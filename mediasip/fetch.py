"""Small HTTPS helpers with cancellation, progress and SHA-256 checks."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__

USER_AGENT = f"MediaSip/{__version__} (+https://github.com/; desktop downloader)"
ProgressCallback = Callable[[int, int], None]


class FetchError(RuntimeError):
    """A network or integrity error with a message suitable for the GUI."""


class DownloadCancelled(FetchError):
    """Raised when the user cancels an in-progress transfer."""


def ensure_safe_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise FetchError("Refusing a non-HTTPS download URL.")
    host = (parsed.hostname or "").lower()
    allowed = (
        host == "github.com"
        or host.endswith(".github.com")
        or host.endswith(".githubusercontent.com")
    )
    if host == "api.github.com":
        return
    if not allowed:
        raise FetchError(f"Refusing an unexpected download host: {host or 'unknown'}")


def _http_error_message(exc: urllib.error.HTTPError, url: str) -> str:
    remaining = exc.headers.get("X-RateLimit-Remaining") if exc.headers else None
    if exc.code in (403, 429) and remaining == "0":
        return (
            "GitHub's API rate limit was reached for this network. "
            "Please try again later."
        )
    if exc.code == 404:
        return f"GitHub returned 404 for {url}. The release asset may have been removed."
    return f"GitHub returned HTTP {exc.code} for {url}."


def _open(url: str, timeout: float) -> Any:
    ensure_safe_url(url)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/octet-stream;q=0.9, */*;q=0.8",
        },
    )
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise FetchError(_http_error_message(exc, url)) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, OSError):
            detail = reason.strerror or str(reason)
        else:
            detail = str(reason)
        raise FetchError(f"Could not reach GitHub: {detail}") from exc
    except (TimeoutError, OSError) as exc:
        raise FetchError(f"Could not reach GitHub: {exc}") from exc


def http_json(url: str, timeout: float = 30) -> Any:
    with _open(url, timeout) as response:
        try:
            charset = response.headers.get_content_charset() or "utf-8"
            return json.loads(response.read().decode(charset))
        except (ValueError, UnicodeDecodeError, OSError) as exc:
            raise FetchError(f"GitHub returned an unreadable response: {exc}") from exc


def http_text(url: str, timeout: float = 30) -> str:
    with _open(url, timeout) as response:
        try:
            charset = response.headers.get_content_charset() or "utf-8"
            return response.read().decode(charset, errors="replace")
        except (OSError, UnicodeDecodeError) as exc:
            raise FetchError(f"Could not read the GitHub response: {exc}") from exc


def resolve_redirect(url: str, timeout: float = 30) -> str:
    """Return the final URL after following HTTP redirects."""
    with _open(url, timeout) as response:
        try:
            return response.geturl()
        except OSError as exc:
            raise FetchError(f"Could not resolve {url}: {exc}") from exc


def download_file(
    url: str,
    destination: Path,
    *,
    expected_sha256: str | None = None,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 60,
) -> str:
    """Download ``url`` to ``destination`` atomically and return its SHA-256.

    The partial file has a ``.part`` suffix, so an interrupted update can never
    leave a half-written executable in place.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    digest = hashlib.sha256()
    downloaded = 0

    try:
        with _open(url, timeout) as response, partial.open("wb") as handle:
            total_header = response.headers.get("Content-Length")
            try:
                total = int(total_header) if total_header else 0
            except (TypeError, ValueError):
                total = 0
            if progress:
                progress(0, total)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("Download canceled.")
                try:
                    chunk = response.read(256 * 1024)
                except OSError as exc:
                    raise FetchError(f"The download was interrupted: {exc}") from exc
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                if progress:
                    progress(downloaded, total)
            handle.flush()
            os.fsync(handle.fileno())
        actual = digest.hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            raise FetchError(
                "The downloaded file failed its SHA-256 check and was discarded."
            )
        os.replace(partial, destination)
        return actual
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
