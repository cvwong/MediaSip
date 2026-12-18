"""The MediaSip desktop interface."""

from __future__ import annotations

import argparse
import math
import os
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from tkinter import BooleanVar, StringVar, Tk, filedialog, font as tkfont, messagebox, ttk
import tkinter as tk

from . import __version__
from . import constants as c
from . import paths
from .config import Settings
from .cookies import inspect_cookie_file
from .download import (
    ToolMissingError,
    is_spotify_url,
    line_tag,
    looks_like_spotdl_error,
    make_music_spec,
    make_video_spec,
    media_files,
    music_engine_for,
    normalize_url,
    parse_spotdl_progress,
    parse_ytdlp_progress,
    run_download,
    build_video_format,
)
from .tools import (
    ToolCheck,
    UpdateOutcome,
    check_for_updates,
    ffmpeg_status,
    installed_versions,
    is_newer,
    update_tools,
)

# ---------------------------------------------------------------------------
# Palette and small presentation helpers
# ---------------------------------------------------------------------------

BG = "#0c121c"
SIDEBAR = "#080e17"
CARD = "#131c2b"
FIELD = "#0e1624"
ACTIVITY_BG = "#101927"
BORDER = "#243248"
BORDER_SOFT = "#1b283a"
TEXT = "#f2f6fc"
MUTED = "#90a2bd"
DIM = "#62738b"
ACCENT = "#2dd4bf"
ACCENT_HOVER = "#57e3d2"
ACCENT_TEXT = "#031b18"
SUCCESS = "#3ddc97"
WARNING = "#ffb454"
DANGER = "#ff6b7a"
NAV_ACTIVE = "#142235"
HOVER = "#1a293e"
LOG_BG = "#070c14"

BUTTON_KINDS = {
    "primary": (ACCENT, ACCENT_TEXT, ACCENT_HOVER, ACCENT),
    "secondary": ("#1a273a", TEXT, HOVER, BORDER),
    "ghost": (CARD, MUTED, HOVER, None),
    "link": (CARD, ACCENT, ACCENT_HOVER, None),
    "danger": ("#2d1a21", "#ff9eaa", "#3b222b", "#4a2934"),
}

STATUS_COLOURS = {
    "normal": TEXT,
    "working": ACCENT,
    "success": SUCCESS,
    "warning": WARNING,
    "error": DANGER,
    "muted": MUTED,
}


