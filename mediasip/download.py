"""Command builders and the subprocess runner for actual downloads."""

from __future__ import annotations

import os
import math
import re
import signal
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from . import constants as c
from . import paths

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07]*(?:\x07|\x1b\\)"
    r"|\x1b[@-_]"
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_BARE_HOST_RE = re.compile(
    r"^(?:www\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?(?:[/?#]\S*)?$"
)
_SPOTDL_COMPLETE_RE = re.compile(r"\b(\d+)\s*/\s*(\d+)\s+complete\b")
_SPOTDL_ERROR_RE = re.compile(
    r"\b[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)\b"
    r"|^ERROR\b"
    r"|No results found"
    r"|Traceback \(most recent call last\)"
    r"|download error -",
    re.IGNORECASE | re.MULTILINE,
)

MEDIA_EXTENSIONS = frozenset(
    {
        ".mp3",
        ".m4a",
        ".ogg",
        ".opus",
        ".flac",
        ".wav",
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".m4v",
        ".avi",
    }
)

PROGRESS_PREFIX = "@MEDIASIP@|"
PROGRESS_TEMPLATE = (
    "download:" + PROGRESS_PREFIX
    + "%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(info.title)s"
)
OUTPUT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"
SPOTDL_OUTPUT_TEMPLATE = "{artists} - {title}.{output-ext}"


class ToolMissingError(RuntimeError):
    def __init__(self, tool: str, message: str | None = None):
        self.tool = tool
        super().__init__(
            message
            or f"{c.TOOL_LABELS.get(tool, tool)} is not installed yet. "
            "Open Tools → Update tools to install it."
        )


class RunnerError(RuntimeError):
    """A download process could not be started."""


@dataclass(frozen=True)
class DownloadSpec:
    kind: str
    engine: str
    url: str
    save_dir: Path
    command: tuple[str, ...]


@dataclass(frozen=True)
class RunResult:
    returncode: int
    canceled: bool


@dataclass(frozen=True)
class ProgressUpdate:
    percent: float | None
    speed: str
    eta: str
    title: str


def normalize_url(value: str) -> str | None:
    """Extract and validate the first URL from pasted text."""
    if not isinstance(value, str):
        return None
    match = _URL_RE.search(value)
    if match:
        url = match.group(0)
    else:
        token = value.strip().split(maxsplit=1)[0] if value.strip() else ""
        if not token or not _BARE_HOST_RE.match(token):
            return None
        url = f"https://{token}"

    # Trim punctuation that surrounds URLs in chat messages, while keeping
    # balanced parentheses that belong to the URL itself.
    while url and url[-1] in ".,;:!?":
        url = url[:-1]
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    while url.endswith("]") and url.count("[") < url.count("]"):
        url = url[:-1]
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    if "." not in parsed.hostname and parsed.hostname != "localhost":
        return None
    return url


def is_spotify_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in c.SPOTIFY_HOSTS or host.endswith(".spotify.com")


def music_engine_for(url: str) -> str:
    return "spotdl" if is_spotify_url(url) else "yt-dlp"


