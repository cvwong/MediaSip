"""Download, verify and update the managed SpotDL and yt-dlp binaries.

The tools are independent executables published on GitHub Releases. MediaSip
keeps them inside its own ``tools/`` directory and records their versions and
SHA-256 digests in ``tools.json``.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from . import constants as c
from . import paths
from .fetch import (
    DownloadCancelled,
    FetchError,
    download_file,
    http_json,
    http_text,
    resolve_redirect,
)

MANIFEST_NAME = "tools.json"
MANIFEST_SCHEMA = 1
TOOL_ORDER = ("spotdl", "yt-dlp")

ProgressFn = Callable[[str], None]
DownloadProgressFn = Callable[[int, int], None]

_VERSION_PATTERN = re.compile(r"\b\d+(?:\.\d+){1,3}\b")


@dataclass(frozen=True)
class PlatformInfo:
    system: str
    machine: str

    @property
    def label(self) -> str:
        return f"{self.system}-{self.machine}"

    @classmethod
    def detect(cls) -> "PlatformInfo":
        system_name = platform.system().lower()
        if system_name.startswith("linux"):
            system = "linux"
        elif system_name.startswith("win"):
            system = "windows"
        elif system_name == "darwin":
            system = "darwin"
        else:
            system = system_name or "unknown"
        machine = platform.machine().lower()
        aliases = {
            "amd64": "x86_64",
            "x64": "x86_64",
            "x86-64": "x86_64",
            "aarch64": "arm64",
            "arm64": "arm64",
            "armv7l": "armv7",
            "i386": "x86",
            "i686": "x86",
            "x86": "x86",
        }
        return cls(system=system, machine=aliases.get(machine, machine))


@dataclass
class Release:
    tool: str
    tag: str
    version: str
    assets: dict[str, str] = field(default_factory=dict)
    digests: dict[str, str] = field(default_factory=dict)
    checksums: dict[str, str] = field(default_factory=dict)
    published_at: str = ""


@dataclass(frozen=True)
class AssetChoice:
    name: str
    url: str
    sha256: str | None
    size: int | None = None


@dataclass
class ToolCheck:
    tool: str
    installed: str | None
    latest: str | None
    update_available: bool
    release: Release | None = None
    error: str | None = None


@dataclass
class UpdateOutcome:
    tool: str
    changed: bool
    installed_before: str | None
    latest: str | None
    error: str | None = None
    canceled: bool = False


def normalize_version(value: str) -> str:
    result = (value or "").strip()
    while result[:1] in ("v", "V"):
        result = result[1:]
    return result


def version_key(value: str) -> tuple[int, ...]:
    numbers = [int(match) for match in re.findall(r"\d+", value or "")]
    return tuple(numbers)


def is_newer(candidate: str, baseline: str | None) -> bool:
    if not baseline:
        return True
    return version_key(candidate) > version_key(baseline)


def asset_candidates(
    tool: str, version: str, platform_info: PlatformInfo | None = None
) -> list[str]:
    """Names of release assets that can run on this platform."""
    info = platform_info or PlatformInfo.detect()
    version_number = normalize_version(version)
    system, machine = info.system, info.machine

    if tool == "spotdl":
        if system == "linux" and machine == "x86_64":
            return [f"spotdl-{version_number}-linux"]
        if system == "windows":
            return [f"spotdl-{version_number}-win32.exe"]
        if system == "darwin":
            return [f"spotdl-{version_number}-darwin"]
        return []

    if tool == "yt-dlp":
        if system == "linux":
            if machine == "x86_64":
                return ["yt-dlp_linux"]
            if machine == "arm64":
                return ["yt-dlp_linux_aarch64"]
        elif system == "windows":
            if machine == "arm64":
                return ["yt-dlp_arm64.exe"]
            if machine == "x86":
                return ["yt-dlp_x86.exe"]
            return ["yt-dlp.exe"]
        elif system == "darwin":
            return ["yt-dlp_macos"]
        return []

    raise ValueError(f"Unknown tool: {tool}")


def _platform_asset_short_name(tool: str, platform_info: PlatformInfo) -> str:
    """A human-readable platform name for error messages."""
    return f"{tool} ({platform_info.label})"


def _release_from_api(tool: str, data: dict) -> Release:
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise FetchError("GitHub returned a release without a tag.")
    assets: dict[str, str] = {}
    digests: dict[str, str] = {}
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        url = asset.get("browser_download_url")
        if not isinstance(name, str) or not isinstance(url, str):
            continue
        assets[name] = url
        digest = asset.get("digest")
        if isinstance(digest, str) and digest.lower().startswith("sha256:"):
            digests[name] = digest.split(":", 1)[1]
    return Release(
        tool=tool,
        tag=tag,
        version=normalize_version(tag),
        assets=assets,
        digests=digests,
        published_at=str(data.get("published_at") or ""),
    )


def _release_from_redirect(tool: str, timeout: float) -> Release:
    """Fallback for API rate limits: find the tag and build asset URLs."""
    repo = c.TOOL_REPOS[tool]
    final_url = resolve_redirect(
        f"https://github.com/{repo}/releases/latest", timeout=timeout
    )
    tag = final_url.rstrip("/").split("/")[-1]
    if not tag or tag == "latest":
        raise FetchError("Could not determine the latest release tag from GitHub.")
    version = normalize_version(tag)
    platform_info = PlatformInfo.detect()
    names = asset_candidates(tool, version, platform_info)
    if tool == "yt-dlp":
        names = [*names, "SHA2-256SUMS"]
    asset_base = f"https://github.com/{repo}/releases/download/{quote(tag, safe='')}"
    assets = {
        name: f"{asset_base}/{quote(name, safe='')}"
        for name in names
    }
    return Release(tool=tool, tag=tag, version=version, assets=assets)


def fetch_latest_release(tool: str, timeout: float = 30) -> Release:
    """Return the latest stable GitHub release for ``tool``."""
    repo = c.TOOL_REPOS[tool]
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        data = http_json(api_url, timeout=timeout)
        if not isinstance(data, dict):
            raise FetchError("GitHub returned an unexpected release response.")
        return _release_from_api(tool, data)
    except FetchError as exc:
        message = str(exc)
        retryable = any(
            token in message
            for token in ("rate limit", "HTTP 403", "HTTP 429", "unreadable response")
        )
        if not retryable:
            raise
        try:
            return _release_from_redirect(tool, timeout=timeout)
        except FetchError:
            raise exc from None


def _load_checksums(release: Release, timeout: float = 30) -> dict[str, str]:
    """Fetch yt-dlp's SHA2-256SUMS once, if the release provides it."""
    if release.checksums:
        return release.checksums
    sums_url = release.assets.get("SHA2-256SUMS")
    if not sums_url:
        return {}
    text = http_text(sums_url, timeout=timeout)
    parsed: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if match:
            parsed[match.group(2)] = match.group(1).lower()
    release.checksums.update(parsed)
    return release.checksums


