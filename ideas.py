"""Ideas: simple lists of ideas and to-dos for the GNOME desktop.

Lists of to-dos with notes and images.  A list can be linked to a project folder; its
to-dos (with their images) can then be sent to Claude Code in that folder.
Everything lives in one JSON file (~/.local/share/ideas/data.json).
"""

import contextlib
import datetime as dt
import json
import locale
import re
import os
import shutil
import sys
import threading
import urllib.parse

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gtk, Pango  # noqa: E402

import ideas_canvas as canvas  # noqa: E402
import ideas_core as core  # noqa: E402
import ideas_git as gitx  # noqa: E402
import ideas_icloud as icloud  # noqa: E402
import ideas_orders as orders  # noqa: E402
import ideas_presence as presence  # noqa: E402
import ideas_qr as qr  # noqa: E402
import ideas_remote as remote  # noqa: E402
import ideas_teams as teams  # noqa: E402
import ideas_whatsapp as whatsapp  # noqa: E402
import ideas_track as track  # noqa: E402
from ideas_agents import (AGENTS, LAUNCHERS, TERMINALS, TERMINAL_SCRIPT, agent_argv, detect_agents,  # noqa: E402
                          detect_launchers, login_shell_facts)

APP_ID = "io.github.voidrlm.Ideas"
APP_NAME = "Ideas"
VERSION = "2.0"

DATA_FILE = os.environ.get("IDEAS_DATA") or os.path.join(GLib.get_user_data_dir(), "ideas", "data.json")
# The app used to be called "Reminders": its data folder is moved over on first start, and the
# login entry it used for notifications is removed.
OLD_DATA_DIR = os.path.join(GLib.get_user_data_dir(), "reminders")
OLD_AUTOSTART_FILE = os.path.join(GLib.get_user_config_dir(), "autostart", "io.github.voidrlm.Reminders.desktop")


def migrate_old_data():
    new_dir = os.path.dirname(DATA_FILE)
    if os.environ.get("IDEAS_DATA") or os.path.exists(DATA_FILE):
        return
    if os.path.exists(os.path.join(OLD_DATA_DIR, "data.json")) and not os.path.exists(new_dir):
        try:
            os.rename(OLD_DATA_DIR, new_dir)
        except OSError as e:
            print("Couldn't move old Reminders data:", e, file=sys.stderr)


def build_css():
    css = """
    .dot { min-width: 12px; min-height: 12px; border-radius: 99px; }
    .sidebar-count { font-feature-settings: "tnum"; opacity: 0.6; }
    .navigation-sidebar row.dragging { opacity: 0.4; }
    .navigation-sidebar row.drop-above { box-shadow: inset 0 2px 0 0 @accent_color; }
    .navigation-sidebar row.drop-below { box-shadow: inset 0 -2px 0 0 @accent_color; }
    .section-heading { margin: 6px 4px 0 4px; }
    .item-title.done { text-decoration-line: line-through; opacity: 0.5; }
    .item-meta { font-size: 0.88em; }
    .priority-mark { font-weight: 800; color: var(--warning-color); }
    .notes-view { padding: 10px; background: none; }
    .notes-frame { border-radius: 12px; }
    .color-choice { min-width: 26px; min-height: 26px; padding: 0; border-radius: 99px; }
    .color-choice:checked { box-shadow: 0 0 0 2px var(--window-bg-color), 0 0 0 4px var(--window-fg-color); }
    row.item-row { padding: 0; }
    .thumb { border-radius: 8px; }
    .thumb-more { font-size: 0.8em; font-weight: bold; }
    .image-remove { min-width: 24px; min-height: 24px; padding: 0; margin: 4px; }
    .image-tile { padding: 0; border-radius: 10px; }
    .agent-btn { min-width: 34px; min-height: 34px; padding: 0; }
    .agent-btn.sent { background-color: transparent; color: inherit; opacity: 0.55; }
    .agent-btn.sent:hover { background-color: alpha(currentColor, 0.1); opacity: 1; }
    .launch-box { margin: 0 2px; }
    .git-btn { min-width: 26px; min-height: 26px; padding: 0; margin: -4px 0; opacity: 0.45; }
    .git-btn:hover { opacity: 1; }
    .git-btn.dirty { color: var(--accent-color); opacity: 1; }
    .git-files { font-family: monospace; font-size: 0.9em; }
    .carrier { font-size: 0.78em; font-weight: 700; padding: 1px 7px; border-radius: 99px; }
    .pkg-status { font-size: 0.88em; }
    .pkg-delivered { color: var(--success-color); }
    .pkg-delayed { color: var(--warning-color); }
    .pkg-out { color: var(--accent-color); }
    .pkg-error { color: var(--error-color); }
    .pkg-done { opacity: 0.55; }
    .pkg-hint { margin: 2px 6px 4px 6px; }
    frame.qr-frame { border-radius: 14px; border: none; background: white; padding: 0; }
    frame.qr-frame > picture { border-radius: 14px; }
    progressbar.usage-high > trough > progress { background-color: @warning_bg_color; }
    progressbar.usage-full > trough > progress { background-color: @error_bg_color; }
    .expense-amount { font-feature-settings: "tnum"; font-weight: 700; }
    .month-total { font-feature-settings: "tnum"; }
    .wallet-in { color: var(--success-color); }
    .wallet-summary { padding: 12px 4px; margin-bottom: 4px; }
    .wallet-figure { font-feature-settings: "tnum"; font-size: 1.35em; font-weight: 800; }
    .flow-toggle button { padding-left: 9px; padding-right: 9px; }
    .due-soon { color: var(--accent-color); }
    .fetch-btn { border-radius: 999px; padding: 3px 14px 3px 10px; min-height: 28px; font-weight: 600;
                 color: var(--accent-color); background-color: alpha(var(--accent-bg-color), 0.14); }
    .fetch-btn:hover { background-color: alpha(var(--accent-bg-color), 0.24); }
    .fetch-btn:active { background-color: alpha(var(--accent-bg-color), 0.34); }
    .fetch-btn.busy, .fetch-btn.busy:disabled { color: var(--window-fg-color); background-color: alpha(currentColor, 0.08);
                                               opacity: 1; }
    .fetch-when { font-size: 0.85em; margin-right: 2px; }
    .convo-name { font-weight: 700; font-size: 0.92em; }
    .convo-time { font-size: 0.82em; }
    .convo-bubble { background-color: var(--card-bg-color); border-radius: 4px 14px 14px 14px;
                    padding: 7px 12px; box-shadow: 0 0 0 1px var(--card-shade-color); }
    .convo-bubble.follow { border-radius: 14px; }
    .convo-bubble.convo-mine { border-radius: 14px 4px 14px 14px; background-color: color-mix(in srgb, var(--accent-bg-color) 22%, var(--card-bg-color)); }
    .convo-quote { border-left: 3px solid var(--accent-color); border-radius: 2px; padding: 1px 0 1px 8px;
                   margin-bottom: 4px; font-size: 0.9em; }
    .convo-day { font-size: 0.82em; font-weight: 700; margin: 6px 0 2px; }
    .due-late { color: var(--warning-color); }
    """
    for key, info in track.CARRIERS.items():
        c = info["color"]
        css += f".carrier-{key} {{ color: {c}; background-color: alpha({c}, 0.16); }}\n"
    for key, c in STORE_COLORS.items():
        css += f".store-{key} {{ color: {c}; background-color: alpha({c}, 0.16); }}\n"
    for key, agent in AGENTS.items():
        c = agent["color"]
        css += f"""
        .agent-{key} {{ color: {c}; background-color: alpha({c}, 0.14); }}
        .agent-{key}:hover {{ background-color: alpha({c}, 0.26); }}
        .agent-{key}:active {{ background-color: alpha({c}, 0.36); }}
        .working-{key} {{ color: {c}; }}
        """
    for key, agent in LAUNCHERS.items():
        if agent.get("color"):
            css += f".launch-{key} {{ color: {agent['color']}; }}\n"
    for name, hexc in core.COLORS:
        css += f"""
        .dot.{name}, .color-choice.{name} {{ background-color: {hexc}; }}
        .list-icon.{name} {{ color: {hexc}; }}
        checkbutton.list-{name} check:checked {{ background-color: {hexc}; color: white; }}
        checkbutton.list-{name} check {{ border-color: alpha({hexc}, 0.7); }}
        """
    return css


def spawn(argv, cwd=None):
    """Start a program without waiting for it.  Raises GLib.Error if it can't start.

    (GLib.spawn_async's Python override is broken in this PyGObject, so use Gio.Subprocess.)
    """
    launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
    if cwd:
        launcher.set_cwd(cwd)
    proc = launcher.spawnv(argv)
    proc.wait_async(None, lambda p, res: p.wait_finish(res))   # reap it when it exits


# ---------------------------------------------------------------- Claude Code


def launch_agent(agent, folder, prompt, extra_dirs=(), images=(), marker=None, agents=None, in_tmux=False):
    """Open a terminal in `folder` running `agent` with `prompt` (None: just open it).  Returns an error or None.

    extra_dirs (where attached images live) let the agent read them; images are also attached
    directly where the agent supports it.  marker: path prefix; "<marker>.done" is touched when the
    agent finishes its turn and "<marker>.exit" when the command ends, so the app can tell how it went.
    in_tmux: run it in Remote Access's tmux (ideas_remote), where your phone can see it and type into it;
    closing the window then leaves it running.
    """
    name = LAUNCHERS[agent]["name"]
    if not folder or not os.path.isdir(folder):
        return "The linked folder doesn't exist any more"
    program = (agents if agents is not None else detect_launchers(detect_agents())).get(agent)
    if not program:
        return {"claude": "Claude Code (the “claude” command) isn't installed",
                "codex": "Codex (the “codex” command) isn't installed",
                "opencode": "OpenCode (the “opencode” command) isn't installed",
                "openrouter": "OpenRouter needs Claude Code and OPENROUTER_API_KEY"}[agent]
    term = next(((shutil.which(t), args) for t, args in TERMINALS if shutil.which(t)), None)
    if not term:
        return "No terminal app found"
    argv = agent_argv(agent, program, prompt, extra_dirs, images, marker)
    exit_marker = marker + ".exit" if marker else ""
    mode = "openrouter" if agent == "openrouter" else "-"
    wrap = []
    if in_tmux and remote.tmux_program():
        wrap = remote.tmux_new_session(agent, folder)
    cmd = [term[0], *term[1], *wrap, "bash", "-lc", TERMINAL_SCRIPT, f"ideas-{agent}", folder, exit_marker, mode,
           *argv]
    try:
        spawn(cmd, cwd=folder)
    except GLib.Error as e:
        return f"Couldn't open the terminal for {name}: {e.message}"
    return None


# ---------------------------------------------------------------- images

_thumb_cache = {}


