from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from mediasip import constants as c
from mediasip.config import Settings
from mediasip.cookies import inspect_cookie_file
from mediasip.download import (
    ToolMissingError,
    build_spotdl_command,
    build_video_command,
    build_video_format,
    build_ytdlp_music_command,
    clean_process_line,
    is_youtube_playlist_url,
    is_spotify_url,
    line_tag,
    looks_like_spotdl_error,
    make_music_spec,
    make_video_spec,
    media_files,
    music_engine_for,
    normalize_url,
    parse_spotdl_progress,
    parse_ytdlp_progress,
)
from mediasip.gui import validate_folder_name
from mediasip.tools import (
    PlatformInfo,
    Release,
    _release_from_api,
    asset_candidates,
    get_installed_version,
    is_newer,
    normalize_version,
    probe_tool_version,
    read_manifest,
    record_tool_install,
    resolve_asset,
    version_key,
)


class UrlTests(unittest.TestCase):
    def test_extracts_url_from_share_text(self) -> None:
        self.assertEqual(
            normalize_url("Listen to this: https://youtu.be/abc123?t=4. Enjoy!"),
            "https://youtu.be/abc123?t=4",
        )

    def test_adds_scheme_to_bare_host(self) -> None:
        self.assertEqual(normalize_url("youtu.be/abc123"), "https://youtu.be/abc123")

    def test_keeps_balanced_parentheses(self) -> None:
        url = "https://example.com/a_(b)"
        self.assertEqual(normalize_url(f"({url})"), url)
        self.assertEqual(
            normalize_url("https://example.com/video),"),
            "https://example.com/video",
        )

    def test_rejects_non_urls(self) -> None:
        for value in ("", "   ", "hello world", "ftp://example.com/x", "http://localhost-ish"):
            with self.subTest(value=value):
                self.assertIsNone(normalize_url(value))

    def test_spotify_routing(self) -> None:
        spotify = "https://open.spotify.com/track/abc"
        self.assertTrue(is_spotify_url(spotify))
        self.assertEqual(music_engine_for(spotify), "spotdl")
        self.assertTrue(is_spotify_url("https://spotify.link/abc"))
        self.assertFalse(is_spotify_url("https://open.spotify.com.evil.example/track"))
        self.assertEqual(
            music_engine_for("https://music.youtube.com/watch?v=abc"), "yt-dlp"
        )

    def test_playlist_url_detection(self) -> None:
        self.assertTrue(
            is_youtube_playlist_url(
                "https://music.youtube.com/playlist?list=OLAK5uy_abc"
            )
        )
        self.assertTrue(
            is_youtube_playlist_url("https://www.youtube.com/playlist?list=PLabc")
        )
        self.assertFalse(
            is_youtube_playlist_url(
                "https://www.youtube.com/watch?v=abc&list=PLxyz"
            )
        )
        self.assertFalse(is_youtube_playlist_url("https://youtu.be/abc"))
        self.assertFalse(is_youtube_playlist_url("https://example.com/playlist?list=x"))


class FolderNameTests(unittest.TestCase):
    def test_valid_names_are_trimmed(self) -> None:
        self.assertEqual(validate_folder_name("  Road Trip  "), ("Road Trip", None))
        self.assertEqual(
            validate_folder_name("Chicane - Far From The Maddening Crowds"),
            ("Chicane - Far From The Maddening Crowds", None),
        )
        self.assertEqual(validate_folder_name("Café 2024"), ("Café 2024", None))

    def test_invalid_names_are_rejected(self) -> None:
        for name in (
            "",
            "   ",
            ".",
            "..",
            "a/b",
            "a\\b",
            "a:b",
            "a*b",
            "a?b",
            'a"b',
            "a<b",
            "a>b",
            "a|b",
            "bad\nname",
            "trailing.",
            "x" * 256,
        ):
            with self.subTest(name=name):
                cleaned, error = validate_folder_name(name)
                self.assertIsNone(cleaned)
                self.assertIsNotNone(error)


class FormatAndCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.spotdl = self.tools / "spotdl"
        self.ytdlp = self.tools / "yt-dlp"
        self.spotdl.write_text("#!/bin/sh\n", encoding="utf-8")
        self.ytdlp.write_text("#!/bin/sh\n", encoding="utf-8")
        self.save = self.root / "out"
        self.save.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_base_video_selector_matches_requested_expression(self) -> None:
        self.assertEqual(
            build_video_format("best", "auto"),
            "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]",
        )

    def test_video_format_caps(self) -> None:
        self.assertEqual(
            build_video_format("1080p", "auto"),
            "bv[ext=mp4][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]",
        )
        self.assertEqual(
            build_video_format("720p", "4000"),
            "bv[ext=mp4][height<=720][vbr<=4000]+ba[ext=m4a]/"
            "b[ext=mp4][height<=720][vbr<=4000]",
        )
        self.assertEqual(
            build_video_format("best", "2000"),
            "bv[ext=mp4][vbr<=2000]+ba[ext=m4a]/b[ext=mp4][vbr<=2000]",
        )

    def test_rejects_unknown_video_options(self) -> None:
        with self.assertRaises(ValueError):
            build_video_format("999p", "auto")
        with self.assertRaises(ValueError):
            build_video_format("best", "99999")

    def test_video_command(self) -> None:
        command = build_video_command(
            self.ytdlp,
            "https://youtu.be/abc",
            self.save,
            quality="1080p",
            max_bitrate="4000",
            cookie_file="/tmp/cookies.txt",
        )
        self.assertEqual(command[0], str(self.ytdlp))
        self.assertIn("--ignore-config", command)
        self.assertIn("--no-playlist", command)
        self.assertEqual(command[command.index("--merge-output-format") + 1], "mp4")
        selector = command[command.index("-f") + 1]
        self.assertEqual(selector, build_video_format("1080p", "4000"))
        self.assertIn("--cookies", command)
        self.assertEqual(command[-1], "https://youtu.be/abc")
        self.assertIn("%(title)s [%(id)s].%(ext)s", command)

    def test_spotdl_music_command(self) -> None:
        spec = make_music_spec(
            url="https://open.spotify.com/track/abc",
            save_dir=self.save,
            music_format="mp3",
            bitrate="320k",
            cookie_file="/tmp/cookies.txt",
            tools_directory=self.tools,
        )
        command = list(spec.command)
        self.assertEqual(spec.engine, "spotdl")
        self.assertEqual(command[:2], [str(self.spotdl), "download"])
        self.assertEqual(command[2], "https://open.spotify.com/track/abc")
        self.assertEqual(command[command.index("--format") + 1], "mp3")
        self.assertEqual(command[command.index("--bitrate") + 1], "320k")
        self.assertEqual(
            command[command.index("--output") + 1],
            "{artists} - {title}.{output-ext}",
        )
        self.assertEqual(command[command.index("--cookie-file") + 1], "/tmp/cookies.txt")
        self.assertIn("--simple-tui", command)
        self.assertNotIn("--merge-output-format", command)

    def test_spotdl_lossless_disables_bitrate(self) -> None:
        command = build_spotdl_command(
            self.spotdl,
            "https://open.spotify.com/track/abc",
            self.save,
            music_format="flac",
            bitrate="320k",
        )
        self.assertEqual(command[command.index("--bitrate") + 1], "disable")
        self.assertEqual(command[command.index("--format") + 1], "flac")

    def test_ytdlp_music_command_and_bitrates(self) -> None:
        spec = make_music_spec(
            url="https://youtu.be/abc",
            save_dir=self.save,
            music_format="mp3",
            bitrate="192k",
            cookie_file=None,
            tools_directory=self.tools,
        )
        command = list(spec.command)
        self.assertEqual(spec.engine, "yt-dlp")
        self.assertIn("-x", command)
        self.assertEqual(command[command.index("--audio-format") + 1], "mp3")
        self.assertEqual(command[command.index("--audio-quality") + 1], "192K")
        self.assertIn("--embed-metadata", command)
        self.assertIn("--embed-thumbnail", command)
        self.assertEqual(command[command.index("--convert-thumbnails") + 1], "jpg")
        self.assertNotIn("--parse-metadata", command)

        auto = build_ytdlp_music_command(
            self.ytdlp,
            "https://youtu.be/abc",
            self.save,
            music_format="mp3",
            bitrate="auto",
        )
        self.assertNotIn("--audio-quality", auto)

        flac = build_ytdlp_music_command(
            self.ytdlp,
            "https://youtu.be/abc",
            self.save,
            music_format="flac",
            bitrate="320k",
        )
        self.assertNotIn("--audio-quality", flac)
        self.assertEqual(flac[flac.index("--audio-format") + 1], "flac")

        wav = build_ytdlp_music_command(
            self.ytdlp,
            "https://youtu.be/abc",
            self.save,
            music_format="wav",
            bitrate="320k",
        )
        self.assertIn("--embed-metadata", wav)
        self.assertNotIn("--embed-thumbnail", wav)
        self.assertNotIn("--convert-thumbnails", wav)

    def test_ytdlp_playlist_adds_track_and_album_metadata(self) -> None:
        playlist = build_ytdlp_music_command(
            self.ytdlp,
            "https://music.youtube.com/playlist?list=OLAK5uy_abc",
            self.save,
            music_format="mp3",
            bitrate="192k",
        )
        metadata_args = [
            playlist[index + 1]
            for index, value in enumerate(playlist)
            if value == "--parse-metadata"
        ]
        self.assertIn("playlist_index:%(meta_track)s", metadata_args)
        self.assertIn(
            "playlist_title:^Album - (?P<meta_album>.+)$",
            metadata_args,
        )
        self.assertIn("--embed-thumbnail", playlist)

        single = build_ytdlp_music_command(
            self.ytdlp,
            "https://music.youtube.com/watch?v=abc&list=OLAK5uy_abc",
            self.save,
            music_format="mp3",
            bitrate="192k",
        )
        self.assertIn("--no-playlist", single)
        self.assertNotIn("--parse-metadata", single)

    def test_video_spec_requires_ytdlp(self) -> None:
        self.ytdlp.unlink()
        with self.assertRaises(ToolMissingError):
            make_video_spec(
                url="https://example.com/video",
                save_dir=self.save,
                quality="best",
                max_bitrate="auto",
                cookie_file=None,
                tools_directory=self.tools,
            )

    def test_local_ffmpeg_is_preferred(self) -> None:
        ffmpeg = self.tools / "ffmpeg"
        ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")
        video = build_video_command(
            self.ytdlp, "https://example.com/v", self.save
        )
        self.assertEqual(video[video.index("--ffmpeg-location") + 1], str(self.tools))
        audio = build_ytdlp_music_command(
            self.ytdlp, "https://example.com/a", self.save
        )
        self.assertEqual(audio[audio.index("--ffmpeg-location") + 1], str(self.tools))
        music = build_spotdl_command(
            self.spotdl, "https://open.spotify.com/track/x", self.save
        )
        self.assertEqual(music[music.index("--ffmpeg") + 1], str(ffmpeg))