def resolve_asset(
    tool: str,
    release: Release,
    platform_info: PlatformInfo | None = None,
    *,
    fetch_checksum: bool = True,
    timeout: float = 30,
) -> AssetChoice:
    """Choose the release asset for this platform and its known SHA-256."""
    info = platform_info or PlatformInfo.detect()
    candidates = asset_candidates(tool, release.version, info)
    if not candidates:
        raise FetchError(
            f"{c.TOOL_LABELS[tool]} does not publish a prebuilt binary for "
            f"{info.system}/{info.machine}."
        )
    for name in candidates:
        url = release.assets.get(name)
        if not url:
            continue
        digest = release.digests.get(name)
        if fetch_checksum and not digest:
            checksums = _load_checksums(release, timeout=timeout)
            digest = checksums.get(name)
        return AssetChoice(name=name, url=url, sha256=digest)
    expected = ", ".join(candidates)
    raise FetchError(
        f"The {c.TOOL_LABELS[tool]} release {release.tag} does not contain "
        f"the expected build ({expected})."
    )


def _tool_environment(executable: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{executable.parent}{os.pathsep}{env.get('PATH', '')}"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["NO_COLOR"] = "1"
    return env


def _subprocess_flags() -> dict:
    flags: dict = {}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        flags["creationflags"] = subprocess.CREATE_NO_WINDOW
    return flags


def probe_tool_version(executable: Path, timeout: float = 45) -> str | None:
    """Run ``<tool> --version`` and return the version string it reports."""
    try:
        completed = subprocess.run(
            [str(executable), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_tool_environment(executable),
            **_subprocess_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = f"{completed.stdout}\n{completed.stderr}"
    for line in output.splitlines():
        match = _VERSION_PATTERN.search(line.strip())
        if match:
            return match.group(0)
    return None


def tool_path(tool: str, tools_directory: Path | None = None) -> Path:
    directory = Path(tools_directory) if tools_directory else paths.tools_dir()
    return directory / paths.executable_name(tool)


def _manifest_path(tools_directory: Path) -> Path:
    return Path(tools_directory) / MANIFEST_NAME


def read_manifest(tools_directory: Path | None = None) -> dict:
    directory = Path(tools_directory) if tools_directory else paths.tools_dir()
    try:
        with _manifest_path(directory).open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {"schema": MANIFEST_SCHEMA, "platform": PlatformInfo.detect().label, "tools": {}}
    if not isinstance(raw, dict):
        raw = {}
    tools = raw.get("tools")
    if not isinstance(tools, dict):
        tools = {}
    raw["tools"] = tools
    raw.setdefault("schema", MANIFEST_SCHEMA)
    raw.setdefault("platform", PlatformInfo.detect().label)
    return raw


def write_manifest(tools_directory: Path, manifest: dict) -> None:
    directory = Path(tools_directory)
    directory.mkdir(parents=True, exist_ok=True)
    manifest["schema"] = MANIFEST_SCHEMA
    manifest["platform"] = manifest.get("platform") or PlatformInfo.detect().label
    manifest["updated_at"] = _utc_now()
    path = _manifest_path(directory)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, path)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_tool_install(
    tools_directory: Path, tool: str, metadata: dict, platform_info: PlatformInfo | None = None
) -> None:
    manifest = read_manifest(tools_directory)
    info = platform_info or PlatformInfo.detect()
    manifest["schema"] = MANIFEST_SCHEMA
    manifest["platform"] = info.label
    manifest["tools"][tool] = metadata
    write_manifest(tools_directory, manifest)


def get_installed_version(
    tool: str,
    tools_directory: Path | None = None,
    *,
    probe: bool = False,
) -> str | None:
    """Version of a tool that is actually present on disk."""
    executable = tool_path(tool, tools_directory)
    if not executable.is_file():
        return None
    manifest = read_manifest(tools_directory)
    entry = manifest.get("tools", {}).get(tool)
    if isinstance(entry, dict):
        version = entry.get("version")
        if isinstance(version, str) and version.strip():
            return normalize_version(version)
    if probe:
        found = probe_tool_version(executable)
        if found:
            return normalize_version(found)
    return None


def installed_versions(tools_directory: Path | None = None) -> dict[str, str | None]:
    return {
        tool: get_installed_version(tool, tools_directory)
        for tool in TOOL_ORDER
    }


def install_release(
    tool: str,
    release: Release,
    tools_directory: Path,
    *,
    progress: ProgressFn | None = None,
    download_progress: DownloadProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    platform_info: PlatformInfo | None = None,
) -> dict:
    """Download, verify and atomically install one tool. Returns manifest data."""
    directory = Path(tools_directory)
    directory.mkdir(parents=True, exist_ok=True)
    choice = resolve_asset(tool, release, platform_info)
    destination = directory / paths.executable_name(tool)
    tmp_suffix = os.path.splitext(destination.name)[1]
    tmp = directory / f".{destination.stem}.new-{os.getpid()}{tmp_suffix}"
    label = c.TOOL_LABELS[tool]

    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("Update canceled.")
    if progress:
        progress(f"Downloading {label} {release.version}…")
    try:
        actual_sha = download_file(
            choice.url,
            tmp,
            expected_sha256=choice.sha256,
            progress=download_progress,
            cancel_event=cancel_event,
        )
        if os.name != "nt":
            tmp.chmod(0o755)
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Update canceled.")
        if progress:
            progress(f"Verifying {label} {release.version}…")
        reported = probe_tool_version(tmp)
        expected = normalize_version(release.version)
        if reported != expected:
            raise FetchError(
                f"The downloaded {label} binary reported "
                f"{reported or 'no version'}; expected {expected}. It was not installed."
            )
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Update canceled.")
        os.replace(tmp, destination)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise FetchError(f"Could not replace {label}: {exc}") from exc
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    metadata = {
        "version": release.version,
        "tag": release.tag,
        "asset": choice.name,
        "sha256": actual_sha,
        "source": f"https://github.com/{c.TOOL_REPOS[tool]}/releases/tag/{release.tag}",
        "installed_at": _utc_now(),
    }
    if choice.sha256:
        metadata["published_sha256"] = choice.sha256
    return metadata


def check_for_updates(
    tools_directory: Path | None = None,
    *,
    timeout: float = 30,
    probe: bool = True,
) -> dict[str, ToolCheck]:
    """Compare installed tools to the latest stable GitHub releases."""
    directory = Path(tools_directory) if tools_directory else paths.tools_dir()
    checks: dict[str, ToolCheck] = {}
    for tool in TOOL_ORDER:
        installed = get_installed_version(tool, directory, probe=probe)
        try:
            release = fetch_latest_release(tool, timeout=timeout)
            latest = release.version
            checks[tool] = ToolCheck(
                tool=tool,
                installed=installed,
                latest=latest,
                update_available=installed is None or is_newer(latest, installed),
                release=release,
            )
        except FetchError as exc:
            checks[tool] = ToolCheck(
                tool=tool,
                installed=installed,
                latest=None,
                update_available=False,
                error=str(exc),
            )
    return checks


def update_tools(
    tools_directory: Path | None = None,
    *,
    progress: ProgressFn | None = None,
    download_progress: DownloadProgressFn | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30,
) -> list[UpdateOutcome]:
    """Install missing tools and update any tool that is behind GitHub."""
    directory = Path(tools_directory) if tools_directory else paths.tools_dir()
    directory.mkdir(parents=True, exist_ok=True)
    outcomes: list[UpdateOutcome] = []

    for tool in TOOL_ORDER:
        if cancel_event is not None and cancel_event.is_set():
            outcomes.append(
                UpdateOutcome(tool, False, None, None, None, canceled=True)
            )
            break
        label = c.TOOL_LABELS[tool]
        installed = get_installed_version(tool, directory, probe=True)
        try:
            if progress:
                progress(f"Checking {label} on GitHub…")
            release = fetch_latest_release(tool, timeout=timeout)
            if installed is not None and not is_newer(release.version, installed):
                outcomes.append(
                    UpdateOutcome(tool, False, installed, release.version)
                )
                if progress:
                    progress(f"{label} {installed} is up to date.")
                continue
            metadata = install_release(
                tool,
                release,
                directory,
                progress=progress,
                download_progress=download_progress,
                cancel_event=cancel_event,
            )
            record_tool_install(directory, tool, metadata)
            outcomes.append(UpdateOutcome(tool, True, installed, release.version))
            if progress:
                progress(f"{label} {release.version} installed.")
        except DownloadCancelled:
            outcomes.append(UpdateOutcome(tool, False, installed, None, canceled=True))
            if progress:
                progress("Update canceled.")
            break
        except FetchError as exc:
            outcomes.append(UpdateOutcome(tool, False, installed, None, str(exc)))
            if progress:
                progress(f"Could not update {label}: {exc}")
    return outcomes


def ffmpeg_status(tools_directory: Path | None = None) -> tuple[bool, str]:
    """Return whether ffmpeg can be found and a useful status/path message."""
    directory = Path(tools_directory) if tools_directory else paths.tools_dir()
    local = directory / paths.executable_name("ffmpeg")
    if local.is_file() and os.access(local, os.X_OK):
        return True, str(local)
    found = None
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry) / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
        if candidate.is_file() and os.access(candidate, os.X_OK):
            found = candidate
            break
    if found:
        return True, str(found)
    return False, "Not found. Install FFmpeg to merge MP4 and convert audio."
