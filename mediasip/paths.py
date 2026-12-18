"""Filesystem locations used by MediaSip."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .constants import APP_ID


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Directory containing read-only assets bundled by PyInstaller."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def asset_path(name: str) -> Path:
    """Find an asset in the bundled resources or the source checkout."""
    candidates = [
        bundle_dir() / "assets" / name,
        Path(__file__).resolve().parent / "assets" / name,
        Path(__file__).resolve().parent.parent / "assets" / name,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    if value:
        return Path(value).expanduser()
    return None


def _unix_data_root() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))


def _unix_config_root() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))


def data_home() -> Path:
    override = _env_path("MEDIASIP_DATA_DIR")
    if override:
        return override
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "MediaSip"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MediaSip"
    return _unix_data_root() / APP_ID


def config_dir() -> Path:
    override = _env_path("MEDIASIP_CONFIG_DIR")
    if override:
        return override
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "MediaSip"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MediaSip"
    return _unix_config_root() / APP_ID


def config_file() -> Path:
    return config_dir() / "config.json"


def tools_dir() -> Path:
    """Return the managed tools directory.

    Priority:
      1. ``MEDIASIP_TOOLS_DIR`` (used by tests and custom builds)
      2. The install layout ``<data>/app/MediaSip`` + ``<data>/tools``
      3. The source checkout ``<repo>/tools``
      4. The per-user data directory ``<data>/tools``
    """
    override = _env_path("MEDIASIP_TOOLS_DIR")
    if override:
        return override

    candidates: list[Path] = []
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([exe_dir.parent / "tools", exe_dir / "tools"])
    else:
        candidates.append(Path(__file__).resolve().parent.parent / "tools")
    candidates.append(data_home() / "tools")

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    if is_frozen():
        return candidates[0]
    # Source runs normally use the per-user tools directory when no local tools
    # directory exists, which matches a previous installation.
    return candidates[-1]


def executable_name(tool: str) -> str:
    suffix = ".exe" if sys.platform == "win32" else ""
    return f"{tool}{suffix}"
