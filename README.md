# MediaSip

MediaSip is a desktop app that turns shared music and video links into saved
files. Paste a link, pick the format, bitrate and destination folder, and let
SpotDL and yt-dlp do the downloading.

It is built as a standalone Linux app and ships with a self-extracting offline
installer that packages the latest official SpotDL and yt-dlp releases from
GitHub. The installer also creates a desktop icon and an applications-menu
entry.

Source code and releases: **https://github.com/cvwong/MediaSip**

![MediaSip Music tab](docs/screenshots/music.png)

## Features

- **Paste and download** - paste a full share message or just a URL. MediaSip
  extracts the first valid HTTP(S) link and copies it into the field. A
  **Clear** button beside **Paste** empties the field for the next link.
- **Music** - Spotify links (`open.spotify.com`, `spotify.link`, `spoti.fi`)
  are downloaded with **SpotDL**, including metadata and cover art. Other music
  links (YouTube Music, SoundCloud, etc.) are downloaded as audio with
  **yt-dlp**. yt-dlp downloads embed artist, album, title and date tags plus a
  JPEG cover (WAV embeds metadata but not cover art), so media servers such as
  Navidrome show the correct artist and artwork. Album playlists (for example
  YouTube Music's "Album - ..." playlists) use the release title from the
  playlist as the album tag, so re-recordings stay separate from older albums
  with a similar name.
- **Music bitrate and format** - MP3, FLAC, OGG, OPUS, M4A or WAV; 64-320 kbps
  or automatic. FLAC/WAV ignore the bitrate selector.
- **Video** - MP4 downloads with **yt-dlp**. Pick a resolution from 360p to 4K
  and an optional maximum video bitrate.
- **Requested yt-dlp selector** - the base selector is exactly:

  ```text
  -f bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4] --merge-output-format mp4
  ```

  Resolution and bitrate limits are added as `[height<=N]` and `[vbr<=N]`
  filters to that selector. The UI shows the exact selector it will use.
- **Separate save locations** - the Music and Video tabs each remember their
  own default folder and open a folder chooser for every download. A folder is
  never chosen silently. Each save card has a **New folder** button that creates
  a subfolder of the current default and selects it as the new default.
- **Cookies** - load a Netscape `cookies.txt` exported by the Chrome extension
  **Get cookies.txt LOCALLY**. MediaSip validates and counts the entries, then
  passes the file to SpotDL as `--cookie-file` and to yt-dlp as `--cookies`.
  Cookie values are never shown or logged.
- **GitHub updates** - the Tools & updates tab compares the installed versions
  with the latest stable GitHub Releases. Updating downloads the matching
  standalone binary, verifies it, replaces it atomically and updates
  `tools.json`. yt-dlp is checked against GitHub's `SHA2-256SUMS`; SpotDL is
  verified by running the binary and checking its reported version.
- **Background check** - at most once every six hours at startup, MediaSip
  checks GitHub and shows an update dot without installing anything by itself.
- **FFmpeg readiness** - shows whether FFmpeg is available, since MP4 merging
  and audio conversion need it.
- **Desktop integration** - generated app icon, desktop shortcut, menu entry,
  CLI launcher and uninstaller.

![MediaSip Video tab](docs/screenshots/video.png)

![MediaSip Tools tab](docs/screenshots/tools.png)

## Download and install

Download the latest offline installer from the
[GitHub Releases page](https://github.com/cvwong/MediaSip/releases/latest):

```text
MediaSip-1.0.3-linux-x64-Installer.run
```

Make it executable and run it:

```bash
chmod +x MediaSip-1.0.3-linux-x64-Installer.run
./MediaSip-1.0.3-linux-x64-Installer.run
```

For an unattended install:

```bash
./MediaSip-1.0.3-linux-x64-Installer.run --yes
```

Installer options:

```text
--yes           Do not wait for the confirmation prompt.
--no-desktop    Do not create menu or desktop shortcuts.
--prefix DIR    Install to DIR instead of ~/.local/share/mediasip.
```

The installer is self-extracting and offline. It contains the compiled app,
the two verified tool binaries, icons and an `install.sh`. Each release also
includes a plain payload tarball for inspection and a SHA-256 checksums file:

```text
MediaSip-1.0.3-linux-x64.tar.gz
MediaSip-1.0.3-linux-x64-SHA256SUMS.txt
```

The release bundles **SpotDL 4.6.0** and **yt-dlp 2026.12.12**. After
installation, launch MediaSip from the desktop icon, the applications menu, or:

```bash
~/.local/bin/mediasip
```

The installed files live under:

```text
~/.local/share/mediasip/
~/.local/bin/mediasip
~/Desktop/mediasip.desktop
~/.local/share/applications/mediasip.desktop
```

Uninstall later with:

```bash
~/.local/share/mediasip/uninstall.sh
```

The uninstaller removes the app, bundled tools and shortcuts. It leaves
settings, cookies and downloaded media alone.

## Requirements and platform notes

- The included installer is built for **Linux x86_64** and expects a graphical
  desktop (Tk is compiled into the app).
- **FFmpeg** is required to merge separate video/audio streams into MP4 and to
  convert audio. MediaSip checks for it and warns if it is missing. On
  Debian/Ubuntu/LMDE:

  ```bash
  sudo apt install ffmpeg
  ```

  If FFmpeg and ffprobe are placed in
  `~/.local/share/mediasip/tools/`, MediaSip adds that folder to the child
  process `PATH` and uses it automatically.
- Network access is required to download media and to check/install tool
  updates. GitHub API rate limits fall back to following the
  `github.com/<repo>/releases/latest` redirect.
- yt-dlp is launched with `--ignore-config` so unrelated options in a global
  `yt-dlp.conf` (output folders, browser cookie settings, format overrides)
  cannot silently override the choices made in MediaSip.
- MediaSip does not bypass DRM. Download only media you have the right to save,
  and respect each site's terms of service.

## Cookies

1. In Chrome, install **Get cookies.txt LOCALLY**.
2. While signed in to the site, open the extension and export a `cookies.txt`
   file in Netscape format.
3. Open **Tools & updates** in MediaSip and click **Choose cookies.txt**.

MediaSip validates the format and reports how many cookie entries it found. It
passes the file to:

```text
SpotDL: --cookie-file /path/to/cookies.txt
yt-dlp: --cookies /path/to/cookies.txt
```

Cookies can grant account access. Keep the file private and export a fresh one
when it expires.

## How it is organized

```text
app.py                          development / PyInstaller entry point
mediasip/
  gui.py                        Tkinter interface, jobs, event pump
  download.py                   selector builders, commands and process runner
  tools.py                      GitHub releases, checksums, install/update
  cookies.py                    Netscape cookies.txt validation
  config.py                     JSON settings
  fetch.py                      HTTPS download/cancellation helpers
  paths.py / constants.py       shared paths and app constants
assets/
  make_icon.py                  icon generator (Pillow, development only)
  mediasip.png / *.png / .svg / .ico
packaging/
  install.sh                    offline installer run from the payload
  build_installer.py            app build + GitHub packaging + .run builder
  README-installer.txt          README installed beside the app
  THIRD-PARTY-NOTICES.txt
tests/                          unit, runner and optional GUI tests
dist/                           final installer artifacts
docs/screenshots/               screenshots used in this README
```

Settings are stored at `~/.config/mediasip/config.json` (XDG config location on
Linux). Installed tools and their versions/checksums are stored at
`~/.local/share/mediasip/tools/`.

### Download commands at a glance

Spotify music:

```text
spotdl download <url> --format <fmt> --bitrate <value|disable>
  --output "{artists} - {title}.{output-ext}" --overwrite skip
  --simple-tui --print-errors [--cookie-file <file>]
```

yt-dlp audio (non-Spotify music links):

```text
yt-dlp --ignore-config --newline --no-playlist -f bestaudio/best -x
  --audio-format <fmt> [--audio-quality <bitrate>K]
  --embed-metadata [--embed-thumbnail --convert-thumbnails jpg]
  -P <folder> -o "%(title)s [%(id)s].%(ext)s" [--cookies <file>] <url>
```

For playlist-only YouTube/YouTube Music URLs, MediaSip adds
`--parse-metadata playlist_index:%(meta_track)s` to record the playlist
position as the track number. It also adds
`--parse-metadata "playlist_title:^Album - (?P<meta_album>.+)$"`, which uses the
release title of YouTube Music's auto-generated "Album - ..." playlists as the
album name, so a new release does not merge into an older album in Navidrome.
Thumbnail embedding is omitted for WAV because WAV has no cover-art slot and
yt-dlp would fail the postprocessing step.

yt-dlp video:

```text
yt-dlp --ignore-config --newline --no-playlist
  -f "bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]" --merge-output-format mp4
  -P <folder> -o "%(title)s [%(id)s].%(ext)s" [--cookies <file>] <url>
```

SpotDL is started with its working directory set to the chosen save folder and
uses a relative output template. This guarantees the selected folder is used
even if its path starts with a dot, which SpotDL's own path sanitizer otherwise
mishandles.

## Build from source

The runtime app uses only the Python standard library (Tkinter included). To
run it from the checkout:

```bash
python3 app.py
```

If no managed tools are installed yet, open **Tools & updates** and click
**Update tools**. It downloads SpotDL and yt-dlp into the managed tools folder.

To rebuild the standalone app and installer:

```bash
python3 -m venv .build-venv
.build-venv/bin/pip install -r packaging/requirements-build.txt
.build-venv/bin/python packaging/build_installer.py
```

`build_installer.py` resolves the latest stable GitHub releases, verifies the
downloads, builds the GUI with PyInstaller, and writes the `.run` installer,
payload tarball and checksums to `dist/`. Rebuilds reuse verified asset
binaries in `.cache/downloads` when possible.

Useful build options:

```bash
.build-venv/bin/python packaging/build_installer.py --skip-app-build
.build-venv/bin/python packaging/build_installer.py --output-dir dist
```

The icon files are already checked in. To regenerate them (requires Pillow):

```bash
python3 assets/make_icon.py
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers URL extraction and routing, command construction, video
selectors, cookie validation, config round-trips, version/asset selection,
runner streaming and cancellation, SpotDL error detection, and GUI download
flows. The GUI flow tests run when an X display is available; otherwise they
skip. They can also be run on a nested display:

```bash
Xephyr :99 -screen 1360x900x24 -nolisten tcp &
DISPLAY=:99 python3 -m unittest discover -s tests -v
```

Live checks performed while building this release:

- SpotDL downloaded a Creative Commons track from Spotify with metadata at the
  requested 128 kbps.
- yt-dlp downloaded a public video with the exact requested MP4 selector and
  merged it to MP4.
- yt-dlp converted audio to a 192 kbps MP3.
- yt-dlp embedded artist, album, date and JPEG cover art in a YouTube Music MP3
  and successfully re-tagged an existing file in place.
- The updater downloaded and installed both tools from GitHub, verified both,
  recorded `tools.json`, and reported them up to date afterwards.
- The offline installer installed into a clean test home with its app, icons,
  desktop entry, menu entry, launcher and uninstaller.

## Troubleshooting

- **Tools show "Not installed"**: click **Update tools** while online. They are
  installed under the app's managed `tools/` folder; nothing depends on the
  system's SpotDL or yt-dlp.
- **A video fails with "Requested format is not available"**: the site may not
  offer an MP4 video plus M4A audio stream, or a combined MP4. Try a lower
  resolution or remove the bitrate cap, and run **Update tools** first so
  yt-dlp has the latest site support.
- **Private, age-restricted or sign-in-only content fails**: export a fresh
  cookies.txt for that site and load it in **Tools & updates**.
- **MP4 merge or conversion fails**: confirm **FFmpeg** shows Available in
  Tools & updates.
- **GitHub update check fails**: check the network; the app reports API rate
  limits and connection errors in the activity log.
- **No sound or missing media after a Music download**: check the log for
  SpotDL error lines. SpotDL can exit with status 0 even when a track failed;
  MediaSip inspects its output and new files rather than trusting the exit code
  alone.
- **Old yt-dlp downloads show "Unknown Artist" in Navidrome**: versions before
  1.0.1 did not add `--embed-metadata`/`--embed-thumbnail` to yt-dlp music
  downloads. Install the latest release (1.0.3 or newer), then paste the same
  link and choose the same folder: yt-dlp reuses existing audio files and adds
  the missing tags and cover art in place. Rescan the Navidrome library
  afterwards.
- **Newly copied tracks are inside an older album in Navidrome**: before 1.0.3,
  yt-dlp used the per-track album field, which can name an older release with
  the same title (for example, an original album instead of its re-recording).
  Install 1.0.3 or newer, re-run the same album-playlist link into the same
  folder, and rescan Navidrome. The files are now tagged with the release title
  from the playlist, so Navidrome creates a separate album. Also confirm the
  files were copied into the library folder Navidrome actually mounts as
  `/music`; for Docker, use the host side of that volume.

## Third-party components

- [SpotDL](https://github.com/spotDL/spotify-downloader) - MIT license
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) - Unlicense
- [Get cookies.txt LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY) -
  not bundled; linked from the Tools tab

The bundled binaries are unmodified official GitHub release assets. See
`packaging/THIRD-PARTY-NOTICES.txt` and each upstream project for license
details.
