from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from mediasip.download import DownloadSpec, run_download


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _spec(self, source: str) -> DownloadSpec:
        return DownloadSpec(
            kind="music",
            engine="yt-dlp",
            url="https://example.invalid/test",
            save_dir=self.root,
            command=(sys.executable, "-u", "-c", source),
        )

    def test_streams_cleaned_lines(self) -> None:
        source = (
            "print('Downloading 50%\\rStill working');"
            "print('\\x1b[31mred\\x1b[0m');"
            "print('last line')"
        )
        lines: list[str] = []
        result = run_download(
            self._spec(source),
            cancel_event=threading.Event(),
            on_line=lines.append,
        )
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.canceled)
        # Popen's text mode uses universal newlines, so a bare carriage return
        # reaches us as a line break. The runner still strips ANSI codes.
        self.assertEqual(
            lines,
            ["Downloading 50%", "Still working", "red", "last line"],
        )

    def test_cancel_terminates_long_running_process(self) -> None:
        source = "import time; print('started', flush=True); time.sleep(30)"
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        lines: list[str] = []
        started = time.monotonic()
        try:
            result = run_download(
                self._spec(source),
                cancel_event=cancel,
                on_line=lines.append,
            )
        finally:
            timer.cancel()
        elapsed = time.monotonic() - started
        self.assertTrue(result.canceled)
        self.assertTrue(lines and lines[0] == "started")
        self.assertLess(elapsed, 8.0)
        # A canceled job must not be reported as a successful exit.
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
