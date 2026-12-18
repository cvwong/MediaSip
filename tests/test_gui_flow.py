"""Optional end-to-end GUI checks. They run when an X display is available."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from tkinter import Tk
from unittest.mock import patch

from mediasip.config import Settings
from mediasip.gui import MediaSipApp, NewFolderDialog


@unittest.skipUnless(os.environ.get("DISPLAY"), "requires an X display")
class GuiFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.config = self.root / "config"
        self.downloads = self.root / "downloads"
        self.downloads.mkdir()
        self._old_env = {
            key: os.environ.get(key)
            for key in (
                "MEDIASIP_TOOLS_DIR",
                "MEDIASIP_CONFIG_DIR",
                "MEDIASIP_DATA_DIR",
            )
        }
        os.environ["MEDIASIP_TOOLS_DIR"] = str(self.tools)
        os.environ["MEDIASIP_CONFIG_DIR"] = str(self.config)
        os.environ["MEDIASIP_DATA_DIR"] = str(self.root / "data")
        self.tk = Tk(className="MediaSip")
        self.tk.withdraw()
        self.app = MediaSipApp(self.tk, auto_check=False)
        self._warnings = patch("mediasip.gui.messagebox.showwarning")
        self._warnings.start()
        self.addCleanup(self._finish)

    def _finish(self) -> None:
        try:
            self._warnings.stop()
        finally:
            try:
                for after_id in self.tk.tk.call("after", "info"):
                    self.tk.after_cancel(after_id)
                self.tk.destroy()
            except Exception:
                pass
            for key, value in self._old_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            self._tmp.cleanup()

    def _fake_tool(self, name: str, body: str) -> None:
        path = self.tools / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def _wait_for_idle(self, timeout: float = 12.0) -> None:
        deadline = time.monotonic() + timeout
        while self.app.busy and time.monotonic() < deadline:
            self.tk.update()
            time.sleep(0.02)
        self.tk.update()
        self.assertFalse(self.app.busy, "the background job did not finish")

    def test_ytdlp_music_download_flow(self) -> None:
        self._fake_tool(
            "yt-dlp",
            'echo "[youtube] fake extractor"\n'
            'echo "@MEDIASIP@| 50.0%|1.0MiB/s|00:01|Test clip"\n'
            'printf "fake audio" > "Test clip [abc].mp3"\n'
            'echo "@MEDIASIP@|100.0%|2.0MiB/s|00:00|Test clip"',
        )
        self.app.music_url_var.set("https://youtu.be/abc123")
        self.app.music_format_var.set("MP3")
        self.app.music_bitrate_var.set("192 kbps")
        with patch(
            "mediasip.gui.filedialog.askdirectory",
            return_value=str(self.downloads),
        ):
            self.app._on_download_music()
        self._wait_for_idle()

        self.assertEqual(
            (self.downloads / "Test clip [abc].mp3").read_bytes(),
            b"fake audio",
        )
        status = self.app.status_label.cget("text")
        self.assertIn("Music saved", status)
        self.assertEqual(str(self.app.download_music_btn["state"]), "normal")
        self.assertEqual(str(self.app.cancel_btn["state"]), "disabled")
        self.assertEqual(str(self.app.open_folder_btn["state"]), "normal")
        self.assertEqual(float(self.app.progress["value"]), 100.0)
        log = self.app.log_text.get("1.0", "end")
        self.assertIn("[youtube] fake extractor", log)
        self.assertIn("Music saved to", log)

    def test_spotdl_error_with_exit_code_zero_is_not_reported_as_success(self) -> None:
        self._fake_tool(
            "spotdl",
            'echo "Fake Artist - Fake Song: Searching for song"\n'
            'echo "1/1 complete"\n'
            'echo "AudioProviderError: YT-DLP download error -"\n'
            "exit 0",
        )
        self.app.music_url_var.set("https://open.spotify.com/track/abc123")
        with patch(
            "mediasip.gui.filedialog.askdirectory",
            return_value=str(self.downloads),
        ):
            self.app._on_download_music()
        self._wait_for_idle()

        status = self.app.status_label.cget("text")
        self.assertIn("SpotDL reported errors", status)
        log = self.app.log_text.get("1.0", "end")
        self.assertIn("AudioProviderError", log)
        self.assertEqual(str(self.app.download_music_btn["state"]), "normal")
        self.assertNotEqual(str(self.app.open_folder_btn["state"]), "normal")
        self.assertFalse(any(self.downloads.iterdir()))

    def test_clear_buttons_empty_link_fields(self) -> None:
        self.app.music_url_var.set("https://youtu.be/abc123")
        self.app.video_url_var.set("https://example.com/video")
        self.app._clear_music_link()
        self.assertEqual(self.app.music_url_var.get(), "")
        self.assertIn("waiting", self.app.music_engine_var.get())
        self.app._clear_video_link()
        self.assertEqual(self.app.video_url_var.get(), "")

    def test_new_folder_creates_subfolder_and_sets_default(self) -> None:
        self.app.music_dir_var.set(str(self.root))
        with patch.object(
            self.app, "_prompt_new_folder_name", return_value="Road Trip"
        ):
            self.app._on_new_folder("music")
        new_folder = self.root / "Road Trip"
        self.assertTrue(new_folder.is_dir())
        self.assertEqual(Path(self.app.music_dir_var.get()), new_folder)
        self.assertIn("New music folder", self.app.status_label.cget("text"))
        self.assertEqual(
            Settings.load(self.config / "config.json").music_dir,
            str(new_folder),
        )

    def test_new_folder_selects_existing_folder(self) -> None:
        existing = self.root / "Existing Video"
        existing.mkdir()
        self.app.video_dir_var.set(str(self.root))
        with patch.object(
            self.app, "_prompt_new_folder_name", return_value="Existing Video"
        ):
            self.app._on_new_folder("video")
        self.assertEqual(Path(self.app.video_dir_var.get()), existing)
        self.assertIn("Existing folder", self.app.status_label.cget("text"))
        self.assertEqual(
            Settings.load(self.config / "config.json").video_dir,
            str(existing),
        )

    def test_new_folder_dialog_validates_name(self) -> None:
        dialog = NewFolderDialog(self.tk, self.app, "music", self.root)
        dialog.name_var.set("bad/name")
        dialog._submit()
        self.assertIsNone(dialog.result)
        self.assertIn("cannot contain", dialog.error_label.cget("text"))
        self.assertTrue(dialog.winfo_exists())
        dialog.name_var.set("Road Trip")
        dialog._submit()
        self.assertEqual(dialog.result, "Road Trip")


if __name__ == "__main__":
    unittest.main()