def is_youtube_playlist_url(url: str) -> bool:
    """True for a playlist-only YouTube/YouTube Music URL.

    URLs that also contain a video id (``watch?v=...&list=...``) are treated as
    a single video, matching the ``--no-playlist`` flag used for downloads.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host != "youtube.com" and not host.endswith(".youtube.com"):
        return False
    query = parse_qs(parsed.query)
    return "list" in query and "v" not in query


def build_video_format(quality: str, max_bitrate: str = "auto") -> str:
    """Build the requested MP4 selector, optionally capped by height/bitrate.

    Base selector for "best" and "auto"::

        bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]
    """
    quality_values = {value for value, _label in c.VIDEO_QUALITIES}
    bitrate_values = {value for value, _label in c.VIDEO_MAX_BITRATES}
    if quality not in quality_values:
        raise ValueError(f"Unknown video quality: {quality}")
    if max_bitrate not in bitrate_values:
        raise ValueError(f"Unknown video bitrate cap: {max_bitrate}")

    filters = ""
    if quality != "best":
        filters += f"[height<={quality[:-1]}]"
    if max_bitrate != "auto":
        filters += f"[vbr<={max_bitrate}]"
    return f"bv[ext=mp4]{filters}+ba[ext=m4a]/b[ext=mp4]{filters}"


def _validate_music_choices(music_format: str, bitrate: str) -> None:
    format_values = {value for value, _label in c.MUSIC_FORMATS}
    bitrate_values = {value for value, _label in c.MUSIC_BITRATES}
    if music_format not in format_values:
        raise ValueError(f"Unknown music format: {music_format}")
    if bitrate not in bitrate_values:
        raise ValueError(f"Unknown music bitrate: {bitrate}")


def _validate_save_dir(save_dir: Path) -> Path:
    if not str(save_dir).strip():
        raise ValueError("A save folder is required.")
    return _absolute_path(save_dir)


def _absolute_path(value: Path | str) -> Path:
    """Absolute path without resolving symlinks.

    The engine is launched with its working directory set to the download
    folder, so every relative path in the command must be made absolute first.
    """
    return Path(os.path.abspath(os.fspath(Path(value).expanduser())))


def _resolve_tool(tool: str, tools_directory: Path | None) -> Path:
    executable = paths.tools_dir() if tools_directory is None else Path(tools_directory)
    executable = _absolute_path(executable / paths.executable_name(tool))
    if not executable.is_file():
        raise ToolMissingError(tool)
    return executable


def _ffmpeg_args(executable: Path) -> list[str]:
    """Use an ffmpeg bundled beside the tool when one is present."""
    local = executable.parent / paths.executable_name("ffmpeg")
    if local.is_file():
        return ["--ffmpeg-location", str(executable.parent)]
    return []


def _cookie_args_ytdlp(cookie_file: str | None) -> list[str]:
    return ["--cookies", cookie_file] if cookie_file else []


def _cookie_args_spotdl(cookie_file: str | None) -> list[str]:
    return ["--cookie-file", cookie_file] if cookie_file else []


def _ytdlp_common(
    executable: Path,
    *,
    no_playlist: bool,
) -> list[str]:
    args = [
        str(executable),
        "--ignore-config",
        "--newline",
        "--progress-template",
        PROGRESS_TEMPLATE,
        "--no-mtime",
    ]
    if no_playlist:
        args.append("--no-playlist")
    args.extend(_ffmpeg_args(executable))
    return args


def build_video_command(
    yt_dlp: Path,
    url: str,
    save_dir: Path,
    *,
    quality: str = "best",
    max_bitrate: str = "auto",
    cookie_file: str | None = None,
) -> list[str]:
    directory = _validate_save_dir(save_dir)
    executable = _absolute_path(yt_dlp)
    selector = build_video_format(quality, max_bitrate)
    args = _ytdlp_common(executable, no_playlist=True)
    args.extend(
        [
            "-f",
            selector,
            "--merge-output-format",
            c.VIDEO_MERGE_FORMAT,
            "-P",
            str(directory),
            "-o",
            OUTPUT_TEMPLATE,
        ]
    )
    args.extend(_cookie_args_ytdlp(cookie_file))
    args.append(url)
    return args


def build_ytdlp_music_command(
    yt_dlp: Path,
    url: str,
    save_dir: Path,
    *,
    music_format: str = "mp3",
    bitrate: str = "192k",
    cookie_file: str | None = None,
) -> list[str]:
    _validate_music_choices(music_format, bitrate)
    directory = _validate_save_dir(save_dir)
    executable = _absolute_path(yt_dlp)
    args = _ytdlp_common(executable, no_playlist=True)
    args.extend(
        [
            "-f",
            "bestaudio/best",
            "-x",
            "--audio-format",
            music_format,
            "--embed-metadata",
        ]
    )
    # WAV has no cover-art slot; yt-dlp reports a postprocessing error if
    # thumbnail embedding is requested for it. Metadata still works.
    if music_format != "wav":
        args.extend(["--embed-thumbnail", "--convert-thumbnails", "jpg"])
    if is_youtube_playlist_url(url):
        args.extend(
            [
                "--parse-metadata",
                "playlist_index:%(meta_track)s",
                # YouTube Music auto-generated album playlists are titled
                # "Album - <release title>". The per-track album field can
                # point at an older release with the same name; use the
                # playlist release title so media servers keep the releases
                # separate instead of merging them into one album.
                "--parse-metadata",
                "playlist_title:^Album - (?P<meta_album>.+)$",
            ]
        )
    if music_format not in c.LOSSLESS_FORMATS and bitrate != "auto":
        args.extend(["--audio-quality", f"{bitrate.rstrip('kK')}K"])
    args.extend(["-P", str(directory), "-o", OUTPUT_TEMPLATE])
    args.extend(_cookie_args_ytdlp(cookie_file))
    args.append(url)
    return args


def build_spotdl_command(
    spotdl: Path,
    url: str,
    save_dir: Path,
    *,
    music_format: str = "mp3",
    bitrate: str = "192k",
    cookie_file: str | None = None,
) -> list[str]:
    _validate_music_choices(music_format, bitrate)
    # Validate the destination, but let SpotDL write into its working directory.
    # The runner starts SpotDL in the chosen save folder. This avoids a SpotDL
    # quirk where hidden directory names in --output lose their leading dot.
    _validate_save_dir(save_dir)
    executable = _absolute_path(spotdl)
    effective_bitrate = "disable" if music_format in c.LOSSLESS_FORMATS else bitrate
    args = [
        str(executable),
        "download",
        url,
        "--format",
        music_format,
        "--bitrate",
        effective_bitrate,
        "--output",
        SPOTDL_OUTPUT_TEMPLATE,
        "--overwrite",
        "skip",
        "--simple-tui",
        "--print-errors",
    ]
    local_ffmpeg = executable.parent / paths.executable_name("ffmpeg")
    if local_ffmpeg.is_file():
        args.extend(["--ffmpeg", str(local_ffmpeg)])
    args.extend(_cookie_args_spotdl(cookie_file))
    return args


def make_music_spec(
    *,
    url: str,
    save_dir: Path,
    music_format: str,
    bitrate: str,
    cookie_file: str | None,
    tools_directory: Path | None = None,
) -> DownloadSpec:
    engine = music_engine_for(url)
    executable = _resolve_tool(engine, tools_directory)
    if engine == "spotdl":
        command = build_spotdl_command(
            executable,
            url,
            save_dir,
            music_format=music_format,
            bitrate=bitrate,
            cookie_file=cookie_file,
        )
    else:
        command = build_ytdlp_music_command(
            executable,
            url,
            save_dir,
            music_format=music_format,
            bitrate=bitrate,
            cookie_file=cookie_file,
        )
    return DownloadSpec(
        kind="music",
        engine=engine,
        url=url,
        save_dir=_absolute_path(save_dir),
        command=tuple(command),
    )


def make_video_spec(
    *,
    url: str,
    save_dir: Path,
    quality: str,
    max_bitrate: str,
    cookie_file: str | None,
    tools_directory: Path | None = None,
) -> DownloadSpec:
    executable = _resolve_tool("yt-dlp", tools_directory)
    command = build_video_command(
        executable,
        url,
        save_dir,
        quality=quality,
        max_bitrate=max_bitrate,
        cookie_file=cookie_file,
    )
    return DownloadSpec(
        kind="video",
        engine="yt-dlp",
        url=url,
        save_dir=_absolute_path(save_dir),
        command=tuple(command),
    )


def clean_process_line(raw: str) -> str:
    """Remove ANSI codes, carriage-return progress and control characters."""
    text = _ANSI_RE.sub("", raw)
    if "\r" in text:
        pieces = [piece for piece in text.split("\r") if piece.strip()]
        text = pieces[-1] if pieces else ""
    text = "".join(ch for ch in text if ch in "\t" or ord(ch) >= 32)
    return text.strip()


def parse_ytdlp_progress(line: str) -> ProgressUpdate | None:
    cleaned = clean_process_line(line)
    if not cleaned.startswith(PROGRESS_PREFIX):
        return None
    payload = cleaned[len(PROGRESS_PREFIX) :]
    parts = payload.split("|", 3)
    if len(parts) != 4:
        return None
    percent_text, speed, eta, title = (part.strip() for part in parts)
    percent: float | None
    try:
        percent = float(percent_text.rstrip("%"))
    except ValueError:
        percent = None
    if percent is not None and not math.isfinite(percent):
        percent = None
    return ProgressUpdate(
        percent=percent,
        speed="" if speed.upper() in ("NA", "N/A") else speed,
        eta="" if eta.upper() in ("NA", "N/A") else eta,
        title=title,
    )


def parse_spotdl_progress(line: str) -> tuple[int, int] | None:
    match = _SPOTDL_COMPLETE_RE.search(line)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def looks_like_spotdl_error(line: str) -> bool:
    """SpotDL can exit 0 even when tracks failed, so watch its error text."""
    return bool(_SPOTDL_ERROR_RE.search(line))


def media_files(directory: Path) -> set[Path]:
    """Media files directly inside a download folder (not recursive)."""
    try:
        return {
            entry
            for entry in Path(directory).iterdir()
            if entry.is_file() and entry.suffix.lower() in MEDIA_EXTENSIONS
        }
    except OSError:
        return set()


def line_tag(line: str) -> str:
    """Pick a console colour tag for one engine output line."""
    lowered = line.lower()
    if "error" in lowered or "traceback" in lowered or "failed" in lowered:
        return "error"
    if "warning" in lowered or "warn:" in lowered:
        return "warning"
    return "info"


def _tool_environment(executable: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{executable.parent}{os.pathsep}{env.get('PATH', '')}"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["NO_COLOR"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _window_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=_window_flags(),
            )
            try:
                proc.kill()
            except OSError:
                pass
            return
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def run_download(
    spec: DownloadSpec,
    *,
    cancel_event: threading.Event,
    on_line: Callable[[str], None],
    tools_directory: Path | None = None,
) -> RunResult:
    """Run a download, streaming cleaned lines to ``on_line``.

    The engine runs in its own process group so cancel and window-close can
    stop both the downloader and any ffmpeg child it started.
    """
    if cancel_event.is_set():
        return RunResult(-1, True)
    save_dir = _absolute_path(spec.save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    command = list(spec.command)
    executable = _absolute_path(command[0])
    command[0] = str(executable)
    env = _tool_environment(executable)
    popen_kwargs: dict = {
        "cwd": str(save_dir),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = _window_flags()
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(command, **popen_kwargs)
    except OSError as exc:
        raise RunnerError(f"Could not start {executable.name}: {exc}") from exc

    def watch_for_cancel() -> None:
        while proc.poll() is None:
            if cancel_event.wait(0.2):
                _terminate_process_tree(proc)
                return

    watcher = threading.Thread(
        target=watch_for_cancel,
        name="mediasip-cancel-watcher",
        daemon=True,
    )
    watcher.start()

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = clean_process_line(raw_line)
            if line:
                on_line(line)
        returncode = proc.wait()
    except BaseException:
        if proc.poll() is None:
            _terminate_process_tree(proc)
        raise
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass

    return RunResult(returncode=returncode, canceled=cancel_event.is_set())
