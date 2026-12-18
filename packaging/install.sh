#!/usr/bin/env bash
# MediaSip offline installer (run from an unpacked installer payload).
set -euo pipefail

PAYLOAD_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
APP_NAME="MediaSip"
APP_ID="mediasip"
APP_VERSION="$(cat "$PAYLOAD_DIR/VERSION" 2>/dev/null || printf 'unknown')"
TARGET_PLATFORM="$(cat "$PAYLOAD_DIR/PLATFORM" 2>/dev/null || printf 'unknown')"

ASSUME_YES=0
INSTALL_INTEGRATION=1
PREFIX=""

usage() {
    cat <<'EOF'
MediaSip installer

Usage:
  ./install.sh [--yes] [--no-desktop] [--prefix DIR]

Options:
  --yes           Do not wait for the confirmation prompt.
  --no-desktop    Do not create menu or desktop shortcuts.
  --prefix DIR    Install to DIR instead of ~/.local/share/mediasip.
  -h, --help      Show this help.

The installer copies the bundled MediaSip app, SpotDL and yt-dlp into place.
Your settings and cookies are stored separately and are never removed by an
upgrade.
EOF
}

die() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --yes|-y)
            ASSUME_YES=1
            shift
            ;;
        --no-desktop)
            INSTALL_INTEGRATION=0
            shift
            ;;
        --prefix)
            [ "$#" -ge 2 ] || die "--prefix needs a directory."
            PREFIX="$2"
            shift 2
            ;;
        --prefix=*)
            PREFIX="${1#--prefix=}"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            die "Unknown option: $1"
            ;;
    esac
done

[ -x "$PAYLOAD_DIR/app/MediaSip" ] || die "The app payload is missing."
[ -f "$PAYLOAD_DIR/tools/spotdl" ] || die "The bundled SpotDL binary is missing."
[ -f "$PAYLOAD_DIR/tools/yt-dlp" ] || die "The bundled yt-dlp binary is missing."

if [ -z "$PREFIX" ]; then
    PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/mediasip"
fi
case "$PREFIX" in
    "~")
        PREFIX="$HOME"
        ;;
    "~/"*)
        PREFIX="$HOME/${PREFIX#~/}"
        ;;
