"""Validation for Netscape cookies.txt files.

The Chrome extension "Get cookies.txt LOCALLY" exports the Netscape format used
by curl, yt-dlp and SpotDL. This module never copies cookie values anywhere; it
only counts entries and reports whether the file looks usable.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CookieReport:
    ok: bool
    count: int
    message: str


def inspect_cookie_file(path_value: str | Path) -> CookieReport:
    """Return a safe, user-facing report for a cookies.txt file."""
    text = str(path_value).strip()
    if not text:
        return CookieReport(False, 0, "No cookie file selected.")

    path = Path(text).expanduser()
    if not path.exists():
        return CookieReport(False, 0, "Cookie file not found. Choose it again.")
    if not path.is_file():
        return CookieReport(False, 0, "The cookie path is not a regular file.")

    try:
        if path.stat().st_size == 0:
            return CookieReport(False, 0, "The cookie file is empty.")
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return CookieReport(False, 0, f"Could not read the cookie file: {exc.strerror or exc}")

    count = 0
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # HttpOnly cookies are written as "#HttpOnly_" followed by a normal
        # seven-column Netscape entry.
        if stripped.startswith("#HttpOnly_"):
            stripped = stripped[len("#HttpOnly_") :]
        elif stripped.startswith("#"):
            continue
        columns = stripped.split("\t")
        if len(columns) == 7 and columns[0] and columns[5]:
            count += 1

    if count == 0:
        return CookieReport(
            False,
            0,
            "No Netscape cookie entries found. Use Export → Netscape in the extension.",
        )

    noun = "cookie" if count == 1 else "cookies"
    return CookieReport(True, count, f"{count} {noun} loaded.")
