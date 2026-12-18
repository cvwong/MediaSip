"""Shared constants for MediaSip."""

from __future__ import annotations

APP_ID = "mediasip"
APP_NAME = "MediaSip"
APP_VERSION = "1.0.3"

# Music tab choices. The values are what the engines understand.
MUSIC_FORMATS: tuple[tuple[str, str], ...] = (
    ("mp3", "MP3"),
    ("flac", "FLAC"),
    ("ogg", "OGG"),
    ("opus", "OPUS"),
    ("m4a", "M4A"),
    ("wav", "WAV"),
)
LOSSLESS_FORMATS = frozenset({"flac", "wav"})

MUSIC_BITRATES: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (source)"),
    ("64k", "64 kbps"),
    ("96k", "96 kbps"),
    ("128k", "128 kbps"),
    ("160k", "160 kbps"),
    ("192k", "192 kbps"),
    ("256k", "256 kbps"),
    ("320k", "320 kbps"),
)

# Video tab choices. The height/vbr filters extend the requested base selector:
#   bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]
VIDEO_QUALITIES: tuple[tuple[str, str], ...] = (
    ("best", "Best available"),
    ("2160p", "2160p (4K)"),
    ("1440p", "1440p (2K)"),
    ("1080p", "1080p (Full HD)"),
    ("720p", "720p (HD)"),
    ("480p", "480p"),
    ("360p", "360p"),
)

VIDEO_MAX_BITRATES: tuple[tuple[str, str], ...] = (
    ("auto", "No limit"),
    ("8000", "8 Mbps"),
    ("4000", "4 Mbps"),
    ("2000", "2 Mbps"),
    ("1000", "1 Mbps"),
)

VIDEO_BASE_SELECTOR = "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]"
VIDEO_MERGE_FORMAT = "mp4"

SPOTIFY_HOSTS = frozenset(
    {
        "open.spotify.com",
        "spotify.com",
        "www.spotify.com",
        "play.spotify.com",
        "spotify.link",
        "spoti.fi",
    }
)

COOKIE_EXTENSION_URL = (
    "https://chromewebstore.google.com/detail/"
    "get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc"
)
COOKIE_EXTENSION_SOURCE_URL = "https://github.com/kairi003/Get-cookies.txt-LOCALLY"

TOOL_REPOS: dict[str, str] = {
    "spotdl": "spotDL/spotify-downloader",
    "yt-dlp": "yt-dlp/yt-dlp",
}
TOOL_LABELS: dict[str, str] = {
    "spotdl": "SpotDL",
    "yt-dlp": "yt-dlp",
}
TOOL_DESCRIPTIONS: dict[str, str] = {
    "spotdl": "Spotify music, metadata and cover art",
    "yt-dlp": "Video downloads and non-Spotify audio",
}