esac
case "$PREFIX" in
    /*) ;;
    *) PREFIX="$PWD/$PREFIX" ;;
esac
PREFIX="${PREFIX%/}"

case "$PREFIX" in
    ""|"/"|"$HOME"|"$HOME/.local"|"$HOME/.local/share")
        die "Refusing unsafe install prefix: '${PREFIX:-/}'. Use a dedicated MediaSip folder."
        ;;
esac

BIN_DIR="$HOME/.local/bin"
MENU_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_THEME_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"
DESKTOP_MENU_FILE="$MENU_DIR/$APP_ID.desktop"

DESKTOP_USER_DIR=""
if command -v xdg-user-dir >/dev/null 2>&1; then
    DESKTOP_USER_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
fi
if [ -z "$DESKTOP_USER_DIR" ]; then
    DESKTOP_USER_DIR="$HOME/Desktop"
fi
DESKTOP_LAUNCHER="$DESKTOP_USER_DIR/$APP_ID.desktop"

printf '\nMediaSip %s (%s)\n' "$APP_VERSION" "$TARGET_PLATFORM"
printf '  App folder : %s\n' "$PREFIX"
printf '  Command    : %s/mediasip\n' "$BIN_DIR"
if [ "$INSTALL_INTEGRATION" -eq 1 ]; then
    printf '  Menu icon  : %s\n' "$DESKTOP_MENU_FILE"
    printf '  Desktop    : %s\n' "$DESKTOP_LAUNCHER"
fi
printf '\n'

if ! command -v ffmpeg >/dev/null 2>&1; then
    printf 'Note: FFmpeg was not found on PATH.\n'
    printf '      MediaSip needs FFmpeg to merge MP4 files and convert audio.\n'
    printf '      On Debian/Ubuntu/LMDE: sudo apt install ffmpeg\n\n'
fi

if [ "$ASSUME_YES" -ne 1 ] && [ -t 0 ]; then
    printf 'Press Enter to install, or Ctrl+C to cancel. '
    read -r _ || true
fi

install -d "$PREFIX" "$BIN_DIR"

# Replace the managed folders only. Settings live under the user's config
# directory and are deliberately left untouched.
rm -rf "$PREFIX/app" "$PREFIX/tools" "$PREFIX/assets"
cp -R "$PAYLOAD_DIR/app" "$PREFIX/app"
cp -R "$PAYLOAD_DIR/tools" "$PREFIX/tools"
cp -R "$PAYLOAD_DIR/assets" "$PREFIX/assets"
install -m 0644 "$PAYLOAD_DIR/README.txt" "$PREFIX/README.txt"
install -m 0644 "$PAYLOAD_DIR/THIRD-PARTY-NOTICES.txt" "$PREFIX/THIRD-PARTY-NOTICES.txt"
chmod 0755 "$PREFIX/app/MediaSip" "$PREFIX/tools/spotdl" "$PREFIX/tools/yt-dlp"

write_desktop_entry() {
    local target="$1"
    local exec_path="$PREFIX/app/MediaSip"
    local escaped_exec="$exec_path"
    escaped_exec="${escaped_exec//\\/\\\\}"
    escaped_exec="${escaped_exec//\"/\\\"}"
    escaped_exec="${escaped_exec//%/%%}"

    install -d "$(dirname -- "$target")"
    {
        printf '[Desktop Entry]\n'
        printf 'Version=1.0\n'
        printf 'Type=Application\n'
        printf 'Name=%s\n' "$APP_NAME"
        printf 'GenericName=Music and Video Downloader\n'
        printf 'Comment=Download music and video from shared links\n'
        printf 'Exec="%s" %%U\n' "$escaped_exec"
        printf 'Icon=%s\n' "$PREFIX/assets/mediasip.png"
        printf 'Terminal=false\n'
        printf 'Categories=AudioVideo;\n'
        printf 'Keywords=music;video;download;spotdl;yt-dlp;spotify;youtube;\n'
        printf 'StartupNotify=true\n'
        printf 'StartupWMClass=Mediasip\n'
        printf 'Actions=Tools;\n'
        printf '\n'
        printf '[Desktop Action Tools]\n'
        printf 'Name=Open Tools & updates\n'
        printf 'Exec="%s" --tab tools\n' "$escaped_exec"
    } > "$target"
    chmod 0755 "$target"
}

if [ "$INSTALL_INTEGRATION" -eq 1 ]; then
    install -d "$MENU_DIR"
    THEME_ICONS_SKIPPED=0
    install_theme_icon() {
        local source_file="$1"
        local relative_target="$2"
        if ! install -Dm0644 "$source_file" "$ICON_THEME_DIR/$relative_target" 2>/dev/null; then
            THEME_ICONS_SKIPPED=1
        fi
    }
    install_theme_icon "$PREFIX/assets/mediasip.png" "512x512/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip-256.png" "256x256/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip-128.png" "128x128/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip-64.png" "64x64/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip-48.png" "48x48/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip-32.png" "32x32/apps/$APP_ID.png"
    install_theme_icon "$PREFIX/assets/mediasip.svg" "scalable/apps/$APP_ID.svg"
    if [ "$THEME_ICONS_SKIPPED" -eq 1 ]; then
        printf 'Note: could not write all copies into %s.\n' "$ICON_THEME_DIR"
        printf '      The app still uses its own bundled icon via the desktop entry.\n'
    fi

    write_desktop_entry "$DESKTOP_MENU_FILE"
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$MENU_DIR" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t "$ICON_THEME_DIR" >/dev/null 2>&1 || true
    fi

    if [ -d "$DESKTOP_USER_DIR" ]; then
        write_desktop_entry "$DESKTOP_LAUNCHER"
        if command -v gio >/dev/null 2>&1; then
            gio set "$DESKTOP_LAUNCHER" metadata::trusted true >/dev/null 2>&1 || true
        fi
    fi
fi

if [ -e "$BIN_DIR/mediasip" ] && [ ! -L "$BIN_DIR/mediasip" ]; then
    printf 'Note: %s already exists and is not a symlink; leaving it alone.\n' \
        "$BIN_DIR/mediasip"
else
    ln -sfn "$PREFIX/app/MediaSip" "$BIN_DIR/mediasip"
fi

# Write a small uninstaller next to the installed app. The user's config and
# cookies remain in place.
{
    printf '#!/usr/bin/env bash\n'
    printf 'set -e\n'
    printf 'rm -f -- %q\n' "$DESKTOP_MENU_FILE"
    printf 'rm -f -- %q\n' "$DESKTOP_LAUNCHER"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/512x512/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/256x256/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/128x128/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/64x64/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/48x48/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/32x32/apps/$APP_ID.png"
    printf 'rm -f -- %q\n' "$ICON_THEME_DIR/scalable/apps/$APP_ID.svg"
    printf 'rm -f -- %q\n' "$BIN_DIR/mediasip"
    printf 'rm -rf -- %q\n' "$PREFIX"
    printf 'echo %q\n' "MediaSip was removed. Your settings and cookies were left in place."
} > "$PREFIX/uninstall.sh"
chmod 0755 "$PREFIX/uninstall.sh"

if [ "$INSTALL_INTEGRATION" -eq 1 ] && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$MENU_DIR" >/dev/null 2>&1 || true
fi

printf 'MediaSip %s installed successfully.\n' "$APP_VERSION"
printf '  Launch it from the desktop icon, the applications menu, or:\n'
printf '    %s/mediasip\n' "$BIN_DIR"
printf '  Uninstall later with:\n'
printf '    %s/uninstall.sh\n' "$PREFIX"
