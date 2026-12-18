#!/usr/bin/env python3
"""Build the MediaSip desktop app and an offline Linux installer.

Steps:
  1. Resolve the latest SpotDL and yt-dlp GitHub releases and verify/download
     their standalone binaries (a local cache under .cache/downloads is used).
  2. Build the MediaSip GUI as a standalone executable with PyInstaller.
  3. Assemble a payload containing the app, both tools, icons and install.sh.
  4. Create a payload tarball and a self-extracting *.run installer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mediasip import constants as c  # noqa: E402
from mediasip.fetch import FetchError, download_file  # noqa: E402
from mediasip.tools import (  # noqa: E402
    AssetChoice,
    PlatformInfo,
    Release,
    fetch_latest_release,
    probe_tool_version,
    resolve_asset,
)

BUILD_DIR = ROOT / "build"
APP_DIST = BUILD_DIR / "app"
PYI_WORK = BUILD_DIR / "pyinstaller"
PYI_SPEC = BUILD_DIR / "spec"
PAYLOAD_ROOT = BUILD_DIR / "payload"
CACHE_DIR = ROOT / ".cache" / "downloads"
ASSETS_DIR = ROOT / "assets"
DIST_DIR = ROOT / "dist"
MARKER = "__MEDIASIP_PAYLOAD_ARCHIVE_BELOW__"


class BuildError(RuntimeError):
    pass


@dataclass
class ToolArtifact:
    tool: str
    release: Release
    choice: AssetChoice
    path: Path
    actual_sha256: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GiB"


def _chmod_executable(path: Path) -> None:
    if os.name != "nt":
        mode = path.stat().st_mode
        path.chmod(mode | 0o111)


def _download_with_progress(url: str, destination: Path, sha256: str | None) -> None:
    last_percent = -20

    def progress(done: int, total: int) -> None:
        nonlocal last_percent
        if total <= 0:
            return
        percent = int(done * 100 / total)
        if percent >= last_percent + 20 or done == total:
            last_percent = percent
            print(
                f"    {percent:3d}%  {_format_size(done)} / {_format_size(total)}",
                flush=True,
            )

    download_file(
        url,
        destination,
        expected_sha256=sha256,
        progress=progress,
    )


def fetch_tool(tool: str, info: PlatformInfo) -> ToolArtifact:
    """Resolve the latest release, then use or download and verify its asset."""
    label = c.TOOL_LABELS[tool]
    print(f"==> {label}")
    release = fetch_latest_release(tool)
    choice = resolve_asset(tool, release, info)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / choice.name
    expected_version = release.version

    def verify_cached() -> bool:
        if not cached.is_file():
            return False
        if choice.sha256:
            if _sha256_file(cached).lower() != choice.sha256.lower():
                return False
        _chmod_executable(cached)
        if probe_tool_version(cached) != expected_version:
            return False
        return True

    if verify_cached():
        print(f"    Using cached {choice.name} ({expected_version}).")
    else:
        cached.unlink(missing_ok=True)
        print(f"    Downloading {choice.name} ({expected_version}) from GitHub…")
        try:
            _download_with_progress(choice.url, cached, choice.sha256)
        except FetchError as exc:
            raise BuildError(f"Could not download {label}: {exc}") from exc
        _chmod_executable(cached)
        reported = probe_tool_version(cached)
        if reported != expected_version:
            cached.unlink(missing_ok=True)
            raise BuildError(
                f"{label} reported version {reported or 'unknown'}, "
                f"expected {expected_version}."
            )

    actual_sha = _sha256_file(cached)
    if choice.sha256 and actual_sha.lower() != choice.sha256.lower():
        raise BuildError(f"{label} SHA-256 verification failed for {cached}.")
    print(f"    Verified {label} {release.version} ({_format_size(cached.stat().st_size)}).")
    return ToolArtifact(
        tool=tool,
        release=release,
        choice=choice,
        path=cached,
        actual_sha256=actual_sha,
    )


def _require_asset(name: str) -> Path:
    path = ASSETS_DIR / name
    if not path.is_file():
        raise BuildError(
            f"Missing icon asset {name}. Run: python3 assets/make_icon.py"
        )
    return path


def build_app(*, skip_app_build: bool) -> Path:
    app_dir = APP_DIST / c.APP_NAME
    executable = app_dir / (c.APP_NAME + (".exe" if os.name == "nt" else ""))
    if skip_app_build:
        if not executable.is_file():
            raise BuildError(f"Cannot reuse app; {executable} does not exist.")
        print(f"==> Reusing existing app build: {executable}")
        return executable

    try:
        import PyInstaller  # noqa: F401
    except ImportError as exc:
        raise BuildError(
            "PyInstaller is not installed in this Python. Run:\n"
            f"  {sys.executable} -m pip install -r packaging/requirements-build.txt"
        ) from exc

    icon_png = _require_asset("mediasip.png")
    icon_48 = _require_asset("mediasip-48.png")
    icon_ico = _require_asset("mediasip.ico")
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        c.APP_NAME,
        "--windowed",
        "--icon",
        str(icon_ico),
        "--paths",
        str(ROOT),
        "--add-data",
        f"{icon_png}{os.pathsep}assets",
        "--add-data",
        f"{icon_48}{os.pathsep}assets",
        "--distpath",
        str(APP_DIST),
        "--workpath",
        str(PYI_WORK),
        "--specpath",
        str(PYI_SPEC),
        str(ROOT / "app.py"),
    ]
    print("==> Building the MediaSip executable with PyInstaller")
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    log_path = BUILD_DIR / "pyinstaller-build.log"
    log_path.write_text(completed.stdout + "\n" + completed.stderr, encoding="utf-8")
    if completed.returncode != 0:
        tail = "\n".join((completed.stdout + "\n" + completed.stderr).splitlines()[-60:])
        raise BuildError(
            "PyInstaller failed. The last lines of its log follow:\n\n"
            f"{tail}\n\nFull log: {log_path}"
        )
    if not executable.is_file():
        raise BuildError(f"PyInstaller finished but {executable} is missing.")
    print(f"    Built {executable} ({_format_size(executable.stat().st_size)}).")
    print(f"    Full PyInstaller log: {log_path}")
    return executable


def _copy_runtime_assets(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in (
        "mediasip.png",
        "mediasip-256.png",
        "mediasip-128.png",
        "mediasip-64.png",
        "mediasip-48.png",
        "mediasip-32.png",
        "mediasip.svg",
        "mediasip.ico",
    ):
        shutil.copy2(_require_asset(name), target / name)


def assemble_payload(
    artifacts: list[ToolArtifact],
    info: PlatformInfo,
    *,
    package_label: str,
) -> Path:
    package_name = f"{c.APP_NAME}-{c.APP_VERSION}-{package_label}"
    payload_dir = PAYLOAD_ROOT / package_name
    print(f"==> Assembling installer payload: {package_name}")
    if PAYLOAD_ROOT.exists():
        shutil.rmtree(PAYLOAD_ROOT)
    payload_dir.mkdir(parents=True)

    app_built = APP_DIST / c.APP_NAME
    if not app_built.is_dir():
        raise BuildError(f"Built app folder is missing: {app_built}")
    shutil.copytree(app_built, payload_dir / "app")

    tools_dir = payload_dir / "tools"
    tools_dir.mkdir()
    manifest_tools: dict[str, dict] = {}
    installed_at = _utc_now()
    for artifact in artifacts:
        destination_name = artifact.tool + (".exe" if os.name == "nt" else "")
        destination = tools_dir / destination_name
        shutil.copy2(artifact.path, destination)
        _chmod_executable(destination)
        metadata: dict = {
            "version": artifact.release.version,
            "tag": artifact.release.tag,
            "asset": artifact.choice.name,
            "sha256": artifact.actual_sha256,
            "source": (
                f"https://github.com/{c.TOOL_REPOS[artifact.tool]}/releases/tag/"
                f"{artifact.release.tag}"
            ),
            "installed_at": installed_at,
        }
        if artifact.choice.sha256:
            metadata["published_sha256"] = artifact.choice.sha256
        manifest_tools[artifact.tool] = metadata

    manifest = {
        "schema": 1,
        "platform": info.label,
        "updated_at": _utc_now(),
        "tools": manifest_tools,
    }
    (tools_dir / "tools.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    _copy_runtime_assets(payload_dir / "assets")
    shutil.copy2(ROOT / "packaging" / "install.sh", payload_dir / "install.sh")
    _chmod_executable(payload_dir / "install.sh")
    shutil.copy2(
        ROOT / "packaging" / "README-installer.txt", payload_dir / "README.txt"
    )
    shutil.copy2(
        ROOT / "packaging" / "THIRD-PARTY-NOTICES.txt",
        payload_dir / "THIRD-PARTY-NOTICES.txt",
    )
    (payload_dir / "VERSION").write_text(c.APP_VERSION + "\n", encoding="utf-8")
    (payload_dir / "PLATFORM").write_text(package_label + "\n", encoding="utf-8")
    return payload_dir


def make_tarball(payload_dir: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(destination, "w:gz", compresslevel=6) as archive:
        archive.add(payload_dir, arcname=payload_dir.name)
    print(f"    Wrote {destination}")


def _extractor_header(package_name: str) -> str:
    return f"""#!/bin/sh
