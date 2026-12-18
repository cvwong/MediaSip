MediaSip - music and video downloader
=====================================

MediaSip turns shared links into music files and MP4 videos:

  * Paste a music link -> choose a folder -> pick the audio format and bitrate.
    Spotify links use SpotDL. Other music links are downloaded as audio by
    yt-dlp, with artist/album tags and embedded JPEG cover art (except WAV,
    which supports metadata but not cover art). Clear empties the link field
    for the next link. Album playlists use their "Album - <release>" playlist
    title as the album name so re-recordings are not merged into an older album.
  * Each default save folder card has a New folder button. It creates a
    subfolder inside the shown folder and selects it as the new default.
  * Paste a video link -> choose a folder -> pick a resolution and optional
    maximum video bitrate. yt-dlp uses:
        -f bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4] --merge-output-format mp4
    with optional [height<=...] and [vbr<=...] filters added to that selector.

Where things live
-----------------

App, tools and launcher icons are installed under:
    ~/.local/share/mediasip/

The command-line launcher is:
    ~/.local/bin/mediasip

Settings are stored at:
    ~/.config/mediasip/config.json
    (or %APPDATA%\MediaSip on Windows, Application Support on macOS)

Start MediaSip from the desktop icon, the applications menu ("MediaSip"), or
run ~/.local/bin/mediasip.

FFmpeg
------

SpotDL and the MP4 merge/audio conversion steps need FFmpeg. Most desktop Linux
installations already have it. If the Tools & updates tab says "Missing",
install it, for example:

    sudo apt install ffmpeg         # Debian, Ubuntu, LMDE
    sudo dnf install ffmpeg         # Fedora
    sudo pacman -S ffmpeg           # Arch

You can also put an ffmpeg executable (and ffprobe for best results) in:
    ~/.local/share/mediasip/tools/
MediaSip puts that folder first on PATH for its child processes.

Cookies for private, age-restricted or sign-in-only content
-----------------------------------------------------------

1. In Chrome, install the extension "Get cookies.txt LOCALLY".
2. Open the site while signed in, click the extension and export cookies.txt
   in Netscape format.
3. In MediaSip open Tools & updates and choose that cookies.txt file.

MediaSip passes the file to SpotDL as --cookie-file and to yt-dlp as --cookies.
The cookie values are never displayed or copied by MediaSip; only the file path
is stored in the settings. Cookie files are like passwords: keep them private
and export only when needed.

Updating SpotDL and yt-dlp
--------------------------

The Tools & updates tab can check GitHub Releases and update both tools:

  * Check for updates compares the installed versions with the latest stable
    releases on GitHub.
  * Update tools downloads the matching standalone binary for this platform,
    verifies yt-dlp against GitHub's SHA2-256SUMS (and SpotDL by running its
    reported version), installs it atomically, and records it in tools.json.
  * Auto-check runs at most once every six hours at startup and never installs
    anything by itself.

Keep MediaSip open while updating. Downloads should not run at the same time as
a tool update; the app disables that combination for you.

Respect copyright and each site's terms of service. Download only media you
have the right to save.

Troubleshooting
---------------

  * "Not installed" in Tools & updates: click Update tools. The internet is
    required for the first install or if the managed tools were deleted.
  * "Could not check GitHub": this machine could not reach the GitHub API.
    Check the network and try again later.
  * A download fails: read the activity log, try updating the tools, confirm
    the link is public, and (for private content) load a fresh cookies.txt.

Uninstall
---------

Run:
    ~/.local/share/mediasip/uninstall.sh

This removes the app, tools, launchers and menu entry. It leaves your settings,
cookies and downloaded media untouched.