class OutputParsingTests(unittest.TestCase):
    def test_clean_process_line(self) -> None:
        self.assertEqual(
            clean_process_line("\x1b[31mERROR\x1b[0m: bad\rDownloading 50%\r"),
            "Downloading 50%",
        )
        self.assertEqual(clean_process_line("  hello\tworld  \n"), "hello\tworld")

    def test_ytdlp_progress(self) -> None:
        update = parse_ytdlp_progress(
            "@MEDIASIP@| 42.5%|1.50MiB/s|00:12|A title | with a pipe"
        )
        self.assertIsNotNone(update)
        assert update is not None
        self.assertEqual(update.percent, 42.5)
        self.assertEqual(update.speed, "1.50MiB/s")
        self.assertEqual(update.eta, "00:12")
        self.assertEqual(update.title, "A title | with a pipe")

        unknown = parse_ytdlp_progress("@MEDIASIP@| N/A|N/A|N/A|Title")
        self.assertIsNotNone(unknown)
        assert unknown is not None
        self.assertIsNone(unknown.percent)
        self.assertEqual(unknown.speed, "")
        self.assertIsNone(parse_ytdlp_progress("regular log line"))

    def test_spotdl_progress(self) -> None:
        self.assertEqual(parse_spotdl_progress("INFO 2/5 complete"), (2, 5))
        self.assertEqual(parse_spotdl_progress("3 / 7 complete"), (3, 7))
        self.assertIsNone(parse_spotdl_progress("5 complete"))

    def test_line_tags(self) -> None:
        self.assertEqual(line_tag("ERROR: there was a problem"), "error")
        self.assertEqual(line_tag("WARNING: something"), "warning")
        self.assertEqual(line_tag("Downloaded 1 track"), "info")

    def test_spotdl_error_detection(self) -> None:
        self.assertTrue(
            looks_like_spotdl_error("AudioProviderError: YT-DLP download error -")
        )
        self.assertTrue(looks_like_spotdl_error("LookupError: No results found for song"))
        self.assertTrue(looks_like_spotdl_error("ERROR: unable to open for writing"))
        self.assertTrue(looks_like_spotdl_error("Traceback (most recent call last):"))
        self.assertFalse(looks_like_spotdl_error("Scott Buckley - Undertow: Done"))
        self.assertFalse(looks_like_spotdl_error("1/1 complete"))
        self.assertFalse(looks_like_spotdl_error("Downloaded 0 errors"))

    def test_media_file_counting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "song.mp3").write_bytes(b"x")
            (directory / "video.MP4").write_bytes(b"x")
            (directory / "song.mp3.part").write_bytes(b"x")
            (directory / "notes.txt").write_text("x", encoding="utf-8")
            self.assertEqual(
                {path.name for path in media_files(directory)},
                {"song.mp3", "video.MP4"},
            )


class CookieTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_extension_export(self) -> None:
        path = self.root / "cookies.txt"
        path.write_text(
            "# Netscape HTTP Cookie File\n"
            "# This file was generated by Get cookies.txt LOCALLY\n"
            ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tabc\n"
            "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\tHSID\tdef\n"
            ".spotify.com\tTRUE\t/\tFALSE\t1999999999\tsp_dc\tghi\n",
            encoding="utf-8",
        )
        report = inspect_cookie_file(path)
        self.assertTrue(report.ok)
        self.assertEqual(report.count, 3)
        self.assertIn("3 cookies", report.message)

    def test_windows_line_endings_and_bom(self) -> None:
        path = self.root / "cookies.txt"
        path.write_bytes(
            "\ufeff# Netscape HTTP Cookie File\r\n"
            ".example.com\tTRUE\t/\tFALSE\t0\tname\tvalue\r\n".encode("utf-8")
        )
        report = inspect_cookie_file(path)
        self.assertTrue(report.ok)
        self.assertEqual(report.count, 1)

    def test_invalid_files(self) -> None:
        missing = inspect_cookie_file(self.root / "nope.txt")
        self.assertFalse(missing.ok)
        empty = self.root / "empty.txt"
        empty.write_text("", encoding="utf-8")
        self.assertFalse(inspect_cookie_file(empty).ok)
        browser_export = self.root / "wrong.txt"
        browser_export.write_text("not a netscape cookie file\n", encoding="utf-8")
        report = inspect_cookie_file(browser_export)
        self.assertFalse(report.ok)
        self.assertEqual(report.count, 0)
        directory = inspect_cookie_file(self.root)
        self.assertFalse(directory.ok)
        self.assertFalse(inspect_cookie_file("").ok)


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "nested" / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_round_trip(self) -> None:
        settings = Settings(
            music_format="flac",
            music_bitrate="320k",
            video_quality="1080p",
            video_max_bitrate="4000",
            cookie_file="/tmp/cookies.txt",
            music_dir="/music",
            video_dir="/video",
            auto_check_updates=False,
            last_update_check=1234.5,
            cached_latest_spotdl="4.6.0",
            cached_latest_ytdlp="2026.12.12",
        )
        self.assertTrue(settings.save(self.path))
        loaded = Settings.load(self.path)
        self.assertEqual(loaded, settings)
        self.assertTrue(self.path.exists())
        self.assertFalse(any(self.path.parent.glob("*.tmp-*")))

    def test_invalid_values_are_sanitized(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            json.dumps(
                {
                    "music_format": "exe",
                    "music_bitrate": "9999k",
                    "video_quality": "10000p",
                    "video_max_bitrate": "nope",
                    "cookie_file": 5,
                    "auto_check_updates": "yes",
                    "last_update_check": "soon",
                    "unknown_future_field": 1,
                }
            ),
            encoding="utf-8",
        )
        loaded = Settings.load(self.path)
        self.assertEqual(loaded.music_format, "mp3")
        self.assertEqual(loaded.music_bitrate, "192k")
        self.assertEqual(loaded.video_quality, "best")
        self.assertEqual(loaded.video_max_bitrate, "auto")
        self.assertEqual(loaded.cookie_file, "")
        self.assertTrue(loaded.auto_check_updates)
        self.assertEqual(loaded.last_update_check, 0.0)

    def test_corrupt_file_falls_back_to_defaults(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not valid json", encoding="utf-8")
        loaded = Settings.load(self.path)
        self.assertEqual(loaded.music_format, "mp3")
        self.assertEqual(loaded.music_bitrate, "192k")


class ToolInfoTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_version_helpers(self) -> None:
        self.assertEqual(normalize_version("v4.6.0"), "4.6.0")
        self.assertEqual(normalize_version("2026.12.12"), "2026.12.12")
        self.assertEqual(version_key("4.6.0"), (4, 6, 0))
        self.assertEqual(version_key("2026.12.12"), (2026, 12, 12))
        self.assertTrue(is_newer("4.6.1", "4.6.0"))
        self.assertTrue(is_newer("2026.12.12", "2026.11.30"))
        self.assertFalse(is_newer("4.6.0", "4.6.0"))
        self.assertFalse(is_newer("4.5.9", "4.6.0"))
        self.assertTrue(is_newer("1.0.0", None))

    def test_platform_asset_names(self) -> None:
        linux_x64 = PlatformInfo("linux", "x86_64")
        self.assertEqual(
            asset_candidates("spotdl", "v4.6.0", linux_x64),
            ["spotdl-4.6.0-linux"],
        )
        self.assertEqual(
            asset_candidates("yt-dlp", "2026.12.12", linux_x64),
            ["yt-dlp_linux"],
        )
        linux_arm = PlatformInfo("linux", "arm64")
        self.assertEqual(asset_candidates("spotdl", "v4.6.0", linux_arm), [])
        self.assertEqual(
            asset_candidates("yt-dlp", "2026.12.12", linux_arm),
            ["yt-dlp_linux_aarch64"],
        )
        windows = PlatformInfo("windows", "x86_64")
        self.assertEqual(
            asset_candidates("spotdl", "v4.6.0", windows),
            ["spotdl-4.6.0-win32.exe"],
        )
        self.assertEqual(
            asset_candidates("yt-dlp", "2026.12.12", windows),
            ["yt-dlp.exe"],
        )
        self.assertEqual(
            asset_candidates("yt-dlp", "2026.12.12", PlatformInfo("darwin", "arm64")),
            ["yt-dlp_macos"],
        )

    def test_release_parsing_and_asset_resolution(self) -> None:
        release = _release_from_api(
            "yt-dlp",
            {
                "tag_name": "2026.12.12",
                "published_at": "2026-12-13T00:16:44Z",
                "assets": [
                    {
                        "name": "yt-dlp_linux",
                        "browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp_linux",
                        "digest": "sha256:abc123",
                    },
                    {
                        "name": "SHA2-256SUMS",
                        "browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/SHA2-256SUMS",
                    },
                ],
            },
        )
        self.assertEqual(release.version, "2026.12.12")
        choice = resolve_asset(
            "yt-dlp",
            release,
            PlatformInfo("linux", "x86_64"),
            fetch_checksum=False,
        )
        self.assertEqual(choice.name, "yt-dlp_linux")
        self.assertEqual(choice.sha256, "abc123")

    def test_missing_asset_is_reported(self) -> None:
        release = Release(
            tool="spotdl",
            tag="v4.6.0",
            version="4.6.0",
            assets={},
        )
        from mediasip.fetch import FetchError

        with self.assertRaises(FetchError):
            resolve_asset(
                "spotdl",
                release,
                PlatformInfo("linux", "x86_64"),
                fetch_checksum=False,
            )
        with self.assertRaises(FetchError):
            resolve_asset(
                "spotdl",
                release,
                PlatformInfo("linux", "arm64"),
                fetch_checksum=False,
            )

    def test_manifest_round_trip(self) -> None:
        metadata = {
            "version": "4.6.0",
            "tag": "v4.6.0",
            "asset": "spotdl-4.6.0-linux",
            "sha256": "deadbeef",
        }
        record_tool_install(
            self.tools,
            "spotdl",
            metadata,
            PlatformInfo("linux", "x86_64"),
        )
        manifest = read_manifest(self.tools)
        self.assertEqual(manifest["tools"]["spotdl"]["version"], "4.6.0")
        self.assertEqual(manifest["platform"], "linux-x86_64")
        self.assertIn("updated_at", manifest)
        # The manifest records a version, but the binary must exist to count.
        self.assertIsNone(get_installed_version("spotdl", self.tools))
        (self.tools / "spotdl").write_text("#!/bin/sh\n", encoding="utf-8")
        self.assertEqual(get_installed_version("spotdl", self.tools), "4.6.0")

    def test_probe_version(self) -> None:
        executable = self.tools / "fake-tool"
        executable.write_text("#!/bin/sh\necho 4.6.0\n", encoding="utf-8")
        executable.chmod(0o755)
        self.assertEqual(probe_tool_version(executable), "4.6.0")
        broken = self.tools / "broken-tool"
        broken.write_text("#!/bin/sh\necho 'no version here'\n", encoding="utf-8")
        broken.chmod(0o755)
        self.assertIsNone(probe_tool_version(broken))
        self.assertIsNone(probe_tool_version(self.tools / "missing-tool"))


if __name__ == "__main__":
    unittest.main()