# Self-extracting MediaSip installer. The archive follows the marker line below.
set -eu
SELF="$0"
TMP="$(mktemp -d "${{TMPDIR:-/tmp}}/mediasip-installer.XXXXXX")"
cleanup() {{ rm -rf "$TMP"; }}
trap cleanup EXIT HUP INT TERM
LINE="$(awk -v marker="{MARKER}" '$0 == marker {{ print NR + 1; exit 0 }}' "$SELF")"
if [ -z "${{LINE:-}}" ]; then
    echo "Error: the installer payload is missing." >&2
    exit 1
fi
tail -n +"$LINE" "$SELF" | tar -xzf - -C "$TMP"
PKG_DIR="$TMP/{package_name}"
if [ ! -x "$PKG_DIR/install.sh" ]; then
    echo "Error: the unpacked installer payload is incomplete." >&2
    exit 1
fi
"$PKG_DIR/install.sh" "$@"
status=$?
exit "$status"
{MARKER}
"""


def make_self_extracting_installer(
    payload_dir: Path,
    tar_path: Path,
    destination: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    header = _extractor_header(payload_dir.name).encode("utf-8")
    with destination.open("wb") as output, tar_path.open("rb") as source:
        output.write(header)
        shutil.copyfileobj(source, output, length=1024 * 1024)
    _chmod_executable(destination)
    print(f"    Wrote {destination} ({_format_size(destination.stat().st_size)})")


def write_checksums(paths: list[Path], destination: Path) -> None:
    lines = []
    for path in paths:
        lines.append(f"{_sha256_file(path)}  {path.name}")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"    Wrote {destination}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the MediaSip application and an offline Linux installer "
            "containing the latest GitHub releases of SpotDL and yt-dlp."
        )
    )
    parser.add_argument(
        "--skip-app-build",
        action="store_true",
        help="reuse the existing PyInstaller output under build/app",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DIST_DIR,
        help="where installer artifacts are written (default: dist)",
    )
    args = parser.parse_args(argv)

    if platform.system().lower() != "linux":
        raise BuildError(
            "This packaging script builds the Linux installer. The app code and "
            "tool updater are cross-platform, but this installer layout uses a "
            ".desktop launcher and a self-extracting shell installer."
        )

    info = PlatformInfo.detect()
    arch_label = {"x86_64": "x64", "arm64": "arm64"}.get(info.machine, info.machine)
    package_label = f"{info.system}-{arch_label}"
    package_name = f"{c.APP_NAME}-{c.APP_VERSION}-{package_label}"
    output_dir = args.output_dir.resolve()

    print(f"{c.APP_NAME} {c.APP_VERSION} packaging")
    print(f"  Project : {ROOT}")
    print(f"  Platform: {info.label}")
    print()

    artifacts = [fetch_tool(tool, info) for tool in ("spotdl", "yt-dlp")]
    print()
    executable = build_app(skip_app_build=args.skip_app_build)
    print(f"  App executable: {executable}")
    print()
    payload_dir = assemble_payload(artifacts, info, package_label=package_label)
    print()

    output_dir.mkdir(parents=True, exist_ok=True)
    tar_path = output_dir / f"{package_name}.tar.gz"
    installer_path = output_dir / f"{package_name}-Installer.run"
    make_tarball(payload_dir, tar_path)
    make_self_extracting_installer(payload_dir, tar_path, installer_path)
    checksum_path = output_dir / f"{package_name}-SHA256SUMS.txt"
    write_checksums([installer_path, tar_path], checksum_path)

    print()
    print("Installer ready:")
    print(f"  {installer_path}")
    print(f"  {tar_path}")
    print(f"  {checksum_path}")
    print()
    print("Run it with:")
    print(f'  "{installer_path}"')
    print("or, without the confirmation prompt:")
    print(f'  "{installer_path}" --yes')
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BuildError as exc:
        print(f"\nBuild failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
    except FetchError as exc:
        print(f"\nGitHub request failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
