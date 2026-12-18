"""User settings persisted as JSON."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from . import constants as c
from . import paths


def _allowed_values(choices: tuple[tuple[str, str], ...]) -> set[str]:
    return {value for value, _label in choices}


FORMAT_VALUES = _allowed_values(c.MUSIC_FORMATS)
BITRATE_VALUES = _allowed_values(c.MUSIC_BITRATES)
QUALITY_VALUES = _allowed_values(c.VIDEO_QUALITIES)
VIDEO_BITRATE_VALUES = _allowed_values(c.VIDEO_MAX_BITRATES)


@dataclass
class Settings:
    """Everything MediaSip remembers between launches."""

    music_format: str = "mp3"
    music_bitrate: str = "192k"
    video_quality: str = "best"
    video_max_bitrate: str = "auto"
    cookie_file: str = ""
    music_dir: str = ""
    video_dir: str = ""
    auto_check_updates: bool = True
    last_update_check: float = 0.0
    cached_latest_spotdl: str = ""
    cached_latest_ytdlp: str = ""

    def normalized(self) -> "Settings":
        """Return a copy with invalid values replaced by safe defaults."""
        copy = Settings(**asdict(self))
        if copy.music_format not in FORMAT_VALUES:
            copy.music_format = "mp3"
        if copy.music_bitrate not in BITRATE_VALUES:
            copy.music_bitrate = "192k"
        if copy.video_quality not in QUALITY_VALUES:
            copy.video_quality = "best"
        if copy.video_max_bitrate not in VIDEO_BITRATE_VALUES:
            copy.video_max_bitrate = "auto"
        if not isinstance(copy.cookie_file, str):
            copy.cookie_file = ""
        if not isinstance(copy.music_dir, str):
            copy.music_dir = ""
        if not isinstance(copy.video_dir, str):
            copy.video_dir = ""
        if not isinstance(copy.auto_check_updates, bool):
            copy.auto_check_updates = True
        try:
            copy.last_update_check = max(0.0, float(copy.last_update_check))
        except (TypeError, ValueError):
            copy.last_update_check = 0.0
        if not isinstance(copy.cached_latest_spotdl, str):
            copy.cached_latest_spotdl = ""
        if not isinstance(copy.cached_latest_ytdlp, str):
            copy.cached_latest_ytdlp = ""
        return copy

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or paths.config_file()
        try:
            with path.open("r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, TypeError):
            return cls()
        if not isinstance(raw, dict):
            return cls()

        known = {field.name for field in fields(cls)}
        values: dict[str, Any] = {}
        for key in known:
            if key in raw:
                values[key] = raw[key]
        try:
            return cls(**values).normalized()
        except TypeError:
            return cls()

    def save(self, path: Path | None = None) -> bool:
        """Write atomically. Returns ``False`` when the config cannot be saved."""
        self.normalize_in_place()
        path = path or paths.config_file()
        tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as handle:
                json.dump(asdict(self), handle, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(tmp, path)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def normalize_in_place(self) -> None:
        fixed = self.normalized()
        for field in fields(self):
            setattr(self, field.name, getattr(fixed, field.name))