def thumb_texture(path, size):
    """A square, center-cropped texture of the image, cached by file and size."""
    try:
        key = (path, size, os.path.getmtime(path))
    except OSError:
        return None
    tex = _thumb_cache.get(key)
    if tex is None:
        try:
            _fmt, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
            target = size * 2  # sharp on HiDPI
            scale = min(1.0, max(target / max(w, 1), target / max(h, 1)))
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, max(1, int(w * scale)), max(1, int(h * scale)), False)
            pb = pb.apply_embedded_orientation() or pb
            side = min(pb.get_width(), pb.get_height())
            pb = pb.new_subpixbuf((pb.get_width() - side) // 2, (pb.get_height() - side) // 2, side, side).copy()
        except (GLib.Error, TypeError):
            return None
        fmt = Gdk.MemoryFormat.R8G8B8A8 if pb.get_has_alpha() else Gdk.MemoryFormat.R8G8B8
        tex = Gdk.MemoryTexture.new(pb.get_width(), pb.get_height(), fmt, pb.read_pixel_bytes(), pb.get_rowstride())
        _thumb_cache[key] = tex
    return tex


def thumb_picture(path, size):
    """A size×size rounded thumbnail (Gtk.Image keeps an exact size, unlike Gtk.Picture)."""
    tex = thumb_texture(path, size)
    img = Gtk.Image(pixel_size=size, css_classes=["thumb"], valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    img.set_overflow(Gtk.Overflow.HIDDEN)
    if tex:
        img.set_from_paintable(tex)
    else:
        img.set_from_icon_name("image-missing-symbolic")
    return img


def save_texture(store, texture):
    name = store.new_image_name(".png")
    texture.save_to_png(store.image_path(name))
    return name


def import_image_file(store, gfile):
    """Copy an image file into the store; returns its new name, or None if it isn't an image."""
    path = gfile.get_path()
    ext = os.path.splitext(gfile.get_basename() or "")[1].lower()
    try:
        if ext in core.IMAGE_EXTS:
            name = store.new_image_name(".jpg" if ext == ".jpeg" else ext)
            data = gfile.load_bytes(None)[0].get_data()
            with open(store.image_path(name), "wb") as f:
                f.write(data)
            return name
        if not path:
            return None
        pb = GdkPixbuf.Pixbuf.new_from_file(path)       # HEIC, BMP, TIFF, AVIF… → PNG
        pb = pb.apply_embedded_orientation() or pb
        name = store.new_image_name(".png")
        pb.savev(store.image_path(name), "png", [], [])
        return name
    except (GLib.Error, OSError):
        return None


def import_value(store, value):
    """Names of images saved from a dropped/pasted Gdk.Texture or Gdk.FileList."""
    if isinstance(value, Gdk.Texture):
        return [save_texture(store, value)]
    if isinstance(value, Gdk.FileList):
        return [n for n in (import_image_file(store, f) for f in value.get_files()) if n]
    return []


def clipboard_has_image(clipboard):
    """True when Ctrl+V should attach an image instead of pasting text."""
    fmts = clipboard.get_formats()
    if fmts.contain_gtype(Gdk.FileList.__gtype__):
        return True
    # Office apps put a picture of copied text on the clipboard too; prefer the text then.
    return fmts.contain_gtype(Gdk.Texture.__gtype__) and not fmts.contain_mime_type("text/plain")


def read_clipboard_images(store, clipboard, done):
    """Read pasted images and call done(names)."""
    fmts = clipboard.get_formats()
    if fmts.contain_gtype(Gdk.FileList.__gtype__):
        def got_files(cb, res):
            try:
                value = cb.read_value_finish(res)
            except GLib.Error:
                value = None
            done(import_value(store, value) if value is not None else [])
        clipboard.read_value_async(Gdk.FileList.__gtype__, GLib.PRIORITY_DEFAULT, None, got_files)
    else:
        def got_texture(cb, res):
            try:
                tex = cb.read_texture_finish(res)
            except GLib.Error:
                tex = None
            done([save_texture(store, tex)] if tex else [])
        clipboard.read_texture_async(None, got_texture)


def image_drop_target(on_drop):
    """A drop target accepting image files and raw images; on_drop(value, x, y) -> bool."""
    target = Gtk.DropTarget.new(GObject.TYPE_NONE, Gdk.DragAction.COPY)
    target.set_gtypes([Gdk.FileList.__gtype__, Gdk.Texture.__gtype__])
    target.connect("drop", lambda _t, value, x, y: on_drop(value, x, y))
    return target


def open_image(path, parent):
    Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(parent, None)


# ---------------------------------------------------------------- small widgets


def color_dot(color, size=12):
    d = Gtk.Box(css_classes=["dot", color], valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    d.set_size_request(size, size)
    return d


def color_picker(current, on_pick):
    """A row of round color buttons; returns the box."""
    box = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
    first = None
    for name, _hex in core.COLORS:
        b = Gtk.ToggleButton(css_classes=["color-choice", name], tooltip_text=name.title())
        if first:
            b.set_group(first)
        else:
            first = b
        b.set_active(name == current)
        b.connect("toggled", lambda btn, n=name: btn.get_active() and on_pick(n))
        box.append(b)
    return box


def money(amount):
    """12.5 -> "$12.50" in the desktop's currency."""
    if amount is None:
        return "—"
    try:
        locale.setlocale(locale.LC_MONETARY, "")
        return locale.currency(amount, grouping=True)
    except (locale.Error, ValueError):
        return f"${amount:,.2f}"


def signed_money(amount, income):
    """Income as "+$500.00", spending as "−$12.50"."""
    return ("+" if income else "−") + money(abs(amount or 0))


def net_money(income, spent):
    net = income - spent
    return ("+" if net > 0 else "−" if net < 0 else "") + money(abs(net))


def day_label(iso):
    try:
        d = dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    today = dt.date.today()
    if d == today:
        return "Today"
    if d == today - dt.timedelta(days=1):
        return "Yesterday"
    return f"{d:%a}, {d:%b} {d.day}" + (f" {d.year}" if d.year != today.year else "")


def due_label(iso):
    """(text, css class) for a Canvas to-do's or iCloud reminder's due date: "Due tomorrow, 11:59 PM",
    "Due Sat, Aug 29 2027" (a whole day), "Overdue · Mon, Nov 30"."""
    try:
        d = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return "", ""
    now = dt.datetime.now()
    today = now.date()
    day = {today: "today", today + dt.timedelta(days=1): "tomorrow"}.get(d.date()) or day_label(d.date().isoformat())
    whole_day = len(iso) == 10          # an iCloud reminder due on a day, at no particular time
    when = day if whole_day else f"{day}, {d:%-I:%M %p}"
    if (d.date() < today) if whole_day else (d < now):
        return f"Overdue · was due {when}", "due-late"
    return f"Due {when}", "due-soon" if d.date() <= today + dt.timedelta(days=1) else "dim-label"


def time_label(iso):
    """'10:04 AM' today, 'Mon, Nov 30, 10:04 AM' another day."""
    try:
        d = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    clock = f"{d:%-I:%M %p}"
    return clock if d.date() == dt.date.today() else f"{day_label(d.date().isoformat())}, {clock}"


def web_label(it):
    """What an item's link button says."""
    return {"teams": "Open in Teams", "whatsapp": "Open in WhatsApp"}.get(core.chat_kind(it), "Open in Canvas")


def fetch_button(label, busy, action, tooltip, when=None):
    """The Fetch button of a list that reads from somewhere (Shopping, Canvas, Teams, WhatsApp, Reminders): a pill with a
    spinner while it works, and when it last fetched beside it."""
    box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
    if when and not busy:
        box.append(Gtk.Label(label=ago(when), css_classes=["dim-label", "fetch-when"],
                             tooltip_text=f"Last fetched {ago(when)}"))
    inner = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
    if busy:
        inner.append(Adw.Spinner(width_request=14, height_request=14))
        inner.append(Gtk.Label(label="Fetching…"))
    else:
        inner.append(Gtk.Image(icon_name="view-refresh-symbolic", pixel_size=14))
        inner.append(Gtk.Label(label=label))
    btn = Gtk.Button(child=inner, css_classes=["fetch-btn"] + (["busy"] if busy else []), sensitive=not busy,
                     valign=Gtk.Align.CENTER, action_name=action, tooltip_text=tooltip)
    btn.update_property([Gtk.AccessibleProperty.LABEL], ["Fetching" if busy else label])
    box.append(btn)
    return box


def ago(iso):
    try:
        secs = (dt.datetime.now() - dt.datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError):
        return ""
    if secs < 90:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return plural(int(secs // 3600), "hour") + " ago"
    return plural(int(secs // 86400), "day") + " ago"


STORE_COLORS = {"walmart": "#0071dc", "aliexpress": "#e43225", "amazon": "#ff9900"}


def package_site(p):
    """(url, name) of the page that shows where a package is: the carrier's, or for an order fetched
    from a store that has no tracking number (or a carrier Ideas doesn't know) the store's own."""
    if p.get("store") and (not p["number"] or p["carrier"] == "other"):
        return p.get("track_url") or p.get("url"), core.STORE_NAMES.get(p["store"], "the Store")
    return track.tracking_url(p["carrier"], p["number"]), track.carrier_name(p["carrier"])


def package_summary(p):
    """(status line, css class) for a package row."""
    if p.get("received") and p.get("state") != "delivered":
        return "Received", "pkg-delivered"
    if p.get("order_status") and not (p["carrier"] in track.LIVE and p.get("state")):
        parts = [p["order_status"]]
        if p.get("order_eta") and not re.search(r"\d", p["order_status"]):     # unless it already says when
            parts.append(f"arriving {track.friendly_date(p['order_eta'])}")
        return " · ".join(parts), {"delayed": "pkg-delayed", "out": "pkg-out",
                                   "delivered": "pkg-delivered"}.get(p.get("order_state"), "dim-label")
    if p["carrier"] not in track.LIVE:
        return f"Open on {track.carrier_name(p['carrier'])} to see where it is", "dim-label"
    if p.get("error") and not p.get("state"):
        return p["error"], "pkg-error"
    state = p.get("state")
    if not state:
        return "Not checked yet", "dim-label"
    parts = [p.get("status") or ""]
    if state == "delivered" and p.get("delivered_at"):
        parts = [f"Delivered {track.friendly_date(p['delivered_at'])}"]
    elif p.get("eta"):
        parts.append(f"arriving {track.friendly_date(p['eta'])}")
    if p.get("where") and state != "delivered":
        parts.append(p["where"])
    cls = {"delivered": "pkg-delivered", "delayed": "pkg-delayed", "out": "pkg-out"}.get(state, "dim-label")
    return " · ".join(x for x in parts if x), cls


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def join_names(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def agent_name(item):
    """Name of the agent a to-do was last sent to."""
    return AGENTS.get(item.get("agent") or "claude", AGENTS["claude"])["name"]


def in_background(work, done):
    """Run work() off the main thread, then done(result) back on it."""
    def run():
        try:
            result = work()
        except Exception as e:          # report it instead of dying silently in a thread
            result = e
        GLib.idle_add(lambda: done(result) and False)
    threading.Thread(target=run, daemon=True).start()


# ===================================================================== application


# The built-in lists Preferences can turn off: (kind, title, what it does).
MODULES = (
    ("shopping", "Shopping", "A shopping list that tracks packages and fetches store orders"),
    ("wallet", "Wallet", "Income and spending, with your balance"),
    ("canvas", "Canvas", "Your pending Canvas to-dos, each linked to its page in Canvas"),
    ("teams", "Teams", "Your unread Teams chats, read without marking them as read"),
    ("whatsapp", "WhatsApp", "Your unread WhatsApp chats, read without marking them as read"),
    ("icloud", "iCloud Reminders", "The reminders still to do on your iPhone, by list, with their due dates"),
)


class IdeasApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.store = None
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name(APP_NAME)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
            os.path.join(os.path.dirname(os.path.realpath(core.__file__)), "icons"))   # agent icons
        provider = Gtk.CssProvider()
        provider.load_from_string(build_css())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        migrate_old_data()
        self.store = core.Store(DATA_FILE)
        self.agents = detect_agents()       # {agent: program}; refined by a login shell below
        self.launchers = detect_launchers(self.agents)      # what the header buttons can open
        in_background(login_shell_facts, self._got_shell_facts)
        self._watch_claude_runs()
        self._watch_data_file()
        try:
            os.remove(OLD_AUTOSTART_FILE)
        except OSError:
            pass

        def add(name, cb, accels=None):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)

        add("about", lambda *a: self._show_about())
        add("preferences", lambda *a: self._show_preferences(), accels=["<Control>comma"])
        add("remote", lambda *a: self._show_remote())
        add("shortcuts", lambda *a: self._show_shortcuts(), accels=["<Control>question"])
        add("quit", lambda *a: self.quit(), accels=["<Control>q"])
        self.set_accels_for_action("window.close", ["<Control>w"])

    def do_shutdown(self):
        orders.stop_children()          # a fetch still running, and its Chrome, end with Ideas
        Adw.Application.do_shutdown(self)

    def do_command_line(self, cmdline):
        args = cmdline.get_arguments()[1:]
        if "--add" in args:
            text = " ".join(args[args.index("--add") + 1:]).strip()
            if text:
                self.quick_add(text, None)
            return 0
        if "--background" in args:      # left over from an old login entry: nothing to do
            return 0
        self.activate()
        if "--new" in args and self.window:
            self.window.activate_action("win.new-item", None)
        return 0

    def do_activate(self):
        # GTK 4 doesn't emit "destroy" on close, so also check the window is still ours.
        if self.window is None or self.window not in self.get_windows():
            self.window = MainWindow(self)
        self.window.present()
        self.check_claude_runs()        # sessions that finished while Ideas was closed
        self.window.sync_keep_active()  # Keep me Available after a restart, if it's on
        self.sync_remote()              # Remote Access after a restart, if it's on

    # -- Remote Access

    def remote_on(self):
        """Whether agents are opened in Remote Access's tmux, where the phone can reach them."""
        return bool(self.store.settings.get("remote")) and bool(remote.tmux_program())

    def sync_remote(self, restart=False, done=None):
        """Start or stop the Remote Access service to match its switch."""
        on = bool(self.store.settings.get("remote"))

        def work():
            if not on:
                if remote.status()["running"]:
                    remote.stop()
            else:
                remote.start(DATA_FILE, restart=restart)

        def finished(res):
            if isinstance(res, Exception) and self.window in self.get_windows():
                self.window.toast(f"Remote Access: {res}")
            if done:
                done()
        in_background(work, finished)

    def _got_shell_facts(self, facts):
        agents = detect_agents(facts if isinstance(facts, dict) else None)
        if agents != self.agents:
            self.agents = agents
            self.launchers = detect_launchers(agents)
            if self.window in self.get_windows():
                self.window.refresh()

    # -- agent sessions finishing

    def _watch_claude_runs(self):
        self._runs_check_queued = False
        os.makedirs(self.store.claude_runs_dir, exist_ok=True)
        self._runs_monitor = Gio.File.new_for_path(self.store.claude_runs_dir).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self._runs_monitor.connect("changed", lambda *_: self._queue_claude_check())

    def _watch_data_file(self):
        """Remote Access (your phone) changes the same file: take its changes in as they happen."""
        self._data_check_queued = False
        self._data_monitor = Gio.File.new_for_path(DATA_FILE).monitor_file(Gio.FileMonitorFlags.NONE, None)

        def check():
            self._data_check_queued = False
            self.store.reload()             # does nothing if the file is the one Ideas wrote itself
            return False

        def changed(*_):
            if not self._data_check_queued:
                self._data_check_queued = True
                GLib.timeout_add(150, check)
        self._data_monitor.connect("changed", changed)

    def _queue_claude_check(self):
        if not self._runs_check_queued:
            self._runs_check_queued = True
            GLib.timeout_add(200, self.check_claude_runs)

    def check_claude_runs(self):
        self._runs_check_queued = False
        finished, abandoned = self.store.finish_claude_runs()
        win = self.window if self.window in self.get_windows() else None
        if win and finished:
            ids = [it["id"] for it in finished]

            def undo():
                for iid in ids:
                    self.store.set_done(iid, False)
            what = f"“{finished[0]['title']}”" if len(finished) == 1 else plural(len(finished), "to-do")
            win.toast(f"{agent_name(finished[0])} finished {what}: marked done", undo)
        if win and abandoned:
            what = f"“{abandoned[0]['title']}”" if len(abandoned) == 1 else plural(len(abandoned), "to-do")
            win.toast(f"{agent_name(abandoned[0])} closed before finishing {what}, so it's still open")
        return False

    def window_closed(self, win):
        if self.window is win:
            self.window = None

    def quick_add(self, text, list_id, images=(), income=False):
        """Add a to-do typed in the add box (or --add); "!!" sets priority, "#List" picks the list."""
        s = self.store
        p = core.parse_quick(text, [lst["name"] for lst in s.shown_lists])
        title = p["title"]
        if not title and images:
            title = "Image" if len(images) == 1 else "Images"
        if p["list_name"]:
            list_id = s.list_by_name(p["list_name"])["id"]
        if s.list_kind(list_id) == "wallet":
            title, amount, sign = core.parse_money(title)
            if amount is None:
                return None
            income = income if sign is None else sign
            title = title[:1].upper() + title[1:] or ("Income" if income else "Spent")
            return s.add_item(title, list_id, amount=amount, income=income, images=list(images),
                              spent_on=dt.date.today().isoformat())
        return s.add_item(title, list_id, priority=p["priority"], images=list(images))

    def _show_shortcuts(self):
        self.activate()
        d = Adw.ShortcutsDialog()
        for title, items in (
            ("To-dos", [("New to-do", "<Control>n"), ("Search", "<Control>f"),
                        ("Show or hide completed", "<Control>h"), ("Paste an image", "<Control>v")]),
            ("General", [("New list", "<Control><Shift>n"), ("Preferences", "<Control>comma"),
                         ("Keyboard shortcuts", "<Control>question"),
                         ("Close window", "<Control>w"), ("Quit", "<Control>q")]),
        ):
            sec = Adw.ShortcutsSection(title=title)
            for label, accel in items:
                sec.add(Adw.ShortcutsItem.new(label, accel))
            d.add(sec)
        d.present(self.window)

    def _show_preferences(self):
        """Turn the built-in lists on or off.  Turning one off only hides it: what's in it is kept."""
        self.activate()
        d = Adw.PreferencesDialog(title="Preferences", search_enabled=False, content_width=460)
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Modules",
                                 description="Turn off what you don't use. Nothing in it is deleted, and it "
                                             "comes back as it was when you turn it on again.")
        for kind, title, subtitle in MODULES:
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=self.store.module_on(kind))
            row.connect("notify::active", lambda r, _p, k=kind: self._set_module(k, r.get_active()))
            g.add(row)
        page.add(g)
        d.add(page)
        d.present(self.window)

    def _show_remote(self):
        self.activate()
        RemoteDialog(self.window).present(self.window)

    def _set_module(self, kind, on):
        self.store.set_module(kind, on)
        if kind == "teams" and self.window:
            self.window.sync_keep_active()      # Keep me Available stops with the Teams list, and comes back with it

    def _show_about(self):
        Adw.AboutDialog(
            application_name=APP_NAME, application_icon=APP_ID, version=VERSION, developer_name="Arjun",
            comments="Lists of ideas and to-dos with notes and images. Send a to-do to Claude Code, "
                     "Codex or OpenRouter and follow it from your phone, commit and push a list's project folder, "
                     "track packages and "
                     "keep a wallet of income and spending.",
            website="https://github.com/voidrlm/ideas",
        ).present(self.window)


# ===================================================================== main window


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        st = app.store.settings
        super().__init__(application=app, title=APP_NAME,
                         default_width=st.get("window_width", 900), default_height=st.get("window_height", 640))
        if st.get("window_maximized"):
            self.maximize()
        self.set_size_request(360, 400)
        self.app = app
        self.store = app.store
        self.list_id = st.get("last_list") if self.store.list_shown(st.get("last_list")) \
            else self.store.shown_lists[0]["id"]
        self._building = False
        self.pending_images = []
        self.git_state = {}             # list id -> every repository under its folder (with what is uncommitted or unpushed)
        self.git_busy = set()           # list ids being committed and pushed right now
        self.pkg_busy = set()           # package ids whose status is being read right now
        self.orders_busy = False        # Fetch All is reading the stores right now
        self.canvas_busy = False        # Canvas is being read right now
        self.canvas_error = ""          # why the last Canvas fetch failed
        self.teams_busy = False         # Teams is being read right now
        self.teams_error = ""           # why the last Teams fetch failed
        self.whatsapp_busy = False      # WhatsApp is being read right now
        self.whatsapp_error = ""        # why the last WhatsApp fetch failed altogether
        self.whatsapp_errors = {}       # account id -> how its last read went wrong (ideas_whatsapp's "read")
        self.whatsapp_filter = ""       # the one account whose chats are shown ("": all of them)
        self.icloud_busy = False        # iCloud Reminders is being read right now
        self.icloud_error = ""          # why the last iCloud fetch failed
        self.wallet_open = False        # the Wallet's password was typed; it locks again when you leave it
        self._git_checking = self._git_again = self._closed = False

        self.toasts = Adw.ToastOverlay()
        self.split = Adw.NavigationSplitView(min_sidebar_width=250, max_sidebar_width=300, sidebar_width_fraction=0.3)
        self.toasts.set_child(self.split)
        self.set_content(self.toasts)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)

        self._build_actions()
        self._build_sidebar()
        self._build_content()

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)
        self.scroller.add_controller(image_drop_target(self._on_drop_list))
        self.quick_box.add_controller(image_drop_target(lambda v, x, y: self._stage_images(import_value(self.store, v))))

        self.store.connect(self._on_store_changed)
        self.connect("close-request", self._on_close_request)
        # Uncommitted work shows up when you come back to the window, and every half minute.
        self.connect("notify::is-active", lambda *_: self.is_active() and self.refresh_git())
        self._git_timer = GLib.timeout_add_seconds(30, lambda: (self.is_active() and self.refresh_git(), True)[1])
        # Nothing is fetched from the internet on its own: packages, orders, Canvas, Teams and Reminders are read
        # only when you press their button.
        self.refresh()
        self.refresh_git()
        self.split.set_show_content(True)

    def _on_close_request(self, _win):
        self._closed = True
        GLib.source_remove(self._git_timer)
        self._clear_pending()
        st = self.store.settings
        st["window_maximized"] = self.is_maximized()
        if not self.is_maximized():
            st["window_width"], st["window_height"] = self.get_width(), self.get_height()
        st["last_list"] = self.list_id
        self.store.save()
        self.store.disconnect(self._on_store_changed)
        self.app.window_closed(self)
        GLib.idle_add(lambda: self.app.quit() and False)    # closing the window quits Ideas
        return False

    # -- actions

    def _build_actions(self):
        def add(name, cb, param=None, accels=None):
            a = Gio.SimpleAction.new(name, GLib.VariantType.new(param) if param else None)
            a.connect("activate", cb)
            self.add_action(a)
            if accels:
                self.app.set_accels_for_action(f"win.{name}", accels)

        add("new-item", lambda *a: self._focus_quick_add(), accels=["<Control>n"])
        add("new-list", lambda *a: self.edit_list_dialog(None), accels=["<Control><Shift>n", "<Control>l"])
        add("search", lambda *a: self.search_bar.set_search_mode(True), accels=["<Control>f"])
        add("edit-list", lambda a, v: self.edit_list_dialog(v.get_string()), "s")
        add("delete-list", lambda a, v: self.delete_list(v.get_string()), "s")
        add("clear-completed", lambda *a: self.clear_completed())
        add("item-open", lambda a, v: self.open_item(v.get_string()), "s")
        add("item-delete", lambda a, v: self.delete_item(v.get_string()), "s")
        # target "<agent>:<id>"
        add("item-agent", lambda a, v: self._send_target(v.get_string(), whole_list=False), "s")
        add("list-agent", lambda a, v: self._send_target(v.get_string(), whole_list=True), "s")
        add("open-agent", lambda a, v: self.open_agent(v.get_string()), "s")
        add("list-push", lambda a, v: self.push_list(v.get_string()), "s")
        add("package-add", lambda *a: self.add_package_dialog())
        add("wallet-lock", lambda *a: self.lock_wallet())
        add("wallet-password", lambda *a: self.wallet_password_dialog())
        add("wallet-password-remove", lambda *a: self.wallet_password_dialog(remove=True))
        add("orders-fetch", lambda *a: self.fetch_orders())
        add("canvas-fetch", lambda *a: self.fetch_canvas(manual=True))
        add("teams-fetch", lambda *a: self.fetch_teams(manual=True))
        add("whatsapp-fetch", lambda *a: self.fetch_whatsapp(manual=True))
        add("whatsapp-link", lambda *a: self.link_whatsapp())
        add("whatsapp-relink", lambda a, v: self.link_whatsapp(v.get_string()), "s")
        add("whatsapp-add", lambda a, v: self.add_whatsapp(v.get_string()), "s")
        add("whatsapp-rename", lambda a, v: self.rename_whatsapp(v.get_string()), "s")
        add("whatsapp-remove", lambda a, v: self.remove_whatsapp(v.get_string()), "s")
        add("whatsapp-live", lambda *a: self.toggle_whatsapp_live())
        add("icloud-fetch", lambda *a: self.fetch_icloud(manual=True))
        add("ms-account", lambda a, v: self.pick_ms_account(v.get_string()), "s")
        add("item-web", lambda a, v: self.open_item_page(v.get_string()), "s")
        add("packages-refresh", lambda *a: self.refresh_packages(manual=True))
        add("packages-clear", lambda *a: self.clear_done_packages())
        add("package-open", lambda a, v: self.open_package(v.get_string()), "s")
        add("package-web", lambda a, v: self.open_package_site(v.get_string()), "s")
        add("package-delete", lambda a, v: self.delete_package(v.get_string()), "s")
        show = Gio.SimpleAction.new_stateful("show-completed", None,
                                             GLib.Variant("b", self.store.settings["show_completed"]))
        show.connect("change-state", self._on_show_completed)
        self.add_action(show)
        pick = Gio.SimpleAction.new_stateful("agent", GLib.VariantType.new("s"),
                                             GLib.Variant("s", self.store.settings.get("agent") or "claude"))
        pick.connect("change-state", self._on_pick_agent)
        self.add_action(pick)
        self.app.set_accels_for_action("win.show-completed", ["<Control>h"])

    def _send_target(self, target, whole_list):
        """An item-agent / list-agent action's target is "<agent>:<item or list id>"."""
        agent, _, oid = target.partition(":")
        if agent not in AGENTS or not oid:
            return
        if whole_list:
            self.send_list_to_agent(oid, agent)
        else:
            self.send_to_agent([oid], agent=agent)

    def _on_pick_agent(self, action, value):
        """The header dropdown picks the agent: the main button opens it and each to-do sends to it."""
        if value.get_string() not in LAUNCHERS:
            return
        action.set_state(value)
        self.store.set_setting("agent", value.get_string())
        self.refresh(sidebar=False)

    def picked_launcher(self):
        """The agent picked in the header, if it's installed; else Claude Code (or whatever there is)."""
        key = self.store.settings.get("agent")
        if key in self.app.launchers:
            return key
        return "claude" if "claude" in self.app.launchers else next(iter(self.app.launchers), None)

    def row_agents(self):
        """The agents each to-do shows a send button for: just the picked one.  OpenCode can't be sent
        to-dos, so with it picked the rows offer Claude Code (or the first agent there is)."""
        key = self.picked_launcher()
        if key in self.app.agents:
            return [key]
        return ["claude"] if "claude" in self.app.agents else list(self.app.agents)[:1]

    def _on_show_completed(self, action, value):
        action.set_state(value)
        self.store.set_setting("show_completed", value.get_boolean())

    # -- sidebar

    def _build_sidebar(self):
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        menu = Gio.Menu()
        menu.append("New List", "win.new-list")
        sec = Gio.Menu()
        sec.append("Remote Access", "app.remote")
        sec.append("Preferences", "app.preferences")
        sec.append("Keyboard Shortcuts", "app.shortcuts")
        sec.append("About Ideas", "app.about")
        menu.append_section(None, sec)
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Main Menu",
                                   primary=True))
        self.remote_btn = Gtk.Button(icon_name="phone-symbolic", action_name="app.remote",
                                     tooltip_text="Remote Access: your agents on your phone")
        self.remote_btn.update_property([Gtk.AccessibleProperty.LABEL], ["Remote Access"])
        hb.pack_end(self.remote_btn)
        tv.add_top_bar(hb)

        self.sidebar_list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.sidebar_list.connect("row-selected", self._on_sidebar_selected)
        self.sidebar_list.connect("row-activated", lambda lb, row: self.split.set_show_content(True))
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_sidebar_right_click)
        self.sidebar_list.add_controller(right)
        drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop.connect("motion", self._on_sidebar_drag_motion)
        drop.connect("leave", lambda *_: self._mark_drop(None))
        drop.connect("drop", self._on_sidebar_drop)
        self.sidebar_list.add_controller(drop)
        self._drop_row = None
        self.sidebar_scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                   child=self.sidebar_list)
        tv.set_content(self.sidebar_scroller)

        add_btn = Gtk.Button(css_classes=["flat"], margin_start=6, margin_end=6, margin_bottom=6, margin_top=6)
        add_btn.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="New List"))
        add_btn.set_action_name("win.new-list")
        tv.add_bottom_bar(add_btn)

        self.list_popover = Gtk.PopoverMenu(has_arrow=False, halign=Gtk.Align.START)
        self.list_popover.set_parent(self.sidebar_scroller)
        self.split.set_sidebar(Adw.NavigationPage(title="Lists", child=tv))

    def _rebuild_sidebar(self):
        counts = self.store.open_counts()
        self._building = True
        self.sidebar_list.remove_all()
        selected = None
        for lst in self.store.shown_lists:
            row = Gtk.ListBoxRow()
            row.list_id = lst["id"]
            self._make_row_draggable(row)
            # Fixed columns so every row lines up: [dot or icon] name [folder] [push] [count].
            box = Gtk.Box(spacing=10, margin_top=4, margin_bottom=4)
            kind_icon = {"shopping": "ideas-cart-symbolic", "wallet": "ideas-wallet-symbolic",
                         "canvas": "ideas-canvas-symbolic", "teams": "ideas-teams-symbolic",
                         "whatsapp": "ideas-whatsapp-symbolic",
                         "icloud": "ideas-icloud-symbolic"}.get(lst.get("kind"))
            if kind_icon:
                lead = Gtk.Image(icon_name=kind_icon, pixel_size=14, css_classes=["list-icon", lst["color"]])
                lead.set_size_request(14, 14)
            else:
                lead = color_dot(lst["color"], 14)
            box.append(lead)
            box.append(Gtk.Label(label=lst["name"], xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))

            if lst.get("kind") == "wallet" and not lst.get("folder"):
                box.append(self._wallet_count(lst["id"]))
                row.set_child(box)
                self.sidebar_list.append(row)
                if lst["id"] == self.list_id:
                    selected = row
                continue

            folder = Gtk.Box(valign=Gtk.Align.CENTER)
            folder.set_size_request(16, -1)
            if lst.get("folder"):
                folder.append(Gtk.Image(icon_name="folder-symbolic", pixel_size=12, css_classes=["dim-label"],
                                        width_request=16, tooltip_text=core.short_path(lst["folder"])))
            box.append(folder)

            git = Gtk.Box(valign=Gtk.Align.CENTER)
            git.set_size_request(26, -1)
            if lst["id"] in self.git_busy:
                git.append(Gtk.Button(child=Adw.Spinner(), css_classes=["flat", "circular", "git-btn"], sensitive=False,
                                      valign=Gtk.Align.CENTER, tooltip_text="Committing and pushing…"))
            elif self.git_state.get(lst["id"]):
                repos = self.git_state[lst["id"]]
                dirty = any(gitx.has_work(st) for st in repos)
                push = Gtk.Button(icon_name="git-push-symbolic", valign=Gtk.Align.CENTER,
                                  css_classes=["flat", "circular", "git-btn"] + (["dirty"] if dirty else []),
                                  tooltip_text=self._git_summary(repos))
                push.connect("clicked", lambda _b, lid=lst["id"]: self.push_list(lid))
                git.append(push)
            box.append(git)

            if lst.get("kind") == "wallet":
                count = self._wallet_count(lst["id"])
            else:
                n = counts.get(lst["id"], 0)
                count = Gtk.Label(label=str(n) if n else "", xalign=1, css_classes=["sidebar-count"])
            count.set_size_request(20, -1)
            box.append(count)
            row.set_child(box)
            self.sidebar_list.append(row)
            if lst["id"] == self.list_id:
                selected = row
        if selected is None:                    # its list was deleted or its module turned off
            self.list_id = self.store.shown_lists[0]["id"]
            self.wallet_open = False
            selected = self.sidebar_list.get_row_at_index(0)
        self.sidebar_list.select_row(selected)
        self._building = False

    def _wallet_count(self, list_id):
        """The sidebar's figure for the Wallet: the balance, or a lock while it's locked."""
        if self._wallet_locked():
            return Gtk.Image(icon_name="system-lock-screen-symbolic", pixel_size=12, halign=Gtk.Align.END,
                             css_classes=["dim-label"], tooltip_text="Locked")
        income, spent = self.store.month_totals(list_id)
        return Gtk.Label(label=net_money(income, spent) if income or spent else "", xalign=1,
                         css_classes=["sidebar-count"],
                         tooltip_text=f"{money(income)} in, {money(spent)} spent")

    def _on_sidebar_selected(self, _lb, row):
        if self._building or row is None:
            return
        if row.list_id != self.list_id:
            if self.store.list_kind(self.list_id) == "wallet" and self.wallet_open:
                self.wallet_open = False          # leaving the Wallet locks it again
                GLib.idle_add(lambda: self._rebuild_sidebar() and False)
            self.list_id = row.list_id
            if self.search_bar.get_search_mode():
                self.search_bar.set_search_mode(False)
            self.refresh(sidebar=False, scroll_top=True)

    # Reordering: drag a row onto another; it lands above or below it depending on which half you drop on.

    def _make_row_draggable(self, row):
        src = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        grab = [0, 0]

        def prepare(_source, x, y):
            grab[:] = int(x), int(y)
            return Gdk.ContentProvider.new_for_value(row.list_id)

        def begin(source, _drag):
            source.set_icon(Gtk.WidgetPaintable.new(row).get_current_image(), *grab)
            row.add_css_class("dragging")
        src.connect("prepare", prepare)
        src.connect("drag-begin", begin)
        src.connect("drag-end", lambda *_: row.remove_css_class("dragging"))
        row.add_controller(src)

    def _drop_spot(self, y):
        """(row, after) for a drop at y in the sidebar list, or (None, False)."""
        row = self.sidebar_list.get_row_at_y(int(y))
        if row is None:                         # below the last row: drop after it
            n = 0
            while self.sidebar_list.get_row_at_index(n + 1):
                n += 1
            return self.sidebar_list.get_row_at_index(n), True
        ok, top = row.compute_point(self.sidebar_list, Graphene.Point().init(0, 0))
        return row, y - top.y > row.get_height() / 2

    def _mark_drop(self, row, after=False):
        if self._drop_row:
            self._drop_row.remove_css_class("drop-above")
            self._drop_row.remove_css_class("drop-below")
        self._drop_row = row
        if row:
            row.add_css_class("drop-below" if after else "drop-above")

    def _on_sidebar_drag_motion(self, target, _x, y):
        if target.get_current_drop().get_drag() is None:     # text dragged in from another app
            return 0
        row, after = self._drop_spot(y)
        self._mark_drop(row, after)
        return Gdk.DragAction.MOVE

    def _on_sidebar_drop(self, target, list_id, _x, y):
        row, after = self._drop_spot(y)
        self._mark_drop(None)
        if row is None or row.list_id == list_id or target.get_current_drop().get_drag() is None:
            return False
        target_id = row.list_id
        GLib.idle_add(lambda: self.store.move_list(list_id, target_id, after) and False)  # rebuild after the drag ends
        return True

    def _on_sidebar_right_click(self, gesture, _n, x, y):
        row = self.sidebar_list.get_row_at_y(int(y))
        if not row:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.list_popover.set_menu_model(self._list_menu(row.list_id))
        ok, p = self.sidebar_list.compute_point(self.sidebar_scroller, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(p.x), int(p.y), 1, 1
        self.list_popover.set_pointing_to(rect)
        self.list_popover.popup()

    def _list_menu(self, list_id):
        menu = Gio.Menu()
        lst = self.store.get_list(list_id)
        if lst and lst.get("folder"):
            cc = Gio.Menu()
            for key in self.app.agents:
                cc.append(f"Send Open To-dos to {AGENTS[key]['name']}", f"win.list-agent::{key}:{list_id}")
            if self._git_dirty(list_id) and list_id not in self.git_busy:
                cc.append("Commit and Push Changes…", f"win.list-push::{list_id}")
            menu.append_section(None, cc)
        menu.append("Edit List…", f"win.edit-list::{list_id}")
        if lst and not lst.get("kind"):         # the built-in lists are always there
            danger = Gio.Menu()
            danger.append("Delete List…", f"win.delete-list::{list_id}")
            menu.append_section(None, danger)
        return menu

    # -- content

    def _build_content(self):
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.search_btn = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text="Search (Ctrl+F)")
        hb.pack_end(self.search_btn)
        self.view_menu_btn = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text="List Options")
        hb.pack_end(self.view_menu_btn)
        self.launch_box = Gtk.Box(css_classes=["launch-box"], visible=False)   # filled by _render_launchers
        self._launch_shown = None
        hb.pack_start(self.launch_box)
        self.window_title = Adw.WindowTitle()
        hb.set_title_widget(self.window_title)
        tv.add_top_bar(hb)

        self.search_bar = Gtk.SearchBar(show_close_button=False)
        self.search_entry = Gtk.SearchEntry(placeholder_text="Search all lists", hexpand=True)
        self.search_bar.set_child(Adw.Clamp(maximum_size=720, child=self.search_entry))
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.set_key_capture_widget(self)
        self.search_bar.bind_property("search-mode-enabled", self.search_btn, "active",
                                      GObject.BindingFlags.BIDIRECTIONAL)
        self.search_entry.connect("search-changed", lambda *_: self.refresh(sidebar=False, scroll_top=True))
        self.search_bar.connect("notify::search-mode-enabled",
                                lambda *_: not self.search_bar.get_search_mode() and self.search_entry.set_text(""))
        tv.add_top_bar(self.search_bar)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.quick_entry = Gtk.Entry(placeholder_text="Add an idea or to-do…  (paste an image with Ctrl+V)",
                                     primary_icon_name="list-add-symbolic", hexpand=True)
        self.quick_entry.connect("activate", self._on_quick_add)
        self.quick_entry.set_width_chars(6)       # room for the Loans switches beside it
        qbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=12, margin_bottom=6,
                       margin_start=12, margin_end=12)
        self.flow_toggle = Gtk.Box(css_classes=["linked", "flow-toggle"], visible=False)
        self.spent_btn = Gtk.ToggleButton(label="Spent", active=True, tooltip_text="Add money you spent")
        self.income_btn = Gtk.ToggleButton(label="Income", group=self.spent_btn,
                                           tooltip_text="Add money that came in (or type + before the amount)")
        # Loans is the Wallet's third tab: it shows your loans in place of the entries.
        self.loans_btn = Gtk.ToggleButton(label="Loans", group=self.spent_btn,
                                          tooltip_text="Money you owe and money owed to you")
        for b in (self.spent_btn, self.income_btn, self.loans_btn):
            self.flow_toggle.append(b)
        self.income_btn.connect("toggled", lambda *_: self._sync_placeholder())
        self.loans_btn.connect("toggled", lambda *_: self.refresh(sidebar=False, scroll_top=True))
        # On the Loans tab: which way a new loan goes.
        self.loan_toggle = Gtk.Box(css_classes=["linked", "flow-toggle"], visible=False)
        self.get_btn = Gtk.ToggleButton(label="To Get", active=True, tooltip_text="They owe you (or type + before the amount)")
        self.give_btn = Gtk.ToggleButton(label="To Give", group=self.get_btn,
                                         tooltip_text="You owe them (or type - before the amount)")
        for b in (self.get_btn, self.give_btn):
            self.loan_toggle.append(b)
        self.get_btn.connect("toggled", lambda *_: self._sync_placeholder())
        entry_row = Gtk.Box(spacing=8)
        entry_row.append(self.flow_toggle)
        entry_row.append(self.loan_toggle)
        entry_row.append(self.quick_entry)
        qbox.append(entry_row)
        self.pending_box = Gtk.Box(spacing=8, margin_top=6, margin_start=6, visible=False)
        qbox.append(self.pending_box)
        # The same tightening as the list's clamp, so the add row and the list are always as wide.
        self.quick_box = Adw.Clamp(maximum_size=720, tightening_threshold=500, child=qbox)
        body.append(self.quick_box)

        self.scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.items_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=6,
                                 margin_bottom=24, margin_start=12, margin_end=12)
        self.empty = Adw.StatusPage(vexpand=True)
        self.content_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.content_stack.add_named(Adw.Clamp(maximum_size=720, tightening_threshold=500, child=self.items_box),
                                     "items")
        self.content_stack.add_named(self.empty, "empty")
        self.content_stack.add_named(self._build_lock_page(), "locked")
        self.scroller.set_child(self.content_stack)
        body.append(self.scroller)

        self.item_popover = Gtk.PopoverMenu(has_arrow=False, halign=Gtk.Align.START)
        self.item_popover.set_parent(self.items_box)

        tv.set_content(body)
        self.content_page = Adw.NavigationPage(title=APP_NAME, child=tv)
        self.split.set_content(self.content_page)

    def _focus_quick_add(self):
        if self.search_bar.get_search_mode():
            self.search_bar.set_search_mode(False)
        self.split.set_show_content(True)
        self.quick_entry.grab_focus()

    def _on_quick_add(self, entry):
        text = entry.get_text().strip()
        if not text and not self.pending_images:
            return
        kind = self.store.list_kind(self.list_id)
        if kind == "shopping" and not self.pending_images and self._looks_like_tracking(text):
            entry.set_text("")
            self.track_package(text)
            return
        if self._loans_tab():          # "Kashif 250": To Get / To Give picks the side, or a + / - typed
            title, amount, sign = core.parse_money(text)
            if amount is None:
                self.toast("Add the amount too, like “Kashif 250”")
                return
            self.store.add_loan(title[:1].upper() + title[1:] or "Someone", amount,
                                self.get_btn.get_active() if sign is None else sign)
            self._clear_pending(discard=True)
            entry.set_text("")
            return
        item = self.app.quick_add(text, self.list_id, self.pending_images, income=self.income_btn.get_active())
        if item is None:
            self.toast("Add the amount too, like “Salary 2000”" if self.income_btn.get_active()
                       else "Add the amount too, like “Lunch 12.50”")
            return
        self._clear_pending(discard=False)
        entry.set_text("")
        if item["list_id"] != self.list_id:     # "#OtherList" sent it elsewhere
            self.toast(f"Added to {self.store.get_list(item['list_id'])['name']}")

    # -- pasting and dropping images

    def _on_key_pressed(self, _ctl, keyval, _code, state):
        if keyval not in (Gdk.KEY_v, Gdk.KEY_V) or not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        clipboard = self.get_clipboard()
        if not clipboard_has_image(clipboard):
            return False                     # ordinary text paste
        dialog = self.get_visible_dialog()
        if isinstance(dialog, ItemDialog):
            read_clipboard_images(self.store, clipboard, dialog.attach)
            return True
        if dialog is not None:
            return False
        row = self._focused_item_row()
        if row is not None:
            item_id = row.item_id
            read_clipboard_images(self.store, clipboard, lambda names: self._attach(item_id, names))
        else:
            read_clipboard_images(self.store, clipboard, self._stage_images)
        return True

    def _focused_item_row(self):
        w = self.get_focus()
        while w is not None:
            if isinstance(w, Gtk.ListBoxRow) and hasattr(w, "item_id"):
                return w
            if w is self.quick_entry:
                return None
            w = w.get_parent()
        return None

    def _attach(self, item_id, names):
        if not names:
            self.toast("No image found to attach")
            return
        self.store.add_images(item_id, names)
        self.toast(f"Attached {plural(len(names), 'image')} to “{self.store.get_item(item_id)['title']}”")

    def _on_drop_list(self, value, x, y):
        w = self.scroller.pick(x, y, Gtk.PickFlags.DEFAULT)
        while w is not None and not (isinstance(w, Gtk.ListBoxRow) and hasattr(w, "item_id")):
            w = w.get_parent()
        names = import_value(self.store, value)
        if w is not None:
            self._attach(w.item_id, names)
        else:
            self._stage_images(names)
        return bool(names)

    def _stage_images(self, names):
        """Images pasted into the add box wait there until the to-do is added."""
        if not names:
            self.toast("No image found to attach")
            return
        if self.search_bar.get_search_mode():
            self.search_bar.set_search_mode(False)
        self.pending_images += names
        self._sync_pending()
        self.split.set_show_content(True)
        self.quick_entry.grab_focus()

    def _clear_pending(self, discard=True):
        if discard:
            for n in self.pending_images:
                self.store.discard_image_file(n)
        self.pending_images = []
        self._sync_pending()

    def _sync_pending(self):
        box = self.pending_box
        while box.get_first_child():
            box.remove(box.get_first_child())
        for n in self.pending_images:
            box.append(thumb_picture(self.store.image_path(n), 36))
        if self.pending_images:
            box.append(Gtk.Label(label=plural(len(self.pending_images), "image") + " — type a title and press Enter",
                                 css_classes=["dim-label"]))
            x = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"],
                           tooltip_text="Remove images", valign=Gtk.Align.CENTER)
            x.connect("clicked", lambda *_: self._clear_pending())
            box.append(x)
        box.set_visible(bool(self.pending_images))

    # -- rendering

    def _on_store_changed(self):
        self.refresh()

    def refresh(self, sidebar=True, scroll_top=False):
        if sidebar:
            self._rebuild_sidebar()
        adj = self.scroller.get_vadjustment()
        pos = 0 if scroll_top else adj.get_value()
        self._render_items()
        GLib.idle_add(lambda: adj.set_value(pos) and False)

    def _render_items(self):
        search = self.search_entry.get_text().strip()
        lst = self.store.get_list(self.list_id)
        title = f"Search: {search}" if search else lst["name"]
        self.content_page.set_title(title)
        self.window_title.set_title(title)
        self.window_title.set_subtitle(core.short_path(lst["folder"]) if lst.get("folder") and not search else "")
        self._render_launchers(None if search else lst.get("folder"))
        kind = None if search else lst.get("kind")
        locked = kind == "wallet" and self._wallet_locked()
        self.quick_box.set_visible(not search and not locked)
        self.flow_toggle.set_visible(lst.get("kind") == "wallet")
        self.loan_toggle.set_visible(self._loans_tab())
        self._sync_placeholder()

        menu = Gio.Menu()
        if lst.get("kind") != "wallet":
            menu.append("Show Completed", "win.show-completed")
            menu.append("Clear Completed…", "win.clear-completed")
        else:
            lk = Gio.Menu()
            if self.store.wallet_has_password():
                if not locked:
                    lk.append("Lock Wallet", "win.wallet-lock")
                lk.append("Change Password…", "win.wallet-password")
                lk.append("Remove Password…", "win.wallet-password-remove")
            else:
                lk.append("Lock with a Password…", "win.wallet-password")
            menu.append_section(None, lk)
        if lst.get("kind") == "shopping":
            pk = Gio.Menu()
            pk.append("Fetch All Orders", "win.orders-fetch")
            pk.append("Track a Package…", "win.package-add")
            pk.append("Check Packages Now", "win.packages-refresh")
            pk.append("Clear Delivered Packages", "win.packages-clear")
            menu.append_section(None, pk)
        if lst.get("kind") == "canvas":
            cv = Gio.Menu()
            cv.append("Fetch from Canvas", "win.canvas-fetch")
            if len(self.store.settings.get("ms_accounts") or ()) > 1:
                cv.append("Microsoft Account…", "win.ms-account::canvas")
            menu.append_section(None, cv)
        if lst.get("kind") == "teams":
            tm = Gio.Menu()
            tm.append("Fetch from Teams", "win.teams-fetch")
            if len(self.store.settings.get("ms_accounts") or ()) > 1:
                tm.append("Microsoft Account…", "win.ms-account::teams")
            menu.append_section(None, tm)
        if lst.get("kind") == "whatsapp":
            wa = Gio.Menu()
            if self.whatsapp_accounts():
                wa.append("Fetch from WhatsApp", "win.whatsapp-fetch")
            wa.append_submenu("Accounts", self._whatsapp_accounts_menu())
            menu.append_section(None, wa)
        if lst.get("kind") == "icloud":
            ic = Gio.Menu()
            ic.append("Fetch from iCloud", "win.icloud-fetch")
            menu.append_section(None, ic)
        menu.append_section(None, self._list_menu(self.list_id))
        self.view_menu_btn.set_menu_model(menu)

        child = self.items_box.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            if child is not self.item_popover:
                self.items_box.remove(child)
            child = nxt

        if locked:
            if self.content_stack.get_visible_child_name() != "locked":
                self.lock_entry.set_text("")
                self.lock_entry.remove_css_class("error")
                GLib.idle_add(lambda: self.lock_entry.grab_focus() and False)
            self.content_stack.set_visible_child_name("locked")
            return
        sections = self.store.sections(self.list_id, self.store.settings["show_completed"], search)
        if search and self._wallet_locked():        # a locked Wallet's entries don't turn up in a search
            hidden = {lst["id"] for lst in self.store.lists if lst.get("kind") == "wallet"}
            sections = [(h, its) for h, its in
                        ((h, [it for it in its if it["list_id"] not in hidden]) for h, its in sections) if its]
        if kind == "shopping":
            self.content_stack.set_visible_child_name("items")
            self._render_packages()
            self.items_box.append(Gtk.Label(label="To Buy", xalign=0, css_classes=["heading", "section-heading"]))
            if not sections:
                self.items_box.append(Gtk.Label(label="Nothing to buy. Add something above.", xalign=0,
                                                css_classes=["dim-label", "pkg-hint"]))
        if kind == "wallet":
            self.content_stack.set_visible_child_name("items")
            self._render_loans() if self._loans_tab() else self._render_wallet()
            return
        if kind == "canvas":
            self.content_stack.set_visible_child_name("items")
            self._render_canvas_head(bool(sections))
            if not sections:
                return
        if kind == "teams":
            self.content_stack.set_visible_child_name("items")
            self._render_teams_head(bool(sections))
            if not sections:
                return
        if kind == "whatsapp":
            self.content_stack.set_visible_child_name("items")
            if self.whatsapp_filter not in [a.id for a in self.whatsapp_accounts()]:
                self.whatsapp_filter = ""
            if self.whatsapp_filter and not search:
                sections = [(h, its) for h, its in
                            ((h, [it for it in its if not it.get("whatsapp_chat")
                                  or (it.get("whatsapp_account") or whatsapp.FIRST) == self.whatsapp_filter])
                             for h, its in sections) if its]
            self._render_whatsapp_head(bool(sections))
            if not sections:
                return
        if kind == "icloud":
            self.content_stack.set_visible_child_name("items")
            self._render_icloud_head(bool(sections))
            if not sections:
                return
        if not sections and kind != "shopping":
            self.content_stack.set_visible_child_name("empty")
            if search:
                self.empty.set_icon_name("system-search-symbolic")
                self.empty.set_title("No Results")
                self.empty.set_description("No to-dos match your search.")
            else:
                done = sum(1 for it in self.store.items if it["list_id"] == self.list_id and it["done"])
                self.empty.set_icon_name("checkbox-checked-symbolic")
                self.empty.set_title("All Done" if done else "No To-dos Yet")
                self.empty.set_description("Add one above, or paste a screenshot with Ctrl+V.")
            return
        self.content_stack.set_visible_child_name("items")
        for heading, items in sections:
            if heading:
                self.items_box.append(Gtk.Label(label=heading, xalign=0, css_classes=["heading", "section-heading"]))
            lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
            lb.connect("row-activated", lambda _lb, row: self.open_item(row.item_id))
            for it in items:
                lb.append(self._item_row(it, show_list=bool(search)))
            self.items_box.append(lb)

    def _item_row(self, it, show_list):
        lst = self.store.get_list(it["list_id"]) or {"name": "", "color": "blue"}
        if lst.get("kind") == "wallet":
            return self._expense_row(it, lst, show_list)
        row = Gtk.ListBoxRow(css_classes=["item-row"])
        row.item_id = it["id"]
        box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)

        check = Gtk.CheckButton(active=it["done"], valign=Gtk.Align.CENTER,
                                css_classes=["selection-mode", f"list-{lst['color']}"],
                                tooltip_text="Mark as not done" if it["done"] else "Mark as done")
        check.connect("toggled", self._on_check, it["id"])
        box.append(check)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
        title_box = Gtk.Box(spacing=6)
        if it["priority"]:
            title_box.append(Gtk.Label(label="!" * it["priority"], css_classes=["priority-mark"],
                                       valign=Gtk.Align.START, tooltip_text=core.PRIORITIES[it["priority"]] + " priority"))
        title_box.append(Gtk.Label(label=it["title"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   hexpand=True, css_classes=["item-title"] + (["done"] if it["done"] else [])))
        text.append(title_box)

        meta = Gtk.Box(spacing=8, css_classes=["item-meta"])
        agent = it.get("agent") if it.get("agent") in AGENTS else "claude"
        if it.get("claude_run") and not it["done"]:
            sent = Gtk.Box(spacing=4, css_classes=[f"working-{agent}"],
                           tooltip_text=f"{AGENTS[agent]['name']} is working on this; it's marked done when it finishes")
            sent.append(Gtk.Image(icon_name=AGENTS[agent]["icon"], pixel_size=12))
            sent.append(Adw.Spinner(width_request=12, height_request=12))
            meta.append(sent)
        elif it.get("claude_sent_at"):
            meta.append(Gtk.Image(icon_name=AGENTS[agent]["icon"], pixel_size=12, css_classes=["dim-label"],
                                  tooltip_text=f"Sent to {AGENTS[agent]['name']}"))
        if show_list:
            lb = Gtk.Box(spacing=5)
            lb.append(color_dot(lst["color"], 8))
            lb.append(Gtk.Label(label=lst["name"], css_classes=["dim-label"]))
            meta.append(lb)
        if it.get("canvas_id") or it.get("icloud_id"):
            due, due_cls = due_label(it.get("due"))
            if due and not it["done"]:
                meta.append(Gtk.Label(label=due, css_classes=[due_cls], tooltip_text=it.get("canvas_kind") or None))
            if it.get("course"):
                meta.append(Gtk.Label(label=it["course"], css_classes=["dim-label"],
                                      ellipsize=Pango.EllipsizeMode.END, xalign=0))
        chat = core.chat_kind(it)                 # an unread Teams or WhatsApp chat
        if chat and not it["done"]:
            when = time_label(core.chat_time(it))
            kind = (it.get(f"{chat}_kind") or "chat").title()
            meta.append(Gtk.Label(label=f"{it.get('unread') or 1} unread" + (f" · {when}" if when else ""),
                                  css_classes=["due-soon"], tooltip_text=kind))
            if chat == "whatsapp" and not self.whatsapp_filter:        # which of your WhatsApps, when there are several
                names = self.whatsapp_names()
                if len(names) > 1 and names.get(it.get("whatsapp_account") or whatsapp.FIRST):
                    meta.append(Gtk.Label(label=names[it.get("whatsapp_account") or whatsapp.FIRST], css_classes=["dim-label"]))
        notes = it["notes"].strip().splitlines()
        if chat:                                  # the newest message first
            notes.reverse()
        if notes:
            meta.append(Gtk.Label(label=notes[0], css_classes=["dim-label"], ellipsize=Pango.EllipsizeMode.END,
                                  xalign=0, hexpand=True))
        if meta.get_first_child():
            text.append(meta)
        box.append(text)

        if it["images"]:
            tb = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER, tooltip_text=plural(len(it["images"]), "image"))
            tb.append(thumb_picture(self.store.image_path(it["images"][0]), 40))
            if len(it["images"]) > 1:
                tb.append(Gtk.Label(label=f"+{len(it['images']) - 1}", css_classes=["thumb-more", "dim-label"]))
            box.append(tb)
        if lst.get("folder") and not it["done"]:
            buttons = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
            for key in self.row_agents():
                name = AGENTS[key]["name"]
                sent = bool(it.get("claude_sent_at")) and key == agent
                label = f"Send to {name} again" if sent else f"Send to {name}"
                if key == "openrouter":
                    label += " (Claude Code with an OpenRouter model)"
                send = Gtk.Button(icon_name=AGENTS[key]["icon"], valign=Gtk.Align.CENTER,
                                  css_classes=["circular", "agent-btn"] + (["sent"] if sent else [f"agent-{key}"]),
                                  tooltip_text=label + f" — opens in {core.short_path(lst['folder'])}"
                                               + (" with its images" if it["images"] else ""))
                send.update_property([Gtk.AccessibleProperty.LABEL], [label])
                send.set_action_name("win.item-agent")
                send.set_action_target_value(GLib.Variant("s", f"{key}:{it['id']}"))
                buttons.append(send)
            if buttons.get_first_child():
                box.append(buttons)
        if it.get("url"):
            web = Gtk.Button(icon_name="adw-external-link-symbolic", css_classes=["flat", "circular"],
                             valign=Gtk.Align.CENTER, tooltip_text=web_label(it))
            web.set_action_name("win.item-web")
            web.set_action_target_value(GLib.Variant("s", it["id"]))
            web.update_property([Gtk.AccessibleProperty.LABEL], [web_label(it)])
            box.append(web)
        row.set_child(box)

        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_item_right_click, row)
        row.add_controller(right)
        lp = Gtk.GestureLongPress()
        lp.connect("pressed", lambda g, x, y, r=row: self._on_item_right_click(g, 1, x, y, r))
        row.add_controller(lp)
        return row

    def _sync_placeholder(self):
        lst = self.store.get_list(self.list_id) or {}
        if self._loans_tab():
            text = "Who owes you, like “Kashif 250”…" if self.get_btn.get_active() else "Who you owe, like “Bob 30”…"
        elif lst.get("kind") == "wallet":
            text = ("Add income, like “Salary 2000”…" if self.income_btn.get_active()
                    else "Add spending, like “Lunch 12.50”…")
        elif lst.get("kind") == "shopping":
            text = "Add something to buy, or paste a tracking number…"
        else:
            text = "Add an idea or to-do…  (paste an image with Ctrl+V)"
        self.quick_entry.set_placeholder_text(text)

    # -- the Wallet: the income, spending and balance of every entry, then the entries

    def _render_wallet(self):
        self.items_box.append(self._wallet_summary())
        entries = self.store.wallet_entries(self.list_id)
        if not entries:
            self.items_box.append(Gtk.Label(
                label="Add what you spent, like “Lunch 12.50”, or what came in, like “Salary +2000”.",
                xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))
            return
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        lb.connect("row-activated", lambda _lb, row: self.open_item(row.item_id))
        for it in entries:
            lb.append(self._item_row(it, show_list=False))
        self.items_box.append(lb)

    def _wallet_summary(self):
        """Total income, spending and what's left, above the Wallet's entries."""
        income, spent = self.store.month_totals(self.list_id)
        card = Gtk.Box(css_classes=["card", "wallet-summary"], homogeneous=True)
        for label, value, cls in (("Income", money(income), ["wallet-in"]), ("Spent", money(spent), []),
                                  ("Balance", net_money(income, spent), ["wallet-in"] if income > spent else [])):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.append(Gtk.Label(label=value, css_classes=["wallet-figure"] + cls))
            col.append(Gtk.Label(label=label, css_classes=["dim-label", "caption"]))
            card.append(col)
        return card

    def _loans_tab(self):
        """True while the Wallet shows its Loans tab."""
        return (self.store.list_kind(self.list_id) == "wallet" and not self.search_entry.get_text().strip()
                and self.loans_btn.get_active())

    def _render_loans(self):
        """The Wallet's Loans tab: what you're owed, what you owe and the difference, then each loan."""
        get, give = self.store.loan_totals()
        card = Gtk.Box(css_classes=["card", "wallet-summary"], homogeneous=True)
        for label, value, cls in (("To Get", money(get), ["wallet-in"]), ("To Give", money(give), []),
                                  ("Net", net_money(get, give), ["wallet-in"] if get > give else [])):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            col.append(Gtk.Label(label=value, css_classes=["wallet-figure"] + cls))
            col.append(Gtk.Label(label=label, css_classes=["dim-label", "caption"]))
            card.append(col)
        self.items_box.append(card)
        if not self.store.loans:
            self.items_box.append(Gtk.Label(
                label="Pick To Get or To Give above, then type who and how much, like “Kashif 250”.",
                xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))
            return
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        lb.connect("row-activated", lambda _lb, row: self.loan_dialog(row.loan_id))
        # Money to get first, then money to give; the biggest first in each.
        for x in sorted(self.store.loans, key=lambda x: (not x["get"], -x["amount"])):
            row = Gtk.ListBoxRow(css_classes=["item-row"])
            row.loan_id = x["id"]
            box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=16, margin_end=16)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(Gtk.Label(label=x["name"] or "Someone", xalign=0, wrap=True,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["item-title"]))
            since = day_label((x.get("created") or "")[:10])
            since = since.lower() if since in ("Today", "Yesterday") else since
            text.append(Gtk.Label(label=("Owes you" if x["get"] else "You owe") + (f" · since {since}" if since else ""),
                                  xalign=0, css_classes=["dim-label", "item-meta"]))
            box.append(text)
            box.append(Gtk.Label(label=signed_money(x["amount"], x["get"]), valign=Gtk.Align.CENTER,
                                 tooltip_text="To get" if x["get"] else "To give",
                                 css_classes=["expense-amount"] + (["wallet-in"] if x["get"] else [])))
            row.set_child(box)
            lb.append(row)
        self.items_box.append(lb)

    def loan_dialog(self, lid=None):
        """Add a loan, or change one or mark it paid back."""
        x = self.store.get_loan(lid) if lid else None
        if lid and not x:
            return
        d = Adw.AlertDialog(heading="Edit Loan" if x else "Add a Loan")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        name = Gtk.Entry(placeholder_text="Who, like “Monkey”", activates_default=True, text=x["name"] if x else "")
        amount = Gtk.Entry(placeholder_text="Amount, like 50", activates_default=True,
                           input_purpose=Gtk.InputPurpose.NUMBER, text=f"{x['amount']:.2f}" if x else "")
        way = Gtk.DropDown.new_from_strings(["I owe them (to give)", "They owe me (to get)"])
        way.set_selected(1 if x and x["get"] else 0)
        for w in (name, amount, way):
            box.append(w)

        def parsed():
            try:
                v = float(amount.get_text().replace(",", "").replace("$", "").strip())
            except ValueError:
                return None
            return v if v > 0 else None

        amount.connect("changed", lambda *_: d.set_response_enabled("ok", parsed() is not None))
        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        if x:
            d.add_response("paid", "Paid Back")
        d.add_response("ok", "Save" if x else "Add")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.set_response_enabled("ok", parsed() is not None)

        def done(_d, resp):
            if resp == "paid":
                saved = self.store.delete_loan(lid)
                if saved:
                    who = x["name"] or "Someone"
                    self.toast(f"{who} paid you back" if x["get"] else f"Paid {who} back",
                               lambda: self.store.restore_loan(saved))
                return
            pay = parsed()
            if resp != "ok" or pay is None:
                return
            fields = dict(name=name.get_text().strip(), amount=pay, get=way.get_selected() == 1)
            if x:
                self.store.update_loan(lid, **fields)
            else:
                self.store.add_loan(**fields)
        d.connect("response", done)
        d.present(self)
        name.grab_focus()

    def _expense_row(self, it, lst, show_list):
        row = Gtk.ListBoxRow(css_classes=["item-row"])
        row.item_id = it["id"]
        box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=16, margin_end=16)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=it["title"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                              css_classes=["item-title"]))
        meta = Gtk.Box(spacing=8, css_classes=["item-meta"])
        meta.append(Gtk.Label(label=day_label(core.expense_day(it)), css_classes=["dim-label"]))
        if show_list:
            lb = Gtk.Box(spacing=5)
            lb.append(color_dot(lst["color"], 8))
            lb.append(Gtk.Label(label=lst["name"], css_classes=["dim-label"]))
            meta.append(lb)
        notes = it["notes"].strip().splitlines()
        if notes:
            meta.append(Gtk.Label(label=notes[0], css_classes=["dim-label"], ellipsize=Pango.EllipsizeMode.END,
                                  xalign=0, hexpand=True))
        text.append(meta)
        box.append(text)
        if it["images"]:
            tb = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER, tooltip_text=plural(len(it["images"]), "image"))
            tb.append(thumb_picture(self.store.image_path(it["images"][0]), 40))
            box.append(tb)
        income = bool(it.get("income"))
        box.append(Gtk.Label(label=signed_money(it.get("amount"), income), valign=Gtk.Align.CENTER,
                             tooltip_text="Income" if income else "Spent",
                             css_classes=["expense-amount"] + (["wallet-in"] if income else [])))
        row.set_child(box)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_item_right_click, row)
        row.add_controller(right)
        return row

    def _on_item_right_click(self, gesture, _n, x, y, row):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        it = self.store.get_item(row.item_id)
        if not it:
            return
        iid = it["id"]
        menu = Gio.Menu()
        menu.append("Edit Details…", f"win.item-open::{iid}")
        if it.get("url"):
            menu.append(web_label(it), f"win.item-web::{iid}")
        lst = self.store.get_list(it["list_id"])
        if lst and lst.get("folder"):
            for key in self.app.agents:
                menu.append(f"Send to {AGENTS[key]['name']}", f"win.item-agent::{key}:{iid}")
        d = Gio.Menu()
        d.append("Delete", f"win.item-delete::{iid}")
        menu.append_section(None, d)
        self.item_popover.set_menu_model(menu)
        ok, p = row.compute_point(self.items_box, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(p.x), int(p.y), 1, 1
        self.item_popover.set_pointing_to(rect)
        self.item_popover.popup()

    # -- item operations

    def _on_check(self, check, item_id):
        it = self.store.get_item(item_id)
        if not it or it["done"] == check.get_active():
            return
        done = check.get_active()
        title = it["title"]

        def apply():
            if check.get_active() != done:   # changed its mind before the delay ran out
                return False
            self.store.set_done(item_id, done)
            if done:
                self.toast(f"Completed “{title}”", lambda: self.store.set_done(item_id, False))
            return False
        # Let the tick animation play before the row moves away.
        GLib.timeout_add(350 if done else 0, apply)

    def toast(self, text, undo=None, action=None):
        """action: (button label, callback) for something other than Undo."""
        if undo:
            action = ("Undo", undo)
        t = Adw.Toast(title=text, timeout=10 if action and not undo else 5)
        t.set_use_markup(False)
        if action:
            t.set_button_label(action[0])
            t.connect("button-clicked", lambda *_: action[1]())
        self.toasts.add_toast(t)

    # -- git: commit and push a list's folder

    def _git_dirty(self, list_id):
        return any(gitx.has_work(st) for st in self.git_state.get(list_id, ()))

    @staticmethod
    def _git_summary(repos):
        parts = []
        for st in repos:
            what = [plural(len(st["files"]), "uncommitted change")] if st["files"] else []
            if st["ahead"]:
                what.append(plural(st["ahead"], "unpushed commit"))
            parts.append(f"{st['name']}: {' and '.join(what) or 'up to date'}")
        dirty = any(gitx.has_work(st) for st in repos)
        return ("Commit and push" if dirty else "Nothing to push") + "\n" + "\n".join(parts)

    def refresh_git(self):
        """Look (in the background) for uncommitted or unpushed work in the lists' folders."""
        if self._git_checking:
            self._git_again = True
            return
        folders = {lst["id"]: lst["folder"] for lst in self.store.shown_lists if lst.get("folder")}
        if not folders:
            if self.git_state:
                self.git_state = {}
                self._rebuild_sidebar()
            return
        self._git_checking = True

        def done(state):
            self._git_checking = False
            if self._closed:
                return
            if isinstance(state, dict) and state != self.git_state:
                self.git_state = state
                self._rebuild_sidebar()
            if self._git_again:
                self._git_again = False
                self.refresh_git()
        in_background(lambda: {lid: st for lid, st in ((lid, gitx.folder_repos(f)) for lid, f in folders.items()) if st}, done)

    def push_list(self, list_id):
        """Commit everything uncommitted under the list's folder and push it, after a look at what that is."""
        lst = self.store.get_list(list_id)
        if not lst or not lst.get("folder") or list_id in self.git_busy:
            return
        folder = lst["folder"]

        def checked(repos):
            if self._closed:
                return
            if not isinstance(repos, list) or not repos:
                self.toast(f"Nothing to commit or push in {core.short_path(folder)}")
                self.refresh_git()
                return
            smart = gitx.find_smart_commit()
            if any(st["files"] for st in repos) and not smart:
                self.toast("smart-commit is missing from the Ideas folder, so no commit message can be written")
                return
            self._confirm_push(list_id, repos, smart)
        in_background(lambda: gitx.folder_status(folder), checked)

    def _confirm_push(self, list_id, repos, smart):
        commits = any(st["files"] for st in repos)
        names = join_names(st["name"] for st in repos)
        d = Adw.AlertDialog(heading="Commit and Push?" if commits else "Push?",
                            body=(f"Everything below is committed in {names} with a message written from the changes, "
                                  "then pushed." if commits else f"Pushes the commits waiting in {names}."))
        lines = []
        for st in repos:
            lines.append(f"{st['name']} · {st['branch'] or 'no branch'}"
                         + (f" · {plural(st['ahead'], 'commit')} to push" if st["ahead"] else ""))
            lines += [f"  {code:<2} {path}" for code, path in st["files"][:12]]
            if len(st["files"]) > 12:
                lines.append(f"  … and {len(st['files']) - 12} more")
        label = Gtk.Label(label="\n".join(lines), xalign=0, yalign=0, selectable=False, css_classes=["git-files"],
                          ellipsize=Pango.EllipsizeMode.MIDDLE, margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
        d.set_extra_child(Gtk.ScrolledWindow(child=label, css_classes=["card"], hscrollbar_policy=Gtk.PolicyType.NEVER,
                                             propagate_natural_height=True, max_content_height=260, min_content_width=360))
        d.add_response("cancel", "Cancel")
        d.add_response("push", "Commit and Push" if commits else "Push")
        d.set_response_appearance("push", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("push")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, resp: resp == "push" and self._do_push(list_id, repos, smart))
        d.present(self)

    def _do_push(self, list_id, repos, smart):
        self.git_busy.add(list_id)
        self._rebuild_sidebar()

        def done(results):
            self.git_busy.discard(list_id)
            if self._closed:
                return
            self._rebuild_sidebar()
            self.refresh_git()
            if not isinstance(results, list):
                self.toast(f"Commit and push failed: {results}")
                return
            failed = [r for r in results if r["error"]]
            if failed:
                d = Adw.AlertDialog(heading="Not Everything Was Pushed",
                                    body="\n\n".join(f"{r['name']}: {r['error']}" for r in failed))
                d.add_response("ok", "OK")
                d.present(self)
            ok = [r for r in results if r["pushed"]]
            if len(ok) == 1 and ok[0]["committed"]:
                self.toast(f"Pushed {ok[0]['name']}: {ok[0]['committed']}")
            elif ok:
                self.toast(("Committed and pushed " if any(r["committed"] for r in ok) else "Pushed ")
                           + join_names(r["name"] for r in ok))
        everything = [st["path"] for st in self.git_state.get(list_id, ())] + [st["path"] for st in repos]

        def nested(path):
            return [p for p in everything if p != path and p.startswith(path.rstrip(os.sep) + os.sep)]
        in_background(lambda: [gitx.commit_and_push(st["path"], smart, st["name"], nested(st["path"])) for st in repos], done)

    def _render_launchers(self, folder):
        """The header buttons that open a coding agent in the list's folder."""
        shown = (folder, tuple(self.app.launchers), self.picked_launcher()) if folder else None
        if shown == self._launch_shown:
            return
        self._launch_shown = shown
        while (child := self.launch_box.get_first_child()):
            self.launch_box.remove(child)
        self.launch_box.set_visible(bool(shown and self.app.launchers))
        if not shown:
            return
        # One split button: the main part opens the picked agent, the arrow picks another one.
        where = core.short_path(folder)
        default = self.picked_launcher()
        tip = f"Open {LAUNCHERS[default]['name']} in {where}"
        icon = Gtk.Image(icon_name=LAUNCHERS[default]["icon"], css_classes=[f"launch-{default}"])
        if len(self.app.launchers) == 1:
            btn = Gtk.Button(child=icon, css_classes=["flat"], tooltip_text=tip)
        else:
            menu = Gio.Menu()
            for key in self.app.launchers:
                item = Gio.MenuItem.new(LAUNCHERS[key]["name"], None)
                item.set_action_and_target_value("win.agent", GLib.Variant("s", key))
                menu.append_item(item)
            btn = Adw.SplitButton(child=icon, menu_model=menu, tooltip_text=tip,
                                  dropdown_tooltip="Choose Agent")
        btn.update_property([Gtk.AccessibleProperty.LABEL], [tip])
        btn.set_action_name("win.open-agent")
        btn.set_action_target_value(GLib.Variant("s", default))
        self.launch_box.append(btn)

    def open_agent(self, agent):
        """Open a coding agent in the current list's folder, with nothing to do yet."""
        lst = self.store.get_list(self.list_id)
        if agent not in LAUNCHERS or not lst:
            return
        if not lst.get("folder"):
            self.toast("Link a folder to this list first (Edit List…)")
            return
        try:
            err = launch_agent(agent, lst["folder"], None, agents=self.app.launchers, in_tmux=self.app.remote_on())
        except Exception as e:      # never fail silently: say what went wrong
            err = f"Couldn't start {LAUNCHERS[agent]['name']}: {e}"
        if err:
            self.toast(err)

    def send_to_agent(self, item_ids, list_id=None, agent="claude"):
        items = [it for it in (self.store.get_item(i) for i in item_ids) if it]
        if not items:
            return
        name = AGENTS[agent]["name"]
        lst = self.store.get_list(list_id or items[0]["list_id"])
        if not lst or not lst.get("folder"):
            self.toast("Link a folder to this list first (Edit List…)")
            return
        images = [self.store.image_path(n) for it in items for n in it["images"]]
        run = core.new_id()
        try:
            os.makedirs(self.store.claude_runs_dir, exist_ok=True)
            err = launch_agent(agent, lst["folder"], core.claude_prompt(items, lst["name"], self.store.image_path),
                               [self.store.images_dir] if images else (), images,
                               marker=os.path.join(self.store.claude_runs_dir, run), agents=self.app.agents,
                               in_tmux=self.app.remote_on())
        except Exception as e:      # never fail silently: say what went wrong
            err = f"Couldn't start {name}: {e}"
        if err:
            self.toast(err)
            return
        # They're marked done when the agent finishes (see Application.check_claude_runs).
        self.store.start_claude_run([it["id"] for it in items], run, agent)
        what = f"“{items[0]['title']}”" if len(items) == 1 else plural(len(items), "to-do")
        self.toast(f"Sent {what} to {name} in {os.path.basename(lst['folder'].rstrip(os.sep))}. "
                   "It's marked done when it finishes.")

    def send_list_to_agent(self, list_id, agent="claude"):
        ids = [it["id"] for _h, its in self.store.sections(list_id) for it in its if not it["done"]]
        if not ids:
            self.toast("No open to-dos in this list")
            return
        self.send_to_agent(ids, list_id, agent)

    def delete_item(self, item_id):
        it = self.store.get_item(item_id)
        if not it:
            return
        removed = self.store.delete_items([item_id])
        self.toast(f"Deleted “{it['title']}”", lambda: self.store.restore_items(removed))

    def open_item(self, item_id):
        it = self.store.get_item(item_id)
        if it:
            ItemDialog(self, it).present(self)
        return False

    def open_item_page(self, item_id):
        """Open a to-do's page (a Canvas to-do's assignment, quiz, ...) in the web browser."""
        it = self.store.get_item(item_id)
        if it and it.get("url"):
            Gtk.UriLauncher.new(it["url"]).launch(self, None, None)

    def clear_completed(self):
        ids = [it["id"] for it in self.store.items if it["done"] and it["list_id"] == self.list_id]
        if not ids:
            self.toast("No completed to-dos to clear")
            return
        name = self.store.get_list(self.list_id)["name"]
        d = Adw.AlertDialog(heading="Clear Completed?", body=f"Delete {plural(len(ids), 'completed to-do')} in “{name}”.")
        d.add_response("cancel", "Cancel")
        d.add_response("clear", "Clear")
        d.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, resp):
            if resp == "clear":
                removed = self.store.delete_items(ids)
                self.toast(f"Cleared {plural(len(ids), 'to-do')}", lambda: self.store.restore_items(removed))
        d.connect("response", done)
        d.present(self)

    # -- packages (the Shopping list)

    @staticmethod
    def _looks_like_tracking(text):
        n = track.normalize(text)
        return bool(re.fullmatch(r"[0-9A-Z]{8,34}", n)) and track.detect_carrier(n) is not None

    def track_package(self, number, name="", carrier=None):
        p, new = self.store.add_package(number, name, carrier)
        if not new:
            self.toast(f"Already tracking {p['name'] or p['number']}")
            return p
        self.toast(f"Tracking {track.carrier_name(p['carrier'])} package {p['number']}",
                   lambda pid=p["id"]: self.store.delete_package(pid))
        if p["carrier"] in track.LIVE:
            self.refresh_packages(ids=[p["id"]])
        return p

    def _render_packages(self):
        head = Gtk.Box(spacing=6, css_classes=["section-heading"])
        head.append(Gtk.Label(label="Packages", xalign=0, hexpand=True, css_classes=["heading"]))
        head.append(fetch_button("Fetch All", self.orders_busy, "win.orders-fetch",
                                 "Read the orders still on their way from Walmart, AliExpress and Amazon "
                                 "(signed in with Google Chrome)", self.store.settings.get("orders_fetched")))
        live = [p for p in self.store.packages if p["carrier"] in track.LIVE and not self.store.package_done(p)]
        if live:
            if self.pkg_busy:
                head.append(Gtk.Button(child=Adw.Spinner(), css_classes=["flat", "circular"], sensitive=False,
                                       valign=Gtk.Align.CENTER, tooltip_text="Checking…"))
            else:
                head.append(Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat", "circular"],
                                       valign=Gtk.Align.CENTER, action_name="win.packages-refresh",
                                       tooltip_text="Check Packages Now"))
        head.append(Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat", "circular"],
                               valign=Gtk.Align.CENTER, action_name="win.package-add",
                               tooltip_text="Track a Package…"))
        self.items_box.append(head)
        # On their way first, then what came in the last week; older deliveries aren't shown.
        shown = [p for p in self.store.packages if self.store.package_shown(p)]
        coming = [p for p in shown if not self.store.package_done(p)]
        came = sorted((p for p in shown if self.store.package_done(p)),
                      key=lambda p: p.get("delivered_at") or p.get("received_at") or "", reverse=True)
        if not shown:
            self.items_box.append(Gtk.Label(
                label="Press Fetch All to bring in your Walmart, AliExpress and Amazon orders that are on "
                      "their way, or paste a tracking number above.", xalign=0, wrap=True,
                css_classes=["dim-label", "pkg-hint"]))
            return
        for heading, packages in ((None, coming), ("Delivered This Week", came)):
            if not packages:
                continue
            if heading:
                self.items_box.append(Gtk.Label(label=heading, xalign=0,
                                                css_classes=["dim-label", "caption-heading", "pkg-hint"]))
            lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
            lb.connect("row-activated", lambda _lb, row: self.open_package(row.package_id))
            for p in packages:
                lb.append(self._package_row(p))
            self.items_box.append(lb)

    def _package_row(self, p):
        done = self.store.package_done(p)
        row = Gtk.ListBoxRow(css_classes=["item-row"] + (["pkg-done"] if done else []))
        row.package_id = p["id"]
        box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        icon = "object-select-symbolic" if done else "package-x-generic-symbolic"
        box.append(Gtk.Image(icon_name=icon, pixel_size=20, valign=Gtk.Align.CENTER,
                             css_classes=["pkg-delivered"] if done else ["dim-label"]))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
        title = Gtk.Box(spacing=8)
        title.append(Gtk.Label(label=p["name"] or p["number"], xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                               css_classes=["item-title"]))
        if p.get("store"):
            title.append(Gtk.Label(label=core.STORE_NAMES.get(p["store"], p["store"]), valign=Gtk.Align.CENTER,
                                   css_classes=["carrier", f"store-{p['store']}"]))
        if not p.get("store") or (p["number"] and p["carrier"] != "other"):
            title.append(Gtk.Label(label=track.carrier_name(p["carrier"]), valign=Gtk.Align.CENTER,
                                   css_classes=["carrier", f"carrier-{p['carrier']}"]))
        text.append(title)
        status, cls = package_summary(p)
        if p["id"] in self.pkg_busy:
            status, cls = "Checking…", "dim-label"
        text.append(Gtk.Label(label=status, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                              css_classes=["pkg-status", cls]))
        box.append(text)
        web = Gtk.Button(icon_name="adw-external-link-symbolic", css_classes=["flat", "circular"], valign=Gtk.Align.CENTER,
                         tooltip_text=f"Open on {package_site(p)[1]}'s Website")
        web.set_action_name("win.package-web")
        web.set_action_target_value(GLib.Variant("s", p["id"]))
        box.append(web)
        row.set_child(box)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", self._on_package_right_click, row)
        row.add_controller(right)
        return row

    def _on_package_right_click(self, gesture, _n, x, y, row):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        pid = row.package_id
        menu = Gio.Menu()
        menu.append("Details…", f"win.package-open::{pid}")
        menu.append(f"Open on {package_site(self.store.get_package(pid))[1]}", f"win.package-web::{pid}")
        d = Gio.Menu()
        d.append("Stop Tracking", f"win.package-delete::{pid}")
        menu.append_section(None, d)
        self.item_popover.set_menu_model(menu)
        ok, pt = row.compute_point(self.items_box, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(pt.x), int(pt.y), 1, 1
        self.item_popover.set_pointing_to(rect)
        self.item_popover.popup()

    def refresh_packages(self, ids=None, manual=False, stale_minutes=0):
        """Read the status of packages whose carrier publishes it (all not yet delivered, or just ids)."""
        if not self.store.module_on("shopping"):
            return False
        now = dt.datetime.now()

        def due(p):
            if p["carrier"] not in track.LIVE or p["id"] in self.pkg_busy:
                return False
            if ids is not None:
                return p["id"] in ids
            if self.store.package_done(p):
                return False
            if stale_minutes and p.get("checked"):
                try:
                    return (now - dt.datetime.fromisoformat(p["checked"])).total_seconds() > stale_minutes * 60
                except ValueError:
                    return True
            return True
        todo = [p for p in self.store.packages if due(p)]
        if not todo:
            if manual:
                self.toast("No packages to check. Only OnTrac packages can be checked from here; "
                           "the others open on their carrier's website.")
            return False
        for p in todo:
            self.pkg_busy.add(p["id"])
            in_background(lambda c=p["carrier"], n=p["number"]: track.fetch(c, n),
                          lambda res, pid=p["id"]: self._package_checked(pid, res, manual))
        self._refresh_if_shopping()
        return False

    def _package_checked(self, pid, res, manual):
        self.pkg_busy.discard(pid)
        before = self.store.get_package(pid)
        if not before:
            return
        was = before.get("state")
        if isinstance(res, Exception):
            self.store.set_tracking(pid, error=str(res) or "Couldn't check this package")
            if manual:
                self.toast(str(res))
        else:
            self.store.set_tracking(pid, result=res)
            p = self.store.get_package(pid)
            if p and p["state"] != was and p["state"] in ("delivered", "out", "delayed"):
                what = p["name"] or f"{track.carrier_name(p['carrier'])} package"
                self.toast({"delivered": f"{what} was delivered", "out": f"{what} is out for delivery",
                            "delayed": f"{what} is delayed"}[p["state"]])
        self._refresh_if_shopping()

    def _refresh_if_shopping(self):
        if self.store.list_kind(self.list_id) == "shopping" and not self.search_entry.get_text().strip():
            self.refresh(sidebar=False)

    def open_package(self, pid):
        p = self.store.get_package(pid)
        if p:
            PackageDialog(self, p).present(self)

    def open_package_site(self, pid):
        p = self.store.get_package(pid)
        if p:
            url = package_site(p)[0]
            if url:
                Gtk.UriLauncher.new(url).launch(self, None, None)

    def delete_package(self, pid):
        p = self.store.get_package(pid)
        saved = self.store.delete_package(pid)
        if saved:
            self.toast(f"Stopped tracking {p['name'] or p['number']}", lambda: self.store.restore_package(saved))

    def fetch_orders(self):
        """Fetch All: read the undelivered orders of every store and bring the packages in line."""
        if self.orders_busy:
            return
        self.orders_busy = True
        if not orders.runtime_ready():
            self.toast("Setting up order fetching. This happens once and takes about a minute…")
        in_background(orders.run, self._orders_fetched)
        self._refresh_if_shopping()

    def _orders_fetched(self, res):
        self.orders_busy = False
        if isinstance(res, Exception) or res.get("error"):
            self.toast(str(res if isinstance(res, Exception) else res["error"]) or "Couldn't fetch orders")
            self._refresh_if_shopping()
            return
        out = self.store.sync_orders(res)
        live = [p["id"] for p in out["added"] + out["updated"] if p["carrier"] in track.LIVE]
        if live:
            self.refresh_packages(ids=live)
        on_way = len({p["id"] for p in out["added"] + out["updated"]})
        bits = [f"{plural(on_way, 'order')} on the way" if on_way else "Nothing on its way"]
        if out["added"]:
            bits.append(f"{len(out['added'])} new")
        if out["removed"]:
            bits.append(f"{plural(len(out['removed']), 'delivered order')} removed")
        msg = " · ".join(bits)
        if out["errors"]:
            msg += ". " + "; ".join(out["errors"].values())
        removed = out["removed"]
        self.toast(msg, (lambda: self.store.restore_packages(list(enumerate(removed)))) if removed else None)
        self._refresh_if_shopping()

    def clear_done_packages(self):
        removed = self.store.clear_done_packages()
        if not removed:
            self.toast("No delivered packages to clear")
            return
        self.toast(f"Cleared {plural(len(removed), 'delivered package')}", lambda: self.store.restore_packages(removed))

    # -- Canvas

    def _render_canvas_head(self, has_items):
        """The Canvas list's heading: Fetch, and why the last fetch failed or what to do first."""
        head = Gtk.Box(spacing=6, css_classes=["section-heading"])
        head.append(Gtk.Label(label="Pending in Canvas", xalign=0, hexpand=True, css_classes=["heading"]))
        st = self.store.settings
        when, host = st.get("canvas_fetched"), urllib.parse.urlsplit(st.get("canvas_host") or "").netloc
        head.append(fetch_button("Fetch", self.canvas_busy, "win.canvas-fetch",
                                 "Read your pending to-dos from Canvas" + (f" ({host})" if host else ""), when))
        self.items_box.append(head)
        if self.canvas_error:
            hint = self.canvas_error
        elif has_items:
            return
        elif when:
            hint = "Nothing pending in Canvas. Add a to-do of your own above."
        elif self.canvas_busy:
            return
        else:
            hint = ("Sign in to your school's Canvas in Google Chrome, then press Fetch. Your pending "
                    "assignments, quizzes and discussions come in here, each linked to its page in Canvas.")
        self.items_box.append(Gtk.Label(label=hint, xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))

    def fetch_canvas(self, manual=True):
        """Read what's pending in Canvas and bring the Canvas list in line with it."""
        if self.canvas_busy or not self.store.module_on("canvas"):
            return False
        self.canvas_busy = True
        if not orders.runtime_ready():
            self.toast("Setting up Canvas fetching. This happens once and takes about a minute…")
        account = self.store.settings.get("canvas_account")
        in_background(lambda: canvas.run(account=account), lambda res: self._canvas_fetched(res, manual))
        self._refresh_if_canvas()
        return False

    def _canvas_fetched(self, res, manual):
        self.canvas_busy = False
        if self._closed:
            return
        if isinstance(res, dict) and res.get("accounts"):
            self.canvas_error = ""
            self._refresh_if_canvas()
            self.pick_ms_account("canvas", res["accounts"])
            return
        if isinstance(res, Exception) or not res.get("ok"):
            self.canvas_error = str(res if isinstance(res, Exception) else res.get("error")) or "Couldn't read Canvas"
            if manual:
                self.toast(self.canvas_error)
            self._refresh_if_canvas()
            return
        self.canvas_error = ""
        res, out = res.get("todos") or [], self.store.sync_canvas(res.get("todos") or [], res.get("canvas") or "")
        bits = []
        if out["added"]:
            bits.append(f"{plural(len(out['added']), 'new to-do')} from Canvas")
        if out["finished"]:
            bits.append(f"{plural(len(out['finished']), 'to-do')} done in Canvas ticked off")
        if bits:
            self.toast(" · ".join(bits))
        elif manual:
            self.toast(f"{plural(len(res), 'to-do')} pending in Canvas" if res else "Nothing pending in Canvas")
        self._refresh_if_canvas()

    def _refresh_if_canvas(self):
        if self.store.list_kind(self.list_id) == "canvas" and not self.search_entry.get_text().strip():
            self.refresh(sidebar=False)

    # -- Teams

    def _render_teams_head(self, has_items):
        """The Teams list's heading: Keep me Available, Fetch, and why the last fetch failed or what to do first."""
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        on = bool(self.store.settings.get("teams_keep_active"))
        row = Adw.SwitchRow(title="Keep Me Available", active=on, subtitle=self._keep_active_text(),
                            tooltip_text="Teams doesn't switch you to Away while this is on, even with Ideas closed. "
                                         "A tiny background task does it, without a browser.")
        row.connect("notify::active", lambda r, _p: self.set_keep_active(r.get_active()))
        self._keep_active_row = row
        lb.append(row)
        self.items_box.append(lb)
        if on and not getattr(self, "_keep_active_timer", None):
            self._keep_active_timer = GLib.timeout_add_seconds(20, self._tick_keep_active)
        head = Gtk.Box(spacing=6, css_classes=["section-heading"])
        head.append(Gtk.Label(label="Unread in Teams", xalign=0, hexpand=True, css_classes=["heading"]))
        when = self.store.settings.get("teams_fetched")
        head.append(fetch_button("Fetch", self.teams_busy, "win.teams-fetch",
                                 "Read your unread chats from Teams, without marking them as read", when))
        self.items_box.append(head)
        if self.teams_error:
            hint = self.teams_error
        elif has_items:
            return
        elif when:
            hint = "No unread chats. Add a to-do of your own above."
        elif self.teams_busy:
            return
        else:
            hint = ("Sign in to Teams in Google Chrome, then press Fetch. Your unread chats come in here "
                    "without being marked as read, each linked to its newest message.")
        self.items_box.append(Gtk.Label(label=hint, xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))

    def _keep_active_text(self):
        """The Keep Me Available row's subtitle: what Teams shows you as, or why it isn't working."""
        if not self.store.settings.get("teams_keep_active"):
            return "Off · Teams may show you as Away when you're idle"
        st = presence.status(check_unit=False)
        if st["error"]:
            return st["error"]
        if not st["ok_at"] or not st["running"]:
            return "Starting…"
        return f"On · Teams shows you as {presence.SHOWN.get(st['shown'], st['shown'] or 'Available')}"

    def _tick_keep_active(self):
        row = getattr(self, "_keep_active_row", None)
        if self._closed or not self.store.settings.get("teams_keep_active"):
            self._keep_active_timer = None
            return False
        if row is not None and row.get_root() is self:
            row.set_subtitle(self._keep_active_text())
        return True

    def set_keep_active(self, on):
        if bool(self.store.settings.get("teams_keep_active")) == on:
            return
        self.store.set_setting("teams_keep_active", on)
        self.sync_keep_active()
        if on and not orders.runtime_ready():
            self.toast("Setting up Teams sign-in. This happens once and takes about a minute…")

    def sync_keep_active(self):
        """Start or stop the background task to match the switch (and the Teams list being on)."""
        on = bool(self.store.settings.get("teams_keep_active")) and self.store.module_on("teams")
        account = self.store.settings.get("teams_account")

        def done(res):
            if isinstance(res, Exception) and not self._closed:
                self.toast(f"Keep Me Available: {res}")
            if not self._closed and getattr(self, "_keep_active_row", None) is not None:
                self._keep_active_row.set_subtitle(self._keep_active_text())
        in_background(lambda: presence.start(account) if on else presence.stop(), done)
        if on and not getattr(self, "_keep_active_timer", None):
            self._keep_active_timer = GLib.timeout_add_seconds(20, self._tick_keep_active)

    def fetch_teams(self, manual=True):
        """Read your unread Teams chats (ideas_teams, in Chrome with no window) and bring the Teams list in line."""
        if self.teams_busy or not self.store.module_on("teams"):
            return False
        self.teams_busy = True
        if not orders.runtime_ready():
            self.toast("Setting up Teams fetching. This happens once and takes about a minute…")
        account = self.store.settings.get("teams_account")
        in_background(lambda: teams.run(account=account), lambda res: self._teams_fetched(res, manual))
        self._refresh_if_teams()
        return False

    def _teams_fetched(self, res, manual):
        self.teams_busy = False
        if self._closed:
            return
        if isinstance(res, dict) and res.get("accounts"):
            self.teams_error = ""
            self._refresh_if_teams()
            self.pick_ms_account("teams", res["accounts"])
            return
        if isinstance(res, Exception) or not res.get("ok"):
            self.teams_error = str(res if isinstance(res, Exception) else res.get("error")) or "Couldn't read Teams"
            if manual:
                self.toast(self.teams_error)
            self._refresh_if_teams()
            return
        self.teams_error = ""
        out = self.store.sync_teams(res.get("chats") or [])
        new = len(out["added"]) + len(out["reopened"])
        if new:
            self.toast(f"{plural(new, 'chat')} with new messages in Teams")
        elif manual:
            n = sum(1 for it in self.store.items if it.get("teams_chat") and not it["done"])
            self.toast(f"{plural(n, 'unread chat')} in Teams" if n else "No unread chats in Teams")
        self._refresh_if_teams()

    # -- iCloud Reminders

    def _render_icloud_head(self, has_items):
        """The Reminders list's heading: Fetch, and why the last fetch failed or what to do first."""
        head = Gtk.Box(spacing=6, css_classes=["section-heading"])
        head.append(Gtk.Label(label="To Do in iCloud", xalign=0, hexpand=True, css_classes=["heading"]))
        when = self.store.settings.get("icloud_fetched")
        head.append(fetch_button("Fetch", self.icloud_busy, "win.icloud-fetch",
                                 "Read the reminders still to do from iCloud Reminders", when))
        self.items_box.append(head)
        if self.icloud_error:
            hint = self.icloud_error
        elif has_items:
            return
        elif when:
            hint = "Nothing to do in iCloud Reminders. Add a to-do of your own above."
        elif self.icloud_busy:
            return
        else:
            hint = ("Sign in to icloud.com in Google Chrome, then press Fetch. The reminders still to do on "
                    "your iPhone come in here, grouped by list. Ideas only reads them.")
        self.items_box.append(Gtk.Label(label=hint, xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))

    def fetch_icloud(self, manual=True):
        """Read the reminders to do in iCloud (ideas_icloud, in Chrome with no window) and bring the
        Reminders list in line."""
        if self.icloud_busy or not self.store.module_on("icloud"):
            return False
        self.icloud_busy = True
        if not orders.runtime_ready():
            self.toast("Setting up iCloud fetching. This happens once and takes about a minute…")
        in_background(icloud.run, lambda res: self._icloud_fetched(res, manual))
        self._refresh_if_kind("icloud")
        return False

    def _icloud_fetched(self, res, manual):
        self.icloud_busy = False
        if self._closed:
            return
        if isinstance(res, Exception) or not res.get("ok"):
            self.icloud_error = str(res if isinstance(res, Exception) else res.get("error")) \
                or "Couldn't read iCloud Reminders"
            if manual:
                self.toast(self.icloud_error)
            self._refresh_if_kind("icloud")
            return
        self.icloud_error = ""
        todo = res.get("reminders") or []
        out = self.store.sync_icloud(todo, res.get("lists") or ())
        bits = []
        if out["added"]:
            bits.append(f"{plural(len(out['added']), 'new reminder')} from iCloud")
        if out["finished"]:
            bits.append(f"{plural(len(out['finished']), 'reminder')} done in iCloud ticked off")
        if bits:
            self.toast(" · ".join(bits))
        elif manual:
            self.toast(f"{plural(len(todo), 'reminder')} to do in iCloud" if todo else "Nothing to do in iCloud")
        self._refresh_if_kind("icloud")

    def _refresh_if_kind(self, kind):
        if self.store.list_kind(self.list_id) == kind and not self.search_entry.get_text().strip():
            self.refresh(sidebar=False)

    def pick_ms_account(self, module, accounts=None):
        """Ask which Microsoft account Canvas or Teams signs in with, remember it, and fetch again."""
        st = self.store.settings
        known = st.setdefault("ms_accounts", [])
        for a in accounts or ():
            if a not in known:
                known.append(a)
        self.store.changed()
        accounts = list(accounts or known)
        name = "Canvas" if module == "canvas" else "Teams"
        if len(accounts) < 2:
            self.toast(f"Only one Microsoft account is signed in to Chrome; {name} uses it")
            return
        current = st.get(f"{module}_account")
        d = Adw.AlertDialog(heading="Which Microsoft Account?",
                            body=f"Chrome is signed in to more than one. {name} will sign in with the one you "
                                 "pick, and Ideas remembers it. You can change it from the list's menu.")
        group = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        first = None
        for a in accounts:
            check = Gtk.CheckButton(group=first, active=(a == current) or (not current and first is None),
                                    valign=Gtk.Align.CENTER)
            first = first or check
            row = Adw.ActionRow(title=a, activatable_widget=check)
            row.add_prefix(check)
            row.account = a
            row.check = check
            group.append(row)
        d.set_extra_child(group)
        d.add_response("cancel", "Cancel")
        d.add_response("use", "Use This Account")
        d.set_response_appearance("use", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("use")
        d.set_close_response("cancel")

        def chosen(_d, response):
            if response != "use":
                return
            row = group.get_first_child()
            while row:
                if row.check.get_active():
                    st[f"{module}_account"] = row.account
                    self.store.changed()
                    (self.fetch_canvas if module == "canvas" else self.fetch_teams)()
                    return
                row = row.get_next_sibling()
        d.connect("response", chosen)
        d.present(self)

    def _refresh_if_teams(self):
        if self.store.list_kind(self.list_id) == "teams" and not self.search_entry.get_text().strip():
            self.refresh(sidebar=False)

    # -- WhatsApp

    def whatsapp_accounts(self):
        """Your WhatsApp accounts (ideas_whatsapp.Account), in your order."""
        return whatsapp.accounts(self.store.settings)

    def whatsapp_names(self):
        return {a.id: a.name for a in self.whatsapp_accounts()}

    def _save_whatsapp_accounts(self, accounts):
        self.store.set_setting("whatsapp_accounts", [a if isinstance(a, dict) else a.as_dict() for a in accounts])

    def _whatsapp_accounts_menu(self):
        """Each account with what can be done to it, then the ways to add one."""
        menu = Gio.Menu()
        live = whatsapp.live_allowed()
        mine = Gio.Menu()
        for a in self.whatsapp_accounts():
            sub = Gio.Menu()
            sub.append("Rename…", f"win.whatsapp-rename::{a.id}")
            if a.own:
                sub.append("Link Again…", f"win.whatsapp-relink::{a.id}")
            elif a.app:
                sub.append("Close It to Read It" if live else "Read It Without Closing It…", "win.whatsapp-live")
            sub.append("Remove…", f"win.whatsapp-remove::{a.id}")
            mine.append_submenu(a.name + (f"  {a.number}" if a.number else ""), sub)
        menu.append_section(None, mine)
        add = Gio.Menu()
        for src in whatsapp.sources(self.store.settings):
            add.append(f"Add {src['name']}", f"win.whatsapp-add::{src['profile']}")
        add.append("Link with Your Phone…", "win.whatsapp-link")
        menu.append_section(None, add)
        return menu

    def add_whatsapp(self, profile):
        """Read a WhatsApp you're already signed in to on this computer (one of ideas_whatsapp.sources)."""
        src = next((x for x in whatsapp.sources(self.store.settings) if x["profile"] == os.path.abspath(profile)), None)
        if not src or not self.store.module_on("whatsapp"):
            return
        accounts = self.whatsapp_accounts()
        self._save_whatsapp_accounts(accounts + [whatsapp.new_account(src["name"], src["profile"],
                                                                      [a.id for a in accounts])])
        self.whatsapp_error = ""
        self._refresh_if_kind("whatsapp")
        self.fetch_whatsapp(manual=True)

    def link_whatsapp(self, account=""):
        """Make Ideas one of your linked devices: a new account, or one of Ideas' own that needs its code
        scanned again."""
        if not self.store.module_on("whatsapp"):
            return
        if self.whatsapp_busy:
            self.toast("WhatsApp is being read. Try again in a moment")
            return
        accounts = self.whatsapp_accounts()
        if account:
            acct = next((a.as_dict() for a in accounts if a.id == account and a.own), None)
            if not acct:
                return
        else:
            acct = whatsapp.new_account("WhatsApp", None, [a.id for a in accounts] + [a.profile for a in accounts])
        WhatsAppLinkDialog(self, acct, new=not account).present(self)

    def whatsapp_was_linked(self, acct, new, name="", number=""):
        """The Link dialog's code was scanned: keep the account and read its chats."""
        accounts = [a.as_dict() for a in self.whatsapp_accounts()]
        if new:
            taken = {a["name"] for a in accounts}
            label = "WhatsApp" if "WhatsApp" not in taken else f"WhatsApp ({name or number or len(accounts) + 1})"
            accounts.append(dict(acct, name=label, number=number))
        else:
            for a in accounts:
                if a["id"] == acct["id"]:
                    a["number"] = number or a.get("number") or ""
        self._save_whatsapp_accounts(accounts)
        self.whatsapp_errors.pop(acct["id"], None)
        self.whatsapp_error = ""
        self.toast(f"WhatsApp is linked{' as ' + name if name else ''}")
        self._refresh_if_kind("whatsapp")
        self.fetch_whatsapp(manual=False)

    def rename_whatsapp(self, account):
        acct = next((a for a in self.whatsapp_accounts() if a.id == account), None)
        if not acct:
            return
        d = Adw.AlertDialog(heading="Rename Account", body="What this WhatsApp is called in Ideas and on your phone.")
        entry = Gtk.Entry(text=acct.name, activates_default=True, max_length=40)
        d.set_extra_child(entry)
        d.add_response("cancel", "Cancel")
        d.add_response("save", "Rename")
        d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("save")
        d.set_close_response("cancel")

        def chosen(_d, response):
            name = entry.get_text().strip()
            if response != "save" or not name:
                return
            self._save_whatsapp_accounts([dict(a.as_dict(), name=name) if a.id == account else a.as_dict()
                                          for a in self.whatsapp_accounts()])
            self.refresh(sidebar=False)
        d.connect("response", chosen)
        d.present(self)

    def remove_whatsapp(self, account):
        """Stop reading an account.  One of Ideas' own is signed out of WhatsApp and its profile deleted;
        a browser of yours is left exactly as it is."""
        acct = next((a for a in self.whatsapp_accounts() if a.id == account), None)
        if not acct:
            return
        d = Adw.AlertDialog(
            heading=f"Remove {acct.name}?",
            body=("Ideas signs its own linked device out of WhatsApp and forgets it: it leaves Linked Devices on "
                  "your phone. Its chats leave this list." if acct.own else
                  f"Ideas stops reading it, and its chats leave this list. {acct.name} itself isn't touched: it "
                  "stays signed in."))
        d.add_response("cancel", "Cancel")
        d.add_response("remove", "Remove")
        d.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response("cancel")

        def forget(res=None):
            self.whatsapp_busy = False
            if self._closed:
                return
            self._save_whatsapp_accounts([a for a in self.whatsapp_accounts() if a.id != account])
            self.store.forget_whatsapp_account(account)
            self.whatsapp_errors.pop(account, None)
            if acct.own and not (isinstance(res, dict) and res.get("signed_out")):
                self.toast(f"{acct.name} was forgotten here. If it's still under Linked Devices on your phone, "
                           "remove it there")
            else:
                self.toast(f"{acct.name} was removed")
            self.refresh(sidebar=True)

        def chosen(_d, response):
            if response != "remove" or self.whatsapp_busy:
                return
            if not acct.own:
                forget()
                return
            self.whatsapp_busy = True
            in_background(lambda: whatsapp.run_unlink(account), forget)
            self._refresh_if_kind("whatsapp")
        d.connect("response", chosen)
        d.present(self)

    def toggle_whatsapp_live(self):
        """Whether a WhatsApp app's open window is read in place (it's then started with Chrome's
        debugging port) or closed for a moment each time.  Turning it on is a choice about this computer,
        so it's asked."""
        apps = [a for a in self.whatsapp_accounts() if a.app]
        if not apps:
            return
        name = apps[0].name if len(apps) == 1 else "your WhatsApp apps"

        def set_to(on):
            self.store.set_setting("whatsapp_live", on)
            for a in apps:
                whatsapp.launcher_flag(a.profile, on)
            self.toast(f"{name} is read without being closed, after one last time" if on
                       else f"{name} is closed for a moment when it's read, from the next time it's opened")
            self.refresh(sidebar=False)
        if whatsapp.live_allowed():
            set_to(False)
            return
        d = Adw.AlertDialog(
            heading=f"Read {name} without closing it?",
            body=f"When a WhatsApp app is open, Ideas closes it for a few seconds to read your chats and opens it "
                 f"again. It can read the open window instead, if the app is started with Chrome's debugging port.\n\n"
                 f"That port is only reachable from this computer, but any program running here as you could "
                 f"use it to read and control that window. Turn it on only if you're fine with that.")
        d.add_response("cancel", "Cancel")
        d.add_response("on", "Turn On")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: set_to(True) if r == "on" else None)
        d.present(self)

    def _render_whatsapp_head(self, has_items):
        """The WhatsApp list's heading: your accounts, Fetch, which account's chats to show, and what went
        wrong the last time.  With no account yet: the ways to add one."""
        accounts = self.whatsapp_accounts()
        head = Gtk.Box(spacing=6, css_classes=["section-heading"])
        head.append(Gtk.Label(label="Unread in WhatsApp", xalign=0, hexpand=True, css_classes=["heading"]))
        self.items_box.append(head)
        if not accounts:
            self._render_whatsapp_setup()
            return
        head.append(Gtk.MenuButton(label="Accounts" if len(accounts) > 1 else accounts[0].name,
                                   css_classes=["fetch-btn"], valign=Gtk.Align.CENTER,
                                   menu_model=self._whatsapp_accounts_menu(),
                                   tooltip_text="Your WhatsApp accounts: add, rename or remove one"))
        when = self.store.settings.get("whatsapp_fetched")
        head.append(fetch_button("Fetch", self.whatsapp_busy, "win.whatsapp-fetch",
                                 "Read your unread chats from WhatsApp, without marking them as read", when))
        if len(accounts) > 1:           # all of them together, or one at a time
            counts = {}
            for it in self.store.items:
                if it.get("whatsapp_chat") and not it["done"]:
                    key = it.get("whatsapp_account") or whatsapp.FIRST
                    counts[key] = counts.get(key, 0) + 1
            pick = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.START, margin_bottom=4)
            for aid, label, n in [("", "All", sum(counts.values()))] + [(a.id, a.name, counts.get(a.id, 0)) for a in accounts]:
                b = Gtk.ToggleButton(label=f"{label}  {n}" if n else label, active=self.whatsapp_filter == aid)
                b.connect("clicked", lambda _b, aid=aid: self._show_whatsapp(aid))
                pick.append(b)
            self.items_box.append(pick)
        hints = []
        for a in accounts:              # an account that couldn't be read: why, and what to do
            bad = self.whatsapp_errors.get(a.id)
            if bad:
                hints.append((str(bad.get("error") or f"{a.name} couldn't be read"), a.id if bad.get("link") and a.own else ""))
        if self.whatsapp_error and not hints:
            hints.append((self.whatsapp_error, ""))
        if not hints and not has_items and not self.whatsapp_busy:
            hints.append(("No unread chats. Add a to-do of your own above." if when else
                          "Press Fetch. Your unread chats come in here without being marked as read.", ""))
        for text, relink in hints:
            row = Gtk.Box(spacing=8)
            row.append(Gtk.Label(label=text, xalign=0, wrap=True, hexpand=True, css_classes=["dim-label", "pkg-hint"]))
            if relink:
                again = Gtk.Button(label="Link Again…", css_classes=["fetch-btn"], valign=Gtk.Align.CENTER,
                                   action_name="win.whatsapp-relink")
                again.set_action_target_value(GLib.Variant("s", relink))
                row.append(again)
            self.items_box.append(row)

    def _show_whatsapp(self, account):
        self.whatsapp_filter = account
        self.refresh(sidebar=False)

    def _render_whatsapp_setup(self):
        """No WhatsApp yet: the ones you're already signed in to on this computer, a press each, and
        linking with your phone, which works for anybody."""
        self.items_box.append(Gtk.Label(
            label="Add your WhatsApp. Your unread chats then come in here without being marked as read, and "
                  "you can answer them from here or from your phone.",
            xalign=0, wrap=True, css_classes=["dim-label", "pkg-hint"]))
        lb = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE, margin_top=6)
        for src in whatsapp.sources(self.store.settings):
            row = Adw.ActionRow(
                title=f"Use {src['name']}", activatable=True,
                subtitle="You're signed in there already. Ideas closes it for a few seconds whenever it reads, "
                         "and opens it again." if src["app"] else
                         "You're signed in there already, but it can only be read while that browser is closed.")
            row.set_action_name("win.whatsapp-add")
            row.set_action_target_value(GLib.Variant("s", src["profile"]))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            lb.append(row)
        row = Adw.ActionRow(title="Link with Your Phone", activatable=True,
                            subtitle="Scan a code once with WhatsApp on your phone, as you would for WhatsApp Web. "
                                     "Works at any time, with nothing else to keep open.")
        row.set_action_name("win.whatsapp-link")
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        lb.append(row)
        self.items_box.append(lb)

    def fetch_whatsapp(self, manual=True):
        """Read the unread chats of every WhatsApp account (ideas_whatsapp, in Chrome with no window) and
        bring the WhatsApp list in line."""
        if self.whatsapp_busy or not self.store.module_on("whatsapp"):
            return False
        if not self.whatsapp_accounts():
            if manual:
                self._refresh_if_kind("whatsapp")
            return False
        if "whatsapp_accounts" not in self.store.settings:      # the one from before there could be several
            self._save_whatsapp_accounts(self.whatsapp_accounts())
        self.whatsapp_busy = True
        in_background(whatsapp.run, lambda res: self._whatsapp_fetched(res, manual))
        self._refresh_if_kind("whatsapp")
        return False

    def _whatsapp_fetched(self, res, manual):
        self.whatsapp_busy = False
        if self._closed:
            return
        if not isinstance(res, dict):
            res = {"ok": False, "error": str(res) or "Couldn't read WhatsApp"}
        read = [r for r in res.get("read") or () if isinstance(r, dict)]
        self.whatsapp_errors = {r["id"]: r for r in read if not r.get("ok")}
        self.whatsapp_error = "" if res.get("ok") or self.whatsapp_errors else str(res.get("error") or "Couldn't read WhatsApp")
        numbers = {r["id"]: r["number"] for r in read if r.get("ok") and r.get("number")}
        if any(a.number != numbers.get(a.id, a.number) for a in self.whatsapp_accounts()):
            self._save_whatsapp_accounts([dict(a.as_dict(), number=numbers.get(a.id, a.number))
                                          for a in self.whatsapp_accounts()])
        if not res.get("ok"):
            if manual:
                self.toast(str(res.get("error") or "Couldn't read WhatsApp"))
            self._refresh_if_kind("whatsapp")
            return
        out = self.store.sync_whatsapp(res.get("chats") or [], unread_in=[r["id"] for r in read if r.get("ok")])
        new = len(out["added"]) + len(out["reopened"])
        missed = [r["name"] for r in read if not r.get("ok")]
        if new:
            self.toast(f"{plural(new, 'chat')} with new messages in WhatsApp")
        elif manual and missed:
            self.toast(f"{', '.join(missed)} couldn't be read")
        elif manual:
            n = sum(1 for it in self.store.items if it.get("whatsapp_chat") and not it["done"])
            self.toast(f"{plural(n, 'unread chat')} in WhatsApp" if n else "No unread chats in WhatsApp")
        self._refresh_if_kind("whatsapp")

    def add_package_dialog(self):
        d = Adw.AlertDialog(heading="Track a Package")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        number = Gtk.Entry(placeholder_text="Tracking number", activates_default=True)
        name = Gtk.Entry(placeholder_text="What's in it (optional)", activates_default=True)
        keys = list(track.CARRIERS)
        carrier = Gtk.DropDown.new_from_strings([track.CARRIERS[k]["name"] for k in keys])
        carrier.set_selected(keys.index("other"))
        state = {"picked": False, "auto": False}
        hint = Gtk.Label(css_classes=["dim-label", "caption"], wrap=True)

        def sync_hint():
            k = keys[carrier.get_selected()]
            hint.set_label("Ideas checks its status every half hour." if k in track.LIVE else
                           f"{track.carrier_name(k)} status opens on its website.")

        def on_number(e):
            found = track.detect_carrier(e.get_text())
            d.set_response_enabled("ok", bool(track.normalize(e.get_text())))
            if found and not state["picked"]:
                state["auto"] = True
                carrier.set_selected(keys.index(found))
                state["auto"] = False

        def on_carrier(*_):
            if not state["auto"]:
                state["picked"] = True
            sync_hint()
        number.connect("changed", on_number)
        carrier.connect("notify::selected", on_carrier)
        sync_hint()
        for w in (number, name, carrier, hint):
            box.append(w)
        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Track")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.set_response_enabled("ok", False)

        def done(_d, resp):
            if resp == "ok" and track.normalize(number.get_text()):
                self.track_package(number.get_text(), name.get_text(), keys[carrier.get_selected()])
        d.connect("response", done)
        d.present(self)
        number.grab_focus()

    # -- wallet lock

    def _wallet_locked(self):
        return self.store.wallet_has_password() and not self.wallet_open

    def _build_lock_page(self):
        self.lock_entry = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Password", hexpand=True,
                                            activates_default=False)
        self.lock_entry.connect("activate", lambda *_: self.unlock_wallet())
        self.lock_entry.connect("changed", lambda e: e.remove_css_class("error"))
        go = Gtk.Button(label="Unlock", css_classes=["suggested-action"])
        go.connect("clicked", lambda *_: self.unlock_wallet())
        row = Gtk.Box(spacing=8)
        row.append(self.lock_entry)
        row.append(go)
        return Adw.StatusPage(icon_name="system-lock-screen-symbolic", title="Wallet Is Locked", vexpand=True,
                              description="Type the password to see your income and spending.",
                              child=Adw.Clamp(maximum_size=320, child=row))

    def unlock_wallet(self):
        if self.store.check_wallet_password(self.lock_entry.get_text()):
            self.wallet_open = True
            self.lock_entry.set_text("")
            self.refresh(scroll_top=True)
            self.quick_entry.grab_focus()
        else:
            self.lock_entry.add_css_class("error")
            self.lock_entry.select_region(0, -1)
            self.lock_entry.grab_focus()

    def lock_wallet(self):
        self.wallet_open = False
        if self.search_bar.get_search_mode():
            self.search_bar.set_search_mode(False)
        self.refresh()

    def wallet_password_dialog(self, remove=False):
        """Set, change or (remove=True) take off the Wallet's password.  Changing or removing it asks for
        the current one first."""
        has = self.store.wallet_has_password()
        if remove and not has:
            return
        d = Adw.AlertDialog(heading="Remove the Password?" if remove else "Change Password" if has
                            else "Lock the Wallet",
                            body="The Wallet will open without asking." if remove else
                            "The Wallet will ask for this password each time you open it. "
                            "There's no way to get it back if you forget it.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        current = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Current password", activates_default=True)
        new = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="New password", activates_default=True)
        again = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="New password again", activates_default=True)
        fields = ([current] if has else []) + ([] if remove else [new, again])
        for w in fields:
            box.append(w)
        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Remove" if remove else "Set Password")
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if remove
                                  else Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")

        def sync(*_):
            ok = (not has or current.get_text()) and (remove or (new.get_text() and new.get_text() == again.get_text()))
            d.set_response_enabled("ok", bool(ok))
        for w in fields:
            w.connect("changed", sync)
        sync()

        def done(_d, resp):
            if resp != "ok":
                return
            if has and not self.store.check_wallet_password(current.get_text()):
                self.toast("That isn't the current password")
                return
            self.store.set_wallet_password(None if remove else new.get_text())
            if not has:
                self.wallet_open = True             # you just typed it; it locks when you leave the Wallet
            self.toast("Password removed" if remove else "Password changed" if has else
                       "Password set. The Wallet locks when you leave it")
            self.refresh()
        d.connect("response", done)
        d.present(self)
        fields[0].grab_focus()

    # -- list operations

    def edit_list_dialog(self, list_id):
        lst = self.store.get_list(list_id) if list_id else None
        d = Adw.AlertDialog(heading="Edit List" if lst else "New List")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        entry = Gtk.Entry(text=lst["name"] if lst else "", placeholder_text="List name", activates_default=True)
        if lst and lst.get("kind"):
            entry.set_sensitive(False)
            entry.set_tooltip_text("This list is built in, so it keeps its name")
        box.append(entry)
        chosen = {"color": lst["color"] if lst else core.COLOR_NAMES[len(self.store.lists) % len(core.COLOR_NAMES)],
                  "folder": lst.get("folder") if lst else None}
        box.append(color_picker(chosen["color"], lambda c: chosen.__setitem__("color", c)))

        # Optional project folder: its to-dos can then be sent to Claude Code.
        fbox = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        fbtn = Gtk.Button(css_classes=["pill"])
        fclear = Gtk.Button(icon_name="edit-clear-symbolic", css_classes=["flat", "circular"],
                            tooltip_text="Unlink folder", valign=Gtk.Align.CENTER)
        fbox.append(fbtn)
        fbox.append(fclear)

        def sync_folder():
            f = chosen["folder"]
            fbtn.set_child(Adw.ButtonContent(icon_name="folder-symbolic",
                                             label=(os.path.basename(f.rstrip(os.sep)) or f) if f else "Link a Folder…"))
            fbtn.set_tooltip_text(core.short_path(f) if f else
                                  "Link a project folder to send this list's to-dos to Claude Code")
            fclear.set_visible(bool(f))

        def pick(*_):
            fd = Gtk.FileDialog(title="Choose the Project Folder", modal=True)
            if chosen["folder"] and os.path.isdir(chosen["folder"]):
                fd.set_initial_folder(Gio.File.new_for_path(chosen["folder"]))

            def picked(dlg, res):
                try:
                    f = dlg.select_folder_finish(res)
                except GLib.Error:
                    return
                if f and f.get_path():
                    chosen["folder"] = f.get_path()
                    sync_folder()
            fd.select_folder(self, None, picked)
        fbtn.connect("clicked", pick)
        fclear.connect("clicked", lambda *_: (chosen.__setitem__("folder", None), sync_folder()))
        sync_folder()
        box.append(fbox)

        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Save" if lst else "Create")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.set_response_enabled("ok", bool(entry.get_text().strip()))
        entry.connect("changed", lambda e: d.set_response_enabled("ok", bool(e.get_text().strip())))

        def done(_d, resp):
            name = entry.get_text().strip()
            if resp != "ok" or not name:
                return
            if lst:
                self.store.update_list(lst["id"], name=name, color=chosen["color"], folder=chosen["folder"])
            else:
                new = self.store.add_list(name, chosen["color"], chosen["folder"])
                self.list_id = new["id"]
                self.refresh(scroll_top=True)
                self.split.set_show_content(True)
        d.connect("response", done)
        d.present(self)
        entry.grab_focus()

    def delete_list(self, list_id):
        lst = self.store.get_list(list_id)
        if not lst:
            return
        if lst.get("kind"):
            self.toast(f"{lst['name']} is built in and can't be deleted")
            return
        if len(self.store.shown_lists) <= 1:
            self.toast("You need at least one list")
            return
        n = sum(1 for it in self.store.items if it["list_id"] == list_id)
        d = Adw.AlertDialog(heading=f"Delete “{lst['name']}”?",
                            body=f"This also deletes its {plural(n, 'to-do')}." if n else "The list is empty.")
        d.add_response("cancel", "Cancel")
        d.add_response("delete", "Delete")
        d.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, resp):
            if resp != "delete":
                return
            saved = self.store.delete_list(list_id)
            if saved:
                self.toast(f"Deleted “{lst['name']}”", lambda: self.store.restore_list(saved))
        d.connect("response", done)
        d.present(self)