def _ellipsize(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _short_path(value: str | Path, limit: int = 64) -> str:
    try:
        path = Path(value).expanduser()
    except (TypeError, ValueError):
        return _ellipsize(str(value), limit)
    try:
        display = "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        display = str(path)
    if len(display) <= limit:
        return display
    return "…" + display[-(limit - 1) :]


def _first_font(root: tk.Misc, candidates: list[str]) -> str:
    available = {name.lower(): name for name in tkfont.families(root)}
    for candidate in candidates:
        if candidate.lower() in available:
            return available[candidate.lower()]
    return "TkDefaultFont"


class NavItem(tk.Frame):
    """A sidebar navigation row with an active indicator and update dot."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command,
        *,
        label_font,
        badge_font,
    ) -> None:
        super().__init__(parent, bg=SIDEBAR, cursor="hand2")
        self._command = command
        self._active = False
        self._badge_visible = False
        self.columnconfigure(1, weight=1)

        self.indicator = tk.Frame(self, bg=SIDEBAR, width=3, height=24)
        self.indicator.grid(row=0, column=0, sticky="ns", padx=(0, 10), pady=5)
        self.label = tk.Label(
            self,
            text=text,
            bg=SIDEBAR,
            fg=MUTED,
            font=label_font,
            anchor="w",
        )
        self.label.grid(row=0, column=1, sticky="w", pady=9)
        self.badge = tk.Label(
            self,
            text="",
            bg=SIDEBAR,
            fg=WARNING,
            font=badge_font,
            anchor="e",
        )
        self.badge.grid(row=0, column=2, sticky="e", padx=(6, 4))

        for widget in (self, self.indicator, self.label, self.badge):
            widget.bind("<Button-1>", self._click)
            widget.bind("<Enter>", self._enter)
            widget.bind("<Leave>", self._leave)

    def _click(self, _event=None) -> None:
        self._command()

    def _enter(self, _event=None) -> None:
        if not self._active:
            self._apply(HOVER, TEXT, BORDER)

    def _leave(self, _event=None) -> None:
        if not self._active:
            self._apply(SIDEBAR, MUTED, SIDEBAR)

    def _apply(self, background: str, foreground: str, indicator: str) -> None:
        self.configure(bg=background)
        self.label.configure(bg=background, fg=foreground)
        self.badge.configure(bg=background)
        self.indicator.configure(bg=indicator)

    def set_active(self, active: bool) -> None:
        self._active = active
        if active:
            self._apply(NAV_ACTIVE, TEXT, ACCENT)
        else:
            self._apply(SIDEBAR, MUTED, SIDEBAR)

    def set_badge(self, visible: bool) -> None:
        self._badge_visible = visible
        self.badge.configure(text="●" if visible else "")


_INVALID_FOLDER_CHARACTERS = frozenset('<>:"/\\|?*') | frozenset(
    chr(code) for code in range(32)
)


def validate_folder_name(value: str) -> tuple[str | None, str | None]:
    """Return ``(clean_name, error)`` for a single folder name typed by a user."""
    name = (value or "").strip()
    if not name:
        return None, "Enter a folder name."
    if name in (".", ".."):
        return None, "That folder name is not available. Choose another."
    if any(character in _INVALID_FOLDER_CHARACTERS for character in name):
        return None, 'Folder names cannot contain < > : " / \\ | ? * or control characters.'
    if name.endswith("."):
        return None, "Folder names cannot end with a dot."
    if len(name.encode("utf-8")) > 255:
        return None, "That folder name is too long."
    return name, None


class NewFolderDialog(tk.Toplevel):
    """Small dark modal for naming a new subfolder of the default save folder."""

    def __init__(
        self,
        parent: tk.Misc,
        app: "MediaSipApp",
        kind: str,
        parent_dir: Path,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self.kind = kind
        self.parent_dir = Path(parent_dir)
        self.result: str | None = None
        noun = "music" if kind == "music" else "video"

        self.withdraw()
        self.title(f"New {noun} folder")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", self._cancel)
        self.bind("<Return>", self._submit)

        content = tk.Frame(self, bg=BG)
        content.pack(fill="both", expand=True, padx=20, pady=18)
        tk.Label(
            content,
            text=f"New {noun} folder",
            bg=BG,
            fg=TEXT,
            font=app.font_h2,
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            content,
            text=f"Create a folder inside:\n{self.parent_dir}",
            bg=BG,
            fg=MUTED,
            font=app.font_small,
            justify="left",
            anchor="w",
            wraplength=440,
        ).pack(fill="x", pady=(8, 14))
        tk.Label(
            content,
            text="FOLDER NAME",
            bg=BG,
            fg=MUTED,
            font=app.font_overline,
            anchor="w",
        ).pack(anchor="w")
        self.name_var = StringVar()
        entry_frame, self.entry = app._field(content, self.name_var)
        entry_frame.pack(fill="x", pady=(6, 0))
        self.error_label = tk.Label(
            content,
            text="",
            bg=BG,
            fg=DANGER,
            font=app.font_small,
            justify="left",
            anchor="w",
            wraplength=440,
        )
        self.error_label.pack(fill="x", pady=(6, 0))
        buttons = tk.Frame(content, bg=BG)
        buttons.pack(fill="x", pady=(8, 0))
        app._button(
            buttons,
            "Create folder",
            self._submit,
            kind="primary",
            small=True,
        ).pack(side="right")
        app._button(
            buttons,
            "Cancel",
            self._cancel,
            kind="secondary",
            small=True,
        ).pack(side="right", padx=(0, 8))

        self.update_idletasks()
        width = max(460, self.winfo_reqwidth())
        height = max(self.winfo_reqheight(), 1)
        if parent.winfo_viewable():
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
            y = parent.winfo_rooty() + max(
                0, (parent.winfo_height() - height) // 3
            )
        else:
            x = max(0, (self.winfo_screenwidth() - width) // 2)
            y = max(0, (self.winfo_screenheight() - height) // 3)
        self.minsize(width, height)
        self.geometry(f"+{x}+{y}")

    def show(self) -> str | None:
        self.deiconify()
        self.lift()
        self.wait_visibility()
        self.grab_set()
        self.entry.focus_set()
        self.wait_window(self)
        return self.result

    def _submit(self, _event=None) -> None:
        name, error = validate_folder_name(self.name_var.get())
        if error:
            self.error_label.configure(text=error)
            self.entry.focus_set()
            return
        self.result = name
        self._close()

    def _cancel(self, _event=None) -> None:
        self.result = None
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class MediaSipApp:
    """Main window and controller."""

    AUTO_CHECK_INTERVAL = 6 * 60 * 60

    def __init__(
        self,
        root: Tk,
        *,
        start_tab: str = "music",
        auto_check: bool = True,
    ) -> None:
        self.root = root
        self.settings = Settings.load()
        self.tools_directory = paths.tools_dir()

        self.pages: dict[str, tk.Frame] = {}
        self.nav_items: dict[str, NavItem] = {}
        self.tool_status_vars: dict[str, StringVar] = {}
        self.tool_version_vars: dict[str, StringVar] = {}
        self.tool_status_labels: dict[str, tk.Label] = {}
        self.tool_version_labels: dict[str, tk.Label] = {}

        self.latest_versions: dict[str, str | None] = {
            "spotdl": self.settings.cached_latest_spotdl or None,
            "yt-dlp": self.settings.cached_latest_ytdlp or None,
        }
        self.check_errors: dict[str, str] = {}
        self.checks: dict[str, ToolCheck] = {}

        self.busy = False
        self.job_kind: str | None = None
        self.cancel_event: threading.Event | None = None
        self.worker: threading.Thread | None = None
        self.events: queue.Queue = queue.Queue()
        self._closed = False
        self._closing = False
        self._close_started = 0.0
        self._check_seq = 0
        self._auto_check_started = False
        self._last_output_dir: Path | None = None
        self._save_error_logged = False
        self._ffmpeg_warned = False
        self._cookie_path = (self.settings.cookie_file or "").strip()

        self._music_format_labels = [label for _value, label in c.MUSIC_FORMATS]
        self._music_bitrate_labels = [label for _value, label in c.MUSIC_BITRATES]
        self._video_quality_labels = [label for _value, label in c.VIDEO_QUALITIES]
        self._video_bitrate_labels = [label for _value, label in c.VIDEO_MAX_BITRATES]
        self._format_label_to_value = {
            label: value for value, label in c.MUSIC_FORMATS
        }
        self._bitrate_label_to_value = {
            label: value for value, label in c.MUSIC_BITRATES
        }
        self._quality_label_to_value = {
            label: value for value, label in c.VIDEO_QUALITIES
        }
        self._max_bitrate_label_to_value = {
            label: value for value, label in c.VIDEO_MAX_BITRATES
        }

        self._init_fonts()
        self._create_variables()
        self._setup_styles()
        self._load_icons()
        self._build_ui()
        self._bind_events()
        self._refresh_environment()
        self._refresh_cookie_status()
        self._refresh_tool_status()
        self._update_music_engine()
        self._update_video_format_hint()
        self._update_bitrate_state()
        self._set_busy_ui(False)
        self.show_page(start_tab)
        self._set_status("Ready", "normal")
        self._log(
            f"{c.APP_NAME} {c.APP_VERSION} ready. Paste a link to begin.",
            "muted",
        )

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(60, self._pump_events)
        if auto_check:
            self.root.after(1200, self._maybe_auto_check)
        self.root.after(120, self._focus_active_page)

    # ------------------------------------------------------------------
    # Fonts, variables and styles
    # ------------------------------------------------------------------

    def _init_fonts(self) -> None:
        self.family = _first_font(
            self.root, ["Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans"]
        )
        self.mono_family = _first_font(
            self.root,
            ["JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono"],
        )
        self.font_h1 = (self.family, 23, "bold")
        self.font_h2 = (self.family, 14, "bold")
        self.font_body = (self.family, 10)
        self.font_body_bold = (self.family, 10, "bold")
        self.font_small = (self.family, 9)
        self.font_small_bold = (self.family, 9, "bold")
        self.font_overline = (self.family, 8, "bold")
        self.font_button = (self.family, 10, "bold")
        self.font_button_small = (self.family, 9, "bold")
        self.font_mono = (self.mono_family, 9)
        self.font_brand = (self.family, 16, "bold")

    @staticmethod
    def _label_for(choices: tuple[tuple[str, str], ...], value: str) -> str:
        for choice_value, label in choices:
            if choice_value == value:
                return label
        return choices[0][1]

    def _starting_dir(self, preferred: str, fallback_name: str) -> str:
        candidates: list[Path] = []
        if preferred:
            candidates.append(Path(preferred).expanduser())
        candidates.extend(
            [
                Path.home() / fallback_name,
                Path.home() / "Downloads",
                Path.home(),
            ]
        )
        for candidate in candidates:
            try:
                if candidate.is_dir():
                    return str(candidate)
            except OSError:
                continue
        return str(Path.home())

    def _create_variables(self) -> None:
        self.music_url_var = StringVar()
        self.video_url_var = StringVar()
        self.music_engine_var = StringVar(value="Engine: waiting for a link")
        self.video_format_hint_var = StringVar()
        self.music_format_var = StringVar(
            value=self._label_for(c.MUSIC_FORMATS, self.settings.music_format)
        )
        self.music_bitrate_var = StringVar(
            value=self._label_for(c.MUSIC_BITRATES, self.settings.music_bitrate)
        )
        self.video_quality_var = StringVar(
            value=self._label_for(c.VIDEO_QUALITIES, self.settings.video_quality)
        )
        self.video_max_bitrate_var = StringVar(
            value=self._label_for(c.VIDEO_MAX_BITRATES, self.settings.video_max_bitrate)
        )
        self.music_dir_var = StringVar(
            value=self._starting_dir(self.settings.music_dir, "Music")
        )
        self.video_dir_var = StringVar(
            value=self._starting_dir(self.settings.video_dir, "Videos")
        )
        self.cookie_note_var = StringVar(value="No cookie file selected.")
        self.auto_check_var = BooleanVar(value=self.settings.auto_check_updates)
        self.update_summary_var = StringVar(value="")
        self.ffmpeg_status_var = StringVar(value="Checking…")
        self.ffmpeg_detail_var = StringVar(value="")
        for tool in ("spotdl", "yt-dlp"):
            self.tool_status_vars[tool] = StringVar(value="Not checked")
            self.tool_version_vars[tool] = StringVar(value="")

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "MediaSip.TCombobox",
            fieldbackground=FIELD,
            background=FIELD,
            foreground=TEXT,
            arrowcolor=MUTED,
            bordercolor=BORDER,
            lightcolor=FIELD,
            darkcolor=FIELD,
            selectbackground=FIELD,
            selectforeground=TEXT,
            padding=7,
            relief="flat",
            arrowsize=13,
        )
        style.map(
            "MediaSip.TCombobox",
            fieldbackground=[("readonly", FIELD), ("disabled", FIELD)],
            foreground=[("readonly", TEXT), ("disabled", DIM)],
            selectbackground=[("readonly", FIELD)],
            selectforeground=[("readonly", TEXT)],
            background=[("active", FIELD), ("pressed", FIELD)],
            arrowcolor=[("disabled", DIM), ("!disabled", MUTED)],
            bordercolor=[("focus", ACCENT), ("!focus", BORDER)],
            lightcolor=[("focus", ACCENT), ("!focus", FIELD)],
            darkcolor=[("focus", ACCENT), ("!focus", FIELD)],
        )
        style.configure(
            "MediaSip.Horizontal.TProgressbar",
            troughcolor="#1a2637",
            background=ACCENT,
            bordercolor="#1a2637",
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=6,
        )
        style.configure(
            "MediaSip.Vertical.TScrollbar",
            background=BORDER,
            troughcolor=LOG_BG,
            bordercolor=LOG_BG,
            lightcolor=BORDER,
            darkcolor=BORDER,
            arrowcolor=MUTED,
            arrowsize=12,
            gripcount=0,
        )
        style.map(
            "MediaSip.Vertical.TScrollbar",
            background=[("active", MUTED)],
        )

        for pattern, value in (
            ("*TCombobox*Listbox.background", FIELD),
            ("*TCombobox*Listbox.foreground", TEXT),
            ("*TCombobox*Listbox.selectBackground", ACCENT),
            ("*TCombobox*Listbox.selectForeground", ACCENT_TEXT),
            ("*TCombobox*Listbox.font", self.font_body),
        ):
            self.root.option_add(pattern, value)

    def _load_icons(self) -> None:
        self._icon_refs: list[tk.PhotoImage] = []
        self.sidebar_logo: tk.PhotoImage | None = None
        try:
            icon = tk.PhotoImage(file=str(paths.asset_path("mediasip.png")))
            self.root.iconphoto(True, icon)
            self._icon_refs.append(icon)
        except tk.TclError:
            pass
        try:
            self.sidebar_logo = tk.PhotoImage(
                file=str(paths.asset_path("mediasip-48.png"))
            )
            self._icon_refs.append(self.sidebar_logo)
        except tk.TclError:
            self.sidebar_logo = None

    # ------------------------------------------------------------------
    # Widget helpers
    # ------------------------------------------------------------------

    def _button(
        self,
        parent: tk.Misc,
        text: str,
        command,
        *,
        kind: str = "secondary",
        small: bool = False,
        padx: int | None = None,
        pady: int | None = None,
    ) -> tk.Button:
        bg, fg, hover, border = BUTTON_KINDS[kind]
        if small:
            padx = 10 if padx is None else padx
            pady = 5 if pady is None else pady
            font = self.font_button_small
        else:
            padx = 14 if padx is None else padx
            pady = 8 if pady is None else pady
            font = self.font_button
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            disabledforeground=DIM,
            relief="flat",
            bd=0,
            highlightthickness=0 if border is None else 1,
            highlightbackground=border or bg,
            highlightcolor=border or bg,
            font=font,
            padx=padx,
            pady=pady,
            cursor="hand2",
            takefocus=1,
        )
        button._kind = kind  # type: ignore[attr-defined]
        button._enabled_bg = bg  # type: ignore[attr-defined]
        button._enabled_fg = fg  # type: ignore[attr-defined]
        button._hover_bg = hover  # type: ignore[attr-defined]
        button._border = border or bg  # type: ignore[attr-defined]

        def on_enter(_event=None) -> None:
            if str(button["state"]) != "disabled":
                button.configure(bg=hover)

        def on_leave(_event=None) -> None:
            if str(button["state"]) != "disabled":
                button.configure(bg=button._enabled_bg)  # type: ignore[attr-defined]

        button.bind("<Enter>", on_enter, add="+")
        button.bind("<Leave>", on_leave, add="+")
        return button

    def _set_button_enabled(self, button: tk.Button, enabled: bool) -> None:
        if enabled:
            button.configure(
                state="normal",
                bg=button._enabled_bg,  # type: ignore[attr-defined]
                fg=button._enabled_fg,  # type: ignore[attr-defined]
                cursor="hand2",
                highlightbackground=button._border,  # type: ignore[attr-defined]
            )
        else:
            if button._kind == "primary":  # type: ignore[attr-defined]
                background = "#1b3537"
            else:
                background = button._enabled_bg  # type: ignore[attr-defined]
            button.configure(
                state="disabled",
                bg=background,
                fg=DIM,
                cursor="arrow",
                highlightbackground=BORDER,
            )

    def _card(self, parent: tk.Misc, *, top_pad: int = 0) -> tuple[tk.Frame, tk.Frame]:
        card = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.pack(fill="x", pady=(top_pad, 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=16, pady=14)
        return card, inner

    def _field(
        self,
        parent: tk.Misc,
        variable: StringVar,
        *,
        readonly: bool = False,
    ) -> tuple[tk.Frame, tk.Entry]:
        outer = tk.Frame(
            parent,
            bg=FIELD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        entry = tk.Entry(
            outer,
            textvariable=variable,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            selectbackground=ACCENT,
            selectforeground=ACCENT_TEXT,
            font=self.font_body,
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        entry.pack(fill="x", expand=True, padx=10, pady=7)
        if readonly:
            entry.configure(state="readonly", readonlybackground=FIELD)

        def focus_in(_event=None) -> None:
            outer.configure(highlightbackground=ACCENT)

        def focus_out(_event=None) -> None:
            outer.configure(highlightbackground=BORDER)

        entry.bind("<FocusIn>", focus_in, add="+")
        entry.bind("<FocusOut>", focus_out, add="+")
        return outer, entry

    def _overline(self, parent: tk.Misc, text: str) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            bg=CARD,
            fg=MUTED,
            font=self.font_overline,
        )

    def _autowrap(self, label: tk.Label) -> None:
        label.configure(wraplength=360)

        def on_configure(event) -> None:
            width = max(120, int(event.width))
            try:
                current = int(float(label.cget("wraplength")))
            except (TypeError, ValueError, tk.TclError):
                current = -1
            if current != width:
                label.configure(wraplength=width)

        label.bind("<Configure>", on_configure, add="+")

    def _header(self, parent: tk.Misc, title: str, subtitle: str) -> None:
        tk.Label(
            parent,
            text=title,
            bg=BG,
            fg=TEXT,
            font=self.font_h1,
            anchor="w",
        ).pack(anchor="w")
        subtitle_label = tk.Label(
            parent,
            text=subtitle,
            bg=BG,
            fg=MUTED,
            font=self.font_body,
            justify="left",
            anchor="w",
        )
        subtitle_label.pack(fill="x", pady=(4, 0))
        self._autowrap(subtitle_label)

    def _combobox(
        self,
        parent: tk.Misc,
        variable: StringVar,
        values: list[str],
    ) -> ttk.Combobox:
        combo = ttk.Combobox(
            parent,
            textvariable=variable,
            values=values,
            state="readonly",
            style="MediaSip.TCombobox",
            font=self.font_body,
        )
        return combo

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.root.configure(bg=BG)
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True, padx=16, pady=16)
        shell.grid_rowconfigure(0, weight=1)
        shell.grid_columnconfigure(0, minsize=216)
        shell.grid_columnconfigure(1, weight=1)

        self._build_sidebar(shell)
        content = tk.Frame(shell, bg=BG)
        content.grid(row=0, column=1, sticky="nsew")
        content.grid_rowconfigure(0, weight=1)
        content.grid_columnconfigure(0, weight=1)
        self.content = content

        self.page_holder = tk.Frame(content, bg=BG)
        self.page_holder.grid(row=0, column=0, sticky="nsew")
        self.page_holder.grid_rowconfigure(0, weight=1)
        self.page_holder.grid_columnconfigure(0, weight=1)

        self.pages["music"] = self._build_music_page(self.page_holder)
        self.pages["video"] = self._build_video_page(self.page_holder)
        self.pages["tools"] = self._build_tools_page(self.page_holder)
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self._build_activity(content)

    def _build_sidebar(self, parent: tk.Misc) -> None:
        sidebar = tk.Frame(
            parent,
            bg=SIDEBAR,
            width=216,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 20))
        sidebar.grid_propagate(False)
        self.sidebar = sidebar

        brand = tk.Frame(sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(20, 0))
        if self.sidebar_logo is not None:
            tk.Label(brand, image=self.sidebar_logo, bg=SIDEBAR, bd=0).pack(
                side="left", padx=(0, 10)
            )
        else:
            fallback = tk.Frame(brand, bg=ACCENT, width=44, height=44)
            tk.Label(
                fallback,
                text="M",
                bg=ACCENT,
                fg=ACCENT_TEXT,
                font=self.font_h2,
            ).pack(expand=True)
            fallback.pack_propagate(False)
            fallback.pack(side="left", padx=(0, 10))
        title_box = tk.Frame(brand, bg=SIDEBAR)
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_box,
            text=c.APP_NAME,
            bg=SIDEBAR,
            fg=TEXT,
            font=self.font_brand,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="music & video",
            bg=SIDEBAR,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).pack(anchor="w")

        tk.Label(
            sidebar,
            text="WORKSPACE",
            bg=SIDEBAR,
            fg=DIM,
            font=self.font_overline,
            anchor="w",
        ).pack(anchor="w", padx=20, pady=(30, 8))

        nav_specs = (
            ("music", "Music"),
            ("video", "Video"),
            ("tools", "Tools & updates"),
        )
        for key, label in nav_specs:
            item = NavItem(
                sidebar,
                label,
                lambda page_key=key: self.show_page(page_key),
                label_font=self.font_body_bold,
                badge_font=self.font_small_bold,
            )
            item.pack(fill="x", padx=10, pady=2)
            self.nav_items[key] = item

        bottom = tk.Frame(sidebar, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=14, pady=(0, 14))
        tip = tk.Frame(
            bottom,
            bg="#0f1a29",
            highlightbackground=BORDER_SOFT,
            highlightthickness=1,
        )
        tip.pack(fill="x", pady=(0, 12))
        tk.Label(
            tip,
            text="PASTE · PICK · DONE",
            bg="#0f1a29",
            fg=ACCENT,
            font=self.font_overline,
        ).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Label(
            tip,
            text="Share links become music files and MP4 videos in a few clicks.",
            bg="#0f1a29",
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
            wraplength=158,
        ).pack(anchor="w", padx=12, pady=(0, 10))
        tk.Label(
            bottom,
            text=f"{c.APP_NAME} v{c.APP_VERSION}",
            bg=SIDEBAR,
            fg=DIM,
            font=self.font_small,
            anchor="w",
        ).pack(anchor="w", padx=4)

    def _new_page(self) -> tuple[tk.Frame, tk.Frame]:
        page = tk.Frame(self.page_holder, bg=BG)
        body = tk.Frame(page, bg=BG)
        body.pack(fill="both", expand=True)
        return page, body

    def _build_music_page(self, parent: tk.Misc) -> tk.Frame:
        page, body = self._new_page()
        self._header(
            body,
            "Music",
            "Paste a music link, choose an audio format, and decide where it goes each time.",
        )

        _card, inner = self._card(body, top_pad=14)
        inner.columnconfigure(0, weight=1)
        self._overline(inner, "MUSIC LINK").grid(row=0, column=0, sticky="w")
        self.music_engine_label = tk.Label(
            inner,
            textvariable=self.music_engine_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        )
        self.music_engine_label.grid(row=0, column=1, columnspan=2, sticky="e")
        entry_frame, self.music_entry = self._field(inner, self.music_url_var)
        entry_frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._button(
            inner,
            "Paste",
            self._paste_music,
            kind="secondary",
            small=True,
        ).grid(row=1, column=1, sticky="ns", padx=(8, 0), pady=(8, 0))
        self.music_clear_btn = self._button(
            inner,
            "Clear",
            self._clear_music_link,
            kind="secondary",
            small=True,
        )
        self.music_clear_btn.grid(row=1, column=2, sticky="ns", padx=(6, 0), pady=(8, 0))
        helper = tk.Label(
            inner,
            text=(
                "Spotify links use SpotDL. YouTube Music, SoundCloud and other "
                "links become audio via yt-dlp with embedded tags and cover art."
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        helper.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self._autowrap(helper)

        _card, inner = self._card(body, top_pad=12)
        inner.columnconfigure(0, weight=1)
        inner.columnconfigure(1, weight=1)
        self._overline(inner, "AUDIO QUALITY").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        format_col = tk.Frame(inner, bg=CARD)
        format_col.grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(8, 0))
        tk.Label(
            format_col, text="Format", bg=CARD, fg=MUTED, font=self.font_small
        ).pack(anchor="w")
        self.music_format_combo = self._combobox(
            format_col, self.music_format_var, self._music_format_labels
        )
        self.music_format_combo.pack(fill="x", pady=(5, 0))
        bitrate_col = tk.Frame(inner, bg=CARD)
        bitrate_col.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))
        tk.Label(
            bitrate_col, text="Bitrate", bg=CARD, fg=MUTED, font=self.font_small
        ).pack(anchor="w")
        self.music_bitrate_combo = self._combobox(
            bitrate_col, self.music_bitrate_var, self._music_bitrate_labels
        )
        self.music_bitrate_combo.pack(fill="x", pady=(5, 0))
        note = tk.Label(
            inner,
            text="Lossless formats (FLAC, WAV) ignore the bitrate setting.",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        note.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._autowrap(note)

        self._build_save_card(body, "music")

        action = tk.Frame(body, bg=BG)
        action.pack(fill="x", pady=(14, 0))
        self.download_music_btn = self._button(
            action,
            "Download music",
            self._on_download_music,
            kind="primary",
            padx=22,
            pady=10,
        )
        self.download_music_btn.pack(side="left")
        tk.Label(
            action,
            text="You'll be asked where to save after clicking.",
            bg=BG,
            fg=DIM,
            font=self.font_small,
        ).pack(side="left", padx=(12, 0))
        return page

    def _build_video_page(self, parent: tk.Misc) -> tk.Frame:
        page, body = self._new_page()
        self._header(
            body,
            "Video",
            "Paste a video link and save an MP4 in the resolution and bitrate range you choose.",
        )

        _card, inner = self._card(body, top_pad=14)
        inner.columnconfigure(0, weight=1)
        self._overline(inner, "VIDEO LINK").grid(row=0, column=0, sticky="w")
        tk.Label(
            inner,
            text="Engine: yt-dlp · output: MP4",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).grid(row=0, column=1, columnspan=2, sticky="e")
        entry_frame, self.video_entry = self._field(inner, self.video_url_var)
        entry_frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._button(
            inner,
            "Paste",
            self._paste_video,
            kind="secondary",
            small=True,
        ).grid(row=1, column=1, sticky="ns", padx=(8, 0), pady=(8, 0))
        self.video_clear_btn = self._button(
            inner,
            "Clear",
            self._clear_video_link,
            kind="secondary",
            small=True,
        )
        self.video_clear_btn.grid(row=1, column=2, sticky="ns", padx=(6, 0), pady=(8, 0))
        helper = tk.Label(
            inner,
            text=(
                "Sign-in-only, private or age-restricted videos may need a cookies.txt "
                "file from the Tools tab."
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        helper.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self._autowrap(helper)

        _card, inner = self._card(body, top_pad=12)
        inner.columnconfigure(0, weight=1)
        inner.columnconfigure(1, weight=1)
        self._overline(inner, "VIDEO QUALITY").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        quality_col = tk.Frame(inner, bg=CARD)
        quality_col.grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(8, 0))
        tk.Label(
            quality_col, text="Resolution", bg=CARD, fg=MUTED, font=self.font_small
        ).pack(anchor="w")
        self.video_quality_combo = self._combobox(
            quality_col, self.video_quality_var, self._video_quality_labels
        )
        self.video_quality_combo.pack(fill="x", pady=(5, 0))
        bitrate_col = tk.Frame(inner, bg=CARD)
        bitrate_col.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))
        tk.Label(
            bitrate_col, text="Max bitrate", bg=CARD, fg=MUTED, font=self.font_small
        ).pack(anchor="w")
        self.video_bitrate_combo = self._combobox(
            bitrate_col, self.video_max_bitrate_var, self._video_bitrate_labels
        )
        self.video_bitrate_combo.pack(fill="x", pady=(5, 0))
        hint = tk.Label(
            inner,
            textvariable=self.video_format_hint_var,
            bg=CARD,
            fg="#b9c7da",
            font=self.font_mono,
            justify="left",
            anchor="w",
        )
        hint.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self._autowrap(hint)
        note = tk.Label(
            inner,
            text=(
                "Selects MP4 video + M4A audio, falling back to a combined MP4. "
                "Merge container is always MP4; limits are upper bounds."
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        note.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self._autowrap(note)

        self._build_save_card(body, "video")

        action = tk.Frame(body, bg=BG)
        action.pack(fill="x", pady=(14, 0))
        self.download_video_btn = self._button(
            action,
            "Download video",
            self._on_download_video,
            kind="primary",
            padx=22,
            pady=10,
        )
        self.download_video_btn.pack(side="left")
        tk.Label(
            action,
            text="You'll be asked where to save after clicking.",
            bg=BG,
            fg=DIM,
            font=self.font_small,
        ).pack(side="left", padx=(12, 0))
        return page

    def _build_save_card(self, parent: tk.Misc, kind: str) -> None:
        _card, inner = self._card(parent, top_pad=12)
        inner.columnconfigure(0, weight=1)
        self._overline(inner, "DEFAULT SAVE FOLDER").grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        variable = self.music_dir_var if kind == "music" else self.video_dir_var
        entry_frame, _entry = self._field(inner, variable, readonly=True)
        entry_frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._button(
            inner,
            "New folder",
            lambda page_kind=kind: self._on_new_folder(page_kind),
            kind="secondary",
            small=True,
        ).grid(row=1, column=1, sticky="ns", padx=(8, 0), pady=(8, 0))
        self._button(
            inner,
            "Change",
            lambda page_kind=kind: self._choose_default_dir(page_kind),
            kind="secondary",
            small=True,
        ).grid(row=1, column=2, sticky="ns", padx=(6, 0), pady=(8, 0))
        note = tk.Label(
            inner,
            text=(
                "New folder creates a subfolder here. A folder chooser still "
                "opens every time you click Download."
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        note.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self._autowrap(note)

    def _build_tools_page(self, parent: tk.Misc) -> tk.Frame:
        page, body = self._new_page()
        self._header(
            body,
            "Tools & updates",
            "Connect cookies, keep SpotDL and yt-dlp current from GitHub, and check FFmpeg.",
        )

        # Cookies ---------------------------------------------------------
        _card, inner = self._card(body, top_pad=14)
        inner.columnconfigure(0, weight=1)
        top = tk.Frame(inner, bg=CARD)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self._overline(top, "COOKIES.TXT").grid(row=0, column=0, sticky="w")
        self._button(
            top,
            "Get extension ↗",
            self._open_cookie_extension,
            kind="link",
            small=True,
            padx=2,
            pady=2,
        ).grid(row=0, column=1, sticky="e")
        helper = tk.Label(
            inner,
            text=(
                "In Chrome, use “Get cookies.txt LOCALLY” on the site and export a "
                "Netscape cookies.txt. MediaSip passes it to SpotDL (--cookie-file) "
                "and yt-dlp (--cookies)."
            ),
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        helper.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self._autowrap(helper)
        cookie_buttons = tk.Frame(inner, bg=CARD)
        cookie_buttons.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self._button(
            cookie_buttons,
            "Choose cookies.txt",
            self._choose_cookie_file,
            kind="secondary",
            small=True,
        ).pack(side="left")
        self._button(
            cookie_buttons,
            "Clear",
            self._clear_cookie_file,
            kind="ghost",
            small=True,
        ).pack(side="left", padx=(8, 0))
        self.cookie_status_label = tk.Label(
            inner,
            textvariable=self.cookie_note_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small_bold,
            justify="left",
            anchor="w",
        )
        self.cookie_status_label.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._autowrap(self.cookie_status_label)

        # Tools -----------------------------------------------------------
        _card, inner = self._card(body, top_pad=12)
        inner.columnconfigure(0, weight=1)
        top = tk.Frame(inner, bg=CARD)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self._overline(top, "DOWNLOAD ENGINES").grid(row=0, column=0, sticky="w")
        tk.Label(
            top, text="GitHub Releases", bg=CARD, fg=DIM, font=self.font_small
        ).grid(row=0, column=1, sticky="e")

        rows = tk.Frame(inner, bg=CARD)
        rows.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        rows.columnconfigure(0, weight=1)
        for index, tool in enumerate(("spotdl", "yt-dlp")):
            row_number = index * 2
            if index:
                tk.Frame(rows, bg=BORDER_SOFT, height=1).grid(
                    row=row_number - 1, column=0, sticky="ew", pady=8
                )
            row = tk.Frame(rows, bg=CARD)
            row.grid(row=row_number, column=0, sticky="ew")
            row.columnconfigure(0, weight=1)
            left = tk.Frame(row, bg=CARD)
            left.grid(row=0, column=0, sticky="w")
            tk.Label(
                left,
                text=c.TOOL_LABELS[tool],
                bg=CARD,
                fg=TEXT,
                font=self.font_body_bold,
                anchor="w",
            ).pack(anchor="w")
            tk.Label(
                left,
                text=c.TOOL_DESCRIPTIONS[tool],
                bg=CARD,
                fg=MUTED,
                font=self.font_small,
                anchor="w",
            ).pack(anchor="w", pady=(2, 0))
            right = tk.Frame(row, bg=CARD)
            right.grid(row=0, column=1, sticky="e")
            status_label = tk.Label(
                right,
                textvariable=self.tool_status_vars[tool],
                bg=CARD,
                fg=MUTED,
                font=self.font_small_bold,
                anchor="e",
            )
            status_label.pack(anchor="e")
            version_label = tk.Label(
                right,
                textvariable=self.tool_version_vars[tool],
                bg=CARD,
                fg=MUTED,
                font=self.font_small,
                anchor="e",
            )
            version_label.pack(anchor="e", pady=(2, 0))
            self.tool_status_labels[tool] = status_label
            self.tool_version_labels[tool] = version_label

        button_row = tk.Frame(inner, bg=CARD)
        button_row.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.check_btn = self._button(
            button_row,
            "Check for updates",
            self._on_check_updates,
            kind="secondary",
            small=True,
        )
        self.check_btn.pack(side="left")
        self.update_btn = self._button(
            button_row,
            "Update tools",
            self._on_update_tools,
            kind="primary",
            small=True,
        )
        self.update_btn.pack(side="left", padx=(8, 0))
        self.open_tools_btn = self._button(
            button_row,
            "Open tools folder",
            self._open_tools_folder,
            kind="ghost",
            small=True,
        )
        self.open_tools_btn.pack(side="right")
        self.auto_check_btn = tk.Checkbutton(
            button_row,
            text="Auto-check",
            variable=self.auto_check_var,
            command=self._on_auto_check_toggled,
            bg=CARD,
            fg=MUTED,
            activebackground=CARD,
            activeforeground=TEXT,
            selectcolor=FIELD,
            highlightthickness=0,
            bd=0,
            font=self.font_small,
            cursor="hand2",
        )
        self.auto_check_btn.pack(side="right", padx=(0, 8))
        self.update_summary_label = tk.Label(
            inner,
            textvariable=self.update_summary_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            justify="left",
            anchor="w",
        )
        self.update_summary_label.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._autowrap(self.update_summary_label)

        # FFmpeg ----------------------------------------------------------
        _card, inner = self._card(body, top_pad=12)
        inner.columnconfigure(0, weight=1)
        tk.Label(
            inner,
            text="FFmpeg",
            bg=CARD,
            fg=TEXT,
            font=self.font_body_bold,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            inner,
            text="Needed to merge MP4 and convert audio.",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.ffmpeg_status_label = tk.Label(
            inner,
            textvariable=self.ffmpeg_status_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small_bold,
            anchor="e",
        )
        self.ffmpeg_status_label.grid(row=0, column=1, sticky="e")
        self.ffmpeg_detail_label = tk.Label(
            inner,
            textvariable=self.ffmpeg_detail_var,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            anchor="e",
            justify="right",
            wraplength=330,
        )
        self.ffmpeg_detail_label.grid(row=1, column=1, sticky="e", pady=(2, 0))
        return page

    def _build_activity(self, parent: tk.Misc) -> None:
        panel = tk.Frame(
            parent,
            bg=ACTIVITY_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        panel.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        panel.columnconfigure(0, weight=1)
        inner = tk.Frame(panel, bg=ACTIVITY_BG)
        inner.grid(row=0, column=0, sticky="ew", padx=14, pady=10)
        inner.columnconfigure(0, weight=1)

        top = tk.Frame(inner, bg=ACTIVITY_BG)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.status_label = tk.Label(
            top,
            text="Ready",
            bg=ACTIVITY_BG,
            fg=TEXT,
            font=self.font_small_bold,
            anchor="w",
        )
        self.status_label.grid(row=0, column=0, sticky="w")
        controls = tk.Frame(top, bg=ACTIVITY_BG)
        controls.grid(row=0, column=1, sticky="e")
        self.cancel_btn = self._button(
            controls,
            "Cancel",
            self._on_cancel,
            kind="danger",
            small=True,
            padx=10,
            pady=4,
        )
        self.cancel_btn.pack(side="right")
        self.open_folder_btn = self._button(
            controls,
            "Open folder",
            self._open_last_folder,
            kind="secondary",
            small=True,
            padx=10,
            pady=4,
        )
        self.open_folder_btn.pack(side="right", padx=(0, 8))

        self.progress = ttk.Progressbar(
            inner,
            style="MediaSip.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.grid(row=1, column=0, sticky="ew", pady=(9, 8))

        log_frame = tk.Frame(inner, bg=LOG_BG)
        log_frame.grid(row=2, column=0, sticky="ew")
        log_frame.columnconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_frame,
            height=5,
            bg=LOG_BG,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER_SOFT,
            wrap="word",
            font=self.font_mono,
            padx=10,
            pady=7,
            state="disabled",
            cursor="arrow",
        )
        self.log_text.grid(row=0, column=0, sticky="ew")
        scrollbar = ttk.Scrollbar(
            log_frame,
            orient="vertical",
            command=self.log_text.yview,
            style="MediaSip.Vertical.TScrollbar",
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scrollbar.set)
        for tag, colour in (
            ("info", "#dce7f6"),
            ("muted", MUTED),
            ("success", SUCCESS),
            ("warning", WARNING),
            ("error", DANGER),
        ):
            self.log_text.tag_configure(tag, foreground=colour)
    # ------------------------------------------------------------------
    # Event bindings and small UI state updates
    # ------------------------------------------------------------------

    def _bind_events(self) -> None:
        self.music_url_var.trace_add("write", self._on_music_url_changed)
        self.music_format_combo.bind(
            "<<ComboboxSelected>>", self._on_music_format_selected
        )
        self.music_bitrate_combo.bind(
            "<<ComboboxSelected>>", self._on_music_bitrate_selected
        )
        self.video_quality_combo.bind(
            "<<ComboboxSelected>>", self._on_video_quality_selected
        )
        self.video_bitrate_combo.bind(
            "<<ComboboxSelected>>", self._on_video_bitrate_selected
        )
        for entry in (self.music_entry, self.video_entry):
            entry.bind("<Return>", self._on_entry_return)
        self.root.bind("<Escape>", self._on_escape)

    def _on_music_url_changed(self, *_args) -> None:
        self._update_music_engine()

    def _on_entry_return(self, event) -> None:
        if event.widget is self.music_entry:
            self._on_download_music()
        elif event.widget is self.video_entry:
            self._on_download_video()

    def _on_escape(self, _event=None) -> None:
        if self.busy and self.cancel_event is not None:
            self._on_cancel()

    def _update_music_engine(self) -> None:
        url = normalize_url(self.music_url_var.get())
        if url is None:
            self.music_engine_var.set("Engine: waiting for a link")
            self.music_engine_label.configure(fg=MUTED)
        elif is_spotify_url(url):
            self.music_engine_var.set("Engine: SpotDL")
            self.music_engine_label.configure(fg=ACCENT)
        else:
            self.music_engine_var.set("Engine: yt-dlp audio")
            self.music_engine_label.configure(fg=ACCENT)

    def _update_video_format_hint(self) -> None:
        quality = self._current_video_quality()
        max_bitrate = self._current_video_max_bitrate()
        try:
            selector = build_video_format(quality, max_bitrate)
        except ValueError:
            selector = c.VIDEO_BASE_SELECTOR
        self.video_format_hint_var.set(
            f"yt-dlp -f {selector}  ·  --merge-output-format {c.VIDEO_MERGE_FORMAT}"
        )

    def _update_bitrate_state(self) -> None:
        fmt = self._current_music_format()
        if fmt in c.LOSSLESS_FORMATS:
            self.music_bitrate_combo.configure(state="disabled")
        else:
            self.music_bitrate_combo.configure(state="readonly")

    def _current_music_format(self) -> str:
        return self._format_label_to_value.get(
            self.music_format_var.get(), self.settings.music_format
        )

    def _current_music_bitrate(self) -> str:
        return self._bitrate_label_to_value.get(
            self.music_bitrate_var.get(), self.settings.music_bitrate
        )

    def _current_video_quality(self) -> str:
        return self._quality_label_to_value.get(
            self.video_quality_var.get(), self.settings.video_quality
        )

    def _current_video_max_bitrate(self) -> str:
        return self._max_bitrate_label_to_value.get(
            self.video_max_bitrate_var.get(), self.settings.video_max_bitrate
        )

    def _on_music_format_selected(self, _event=None) -> None:
        self._update_bitrate_state()
        self._save_settings()

    def _on_music_bitrate_selected(self, _event=None) -> None:
        self._save_settings()

    def _on_video_quality_selected(self, _event=None) -> None:
        self._update_video_format_hint()
        self._save_settings()

    def _on_video_bitrate_selected(self, _event=None) -> None:
        self._update_video_format_hint()
        self._save_settings()

    def _on_auto_check_toggled(self) -> None:
        self._save_settings()

    def _focus_active_page(self) -> None:
        if self._closed:
            return
        if self._active_page == "music":
            self.music_entry.focus_set()
        elif self._active_page == "video":
            self.video_entry.focus_set()

    def show_page(self, name: str) -> None:
        if name not in self.pages:
            name = "music"
        self._active_page = name
        for key, item in self.nav_items.items():
            item.set_active(key == name)
        self.pages[name].tkraise()
        if name == "tools":
            self._refresh_tool_status()

    # ------------------------------------------------------------------
    # Status, progress, log and settings helpers
    # ------------------------------------------------------------------

    def _set_status(self, text: str, tag: str = "normal") -> None:
        self.status_label.configure(
            text=_ellipsize(text, 84),
            fg=STATUS_COLOURS.get(tag, TEXT),
        )

    def _log(self, message: str, tag: str = "info") -> None:
        if not getattr(self, "log_text", None):
            return
        self.log_text.configure(state="normal")
        for line in str(message).splitlines() or [""]:
            self.log_text.insert("end", line + "\n", tag)
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 2500:
            self.log_text.delete("1.0", "501.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _progress_indeterminate(self) -> None:
        self.progress.stop()
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

    def _progress_determinate(self, value: float = 0) -> None:
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress["value"] = max(0.0, min(100.0, float(value)))

    def _progress_update(self, value: float | None) -> None:
        if value is None:
            if str(self.progress["mode"]) != "indeterminate":
                self._progress_indeterminate()
            return
        if not math.isfinite(value):
            return
        if str(self.progress["mode"]) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress["value"] = max(0.0, min(100.0, float(value)))

    def _progress_stop(self, reset: bool = False) -> None:
        self.progress.stop()
        if reset:
            self.progress.configure(mode="determinate")
            self.progress["value"] = 0

    def _set_busy_ui(self, busy: bool, cancellable: bool = False) -> None:
        for button in (
            self.download_music_btn,
            self.download_video_btn,
            self.check_btn,
            self.update_btn,
        ):
            self._set_button_enabled(button, not busy)
        self._set_button_enabled(self.cancel_btn, busy and cancellable)
        self._set_button_enabled(self.open_folder_btn, self._last_output_dir is not None)

    def run(self) -> None:
        self.root.mainloop()

    def _apply_ui_to_settings(self) -> None:
        self.settings.music_format = self._current_music_format()
        self.settings.music_bitrate = self._current_music_bitrate()
        self.settings.video_quality = self._current_video_quality()
        self.settings.video_max_bitrate = self._current_video_max_bitrate()
        self.settings.music_dir = self.music_dir_var.get().strip()
        self.settings.video_dir = self.video_dir_var.get().strip()
        self.settings.cookie_file = self._cookie_path
        self.settings.auto_check_updates = bool(self.auto_check_var.get())
        self.settings.cached_latest_spotdl = self.latest_versions.get("spotdl") or ""
        self.settings.cached_latest_ytdlp = self.latest_versions.get("yt-dlp") or ""

    def _save_settings(self) -> bool:
        self._apply_ui_to_settings()
        saved = self.settings.save()
        if not saved and not self._save_error_logged:
            self._save_error_logged = True
            self._log(
                "Settings could not be written to disk; the current session still works.",
                "warning",
            )
        return saved

    # ------------------------------------------------------------------
    # Environment, cookies and tool status
    # ------------------------------------------------------------------

    def _refresh_environment(self) -> None:
        ok, detail = ffmpeg_status(self.tools_directory)
        self.ffmpeg_status_var.set("Available" if ok else "Missing")
        self.ffmpeg_detail_var.set(detail)
        if hasattr(self, "ffmpeg_status_label"):
            self.ffmpeg_status_label.configure(fg=SUCCESS if ok else DANGER)
        if not ok and not self._ffmpeg_warned:
            self._ffmpeg_warned = True
            self._log(
                "FFmpeg was not found. Merging MP4 files and converting audio will fail "
                "until FFmpeg is installed.",
                "warning",
            )

    def _refresh_cookie_status(self) -> None:
        if not self._cookie_path:
            self.cookie_note_var.set("No cookie file selected.")
            self.cookie_status_label.configure(fg=MUTED)
            return
        report = inspect_cookie_file(self._cookie_path)
        name = Path(self._cookie_path).name
        if report.ok:
            self.cookie_note_var.set(f"{name} — {report.message}")
            self.cookie_status_label.configure(fg=SUCCESS)
        else:
            self.cookie_note_var.set(f"{name} — {report.message}")
            self.cookie_status_label.configure(fg=WARNING)

    def _refresh_tool_status(self) -> None:
        installed = installed_versions(self.tools_directory)
        updates: list[str] = []
        missing: list[str] = []
        for tool in ("spotdl", "yt-dlp"):
            label = c.TOOL_LABELS[tool]
            current = installed.get(tool)
            latest = self.latest_versions.get(tool)
            error = self.check_errors.get(tool)
            color = MUTED

            if current is None:
                missing.append(tool)
                status = "Not installed"
                color = DANGER
            elif latest is None:
                status = "Check failed" if error else "Not checked"
                color = WARNING if error else MUTED
            elif is_newer(latest, current):
                updates.append(tool)
                status = "Update available"
                color = WARNING
            else:
                status = "Up to date"
                color = SUCCESS

            if current is None and latest:
                version_text = f"Not installed  ·  Latest {latest}"
            elif current is None:
                version_text = "Not installed"
            elif latest:
                version_text = f"Installed {current}  ·  Latest {latest}"
            else:
                version_text = f"Installed {current}"

            self.tool_status_vars[tool].set(status)
            self.tool_status_labels[tool].configure(fg=color)
            self.tool_version_vars[tool].set(version_text)

        self.nav_items["tools"].set_badge(bool(updates or missing))

        if self.check_errors:
            first_error = next(iter(self.check_errors.values()))
            summary = f"GitHub check failed: {first_error}"
            summary_color = WARNING
        elif missing:
            labels = ", ".join(c.TOOL_LABELS[tool] for tool in missing)
            summary = f"Not installed: {labels}. Click Update tools to install."
            summary_color = DANGER
        elif updates:
            labels = ", ".join(
                f"{c.TOOL_LABELS[tool]} {self.latest_versions.get(tool)}"
                for tool in updates
            )
            summary = f"Updates available: {labels}. Click Update tools."
            summary_color = WARNING
        elif all(self.latest_versions.get(tool) for tool in ("spotdl", "yt-dlp")) and not (
            installed["spotdl"] is None or installed["yt-dlp"] is None
        ):
            summary = "SpotDL and yt-dlp are up to date."
            summary_color = SUCCESS
        else:
            summary = "Not checked yet. Click Check for updates."
            summary_color = MUTED

        self.update_summary_var.set(summary)
        if hasattr(self, "update_summary_label"):
            self.update_summary_label.configure(fg=summary_color)

    def _apply_checks(self, checks: dict[str, ToolCheck], *, manual: bool) -> bool:
        successes = 0
        for tool, check in checks.items():
            if check.latest is not None:
                self.latest_versions[tool] = check.latest
                self.check_errors.pop(tool, None)
                successes += 1
            elif manual:
                self.check_errors[tool] = check.error or "Unknown GitHub error."
        if successes:
            self.settings.last_update_check = time.time()
        self._refresh_tool_status()
        if successes or manual:
            self._save_settings()
        return bool(successes)

    def _cookie_for_download(self) -> tuple[bool, str | None]:
        if not self._cookie_path:
            return True, None
        report = inspect_cookie_file(self._cookie_path)
        if report.ok:
            return True, self._cookie_path
        self._refresh_cookie_status()
        messagebox.showwarning(
            "Cookie file needs attention",
            f"{report.message}\n\nChoose the cookies.txt file again or clear it in the Tools tab.",
            parent=self.root,
        )
        return False, None

    # ------------------------------------------------------------------
    # User actions: clipboard, folders, cookies
    # ------------------------------------------------------------------

    def _paste_text(self) -> str:
        try:
            return str(self.root.clipboard_get())
        except tk.TclError:
            return ""

    def _paste_music(self) -> None:
        text = self._paste_text()
        if text:
            self.music_url_var.set(text)
            self.music_entry.icursor("end")
            self.music_entry.focus_set()

    def _paste_video(self) -> None:
        text = self._paste_text()
        if text:
            self.video_url_var.set(text)
            self.video_entry.icursor("end")
            self.video_entry.focus_set()

    def _clear_music_link(self) -> None:
        self.music_url_var.set("")
        self.music_entry.focus_set()

    def _clear_video_link(self) -> None:
        self.video_url_var.set("")
        self.video_entry.focus_set()

    def _prompt_new_folder_name(
        self, kind: str, parent_dir: Path
    ) -> str | None:
        return NewFolderDialog(self.root, self, kind, parent_dir).show()

    def _on_new_folder(self, kind: str) -> None:
        variable = self.music_dir_var if kind == "music" else self.video_dir_var
        noun = "music" if kind == "music" else "video"
        fallback = "Music" if kind == "music" else "Videos"
        parent = Path(self._starting_dir(variable.get(), fallback))
        name = self._prompt_new_folder_name(kind, parent)
        if not name:
            return

        folder = parent / name
        created = False
        if folder.exists():
            if not folder.is_dir():
                messagebox.showwarning(
                    "Folder not created",
                    f"A file with that name already exists:\n{folder}",
                    parent=self.root,
                )
                self._log(f"Could not use folder {folder}: a file is in the way.", "warning")
                return
        else:
            try:
                folder.mkdir(parents=False, exist_ok=False)
                created = True
            except OSError as exc:
                messagebox.showerror(
                    "Could not create folder",
                    f"Could not create:\n{folder}\n\n{exc.strerror or exc}",
                    parent=self.root,
                )
                self._set_status("Could not create the new folder.", "error")
                self._log(f"Could not create folder {folder}: {exc}", "error")
                return

        variable.set(str(folder))
        self._save_settings()
        if created:
            self._set_status(
                f"New {noun} folder set as default: {_short_path(folder, 56)}",
                "success",
            )
            self._log(f"Created and selected the {noun} folder: {folder}", "info")
        else:
            self._set_status(
                f"Existing folder set as default: {_short_path(folder, 56)}",
                "muted",
            )
            self._log(f"Selected the existing {noun} folder: {folder}", "info")

    def _choose_default_dir(self, kind: str) -> None:
        variable = self.music_dir_var if kind == "music" else self.video_dir_var
        noun = "music" if kind == "music" else "video"
        initial = self._starting_dir(variable.get(), "Music" if kind == "music" else "Videos")
        chosen = filedialog.askdirectory(
            parent=self.root,
            title=f"Choose the default folder for {noun}",
            initialdir=initial,
            mustexist=True,
        )
        if chosen:
            variable.set(str(Path(chosen)))
            self._save_settings()

    def _ask_save_folder(self, kind: str) -> Path | None:
        variable = self.music_dir_var if kind == "music" else self.video_dir_var
        noun = "music" if kind == "music" else "video"
        initial = self._starting_dir(variable.get(), "Music" if kind == "music" else "Videos")
        chosen = filedialog.askdirectory(
            parent=self.root,
            title=f"Where should the {noun} be saved?",
            initialdir=initial,
            mustexist=True,
        )
        if not chosen:
            return None
        destination = Path(chosen)
        variable.set(str(destination))
        self._save_settings()
        return destination

    def _choose_cookie_file(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Choose cookies.txt from Get cookies.txt LOCALLY",
            filetypes=(
                ("Netscape cookies.txt", "*.txt"),
                ("All files", "*"),
            ),
        )
        if not chosen:
            return
        path = str(Path(chosen))
        report = inspect_cookie_file(path)
        if not report.ok:
            self._set_status("Cookie file is not usable.", "warning")
            self._log(f"Cookie file rejected: {report.message}", "warning")
            messagebox.showwarning(
                "Cookie file is not usable",
                f"{report.message}\n\nUse Export → Netscape in “Get cookies.txt LOCALLY”.",
                parent=self.root,
            )
            return
        self._cookie_path = path
        self._refresh_cookie_status()
        self._save_settings()
        self._set_status(f"Cookies ready: {report.message}", "success")
        self._log(f"Cookie file loaded ({report.message}).", "info")

    def _clear_cookie_file(self) -> None:
        if not self._cookie_path:
            return
        self._cookie_path = ""
        self._refresh_cookie_status()
        self._save_settings()
        self._set_status("Cookie file cleared.", "muted")
        self._log("Cookie file cleared.", "info")

    def _open_cookie_extension(self) -> None:
        try:
            webbrowser.open(c.COOKIE_EXTENSION_URL, new=2)
        except Exception as exc:  # pragma: no cover - browser integration is host-specific
            self._log(f"Could not open the browser: {exc}", "warning")

    # ------------------------------------------------------------------
    # Opening folders
    # ------------------------------------------------------------------

    def _open_path(self, path: Path) -> None:
        target = Path(path).expanduser()
        try:
            if sys.platform == "win32":
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(
                    ["xdg-open", str(target)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except OSError as exc:
            self._log(f"Could not open {target}: {exc}", "warning")

    def _open_last_folder(self) -> None:
        if self._last_output_dir is None:
            return
        if not self._last_output_dir.is_dir():
            self._log("The last save folder no longer exists.", "warning")
            self._set_button_enabled(self.open_folder_btn, False)
            return
        self._open_path(self._last_output_dir)

    def _open_tools_folder(self) -> None:
        try:
            self.tools_directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._log(f"Could not create the tools folder: {exc}", "warning")
            return
        self._open_path(self.tools_directory)

    # ------------------------------------------------------------------
    # Download actions
    # ------------------------------------------------------------------

    def _on_download_music(self) -> None:
        if self.busy:
            return
        url = normalize_url(self.music_url_var.get())
        if url is None:
            self._set_status("Paste a valid music link first.", "warning")
            messagebox.showwarning(
                "Music link needed",
                "Paste a Spotify, YouTube Music, SoundCloud or other music link first.",
                parent=self.root,
            )
            return

        destination = self._ask_save_folder("music")
        if destination is None:
            self._set_status("Save canceled — nothing downloaded.", "muted")
            self._log("Music download canceled before starting.", "muted")
            return

        cookies_ok, cookie_file = self._cookie_for_download()
        if not cookies_ok:
            return

        engine = music_engine_for(url)
        engine_label = "SpotDL" if engine == "spotdl" else "yt-dlp"
        try:
            spec = make_music_spec(
                url=url,
                save_dir=destination,
                music_format=self._current_music_format(),
                bitrate=self._current_music_bitrate(),
                cookie_file=cookie_file,
                tools_directory=self.tools_directory,
            )
        except ToolMissingError as exc:
            self._tool_missing(exc)
            return
        except (ValueError, OSError) as exc:
            self._set_status("Could not prepare the download.", "error")
            self._log(f"Could not prepare the music download: {exc}", "error")
            return

        label = f"Music ({engine_label})"
        self._start_download_job(
            "music",
            spec,
            label=label,
            details=(
                f"{self._current_music_format().upper()} · "
                f"{self._current_music_bitrate()} · {engine_label}"
            ),
        )

    def _on_download_video(self) -> None:
        if self.busy:
            return
        url = normalize_url(self.video_url_var.get())
        if url is None:
            self._set_status("Paste a valid video link first.", "warning")
            messagebox.showwarning(
                "Video link needed",
                "Paste a video link first.",
                parent=self.root,
            )
            return

        destination = self._ask_save_folder("video")
        if destination is None:
            self._set_status("Save canceled — nothing downloaded.", "muted")
            self._log("Video download canceled before starting.", "muted")
            return

        cookies_ok, cookie_file = self._cookie_for_download()
        if not cookies_ok:
            return

        try:
            spec = make_video_spec(
                url=url,
                save_dir=destination,
                quality=self._current_video_quality(),
                max_bitrate=self._current_video_max_bitrate(),
                cookie_file=cookie_file,
                tools_directory=self.tools_directory,
            )
        except ToolMissingError as exc:
            self._tool_missing(exc)
            return
        except (ValueError, OSError) as exc:
            self._set_status("Could not prepare the download.", "error")
            self._log(f"Could not prepare the video download: {exc}", "error")
            return

        max_bitrate = self._current_video_max_bitrate()
        bitrate_note = "no bitrate limit" if max_bitrate == "auto" else f"≤ {max_bitrate} kbps"
        self._start_download_job(
            "video",
            spec,
            label="Video (yt-dlp)",
            details=f"{self._current_video_quality()} · {bitrate_note} · MP4",
        )

    def _tool_missing(self, exc: ToolMissingError) -> None:
        label = c.TOOL_LABELS.get(exc.tool, exc.tool)
        self._set_status(f"{label} is not installed.", "warning")
        self._log(str(exc), "warning")
        messagebox.showwarning(
            "Download engine missing",
            f"{label} is not installed yet.\n\nOpen Tools & updates and click Update tools to install it from GitHub.",
            parent=self.root,
        )

    def _start_download_job(self, kind: str, spec, *, label: str, details: str) -> None:
        self._log(
            f"{label} → {_short_path(spec.save_dir, 90)}  ({details})",
            "info",
        )

        def work(cancel_event: threading.Event) -> None:
            spotdl_errors: list[str] = []
            before_media: set[Path] = set()
            if spec.engine == "spotdl":
                try:
                    spec.save_dir.mkdir(parents=True, exist_ok=True)
                    before_media = media_files(spec.save_dir)
                except OSError:
                    before_media = set()

            def on_line(line: str) -> None:
                if spec.engine == "spotdl" and looks_like_spotdl_error(line):
                    spotdl_errors.append(line)
                if spec.engine == "yt-dlp":
                    update = parse_ytdlp_progress(line)
                    if update is not None:
                        if update.percent is not None:
                            self.events.put(("progress", update.percent))
                        parts = [f"Downloading {update.title or 'media'}"]
                        if update.percent is not None:
                            parts.append(f"{update.percent:.1f}%")
                        if update.speed:
                            parts.append(update.speed)
                        if update.eta:
                            parts.append(f"ETA {update.eta}")
                        self.events.put(("status", " · ".join(parts), "working"))
                        return
                if spec.engine == "spotdl":
                    progress = parse_spotdl_progress(line)
                    if progress is not None:
                        done, total = progress
                        if total > 0:
                            self.events.put(("progress", done / total * 100.0))
                        self.events.put(
                            ("status", f"Downloaded {done} of {total} track(s)…", "working")
                        )
                tag = line_tag(line)
                if spec.engine == "spotdl" and ("complete" in line.lower() or "error" in line.lower()):
                    tag = "success" if "error" not in line.lower() else "error"
                self.events.put(("log", line, tag))

            try:
                result = run_download(
                    spec,
                    cancel_event=cancel_event,
                    on_line=on_line,
                    tools_directory=self.tools_directory,
                )
                payload = {
                    "kind": spec.kind,
                    "save_dir": str(spec.save_dir),
                    "engine": spec.engine,
                    "returncode": result.returncode,
                    "canceled": result.canceled,
                    "had_errors": bool(spotdl_errors),
                }
                if spec.engine == "spotdl":
                    payload["new_files"] = len(media_files(spec.save_dir) - before_media)
            except Exception as exc:
                payload = {
                    "kind": spec.kind,
                    "save_dir": str(spec.save_dir),
                    "engine": spec.engine,
                    "error": str(exc),
                }
            self.events.put(("download_done", payload))

        started = self._start_job("download", work, cancellable=True)
        if started:
            self._progress_indeterminate()
            self._set_status(f"Starting {label.lower()} download…", "working")

    def _handle_download_done(self, payload: dict) -> None:
        self._end_job()
        kind = payload.get("kind", "media")
        label = "Music" if kind == "music" else "Video"
        save_dir = payload.get("save_dir", "")
        error = payload.get("error")
        canceled = bool(payload.get("canceled"))
        returncode = payload.get("returncode")
        engine = payload.get("engine")
        had_errors = bool(payload.get("had_errors"))
        new_files = int(payload.get("new_files") or 0)

        if canceled:
            self._progress_stop(reset=True)
            self._set_status("Download canceled.", "muted")
            self._log("Download canceled.", "warning")
            return
        if error or returncode != 0:
            self._progress_stop(reset=True)
            self._set_status(f"{label} download failed — see the activity log.", "error")
            if error:
                self._log(f"{label} download could not start: {error}", "error")
            else:
                self._log(
                    f"{label} download failed (exit code {returncode}). "
                    "The lines above show what yt-dlp or SpotDL reported.",
                    "error",
                )
            return
        if engine == "spotdl" and had_errors:
            self._progress_stop(reset=True)
            if new_files:
                self._last_output_dir = Path(save_dir)
                self._set_button_enabled(self.open_folder_btn, True)
                self._set_status(
                    "Music saved with errors — see the activity log.",
                    "warning",
                )
                self._log(
                    f"SpotDL reported errors, but {new_files} new media file(s) "
                    f"were saved to {save_dir}. Some items may be missing.",
                    "warning",
                )
                self._save_settings()
            else:
                self._set_status(
                    "SpotDL reported errors — nothing new was saved.",
                    "error",
                )
                self._log(
                    "SpotDL reported errors and no new media files appeared in "
                    f"{save_dir}. See the error lines above.",
                    "error",
                )
            return

        self._last_output_dir = Path(save_dir)
        self._progress_update(100)
        self._set_status(f"{label} saved to {_short_path(save_dir, 58)}", "success")
        self._log(f"{label} saved to {save_dir}", "success")
        self._set_button_enabled(self.open_folder_btn, True)
        self._save_settings()

    # ------------------------------------------------------------------
    # Update checks and tool updates
    # ------------------------------------------------------------------

    def _maybe_auto_check(self) -> None:
        if self._closed or self._closing or not self.settings.auto_check_updates:
            return
        if self._auto_check_started:
            return
        if self.busy:
            self.root.after(2500, self._maybe_auto_check)
            return
        if time.time() - self.settings.last_update_check < self.AUTO_CHECK_INTERVAL:
            return
        self._auto_check_started = True
        seq = self._check_seq

        def work() -> None:
            try:
                checks = check_for_updates(self.tools_directory, timeout=20)
            except Exception:
                return
            self.events.put(("auto_check_done", checks, seq))

        threading.Thread(
            target=work,
            name="mediasip-auto-check",
            daemon=True,
        ).start()

    def _on_check_updates(self) -> None:
        if self.busy:
            return
        self._check_seq += 1

        def work(_cancel_event: threading.Event) -> None:
            checks = check_for_updates(self.tools_directory, timeout=30)
            self.events.put(("check_done", checks))

        if self._start_job("check", work, cancellable=False):
            self._log("Checking GitHub for SpotDL and yt-dlp updates…", "info")
            self._set_status("Checking GitHub…", "working")
            self._progress_indeterminate()

    def _handle_check_done(self, checks: dict[str, ToolCheck]) -> None:
        self._end_job()
        self._apply_checks(checks, manual=True)
        errors = 0
        actionable = 0
        for tool, check in checks.items():
            label = c.TOOL_LABELS[tool]
            if check.latest is None:
                errors += 1
                self._log(f"{label}: {check.error or 'GitHub check failed.'}", "error")
            elif check.installed is None:
                actionable += 1
                self._log(
                    f"{label} is not installed. Latest release: {check.latest}.",
                    "warning",
                )
            elif check.update_available:
                actionable += 1
                self._log(
                    f"{label} {check.installed} → {check.latest} is available.",
                    "warning",
                )
            else:
                self._log(f"{label} {check.installed} is up to date.", "info")

        if errors == len(checks):
            self._progress_stop(reset=True)
            self._set_status("Could not check GitHub — see the log.", "error")
        elif errors:
            self._progress_stop(reset=True)
            self._set_status("Update check finished with some errors.", "warning")
        elif actionable:
            self._progress_stop(reset=True)
            self._set_status("Updates available — click Update tools.", "warning")
        else:
            self._progress_stop(reset=True)
            self._set_status("SpotDL and yt-dlp are up to date.", "success")

    def _handle_auto_check_done(
        self,
        checks: dict[str, ToolCheck],
        seq: int,
    ) -> None:
        if seq != self._check_seq or self._closed or self._closing:
            return
        if self.busy:
            # The user is doing something else; don't interfere. The cached
            # results will be used next launch.
            return
        previous = dict(self.latest_versions)
        applied = self._apply_checks(checks, manual=False)
        if not applied:
            return
        for tool, check in checks.items():
            if check.latest and (previous.get(tool) != check.latest or check.update_available):
                installed = check.installed
                if installed is None:
                    self._log(
                        f"{c.TOOL_LABELS[tool]} is not installed. Latest: {check.latest}.",
                        "warning",
                    )
                elif check.update_available:
                    self._log(
                        f"Update available: {c.TOOL_LABELS[tool]} {installed} → {check.latest}.",
                        "warning",
                    )

    def _on_update_tools(self) -> None:
        if self.busy:
            return
        self._check_seq += 1

        def work(cancel_event: threading.Event) -> None:
            def progress(message: str) -> None:
                self.events.put(("log", message, "info"))
                self.events.put(("status", message, "working"))

            def download_progress(downloaded: int, total: int) -> None:
                if total > 0:
                    self.events.put(("progress", downloaded / total * 100.0))
                else:
                    self.events.put(("progress", None))

            try:
                outcomes = update_tools(
                    self.tools_directory,
                    progress=progress,
                    download_progress=download_progress,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                self.events.put(("job_error", f"Tool update failed: {exc}"))
                return
            self.events.put(("update_done", outcomes))

        if self._start_job("update", work, cancellable=True):
            self._log(
                "Checking GitHub Releases and updating missing or outdated tools…",
                "info",
            )
            self._set_status("Updating tools from GitHub…", "working")
            self._progress_determinate(0)

    def _handle_update_done(self, outcomes: list[UpdateOutcome]) -> None:
        self._end_job()
        canceled = any(outcome.canceled for outcome in outcomes)
        errors = [outcome for outcome in outcomes if outcome.error]
        changed: list[UpdateOutcome] = []

        for outcome in outcomes:
            if outcome.latest:
                self.latest_versions[outcome.tool] = outcome.latest
            if outcome.error:
                self.check_errors[outcome.tool] = outcome.error
            elif outcome.latest:
                self.check_errors.pop(outcome.tool, None)
            if outcome.changed:
                changed.append(outcome)

        if not canceled:
            self.settings.last_update_check = time.time()
        self._refresh_tool_status()
        self._refresh_environment()
        self._save_settings()

        if canceled:
            self._progress_stop(reset=True)
            self._set_status("Tool update canceled.", "warning")
            self._log("Tool update canceled.", "warning")
        elif errors:
            self._progress_stop(reset=True)
            self._set_status("Tool update finished with errors — see the log.", "warning")
            for outcome in errors:
                self._log(
                    f"{c.TOOL_LABELS[outcome.tool]} could not be updated: {outcome.error}",
                    "error",
                )
        elif changed:
            self._progress_update(100)
            labels = ", ".join(
                f"{c.TOOL_LABELS[item.tool]} {item.latest}" for item in changed
            )
            self._set_status(f"Tools updated: {labels}", "success")
            self._log(f"Tools updated: {labels}.", "success")
        else:
            self._progress_stop(reset=True)
            self._set_status("SpotDL and yt-dlp are already up to date.", "success")
            self._log("SpotDL and yt-dlp are already up to date.", "success")

    # ------------------------------------------------------------------
    # Jobs, cancellation, event pump and shutdown
    # ------------------------------------------------------------------

    def _start_job(
        self,
        job_kind: str,
        work,
        *,
        cancellable: bool,
    ) -> bool:
        if self.busy:
            return False
        self.busy = True
        self.job_kind = job_kind
        self.cancel_event = threading.Event() if cancellable else None
        self._set_busy_ui(True, cancellable=cancellable)

        def runner() -> None:
            try:
                work(self.cancel_event or threading.Event())
            except Exception as exc:  # keep tkinter work on the main thread
                self.events.put(("job_error", f"{type(exc).__name__}: {exc}"))

        self.worker = threading.Thread(
            target=runner,
            name=f"mediasip-{job_kind}",
            daemon=True,
        )
        self.worker.start()
        return True

    def _end_job(self) -> None:
        self.progress.stop()
        self.busy = False
        self.job_kind = None
        self.cancel_event = None
        self.worker = None
        self._set_busy_ui(False)

    def _on_cancel(self) -> None:
        if self.cancel_event is None:
            return
        self.cancel_event.set()
        self._set_button_enabled(self.cancel_btn, False)
        self._set_status("Canceling…", "warning")

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "log":
            self._log(event[1], event[2] if len(event) > 2 else "info")
        elif kind == "status":
            self._set_status(event[1], event[2] if len(event) > 2 else "normal")
        elif kind == "progress":
            self._progress_update(event[1])
        elif kind == "download_done":
            self._handle_download_done(event[1])
        elif kind == "check_done":
            self._handle_check_done(event[1])
        elif kind == "auto_check_done":
            self._handle_auto_check_done(event[1], event[2])
        elif kind == "update_done":
            self._handle_update_done(event[1])
        elif kind == "job_error":
            message = event[1]
            self._log(message, "error")
            self._progress_stop(reset=True)
            self._set_status("Task failed — see the activity log.", "error")
            self._end_job()

    def _pump_events(self) -> None:
        try:
            while True:
                try:
                    event = self.events.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)
        finally:
            if not self._closed:
                self.root.after(60, self._pump_events)

    def _wait_and_close(self) -> None:
        if (not self.busy or time.time() - self._close_started > 4.0) or self._closed:
            try:
                self._save_settings()
            except Exception:
                pass
            self._destroy()
            return
        self.root.after(100, self._wait_and_close)

    def _destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            for after_id in self.root.tk.call("after", "info"):
                self.root.after_cancel(after_id)
        except tk.TclError:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def on_close(self) -> None:
        if self._closing:
            return
        if self.busy:
            if not messagebox.askyesno(
                "Quit MediaSip?",
                "A task is still running. Cancel it and quit?",
                parent=self.root,
            ):
                return
            if self.cancel_event is not None:
                self.cancel_event.set()
            self._closing = True
            self._close_started = time.time()
            self.root.after(100, self._wait_and_close)
            return
        self._closing = True
        self._save_settings()
        self._destroy()


def _set_app_user_model_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MediaSip.Desktop.1")  # type: ignore[attr-defined]
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=c.APP_NAME,
        description="Download music with SpotDL or yt-dlp, and video with yt-dlp.",
    )
    parser.add_argument("--version", action="store_true", help="print the app version")
    parser.add_argument(
        "--tab",
        choices=("music", "video", "tools"),
        default="music",
        help="open on this tab",
    )
    parser.add_argument(
        "--no-auto-check",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    args, _unknown = parser.parse_known_args(argv)
    if args.version:
        print(f"{c.APP_NAME} {c.APP_VERSION}")
        return 0

    _set_app_user_model_id()
    root = Tk(className="MediaSip")
    root.withdraw()
    root.title(c.APP_NAME)
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    width = min(1140, max(960, screen_width - 60))
    height = min(850, max(700, screen_height - 100))
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // 3)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.minsize(min(1000, width), min(700, height))

    app = MediaSipApp(
        root,
        start_tab=args.tab,
        auto_check=not args.no_auto_check,
    )
    root.deiconify()
    root.lift()
    root.focus_force()
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