# ===================================================================== dialogs


def dialog_frame(dialog):
    """Header bar with Done, and a body that is as tall as its contents (it only scrolls if it must)."""
    tv = Adw.ToolbarView()
    hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
    done_btn = Gtk.Button(label="Done", css_classes=["suggested-action"])
    done_btn.connect("clicked", lambda *_: dialog.close())
    hb.pack_end(done_btn)
    tv.add_top_bar(hb)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=6, margin_bottom=18,
                   margin_start=18, margin_end=18)
    tv.set_content(Gtk.ScrolledWindow(child=body, propagate_natural_height=True,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER))
    dialog.set_child(tv)
    dialog.set_default_widget(done_btn)
    return tv, body


# ===================================================================== package details


class PackageDialog(Adw.Dialog):
    def __init__(self, win, p):
        super().__init__(title="Package", content_width=420)
        self.win = win
        self.store = win.store
        self.pid = p["id"]
        self._deleted = False
        _tv, body = dialog_frame(self)

        g = Adw.PreferencesGroup()
        self.name_row = Adw.EntryRow(title="What's in It", text=p["name"])
        self.number_row = Adw.EntryRow(title="Tracking Number", text=p["number"])
        self.keys = list(track.CARRIERS)
        self.carrier_row = Adw.ComboRow(title="Carrier",
                                        model=Gtk.StringList.new([track.CARRIERS[k]["name"] for k in self.keys]))
        self.carrier_row.set_selected(self.keys.index(p["carrier"]) if p["carrier"] in self.keys else len(self.keys) - 1)
        for r in (self.name_row, self.number_row):
            r.connect("entry-activated", lambda *_: self.close())
        for r in (self.name_row, self.number_row, self.carrier_row):
            g.add(r)
        body.append(g)

        gs = Adw.PreferencesGroup()
        status, _cls = package_summary(p)
        sub = p.get("detail") or ""
        if p["carrier"] in track.LIVE:
            sub = " · ".join(x for x in (sub, f"checked {ago(p['checked'])}" if p.get("checked") else "") if x)
        srow = Adw.ActionRow(title=GLib.markup_escape_text(status), subtitle=GLib.markup_escape_text(sub),
                             subtitle_lines=2)
        if p["carrier"] in track.LIVE:
            again = Gtk.Button(icon_name="view-refresh-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                               tooltip_text="Check Now")
            again.connect("clicked", lambda *_: (self.close(), self.win.refresh_packages(ids=[self.pid], manual=True)))
            srow.add_suffix(again)
        web = Gtk.Button(icon_name="adw-external-link-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                         tooltip_text=f"Open on {package_site(p)[1]}'s Website")
        web.connect("clicked", lambda *_: self.win.open_package_site(self.pid))
        srow.add_suffix(web)
        gs.add(srow)
        if p.get("store") and p.get("url"):
            orow = Adw.ActionRow(title=f"{core.STORE_NAMES.get(p['store'], p['store'])} order {p.get('order') or ''}",
                                 subtitle=f"Fetched {ago(p['fetched'])}" if p.get("fetched") else "")
            ob = Gtk.Button(icon_name="adw-external-link-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                            tooltip_text="Open the Order")
            ob.connect("clicked", lambda *_: Gtk.UriLauncher.new(p["url"]).launch(self.win, None, None))
            orow.add_suffix(ob)
            gs.add(orow)
        if p["carrier"] not in track.LIVE:
            received = Adw.SwitchRow(title="Received", active=bool(p.get("received")))
            received.connect("notify::active", lambda r, _p: self.store.update_package(
                self.pid, received=r.get_active(), received_at=dt.date.today().isoformat() if r.get_active() else None))
            gs.add(received)
        for ev in (p.get("events") or [])[1:4]:          # the latest is the status above
            when = " · ".join(x for x in (ev.get("time"), ev.get("where")) if x)
            gs.add(Adw.ActionRow(title=GLib.markup_escape_text(ev.get("text") or ev.get("detail") or "Update"),
                                 subtitle=GLib.markup_escape_text(when), css_classes=["dim-label"]))
        body.append(gs)

        gx = Adw.PreferencesGroup()
        delete = Adw.ButtonRow(title="Stop Tracking", start_icon_name="user-trash-symbolic",
                               css_classes=["button", "destructive-action"])
        delete.connect("activated", self._on_delete)
        gx.add(delete)
        body.append(gx)
        self.connect("closed", self._apply)

    def _on_delete(self, *_):
        self._deleted = True
        self.close()
        self.win.delete_package(self.pid)

    def _apply(self, *_):
        p = self.store.get_package(self.pid)
        if self._deleted or not p:
            return
        changes = {"name": self.name_row.get_text().strip(),
                   "number": track.normalize(self.number_row.get_text()) or p["number"],
                   "carrier": self.keys[self.carrier_row.get_selected()]}
        changes = {k: v for k, v in changes.items() if p.get(k) != v}
        if changes:
            self.store.update_package(self.pid, **changes)
            if ("number" in changes or "carrier" in changes) and changes.get("carrier", p["carrier"]) in track.LIVE:
                self.win.refresh_packages(ids=[self.pid])


# ===================================================================== to-do details


class ItemDialog(Adw.Dialog):
    def __init__(self, win, item):
        self.is_expense = win.store.list_kind(item["list_id"]) == "wallet"
        super().__init__(title="Entry" if self.is_expense else "Details",
                         content_width=480 if core.chat_messages(item) else 420)
        self.win = win
        self.store = win.store
        self.item_id = item["id"]
        self._deleted = False
        tv, body = dialog_frame(self)

        g = Adw.PreferencesGroup()
        self.title_row = Adw.EntryRow(title="Title", text=item["title"])
        self.title_row.connect("entry-activated", lambda *_: self.close())
        g.add(self.title_row)
        self.flow_row = Adw.ComboRow(title="Type", model=Gtk.StringList.new(["Spent", "Income"]),
                                     visible=self.is_expense)
        self.flow_row.set_selected(1 if item.get("income") else 0)
        g.add(self.flow_row)
        self.amount_row = Adw.EntryRow(title="Amount", input_purpose=Gtk.InputPurpose.NUMBER,
                                       text=f"{item['amount']:.2f}" if item.get("amount") is not None else "")
        self.amount_row.set_visible(self.is_expense)
        self.amount_row.connect("entry-activated", lambda *_: self.close())
        g.add(self.amount_row)
        # The lists in the sidebar, and the to-do's own list even if its module is off.
        self.list_choices = [lst for lst in self.store.lists
                      if self.store.list_shown(lst["id"]) or lst["id"] == item["list_id"]]
        self.list_row = Adw.ComboRow(title="List", model=Gtk.StringList.new([lst["name"] for lst in self.list_choices]),
                                     visible=not self.is_expense)
        ids = [lst["id"] for lst in self.list_choices]
        self.list_row.set_selected(ids.index(item["list_id"]) if item["list_id"] in ids else 0)
        g.add(self.list_row)
        self.priority_row = Adw.ComboRow(title="Priority", model=Gtk.StringList.new(core.PRIORITIES),
                                         visible=not self.is_expense)
        self.priority_row.set_selected(item["priority"])
        g.add(self.priority_row)
        # The list's groups (they're made on the phone page), when it has any.
        self.groups = self.store.list_groups(item["list_id"])
        self.group_row = Adw.ComboRow(title="Group", model=Gtk.StringList.new(["None"] + [x["name"] for x in self.groups]),
                                      visible=bool(self.groups) and not self.is_expense)
        gids = [x["id"] for x in self.groups]
        current = self.store.item_group(item)
        self.group_row.set_selected(gids.index(current) + 1 if current in gids else 0)
        self.list_row.connect("notify::selected", lambda *_: self.group_row.set_visible(
            bool(self.groups) and self._selected_list()["id"] == item["list_id"]))
        g.add(self.group_row)
        body.append(g)

        # An unread Teams or WhatsApp chat: its messages as a conversation, in place of the notes.
        convo = core.chat_messages(item)
        if convo:
            where = "WhatsApp" if core.chat_kind(item) == "whatsapp" else "Teams"
            body.append(self._conversation(convo, item.get("unread") or len(convo), where))
            if item.get("teams_kind") != "channel":         # a channel's posts are answered in their thread, in Teams
                body.append(self._reply_box(item, where))

        # Notes, with the images under them (to-dos only).
        gn = Adw.PreferencesGroup(title="Notes", visible=not self.is_expense and not convo)
        add_img = Gtk.Button(icon_name="insert-image-symbolic", css_classes=["flat"], valign=Gtk.Align.CENTER,
                             tooltip_text="Add Images… (or paste with Ctrl+V, or drop them here)")
        add_img.connect("clicked", self._pick_images)
        gn.set_header_suffix(add_img)
        self.notes = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, css_classes=["notes-view"], accepts_tab=False)
        self.notes.get_buffer().set_text(item["notes"])
        self.notes.set_size_request(-1, 64)
        gn.add(Gtk.Frame(child=self.notes, css_classes=["card", "notes-frame"]))
        self.images_flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=8, row_spacing=8,
                                       max_children_per_line=4, min_children_per_line=2, homogeneous=True,
                                       margin_top=8)
        gn.add(self.images_flow)
        body.append(gn)
        if not self.is_expense:
            tv.add_controller(image_drop_target(lambda v, x, y: bool(self.attach(import_value(self.store, v))) or True))

        self.claude_group = Adw.PreferencesGroup()
        for key in win.app.agents:
            agent_row = Adw.ButtonRow(title=f"Send to {AGENTS[key]['name']}", start_icon_name=AGENTS[key]["icon"])
            agent_row.connect("activated", self._on_agent, key)
            self.claude_group.add(agent_row)
        body.append(self.claude_group)
        self.list_row.connect("notify::selected", lambda *_: self._sync_claude())

        if item.get("url"):
            gw = Adw.PreferencesGroup()
            web = Adw.ButtonRow(title=web_label(item), end_icon_name="adw-external-link-symbolic")
            web.connect("activated", lambda *_: self.win.open_item_page(self.item_id))
            gw.add(web)
            body.append(gw)

        gx = Adw.PreferencesGroup()
        delete = Adw.ButtonRow(title="Delete Entry" if self.is_expense else "Delete To-do",
                               start_icon_name="user-trash-symbolic",
                               css_classes=["button", "destructive-action"])
        delete.connect("activated", self._on_delete)
        gx.add(delete)
        body.append(gx)

        self._refresh_images()
        self._sync_claude()
        self.connect("closed", self._apply)

    # -- a Teams or WhatsApp conversation

    def _conversation(self, messages, unread, where="Teams"):
        """The unread messages of a chat as a conversation: each sender's run of messages under
        their avatar and name, a bubble per message, a reply's quote on top of it, and a line where the
        day changes."""
        group = Adw.PreferencesGroup(title=f"{unread} Unread", description=f"Not marked as read in {where}")
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=2, margin_bottom=2)
        run_box, run_from, run_day, day = None, None, None, None
        for m in messages:
            when = m.get("time") or ""
            m_day = when[:10]
            if m_day and m_day != day:
                day = m_day
                d = dt.date.fromisoformat(day)
                text = "Today" if d == dt.date.today() else \
                    "Yesterday" if d == dt.date.today() - dt.timedelta(days=1) else day_label(day)
                col.append(Gtk.Label(label=text, css_classes=["dim-label", "convo-day"], halign=Gtk.Align.CENTER))
                run_from = None
            who = m.get("from") or "Someone"
            clock = f"{dt.datetime.fromisoformat(when):%-I:%M %p}" if len(when) >= 16 else ""
            if who != run_from or run_day != day:
                run_from, run_day = who, day
                row = Gtk.Box(spacing=10)
                row.append(Adw.Avatar(size=32, text=who, show_initials=True, valign=Gtk.Align.START))
                run_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
                head = Gtk.Box(spacing=8)
                head.append(Gtk.Label(label=who, xalign=0, css_classes=["convo-name"],
                                      ellipsize=Pango.EllipsizeMode.END))
                if clock:
                    head.append(Gtk.Label(label=clock, css_classes=["dim-label", "convo-time"]))
                run_box.append(head)
                row.append(run_box)
                col.append(row)
                first = True
            else:
                first = False
            bubble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.START, margin_end=28,
                             css_classes=["convo-bubble"] + ([] if first else ["follow"]),
                             tooltip_text=None if first or not clock else clock)
            q = m.get("quote")
            if q:
                qb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, css_classes=["convo-quote"])
                if q.get("from"):
                    qb.append(Gtk.Label(label=q["from"], xalign=0, css_classes=["convo-name", "dim-label"]))
                if q.get("text"):
                    qb.append(Gtk.Label(label=q["text"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                        lines=3, ellipsize=Pango.EllipsizeMode.END, css_classes=["dim-label"],
                                        max_width_chars=48))
                bubble.append(qb)
            bubble.append(Gtk.Label(label=m.get("text") or "", xalign=0, wrap=True, selectable=True,
                                    wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=48))
            run_box.append(bubble)
        scroller = Gtk.ScrolledWindow(child=col, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      propagate_natural_height=True, max_content_height=440)
        group.add(scroller)
        return group

    # -- answering a Teams or WhatsApp chat

    def _reply_box(self, item, where):
        """Under a chat's messages: what you last answered from Ideas, and a box to answer in.  Sending
        doesn't mark the chat as read."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.reply_busy = False
        self.reply_said = Gtk.Label(xalign=1, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                                    halign=Gtk.Align.END, css_classes=["convo-bubble", "convo-mine"], visible=False)
        self.reply_when = Gtk.Label(xalign=1, css_classes=["dim-label", "convo-time"], visible=False)
        self._show_reply(item.get("chat_reply"))
        row = Gtk.Box(spacing=6)
        self.reply_entry = Gtk.Entry(placeholder_text=f"Reply in {where}", hexpand=True, max_length=4000)
        self.reply_entry.update_property([Gtk.AccessibleProperty.LABEL], [f"Reply in {where}"])
        self.reply_spin = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self.reply_btn = Gtk.Button(label="Send", css_classes=["suggested-action"],
                                    tooltip_text=f"Send it in {where}. The chat stays unread")
        self.reply_note = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"], visible=False)
        self.reply_entry.connect("activate", lambda *_: self._send_reply(where))
        self.reply_btn.connect("clicked", lambda *_: self._send_reply(where))
        for w in (self.reply_entry, self.reply_spin, self.reply_btn):
            row.append(w)
        for w in (self.reply_said, self.reply_when, row, self.reply_note):
            box.append(w)
        return box

    def _show_reply(self, reply):
        text = (reply or {}).get("text") or ""
        self.reply_said.set_label(text)
        self.reply_said.set_visible(bool(text))
        when = (reply or {}).get("time") or ""
        self.reply_when.set_label(f"You answered {time_label(when) or ''}".strip() if text else "")
        self.reply_when.set_visible(bool(text))

    def _send_reply(self, where):
        text = self.reply_entry.get_text().strip()
        item = self.win.store.get_item(self.item_id)
        kind = core.chat_kind(item) if item else None
        if not text or self.reply_busy or not kind:
            return
        chat, item_id, win = item[f"{kind}_chat"], self.item_id, self.win
        self.reply_busy = True
        for w in (self.reply_entry, self.reply_btn):
            w.set_sensitive(False)
        self.reply_spin.set_visible(True)
        self.reply_note.remove_css_class("error")
        self.reply_note.set_label("Sending…")
        self.reply_note.set_visible(True)
        if kind == "whatsapp":
            work = lambda: whatsapp.run_send(chat, text)                     # noqa: E731
        else:
            account = win.store.settings.get("teams_account")
            work = lambda: teams.run_send(chat, text, account)               # noqa: E731

        def done(res):
            ok = isinstance(res, dict) and res.get("ok") and res.get("sent")
            if ok:
                win.store.set_chat_reply(item_id, text)       # kept even if this was closed meanwhile
                win.toast(f"Sent in {where}")
            self.reply_busy = False
            with contextlib.suppress(Exception):
                for w in (self.reply_entry, self.reply_btn):
                    w.set_sensitive(True)
                self.reply_spin.set_visible(False)
                if ok:
                    self.reply_entry.set_text("")
                    self.reply_note.set_visible(False)
                    self._show_reply((win.store.get_item(item_id) or {}).get("chat_reply"))
                else:
                    self.reply_note.add_css_class("error")
                    self.reply_note.set_label(str(res.get("error") if isinstance(res, dict) else res) or "It wasn't sent")
        in_background(work, done)

    # -- images

    def attach(self, names):
        if names:
            self.store.add_images(self.item_id, names)
            self._refresh_images()
        else:
            self.win.toast("No image found to attach")
        return names

    def _refresh_images(self):
        flow = self.images_flow
        while flow.get_first_child():
            flow.remove(flow.get_first_child())
        item = self.store.get_item(self.item_id)
        names = item["images"] if item else []
        for n in names:
            path = self.store.image_path(n)
            tile = Gtk.Button(css_classes=["flat", "image-tile"], tooltip_text="Open image",
                              child=thumb_picture(path, 96))
            tile.connect("clicked", lambda *_a, p=path: open_image(p, self.win))
            overlay = Gtk.Overlay(child=tile)
            rm = Gtk.Button(icon_name="window-close-symbolic", css_classes=["osd", "circular", "image-remove"],
                            halign=Gtk.Align.END, valign=Gtk.Align.START, tooltip_text="Remove image")
            rm.connect("clicked", lambda *_a, name=n: self._remove_image(name))
            overlay.add_overlay(rm)
            flow.append(overlay)
        flow.set_visible(bool(names))

    def _remove_image(self, name):
        self.store.remove_image(self.item_id, name)
        self._refresh_images()

    def _pick_images(self, *_):
        filt = Gtk.FileFilter(name="Images")
        filt.add_pixbuf_formats()
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        fd = Gtk.FileDialog(title="Add Images", filters=filters, default_filter=filt)

        def picked(dlg, res):
            try:
                files = dlg.open_multiple_finish(res)
            except GLib.Error:
                return
            self.attach([n for n in (import_image_file(self.store, files.get_item(i))
                                     for i in range(files.get_n_items())) if n])
        fd.open_multiple(self.win, None, picked)

    # -- Claude Code

    def _selected_list(self):
        return self.list_choices[min(self.list_row.get_selected(), len(self.list_choices) - 1)]

    def _sync_claude(self):
        lst = self._selected_list()
        self.claude_group.set_visible(bool(lst.get("folder")) and bool(self.win.app.agents) and not self.is_expense)

    def _on_agent(self, _row, agent):
        self.close()        # saves edits first, so the agent gets the latest text
        self.win.send_to_agent([self.item_id], agent=agent)

    # -- save

    def _on_delete(self, *_):
        self._deleted = True
        self.close()
        self.win.delete_item(self.item_id)

    def _apply(self, *_):
        if self._deleted:
            return
        item = self.store.get_item(self.item_id)
        if not item:
            return
        buf = self.notes.get_buffer()
        changes = {
            "title": self.title_row.get_text().strip() or item["title"],
            "notes": buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).rstrip(),
            "list_id": self._selected_list()["id"],
            "priority": self.priority_row.get_selected(),
        }
        if self.is_expense:
            changes["income"] = self.flow_row.get_selected() == 1
            _t, amount, sign = core.parse_money(self.amount_row.get_text())
            if amount is not None:
                changes["amount"] = amount
                if sign is not None:
                    changes["income"] = sign
        changes = {k: v for k, v in changes.items() if item.get(k) != v}
        if changes:
            self.store.update_item(self.item_id, **changes)
        if self.groups and "list_id" not in changes:         # into another group: at the end of it
            chosen = self.group_row.get_selected()
            group = self.groups[chosen - 1]["id"] if 0 < chosen <= len(self.groups) else None
            if group != self.store.item_group(item):
                self.store.place_item(self.item_id, group)


# ===================================================================== WhatsApp: linking


class WhatsAppLinkDialog(Adw.Dialog):
    """Make Ideas one of your linked devices: the code WhatsApp Web offers (read by ideas_whatsapp --link in
    its hidden browser), drawn here for your phone to scan.  Closing it stops the linking."""

    def __init__(self, win, acct, new=True):
        super().__init__(title="Link WhatsApp", content_width=420)
        self.win = win
        self.acct = acct            # the account as it's kept (ideas_whatsapp.new_account)
        self.new = new              # not one of your accounts yet: it becomes one when it's linked
        self.proc = None
        self.gone = False
        self.linked = False
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        hb.pack_start(cancel)
        tv.add_top_bar(hb)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=6, margin_bottom=18,
                       margin_start=18, margin_end=18)
        tv.set_content(body)
        self.set_child(tv)
        self.qr = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, halign=Gtk.Align.CENTER,
                              width_request=264, height_request=264, css_classes=["card"], visible=False)
        self.qr.update_property([Gtk.AccessibleProperty.LABEL], ["Code to scan with WhatsApp on your phone"])
        self.spin = Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER, margin_top=24,
                                margin_bottom=24)
        self.status = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, css_classes=["heading"])
        self.steps = Gtk.Label(wrap=True, xalign=0, css_classes=["dim-label"],
                               label="On your phone, open WhatsApp, go to Settings (or the ⋮ menu), then Linked "
                                     "Devices, tap Link a Device and point the phone at this code.\n\n"
                                     "Ideas becomes one of your linked devices, in a hidden browser of its own. "
                                     "No chat is opened and nothing is marked as read; it sends only what you "
                                     "write as a reply.")
        self.again = Gtk.Button(label="Try Again", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"],
                                visible=False)
        self.again.connect("clicked", lambda *_: self._start())
        for w in (self.qr, self.spin, self.status, self.again, self.steps):
            body.append(w)
        self.connect("closed", self._on_closed)
        self._start()

    def _start(self):
        self.again.set_visible(False)
        self.qr.set_visible(False)
        self.spin.set_visible(True)
        self.steps.set_visible(True)
        self.status.set_label("Opening WhatsApp…" if orders.runtime_ready()
                              else "Setting up. This happens once and takes about a minute…")

        def run():
            last = None
            try:
                proc = self.proc = whatsapp.start_link(self.acct)
                if self.gone:
                    self._stop(proc)
                for line in proc.stdout:
                    try:
                        last = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(last, dict):
                        GLib.idle_add(self._said, last)
                orders.CHILDREN.discard(proc)
            except Exception as e:      # noqa: BLE001 — say it in the dialog
                last = {"linked": False, "error": str(e) or "WhatsApp couldn't be opened"}
                GLib.idle_add(self._said, last)
            if not isinstance(last, dict) or "linked" not in last:
                GLib.idle_add(self._said, {"linked": False, "error": "WhatsApp closed before it was linked."})
        threading.Thread(target=run, daemon=True).start()

    def _said(self, m):
        if self.gone or self.linked:
            return False
        if m.get("qr"):
            self.qr.set_paintable(qr_texture(m["qr"], scale=4, border=3))
            self.qr.set_visible(True)
            self.spin.set_visible(False)
            self.status.set_label("Scan this with WhatsApp on your phone")
        elif m.get("linking"):
            self.qr.set_visible(False)
            self.spin.set_visible(True)
            self.steps.set_visible(False)       # nothing left to scan
            self.status.set_label("Linked. Bringing your chats over…\nThis can take a minute the first time.")
        elif m.get("linked"):
            self.linked = True
            self.close()
            self.win.whatsapp_was_linked(self.acct, self.new, str(m.get("name") or ""), str(m.get("number") or ""))
        elif "linked" in m:
            self.qr.set_visible(False)
            self.spin.set_visible(False)
            self.status.set_label(str(m.get("error") or "WhatsApp couldn't be linked."))
            self.again.set_visible(True)
        return False

    @staticmethod
    def _stop(proc):
        """End the linking: it stops by itself when its input closes (and closes its browser properly);
        if it hasn't a while later, it's ended."""
        with contextlib.suppress(OSError, ValueError):
            proc.stdin.close()

        def end():
            if proc.poll() is None:
                orders._stop(proc)
            return False
        GLib.timeout_add_seconds(15, end)

    def _on_closed(self, *_):
        self.gone = True
        proc = self.proc
        if proc:
            self._stop(proc)
        if self.new and not self.linked:        # it never became an account: its half-made profile goes
            profile = self.acct["profile"]

            def tidy():
                if proc:
                    with contextlib.suppress(Exception):
                        proc.wait(timeout=20)
                whatsapp.forget_profile(profile)
            threading.Thread(target=tidy, daemon=True).start()


# ===================================================================== Remote Access


def qr_texture(text, scale=6, border=4):
    """The QR code for `text`, black on white (also in dark mode, so every camera reads it)."""
    m = qr.encode(text)
    n = len(m)
    rows = bytearray()
    for y in range(-border, n + border):
        line = bytearray()
        for x in range(-border, n + border):
            dark = 0 <= x < n and 0 <= y < n and m[y][x]
            line += (b"\x00\x00\x00" if dark else b"\xff\xff\xff") * scale
        rows += bytes(line) * scale
    size = (n + 2 * border) * scale
    return Gdk.MemoryTexture.new(size, size, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(bytes(rows)), size * 3)


def seen_label(ts):
    if not ts:
        return ""
    minutes = (dt.datetime.now().timestamp() - ts) / 60
    if minutes < 2:
        return "Active now"
    return "Last active " + (ago(dt.datetime.fromtimestamp(ts).isoformat(timespec="seconds")) or "a while ago")


class RemoteDialog(Adw.Dialog):
    """Remote Access: turn it on, link a phone by scanning a QR code, see and unlink linked devices.

    While this is open (and Remote Access is ready) a pairing code is open; it changes every minute and
    stops working when the dialog closes, like WhatsApp's Linked Devices.
    """

    REFRESH = 2             # seconds between looks at the service
    CODE_EVERY = 60         # seconds a pairing code is shown before a new one replaces it

    def __init__(self, win):
        super().__init__(title="Remote Access", content_width=460)
        self.win = win
        self.app = win.app
        self.store = win.store
        self.code = None
        self.code_at = 0
        self.code_url = None
        self.known = {d["id"] for d in remote.devices()}
        tv, body = dialog_frame(self)
        self.set_child(None)
        self.toasts = Adw.ToastOverlay(child=tv)
        self.set_child(self.toasts)

        intro = Gtk.Label(wrap=True, xalign=0, css_classes=["dim-label"],
                          label="Your lists and your coding agents on your phone, wherever you are. "
                                "Scan the code below with your phone's camera to link it.")
        body.append(intro)

        g = Adw.PreferencesGroup()
        self.switch = Adw.SwitchRow(title="Remote Access", active=bool(self.store.settings.get("remote")))
        self.switch.connect("notify::active", self._on_switch)
        g.add(self.switch)
        self.cf_row = Adw.ActionRow(title="Cloudflare", subtitle_selectable=True)
        self.cf_row.add_prefix(Gtk.Image(icon_name="network-server-symbolic"))
        self.cf_spin = Gtk.Spinner(valign=Gtk.Align.CENTER, visible=False)
        self.cf_row.add_suffix(self.cf_spin)
        self.cf_btn = Gtk.Button(label="Set Up", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.cf_btn.connect("clicked", self._set_up_cloudflare)
        self.cf_row.add_suffix(self.cf_btn)
        g.add(self.cf_row)
        self.cf_busy = None             # what the one-click setup is doing, while it runs
        self.hook_row = Adw.SwitchRow(title="Claude in Any Terminal", active=remote.terminal_hook_on(),
                                      subtitle="Claude Code you start in a terminal runs inside tmux, so your phone "
                                               "can show its terminal screen too (new terminal windows)")
        self.hook_row.connect("notify::active", self._on_hook)
        g.add(self.hook_row)
        self.status_row = Adw.ActionRow(title="Off", subtitle_selectable=True)
        self.status_icon = Gtk.Image(icon_name="network-offline-symbolic")
        self.status_row.add_prefix(self.status_icon)
        self.copy_btn = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                                   tooltip_text="Copy Address")
        self.copy_btn.connect("clicked", self._copy_address)
        self.status_row.add_suffix(self.copy_btn)
        g.add(self.status_row)
        body.append(g)
        self.reach_note = Gtk.Label(wrap=True, xalign=0, css_classes=["caption", "warning"], margin_start=6,
                                    margin_end=6, selectable=True)
        body.append(self.reach_note)

        # How much of the Cloudflare plan is used: a meter for each thing the plan counts.
        self.usage_group = Adw.PreferencesGroup(title="Cloudflare Usage", visible=False)
        self.plan_row = Adw.ComboRow(title="Your Workers Plan", model=Gtk.StringList.new(["Free", "Paid"]),
                                     subtitle="What the usage is measured against")
        self.plan_row.set_selected(1 if remote.relay_settings()["plan"] == "paid" else 0)
        self.plan_row.connect("notify::selected", self._on_plan)
        self.usage_group.add(self.plan_row)
        self.usage_rows = {}            # what's counted -> (its row, its meter)
        body.append(self.usage_group)

        self.link_group = Adw.PreferencesGroup(title="Link a Device")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, halign=Gtk.Align.CENTER)
        self.qr_frame = Gtk.Frame(halign=Gtk.Align.CENTER, css_classes=["qr-frame"])
        self.qr = Gtk.Picture(can_shrink=False, halign=Gtk.Align.CENTER)
        self.qr.update_property([Gtk.AccessibleProperty.LABEL], ["QR code to link a phone"])
        self.qr_frame.set_child(self.qr)
        box.append(self.qr_frame)
        self.qr_hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=44,
                                 css_classes=["dim-label", "caption"])
        box.append(self.qr_hint)
        self.link_group.add(box)
        body.append(self.link_group)

        self.requests_group = Adw.PreferencesGroup(title="Asking to Link",
                                                   description="Allow only a phone you're holding right now.")
        self.requests_list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self.requests_group.add(self.requests_list)
        body.append(self.requests_group)
        self._requests_shown = None
        self._asking = {}           # request id -> the "Link This Phone?" question that's up for it

        self.devices_group = Adw.PreferencesGroup(title="Linked Devices")
        unlink_all = Gtk.Button(label="Unlink All", css_classes=["flat", "destructive-action"],
                                valign=Gtk.Align.CENTER)
        unlink_all.connect("clicked", self._unlink_all)
        self.devices_group.set_header_suffix(unlink_all)
        self.unlink_all_btn = unlink_all
        self.devices_list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self.devices_group.add(self.devices_list)
        body.append(self.devices_group)

        self.note = Gtk.Label(wrap=True, xalign=0, css_classes=["dim-label", "caption"])
        body.append(self.note)
        log_btn = Gtk.Button(label="Show Activity Log", css_classes=["flat"], halign=Gtk.Align.START,
                             tooltip_text="Everything linked devices did: what they typed, from where, when")
        log_btn.connect("clicked", self._open_log)
        body.append(log_btn)

        self._devices_shown = None
        self.timer = GLib.timeout_add_seconds(self.REFRESH, self._tick)
        self.connect("closed", self._on_closed)
        self._tick()

    # -- how much of the Cloudflare plan is used

    def _on_plan(self, row, _pspec):
        remote.set_relay_plan("paid" if row.get_selected() == 1 else "free")
        self._show_usage(remote.usage_report())

    def _show_usage(self, u):
        self.usage_group.set_visible(bool(u))
        if not u:
            return
        day = u["period"] == "day"
        # The day ends at midnight UTC, shown as a time here; the month is Cloudflare's (UTC) too.
        when = dt.datetime.fromtimestamp(u["resets"]).strftime("%-I:%M %p") if day else \
            dt.datetime.fromtimestamp(u["resets"], dt.timezone.utc).strftime("%-d %B")
        if u["source"] == "cloudflare":
            source = "Cloudflare's own figures"
            if u["others"]:
                source += f", with {u['others']:,} requests from your other Workers"
        else:
            source = "Counted by Ideas on this computer"
        if day:
            what = f"Starts again at {when}. Past the limit, your phone can't reach this computer until then."
        else:
            what = f"Starts again on {when} (your billing day may differ). Past what's included, Cloudflare charges."
        self.usage_group.set_description(f"{source}. {what}")
        for r in u["rows"]:
            if r["id"] not in self.usage_rows:
                row = Adw.ActionRow(title=r["name"], tooltip_text=r["about"])
                bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=110)
                row.add_suffix(bar)
                self.usage_group.add(row)
                self.usage_rows[r["id"]] = (row, bar)
            row, bar = self.usage_rows[r["id"]]
            part = r["used"] / r["limit"]
            left = f"{r['left']:,} left" if r["left"] else ("none left" if day else "over what's included")
            row.set_subtitle(f"{r['used']:,} of {r['limit']:,} {'today' if day else 'this month'}, {left}")
            bar.set_fraction(min(1.0, part))
            for name, on in (("usage-high", 0.8 <= part < 0.95), ("usage-full", part >= 0.95)):
                (bar.add_css_class if on else bar.remove_css_class)(name)

    # -- switching

    def _on_switch(self, row, _p):
        on = row.get_active()
        if bool(self.store.settings.get("remote")) == on:
            return
        self.store.set_setting("remote", on)
        if not on:
            self._drop_code()
        self.app.sync_remote(done=self._tick)
        self._tick()

    def _on_hook(self, row, _p):
        if row.get_active() == remote.terminal_hook_on():
            return
        try:
            remote.set_terminal_hook(row.get_active())
        except OSError as e:
            self.toasts.add_toast(Adw.Toast(title=f"Couldn't change it: {e}"))
            row.set_active(remote.terminal_hook_on())

    def _set_up_cloudflare(self, *_):
        """One click: sign in to Cloudflare in the browser if needed, deploy your own Worker, connect."""
        if self.cf_busy:
            return
        self.cf_busy = "Starting…"
        if not self.store.settings.get("remote"):
            self.store.set_setting("remote", True)
            self.switch.set_active(True)

        def progress(text):
            def show():
                if self.cf_busy:
                    self.cf_busy = text
                    self._tick()
            GLib.idle_add(show)

        def finished(res):
            self.cf_busy = None
            if isinstance(res, Exception):
                self.toasts.add_toast(Adw.Toast(title=str(res), timeout=0))
            else:
                self._drop_code()
                self.app.sync_remote(restart=True, done=self._tick)
                if not remote.terminal_hook_on():
                    self.hook_row.set_active(True)          # so the Claude you start yourself is reachable too
                self.toasts.add_toast(Adw.Toast(title="Cloudflare is set up", timeout=3))
            self._tick()
        in_background(lambda: remote.cloudflare_setup(progress), finished)
        self._tick()

    def _copy_address(self, *_):
        st = remote.status()
        if st["url"]:
            self.get_clipboard().set(st["url"])
            self.toasts.add_toast(Adw.Toast(title="Address copied", timeout=2))

    # -- the pairing code

    def _drop_code(self):
        if self.code:
            self.code = None
            try:
                remote.close_pairing()
            except OSError:
                pass

    def _on_closed(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self._drop_code()

    # -- what's shown

    def _tick(self):
        on = bool(self.store.settings.get("remote"))
        st = remote.status()
        tmux = bool(remote.tmux_program())
        cf_url = remote.relay_settings()["url"]
        busy = bool(self.cf_busy)
        self.cf_spin.set_visible(busy)
        self.cf_spin.set_spinning(busy)
        self.cf_btn.set_sensitive(not busy)
        self.cf_btn.set_label("Set Up Again" if cf_url else "Set Up")
        self.cf_btn.set_css_classes([] if cf_url else ["suggested-action"])
        self.cf_row.set_subtitle(self.cf_busy or cf_url or
                                 "One click: your own free Cloudflare Worker lets your phone reach this computer "
                                 "from anywhere")

        if not on:
            title, sub, icon = "Off", "Turn it on to reach your agents from your phone", "network-offline-symbolic"
        elif st["url"] and st["phase"] == "ready":
            title, sub, icon = "Ready, from anywhere", st["url"], "network-transmit-receive-symbolic"
        elif st["error"]:
            title, sub, icon = "Not running", st["error"], "dialog-warning-symbolic"
        elif not cf_url:
            title, sub, icon = "Not set up", "Press Set Up above", "dialog-information-symbolic"
        elif st["phase"] == "ready":
            title, sub, icon = "Connecting…", "", "content-loading-symbolic"
        else:
            title, sub, icon = "Starting…", "", "content-loading-symbolic"
        self.status_row.set_title(title)
        self.status_row.set_subtitle(sub)
        self.status_icon.set_from_icon_name(icon)
        self._show_usage(remote.usage_report() if cf_url else None)
        self.copy_btn.set_visible(bool(on and st["url"]))

        ready = on and bool(st["url"]) and st["phase"] == "ready"
        self.link_group.set_visible(on and bool(cf_url))
        now = dt.datetime.now().timestamp()
        if ready and (not self.code or self.code_url != st["url"] or now - self.code_at > self.CODE_EVERY):
            try:
                self.code = remote.open_pairing()
                self.code_at, self.code_url = now, st["url"]
                self.qr.set_paintable(qr_texture(remote.pairing_link(st["url"], self.code)))
            except (OSError, ValueError) as e:
                self.code = None
                self.qr_hint.set_label(f"Couldn't make a code: {e}")
        if not ready:
            self._drop_code()
            self.qr.set_paintable(None)
        self.qr_frame.set_visible(ready)
        if ready:
            hint = ("Point your phone's camera at the code and open the link, on Wi-Fi or mobile data. Or open the "
                    "address shown here on the phone and press Scan the Code. Then press Allow here, and the phone is "
                    "linked. The code works once and changes every minute.")
        elif on and st["error"]:
            hint = "The code appears once Remote Access is reachable."
        else:
            hint = "The code appears in a moment…"
        self.qr_hint.set_label(hint)

        self._show_requests()
        self._show_devices()
        notes = []
        if on and not tmux:
            notes.append("Install tmux to reach your agents: Remote Access runs the agents Ideas opens inside tmux "
                         "(sudo dnf install tmux, or sudo apt install tmux).")
        elif on:
            notes.append("Agents run inside tmux so your phone can see them, and closing their window leaves them "
                         "working: bring one back with “tmux -L ideas attach”. A Claude Code session already open in "
                         "a plain terminal window can be moved to your phone from the phone (tap it).")
        self.reach_note.set_label(st["note"] if on else "")
        self.reach_note.set_visible(bool(on and st["note"]))
        self.note.set_label(" ".join(notes))
        self.note.set_visible(bool(notes))
        return True

    def _show_requests(self):
        try:
            reqs = remote.link_requests()
        except OSError:
            reqs = []
        reqs = [r for r in reqs if r["status"] in ("pending", "approved")]
        self._ask_about(reqs)
        shown = [(r["id"], r["status"]) for r in reqs]
        self.requests_group.set_visible(bool(reqs))
        if shown == self._requests_shown:
            return
        self._requests_shown = shown
        while (child := self.requests_list.get_first_child()):
            self.requests_list.remove(child)
        for r in reqs:
            if r["status"] == "pending":
                row = Adw.ActionRow(title=r["name"], subtitle=f"From {r['ip'] or 'somewhere'} · wants to link")
                row.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
                deny = Gtk.Button(label="Deny", valign=Gtk.Align.CENTER)
                deny.connect("clicked", lambda _b, rid=r["id"]: self._answer(rid, False))
                allow = Gtk.Button(label="Allow", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
                allow.connect("clicked", lambda _b, rid=r["id"]: self._answer(rid, True))
                row.add_suffix(deny)
                row.add_suffix(allow)
            else:
                row = Adw.ActionRow(title=r["name"], subtitle="Allowed · opening on the phone…")
                row.add_prefix(Gtk.Image(icon_name="emblem-ok-symbolic"))
            self.requests_list.append(row)

    def _ask_about(self, reqs):
        """A phone that scanned the code is waiting: ask about it out loud, over everything in this dialog
        (the row under Asking to Link is easy to miss, further down)."""
        waiting = {r["id"]: r for r in reqs if r["status"] == "pending"}
        for rid in [rid for rid in self._asking if rid not in waiting]:     # answered, or it ran out
            d = self._asking.pop(rid)
            if d is not None:
                d.force_close()
        for rid, r in waiting.items():
            if rid in self._asking:
                continue
            d = Adw.AlertDialog(
                heading="Link This Phone?",
                body=f"“{r['name']}” scanned the code and is asking to link"
                     f"{' from ' + r['ip'] if r['ip'] else ''}. It will be able to see your lists and type into "
                     "your agents. Allow only a phone you're holding right now.")
            d.add_response("deny", "Deny")
            d.add_response("allow", "Allow")
            d.set_response_appearance("allow", Adw.ResponseAppearance.SUGGESTED)
            d.set_close_response("later")       # Esc: decide later, with the row under Asking to Link

            def answered(_d, response, rid=rid):
                self._asking[rid] = None        # asked once: not again while this dialog is open
                if response in ("allow", "deny"):
                    self._answer(rid, response == "allow")
            d.connect("response", answered)
            self._asking[rid] = d
            d.present(self)

    def _answer(self, rid, allow):
        try:
            if allow:
                remote.approve_request(rid)
            else:
                remote.deny_request(rid)
        except (remote.Problem, OSError) as e:
            self.toasts.add_toast(Adw.Toast(title=str(e)))
        self._requests_shown = None
        self._show_requests()

    def _open_log(self, *_):
        if not os.path.exists(remote.AUDIT):
            self.toasts.add_toast(Adw.Toast(title="Nothing has happened yet", timeout=2))
            return
        Gtk.FileLauncher.new(Gio.File.new_for_path(remote.AUDIT)).launch(self.win, None, None)

    def _unlink_all(self, *_):
        d = Adw.AlertDialog(heading="Unlink Every Device?",
                            body="None of them can reach this computer any more until you link it again.")
        d.add_response("cancel", "Cancel")
        d.add_response("unlink", "Unlink All")
        d.set_response_appearance("unlink", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, resp):
            if resp == "unlink":
                remote.unlink_all()
                self._devices_shown = None
                self._show_devices()
        d.connect("response", done)
        d.present(self)

    def _show_devices(self):
        devs = remote.devices()
        shown = [(d["id"], d["name"], seen_label(d["seen"]), d["ip"]) for d in devs]
        self.unlink_all_btn.set_visible(len(devs) > 1)
        if shown == self._devices_shown:
            return
        new = [d for d in devs if d["id"] not in self.known]
        self.known |= {d["id"] for d in devs}
        if new:
            self.code = None        # that code is used up: show a fresh one for another device
        self._devices_shown = shown
        while (child := self.devices_list.get_first_child()):
            self.devices_list.remove(child)
        if not devs:
            self.devices_list.append(Adw.ActionRow(title="No devices linked yet", css_classes=["dim-label"]))
        for d in devs:
            seen = seen_label(d["seen"]) or "Not connected yet"
            row = Adw.ActionRow(title=d["name"] or "Phone",
                                subtitle=f"{seen} · from {d['ip']}" if d["seen"] and d["ip"] else seen)
            row.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
            btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                             tooltip_text="Unlink")
            btn.connect("clicked", lambda _b, dev=d: self._unlink(dev))
            row.add_suffix(btn)
            self.devices_list.append(row)

    def _unlink(self, dev):
        try:
            remote.unlink(dev["id"])
        except OSError as e:
            self.toasts.add_toast(Adw.Toast(title=f"Couldn't unlink it: {e}"))
            return
        self._devices_shown = None
        self._show_devices()
        self.toasts.add_toast(Adw.Toast(title=f"Unlinked {dev['name']}. It can't reach this computer any more.",
                                        timeout=3))


def main():
    return IdeasApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
