"""Data and storage for the to-do lists.  No GTK in here, so it can be tested alone."""

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import uuid

import ideas_track as track

PRIORITIES = ["None", "Low", "Medium", "High"]

COLORS = [
    ("blue", "#3584e4"),
    ("green", "#2ec27e"),
    ("yellow", "#e5a50a"),
    ("orange", "#ff7800"),
    ("red", "#e01b24"),
    ("pink", "#d6409f"),
    ("purple", "#9141ac"),
    ("brown", "#986a44"),
    ("slate", "#6f8396"),
]
COLOR_NAMES = [c[0] for c in COLORS]

DEFAULT_SETTINGS = {
    "show_completed": False,
    "agent": "claude",        # the agent picked in the header: opened there, and the one to-dos show a button for
    "modules_off": [],        # built-in list kinds turned off in Preferences: hidden, but their data is kept
    "modules_on": [],         # opt-in list kinds (OPT_IN_MODULES) turned on in Preferences
}

ITEM_DEFAULTS = {
    "title": "",
    "notes": "",
    "list_id": None,
    "priority": 0,
    "done": False,
    "completed_at": None,
    "created": None,
    "claude_sent_at": None,   # last time it was sent to Claude Code
    "claude_run": None,       # id of the Claude Code session working on it; cleared when that finishes
    "agent": None,            # which coding agent it was last sent to ("claude", "codex", "openrouter")
    "images": (),             # file names in Store.images_dir (always replaced, never mutated)
    "amount": None,           # Wallet: how much (always positive)
    "income": False,          # Wallet: money that came in rather than money spent
    "spent_on": None,         # Wallet: the day it happened (YYYY-MM-DD); the day it was added if unset
    # Filled for a to-do fetched from Canvas (ideas_canvas):
    "canvas_id": None,        # "<kind>:<Canvas id>", the same on every fetch
    "canvas_kind": "",        # Assignment, Quiz, Discussion, ...
    "course": "",             # the course it's for
    "due": None,              # when it's due, local time (YYYY-MM-DDTHH:MM)
    "url": "",                # its page: in Canvas, a Teams chat's newest unread message, a Marketplace chat
    # Filled for an unread Teams chat (ideas_teams):
    "teams_chat": None,         # the chat's conversation id
    "teams_last": "",         # id of its newest unread message (a newer one reopens a chat you ticked off)
    "teams_kind": "",         # chat, meeting or channel
    "unread": 0,              # how many messages in it you haven't read
    "teams_time": None,       # when the newest of them arrived, local time (YYYY-MM-DDTHH:MM)
    "teams_messages": [],     # those messages, oldest first: {"from", "time" (local), "text", "quote"}
    # Filled for an unread Facebook Marketplace chat (ideas_marketplace), like a Teams chat:
    "market_chat": None,      # the chat's thread key
    "market_last": "",        # when its newest message came, in ms (a newer one reopens a chat you ticked off)
    "market_time": None,      # the same, local time (YYYY-MM-DDTHH:MM)
    "market_messages": [],    # its unread messages, oldest first: {"from", "time" (local), "text", "quote"}
    # Filled for something new on Instagram (ideas_instagram); a conversation is a chat, like Teams':
    "ig_kind": "",            # request, message, message_request, follower or activity (IG_SECTIONS)
    "ig_id": None,            # "<ig_kind>:<Instagram id>" of a follow request or activity, the same every fetch
    "ig_chat": None,          # a conversation's thread id
    "ig_last": "",            # when its newest unread message came, in µs (a newer one reopens it once ticked off)
    "ig_time": None,          # when it happened, local time (YYYY-MM-DDTHH:MM)
    "ig_messages": [],        # a conversation's unread messages, oldest first, like teams_messages
    "ig_user": "",            # the username it's about: who asked to follow, wrote, or followed you
    # Filled for a reminder fetched from iCloud Reminders (ideas_icloud); `due` as for Canvas, or a whole day:
    "icloud_id": None,        # the reminder's iCloud record name, the same on every fetch
    "icloud_list": "",        # the iCloud list it's in
    "icloud_title": "",       # its title and notes as iCloud last had them: while yours still match,
    "icloud_notes": "",       #   a change made in iCloud comes through
}

# Lists every user has, which can't be deleted or renamed.  kind -> how a new one starts out.
BUILTIN_LISTS = {
    "shopping": {"name": "Shopping", "color": "green"},
    "wallet": {"name": "Wallet", "color": "orange"},
    "canvas": {"name": "Canvas", "color": "red"},
    "teams": {"name": "Teams", "color": "purple"},
    "marketplace": {"name": "Marketplace", "color": "blue"},
    "instagram": {"name": "Instagram", "color": "pink"},
    "icloud": {"name": "Reminders", "color": "yellow"},
}
# Built-in lists that stay off until they're turned on in Preferences (few people use them).
OPT_IN_MODULES = ("canvas", "teams", "marketplace", "instagram", "icloud")

# How the Instagram list is laid out: (ig_kind, heading), in this order; your own to-dos come last.
IG_SECTIONS = (("request", "Follow Requests"), ("message", "Messages"), ("message_request", "Message Requests"),
               ("follower", "New Followers"), ("activity", "Activity"))
IG_USERNAME = re.compile(r"[a-z0-9._]{1,30}")
MAX_IG_PINS = 50

PACKAGE_DEFAULTS = {
    "number": "",
    "carrier": "other",       # a key of ideas_track.CARRIERS
    "name": "",               # what's in it, if the user said
    "created": None,
    "state": None,            # last status read: pending / transit / out / delayed / delivered / unknown
    "status": "",
    "detail": "",
    "where": "",
    "eta": None,
    "delivered_at": None,
    "events": (),
    "checked": None,          # when the status was last read
    "error": None,            # why the last check failed
    "received": False,        # ticked off by hand (for carriers whose status Ideas can't read)
    # Filled by Fetch All (ideas_orders) for an order fetched from a store:
    "store": None,            # walmart / aliexpress / amazon
    "order": "",              # the store's order number
    "url": "",                # the order on the store's site
    "track_url": "",          # the store's own tracking page for it
    "order_status": "",       # what the store says, e.g. "Arrives by Wed, Dec 2"
    "order_state": None,      # pending / transit / out / delayed, as the store sees it
    "order_eta": None,        # YYYY-MM-DD the store promises
    "fetched": None,          # when the store was last read
}

STORE_NAMES = {"walmart": "Walmart", "aliexpress": "AliExpress", "amazon": "Amazon"}

# Left over from the Teams reader, which was removed: dropped when the data is loaded.
OLD_ITEM_KEYS = ("teams_id", "teams_url")
OLD_SETTINGS = ("teams_checked", "canvas_url", "canvas_token")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

def new_id():
    return uuid.uuid4().hex[:12]


def order_name(items):
    """What a fetched order holds, as one line: the first item, and how many more."""
    items = [i.strip() for i in items or () if i and i.strip()]
    if not items:
        return ""
    return items[0] + (f" + {len(items) - 1} more" if len(items) > 1 else "")


def order_carrier(number, service=None):
    """The carrier of a fetched order's tracking number, or the one its store names."""
    found = track.detect_carrier(number) if number else None
    if found:
        return found
    s = (service or "").lower()
    for key, info in track.CARRIERS.items():
        if key != "other" and info["name"].lower() in s:
            return key
    return "other"


def _hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)


def now_str():
    return dt.datetime.now().isoformat(timespec="seconds")


def _local_minute(iso):
    """A UTC time like '2026-11-30T15:04:05.123Z' -> local '2026-11-30T10:04' (None if unreadable)."""
    try:
        d = dt.datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo:
        d = d.astimezone().replace(tzinfo=None)
    return d.isoformat(timespec="minutes")


def _msg_num(mid):
    try:
        return int(mid)
    except (TypeError, ValueError):
        return 0


def chat_messages(item):
    """The unread messages of a Teams, Marketplace or Instagram chat, oldest first ([] for anything else)."""
    return item.get("teams_messages") or item.get("market_messages") or item.get("ig_messages") or []


def _chat_line(msg):
    """One unread chat message as a line of notes: 'Dana: Can you look at this?'."""
    text = " ".join((msg.get("text") or "").split())
    if len(text) > 400:
        text = text[:399] + "…"
    return f"{msg['from']}: {text}" if msg.get("from") else text


def ig_username(text):
    """'@Jane.Doe', 'instagram.com/jane.doe/' or 'jane.doe' -> 'jane.doe' (None if it isn't one)."""
    s = (text or "").strip()
    m = re.search(r"instagram\.com/([^/?#\s]+)", s, re.I)
    if m:
        s = m.group(1)
    s = s.lstrip("@").strip().lower()
    return s if IG_USERNAME.fullmatch(s) else None


def ig_delta(pin):
    """(followers, following) gained since the refresh before the last one, or None before there are two."""
    prev = pin.get("prev") or {}
    if pin.get("followers") is None or prev.get("followers") is None:
        return None
    return pin["followers"] - prev["followers"], pin["following"] - prev["following"]


# ---------------------------------------------------------------- quick add


def parse_quick(text, list_names=()):
    """Pull "!", "!!", "!!!" (priority) and "#ListName" out of a quick-add line.

    Returns {"title", "priority", "list_name"}.  A #tag that isn't a list name stays in the title.
    """
    r = {"priority": 0, "list_name": None}
    s = f" {text} "
    m = re.search(r"(?<=\s)(!{1,3})(?=\s)", s)
    if m:
        r["priority"] = len(m.group(1))
        s = s[:m.start()] + " " + s[m.end():]
    for m in re.finditer(r"(?<=\s)#([\w-]+)(?=\s)", s):
        want = re.sub(r"[\s_-]", "", m.group(1).lower())
        name = next((n for n in list_names if re.sub(r"[\s_-]", "", n.lower()) == want), None)
        if name:
            r["list_name"] = name
            s = s[:m.start()] + " " + s[m.end():]
            break
    title = re.sub(r"\s+", " ", s).strip()
    r["title"] = title or text.strip()
    return r


# ---------------------------------------------------------------- wallet


AMOUNT_RE = re.compile(r"(?<!\S)([+-])?[$€£₹]?([+-])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?!\S)")


def parse_money(text):
    """"Lunch 12.50" -> ("Lunch", 12.5, None); "Salary +2000" -> ("Salary", 2000.0, True).

    The last number is the amount; None if there's none.  The third value is True for a "+" (income),
    False for a "-" (spent) and None when no sign was typed.
    """
    matches = list(AMOUNT_RE.finditer(text))
    if not matches:
        return text.strip(), None, None
    m = matches[-1]
    sign = m.group(1) or m.group(2)
    amount = float(m.group(3).replace(",", "") + "." + (m.group(4) or "0"))
    title = re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end():]).strip()
    return title, amount, {"+": True, "-": False}.get(sign)


def totals(items):
    """(income, spent) of some Wallet entries."""
    income = sum(it.get("amount") or 0 for it in items if it.get("income"))
    spent = sum(it.get("amount") or 0 for it in items if not it.get("income"))
    return income, spent


def expense_day(item):
    return item.get("spent_on") or (item.get("created") or now_str())[:10]


# ---------------------------------------------------------------- Claude Code


def claude_prompt(items, list_name=None, image_path=None):
    """The prompt sent to Claude Code for one to-do, or for several from a list.

    Attached images are listed by absolute path so Claude can open them.
    """
    def paths(it):
        return [image_path(n) for n in it.get("images") or ()] if image_path else []

    if len(items) == 1:
        it = items[0]
        notes = it["notes"].strip()
        text = it["title"].strip() + (f"\n\n{notes}" if notes else "")
        imgs = paths(it)
        if imgs:
            text += ("\n\nAttached image" + ("s" if len(imgs) > 1 else "") + " (open and look at "
                     + ("them" if len(imgs) > 1 else "it") + "):\n" + "\n".join(imgs))
        return text
    head = f"Here are the open to-dos for {list_name or 'this project'}. Work through them in order:"
    parts = []
    for i, it in enumerate(items, 1):
        notes = it["notes"].strip()
        part = f"{i}. {it['title'].strip()}" + ("\n   " + notes.replace("\n", "\n   ") if notes else "")
        imgs = paths(it)
        if imgs:
            part += "\n   Attached images (open and look at them):\n" + "\n".join("   " + p for p in imgs)
        parts.append(part)
    return head + "\n\n" + "\n".join(parts)


def short_path(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path and (path == home or path.startswith(home + os.sep)) else path


# ---------------------------------------------------------------- store


class Store:
    """Lists, to-dos and settings in one JSON file, saved after every change."""

    def __init__(self, path):
        self.path = path
        self.lists = []
        self.items = []
        self.packages = []
        self.settings = dict(DEFAULT_SETTINGS)
        self._listeners = []
        self.load()

    # -- persistence

    def load(self):
        data = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            data = None
        except (OSError, ValueError):
            # Keep the unreadable file instead of overwriting it with an empty one.
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                os.replace(self.path, f"{self.path}.broken-{stamp}")
            except OSError:
                pass
        fresh = data is None
        data = data or {}
        self.lists = [dict({"color": "blue", "folder": None, "kind": None}, **lst)
                      for lst in data.get("lists", []) if lst.get("id")]
        for lst in self.lists:
            if lst["kind"] == "expenses":       # the Expenses list became the Wallet
                lst["kind"] = "wallet"
        self.items = [dict(ITEM_DEFAULTS, **it) for it in data.get("items", []) if it.get("id")]
        for it in self.items:
            it["images"] = list(it["images"] or ())
            for key in OLD_ITEM_KEYS:
                it.pop(key, None)
        self.settings = dict(DEFAULT_SETTINGS, **data.get("settings", {}))
        for key in OLD_SETTINGS:
            self.settings.pop(key, None)
        self.packages = [dict(PACKAGE_DEFAULTS, **p) for p in data.get("packages", []) if p.get("id")]
        if not self.lists:
            self.lists = [{"id": new_id(), "name": "Ideas", "color": "blue", "folder": None, "kind": None}]
        added = self._ensure_builtin_lists()
        ids = {lst["id"] for lst in self.lists}
        for it in self.items:
            if it["list_id"] not in ids:
                it["list_id"] = self.lists[0]["id"]
        if fresh or added:
            try:
                self.save()
            except OSError:
                pass
        self._cleanup_images()

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        # Readable by you alone: it holds the Wallet and your messages from Teams.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "lists": self.lists, "items": self.items, "packages": self.packages,
                       "settings": self.settings}, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def connect(self, callback):
        self._listeners.append(callback)

    def disconnect(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def changed(self):
        self.save()
        for cb in list(self._listeners):
            cb()

    # -- lookups

    def get_item(self, item_id):
        return next((it for it in self.items if it["id"] == item_id), None)

    def get_list(self, list_id):
        return next((lst for lst in self.lists if lst["id"] == list_id), None)

    def list_by_name(self, name):
        return next((lst for lst in self.lists if lst["name"] == name), None)

    def list_of_kind(self, kind):
        return next((lst for lst in self.lists if lst.get("kind") == kind), None)

    def list_kind(self, list_id):
        lst = self.get_list(list_id)
        return lst.get("kind") if lst else None

    # -- modules (the built-in lists, which can be turned off)

    def module_on(self, kind):
        if kind in OPT_IN_MODULES:
            return kind in self.settings.get("modules_on", ())
        return kind not in self.settings.get("modules_off", ())

    def set_module(self, kind, on):
        """Show or hide a built-in list.  Hiding keeps everything in it for when it's turned back on."""
        if self.module_on(kind) == bool(on):
            return
        key, listed = ("modules_on", on) if kind in OPT_IN_MODULES else ("modules_off", not on)
        self.settings[key] = [k for k in self.settings.get(key, ()) if k != kind] + ([kind] if listed else [])
        if not self.shown_lists:                # never leave the sidebar empty
            self.lists.insert(0, {"id": new_id(), "name": "Ideas", "color": "blue", "folder": None, "kind": None})
        self.changed()

    @property
    def shown_lists(self):
        """The lists in the sidebar: every list but the built-in ones whose module is off."""
        return [lst for lst in self.lists if not lst.get("kind") or self.module_on(lst["kind"])]

    def list_shown(self, list_id):
        lst = self.get_list(list_id)
        return bool(lst) and (not lst.get("kind") or self.module_on(lst["kind"]))

    def _ensure_builtin_lists(self):
        """Every built-in list exists (a list already called that becomes it).  True if one was added."""
        added = False
        for kind, spec in BUILTIN_LISTS.items():
            have = self.list_of_kind(kind)
            if have:
                if have["name"] != spec["name"]:
                    have["name"] = spec["name"]
                    added = True
                continue
            # An opt-in list starts hidden, so it never takes over a list of yours with its name.
            lst = None if kind in OPT_IN_MODULES else next(
                (x for x in self.lists if not x.get("kind") and x["name"].strip().lower() == spec["name"].lower()),
                None)
            if lst:
                lst["kind"] = kind
                lst["name"] = spec["name"]
            else:
                self.lists.append({"id": new_id(), "name": spec["name"], "color": spec["color"], "folder": None,
                                   "kind": kind})
            added = True
        return added

    # -- images

    @property
    def images_dir(self):
        return os.path.join(os.path.dirname(self.path), "images")

    def image_path(self, name):
        return os.path.join(self.images_dir, name)

    def new_image_name(self, ext=".png"):
        os.makedirs(self.images_dir, exist_ok=True)
        return uuid.uuid4().hex[:16] + ext

    def _referenced_images(self):
        return {n for it in self.items for n in it["images"]}

    def _cleanup_images(self):
        """Delete image files no to-do uses (left by deletes that can't be undone any more)."""
        try:
            files = os.listdir(self.images_dir)
        except OSError:
            return
        used = self._referenced_images()
        for f in files:
            if f not in used:
                try:
                    os.remove(self.image_path(f))
                except OSError:
                    pass

    def add_images(self, item_id, names):
        item = self.get_item(item_id)
        if item and names:
            item["images"] = item["images"] + [n for n in names if n not in item["images"]]
            self.changed()

    def remove_image(self, item_id, name):
        item = self.get_item(item_id)
        if not item or name not in item["images"]:
            return
        item["images"] = [n for n in item["images"] if n != name]
        self.discard_image_file(name)
        self.changed()

    def discard_image_file(self, name):
        if name not in self._referenced_images():
            try:
                os.remove(self.image_path(name))
            except OSError:
                pass

    # -- items

    def add_item(self, title, list_id=None, **fields):
        item = dict(ITEM_DEFAULTS, id=new_id(), title=title, created=now_str(),
                    list_id=list_id or self.shown_lists[0]["id"])
        item.update(fields)
        item["images"] = list(item["images"] or ())
        self.items.append(item)
        self.changed()
        return item

    def update_item(self, item_id, **changes):
        item = self.get_item(item_id)
        if item:
            item.update(changes)
            self.changed()
        return item

    # -- Claude Code sessions
    #
    # A to-do sent to Claude Code gets a run id.  The session leaves "<run>.done" in
    # claude_runs_dir when Claude finishes its turn (a Stop hook), and "<run>.exit" when
    # the claude command ends.  finish_claude_runs() turns those into done / not-working.

    @property
    def claude_runs_dir(self):
        return os.path.join(os.path.dirname(self.path), "claude-runs")

    def start_claude_run(self, item_ids, run, agent="claude"):
        """Mark items as being worked on by agent session `run` (replacing any earlier one).

        (Named for Claude Code, the first agent; Codex and OpenRouter sessions work the same way.)
        """
        stamp = now_str()
        for iid in item_ids:
            it = self.get_item(iid)
            if it:
                it["claude_sent_at"], it["claude_run"], it["agent"] = stamp, run, agent
        self.changed()

    def finish_claude_runs(self):
        """Apply the markers sessions left.  Returns (items marked done, items whose session
        ended without finishing).  Markers are removed once read."""
        try:
            names = os.listdir(self.claude_runs_dir)
        except OSError:
            return [], []
        finished_runs = {n[:-5] for n in names if n.endswith(".done")}
        exited_runs = {n[:-5] for n in names if n.endswith(".exit")}
        finished, abandoned = [], []
        stamp, touched = now_str(), False
        for it in self.items:
            run = it.get("claude_run")
            if run and (run in finished_runs or run in exited_runs):
                touched = True
            if run in finished_runs:
                it["claude_run"] = None
                if not it["done"]:
                    it["done"], it["completed_at"] = True, stamp
                    finished.append(it)
            elif run in exited_runs:
                it["claude_run"] = None
                if not it["done"]:
                    abandoned.append(it)
        for n in names:
            if n.endswith((".done", ".exit")):
                try:
                    os.remove(os.path.join(self.claude_runs_dir, n))
                except OSError:
                    pass
        if touched:
            self.changed()
        return finished, abandoned

    def set_done(self, item_id, done):
        item = self.get_item(item_id)
        if item and item["done"] != done:
            item["done"] = done
            item["completed_at"] = now_str() if done else None
            self.changed()

    def delete_items(self, ids):
        """Remove items; returns [(index, item)] for restore_items()."""
        ids = set(ids)
        removed = [(i, it) for i, it in enumerate(self.items) if it["id"] in ids]
        self.items = [it for it in self.items if it["id"] not in ids]
        self.changed()
        return removed

    def restore_items(self, removed):
        for i, it in sorted(removed, key=lambda x: x[0]):
            if not self.get_item(it["id"]):
                self.items.insert(min(i, len(self.items)), it)
        self.changed()

    # -- lists

    def add_list(self, name, color="blue", folder=None):
        lst = {"id": new_id(), "name": name, "color": color, "folder": folder}
        self.lists.append(lst)
        self.changed()
        return lst

    def update_list(self, list_id, **changes):
        lst = self.get_list(list_id)
        if lst and lst.get("kind"):
            changes.pop("name", None)           # built-in lists keep their name
            changes.pop("kind", None)
        if lst:
            lst.update(changes)
            self.changed()

    def delete_list(self, list_id):
        """Returns (index, list, removed_items) for restore_list()."""
        lst = self.get_list(list_id)
        if not lst or lst.get("kind") or len(self.shown_lists) <= 1:
            return None
        index = self.lists.index(lst)
        removed = [(i, it) for i, it in enumerate(self.items) if it["list_id"] == list_id]
        self.lists.remove(lst)
        self.items = [it for it in self.items if it["list_id"] != list_id]
        self.changed()
        return index, lst, removed

    def restore_list(self, saved):
        index, lst, removed = saved
        if not self.get_list(lst["id"]):
            self.lists.insert(min(index, len(self.lists)), lst)
        for i, it in sorted(removed, key=lambda x: x[0]):
            if not self.get_item(it["id"]):
                self.items.insert(min(i, len(self.items)), it)
        self.changed()

    def move_list(self, list_id, target_id, after=False):
        """Put a list just before (or after) another one, as when it is dragged in the sidebar."""
        lst, target = self.get_list(list_id), self.get_list(target_id)
        if not lst or not target or lst is target:
            return
        self.lists.remove(lst)
        k = self.lists.index(target)
        self.lists.insert(k + 1 if after else k, lst)
        self.changed()

    def set_setting(self, key, value):
        if self.settings.get(key) != value:
            self.settings[key] = value
            self.changed()

    # -- views

    def open_counts(self):
        per_list = {lst["id"]: 0 for lst in self.lists}
        wallets = {lst["id"] for lst in self.lists if lst.get("kind") == "wallet"}
        for it in self.items:
            if not it["done"] and it["list_id"] not in wallets:
                per_list[it["list_id"]] = per_list.get(it["list_id"], 0) + 1
        return per_list

    def sections(self, list_id, show_completed=False, search=""):
        """[(heading or None, [items])] for one list, or for a search across all lists."""
        def done_key(it):
            return it["completed_at"] or ""

        q = search.strip().lower()
        if q:
            shown = {lst["id"] for lst in self.shown_lists}
            hits = [it for it in self.items if it["list_id"] in shown
                    and (q in it["title"].lower() or q in it["notes"].lower())]
            open_ = [it for it in hits if not it["done"]]
            closed = sorted((it for it in hits if it["done"]), key=done_key, reverse=True)
            return [(None, open_ + closed)] if hits else []

        mine = [it for it in self.items if it["list_id"] == list_id]
        if self.list_kind(list_id) == "wallet":
            entries = [it for _month, its in self.wallet_months(list_id) for it in its]   # newest first
            return [(None, entries)] if entries else []
        open_ = [it for it in mine if not it["done"]]
        if self.list_kind(list_id) in ("canvas", "icloud"):     # soonest due first; those with no due date last
            open_.sort(key=lambda it: (not it.get("due"), it.get("due") or ""))
        elif self.list_kind(list_id) in ("teams", "marketplace"):     # the newest message first
            open_.sort(key=lambda it: it.get("teams_time") or it.get("market_time") or "", reverse=True)
        if self.list_kind(list_id) == "instagram":    # a section per kind, newest first; your own to-dos last
            open_.sort(key=lambda it: it.get("ig_time") or "", reverse=True)
            fetched = [(head, [it for it in open_ if it.get("ig_kind") == kind]) for kind, head in IG_SECTIONS]
            own = [it for it in open_ if not it.get("ig_kind")]
            secs = fetched + [("To-dos" if any(its for _h, its in fetched) else None, own)]
        elif self.list_kind(list_id) == "icloud":     # a section per iCloud list, in iCloud's order; yours last
            order = list(self.settings.get("icloud_lists") or ())
            names = order + sorted({it["icloud_list"] for it in open_ if it.get("icloud_id")} - set(order))
            fetched = [(name, [it for it in open_ if it.get("icloud_id") and it["icloud_list"] == name])
                       for name in names]
            own = [it for it in open_ if not it.get("icloud_id")]
            secs = fetched + [("To-dos" if any(its for _h, its in fetched) else None, own)]
        else:
            secs = [(None, open_)]
        done = [it for it in mine if it["done"]]
        if show_completed and done:
            secs.append(("Completed", sorted(done, key=done_key, reverse=True)))
        return [(h, its) for h, its in secs if its]

    # -- Canvas

    def sync_canvas(self, todos, canvas=""):
        """Bring the Canvas list in line with what Canvas has pending (ideas_canvas.run), at `canvas`.

        A to-do new in Canvas is added; one already here gets its due date, course and link updated
        (never its title or notes, which you may have changed).  One Canvas no longer lists as pending
        (submitted, or marked done there) is ticked off.  Ticking one off here, or deleting it, sticks:
        it isn't brought back while Canvas still lists it.  Returns {"added", "finished": [item...]}.
        """
        lst = self.list_of_kind("canvas")
        out = {"added": [], "finished": []}
        if not lst:
            return out
        when = now_str()
        if canvas and canvas != self.settings.get("canvas_host"):
            self.settings["canvas_seen"] = []      # another Canvas: everything there is new
            self.settings["canvas_host"] = canvas
        have = {it["canvas_id"]: it for it in self.items if it.get("canvas_id")}
        before = set(self.settings.get("canvas_seen") or ())       # pending at the last fetch
        pending = set()
        for t in todos:
            pending.add(t["id"])
            fields = {"canvas_kind": t.get("kind") or "", "course": t.get("course") or "",
                      "due": t.get("due"), "url": t.get("url") or ""}
            it = have.get(t["id"])
            if it:
                it.update(fields)
            elif t["id"] not in before:         # not one you deleted
                it = dict(ITEM_DEFAULTS, id=new_id(), title=t["title"], created=when, list_id=lst["id"],
                          canvas_id=t["id"], images=[], **fields)
                self.items.append(it)
                out["added"].append(it)
        for cid, it in have.items():
            if cid not in pending and not it["done"]:
                it["done"], it["completed_at"] = True, when
                out["finished"].append(it)
        self.settings["canvas_seen"] = sorted(pending)
        self.settings["canvas_fetched"] = when
        self.changed()
        return out

    # -- iCloud Reminders

    def sync_icloud(self, reminders, lists=()):
        """Bring the Reminders list in line with the reminders to do in iCloud (ideas_icloud.run).

        Like sync_canvas: a reminder new in iCloud is added; one already here gets its list, due date
        and priority updated, and its title and notes too while you haven't changed them here.  One
        iCloud no longer has to do (completed or deleted there) is ticked off.  Ticking one off here, or
        deleting it, sticks while iCloud still has it.  `lists` are iCloud's list names, in its order.
        Returns {"added", "finished": [item...]}.
        """
        lst = self.list_of_kind("icloud")
        out = {"added": [], "finished": []}
        if not lst:
            return out
        when = now_str()
        have = {it["icloud_id"]: it for it in self.items if it.get("icloud_id")}
        before = set(self.settings.get("icloud_seen") or ())       # to do at the last fetch
        pending = set()
        for r in reminders:
            pending.add(r["id"])
            title, notes = r.get("title") or "Untitled reminder", r.get("notes") or ""
            fields = {"icloud_list": r.get("list") or "", "due": r.get("due"), "priority": r.get("priority") or 0}
            it = have.get(r["id"])
            if it:
                if it["title"] == it.get("icloud_title"):
                    it["title"] = title
                if it["notes"] == it.get("icloud_notes"):
                    it["notes"] = notes
                it.update(fields, icloud_title=title, icloud_notes=notes)
            elif r["id"] not in before:         # not one you deleted
                it = dict(ITEM_DEFAULTS, id=new_id(), title=title, notes=notes, created=when, list_id=lst["id"],
                          icloud_id=r["id"], icloud_title=title, icloud_notes=notes, images=[], **fields)
                self.items.append(it)
                out["added"].append(it)
        for rid, it in have.items():
            if rid not in pending and not it["done"]:
                it["done"], it["completed_at"] = True, when
                out["finished"].append(it)
        self.settings["icloud_seen"] = sorted(pending)
        self.settings["icloud_lists"] = list(lists)
        self.settings["icloud_fetched"] = when
        self.changed()
        return out

    # -- Teams and Marketplace

    def sync_teams(self, chats):
        """Bring the Teams list in line with your unread chats (ideas_teams.run).  See _sync_chats."""
        return self._sync_chats("teams", "teams", chats, "Teams chat",
                                lambda c: {"teams_kind": c.get("kind") or "chat"})

    def sync_marketplace(self, chats):
        """Bring the Marketplace list in line with your unread chats (ideas_marketplace.run)."""
        return self._sync_chats("marketplace", "market", chats, "Marketplace chat")

    def _sync_chats(self, kind, prefix, chats, untitled, extra=None, notify=True):
        """Bring the list of `kind` in line with the unread chats a reader returned.

        One to-do per chat with unread messages: titled with the chat's name, its notes the unread
        messages, oldest first, one line each; its fields are <prefix>_chat, _last, _time and _messages.
        A chat you've since read leaves the list.  Ticking one off hides it until a newer message comes
        in that chat.  Returns {"added", "reopened", "removed": [item...]}.
        """
        lst = self.list_of_kind(kind)
        out = {"added": [], "reopened": [], "removed": []}
        if not lst:
            return out
        when = now_str()
        key, last = f"{prefix}_chat", f"{prefix}_last"
        have = {it[key]: it for it in self.items if it.get(key)}
        unread = set()
        for c in chats:
            msgs = c.get("messages") or []
            if not c.get("id") or not msgs:
                continue
            unread.add(c["id"])
            fields = {"title": c.get("title") or untitled,
                      "notes": "\n".join(_chat_line(m) for m in msgs),
                      f"{prefix}_messages": [{"from": m.get("from") or "", "time": _local_minute(m.get("time")),
                                              "text": m.get("text") or "", "quote": m.get("quote")} for m in msgs],
                      last: str(c.get("last") or msgs[-1].get("id") or ""),
                      "unread": c.get("unread") or len(msgs), f"{prefix}_time": _local_minute(c.get("time")),
                      "url": c.get("url") or "", **(extra(c) if extra else {})}
            it = have.get(c["id"])
            if not it:
                it = dict(ITEM_DEFAULTS, id=new_id(), created=when, list_id=lst["id"], images=[],
                          **{key: c["id"]}, **fields)
                self.items.append(it)
                out["added"].append(it)
                continue
            if it["done"]:
                if _msg_num(fields[last]) <= _msg_num(it.get(last)):
                    continue                    # ticked off, and nothing new in it since
                it["done"], it["completed_at"] = False, None
                out["reopened"].append(it)
            it.update(fields)
        gone = {it["id"] for cid, it in have.items() if cid not in unread}
        out["removed"] = [it for it in self.items if it["id"] in gone]
        self.items = [it for it in self.items if it["id"] not in gone]
        self.settings[f"{kind}_fetched"] = when
        if notify:
            self.changed()
        return out

    # -- Instagram

    def sync_instagram(self, res, pins_only=False):
        """Bring the Instagram list in line with what ideas_instagram.run read, and update the pins.

        A conversation with unread messages is a chat, as in Teams (see _sync_chats).  A follow request,
        new follower or other activity is a to-do while Instagram still lists it: ticking one off or
        deleting it here sticks, and one Instagram no longer lists (a request you answered, activity
        you've seen in the app) leaves the list.  Something that couldn't be read (None) is left as it
        is.  Returns {"added", "reopened", "removed": [item...], "pins": [pin whose counts changed]}.
        """
        lst = self.list_of_kind("instagram")
        out = {"added": [], "reopened": [], "removed": [], "pins": []}
        if not lst:
            return out
        when = now_str()
        if res.get("threads") is not None:
            def extra(c):
                users = c.get("users") or []
                return {"ig_kind": c.get("kind") or "message", "ig_user": users[0] if len(users) == 1 else ""}
            chats = self._sync_chats("instagram", "ig", res["threads"], "Instagram chat", extra, notify=False)
            for key in ("added", "reopened", "removed"):
                out[key] += chats[key]
        entries = {}
        if res.get("requests") is not None:
            entries["request"] = [{"id": r["id"], "title": r.get("name") or "@" + r["username"],
                                   "notes": f"@{r['username']} wants to follow you", "user": r["username"],
                                   "url": r.get("url") or "", "time": None} for r in res["requests"]]
        if res.get("activity") is not None:
            for kind in ("follower", "activity"):
                entries[kind] = [{"id": a["id"], "title": a.get("text") or "", "notes": "", "user": a.get("username") or "",
                                  "url": a.get("url") or "", "time": a.get("time")}
                                 for a in res["activity"] if a.get("kind") == kind]
        seen = dict(self.settings.get("ig_seen") or {})         # kind -> what Instagram listed last time
        for kind, got in entries.items():
            have = {it["ig_id"]: it for it in self.items if it.get("ig_id") and it.get("ig_kind") == kind}
            before, listed = set(seen.get(kind) or ()), set()
            for e in got:
                iid = f"{kind}:{e['id']}"
                listed.add(iid)
                fields = {"ig_user": e["user"], "url": e["url"], "ig_time": _local_minute(e["time"])}
                if iid in have:
                    have[iid].update(fields)
                elif iid not in before:             # not one you deleted
                    it = dict(ITEM_DEFAULTS, id=new_id(), title=e["title"], notes=e["notes"], created=when,
                              list_id=lst["id"], ig_kind=kind, ig_id=iid, images=[], **fields)
                    if not it["ig_time"]:
                        it["ig_time"] = when[:16]
                    self.items.append(it)
                    out["added"].append(it)
            gone = {it["id"] for iid, it in have.items() if iid not in listed}
            out["removed"] += [it for it in self.items if it["id"] in gone]
            self.items = [it for it in self.items if it["id"] not in gone]
            seen[kind] = sorted(listed)
        self.settings["ig_seen"] = seen
        out["pins"] = self._update_ig_pins(res.get("pins") or [], when)
        if not pins_only:
            self.settings["instagram_fetched"] = when
            if res.get("viewer"):
                self.settings["ig_viewer"] = res["viewer"]
        self.changed()
        return out

    @property
    def ig_pins(self):
        """The people pinned in the Instagram list, in the order they were pinned:
        {"username", "id", "name", "followers", "following", "posts", "private", "checked", "error",
         "prev": {"followers", "following", "checked"} (the reading before the last) | None}."""
        return self.settings.setdefault("ig_pins", [])

    def get_ig_pin(self, username):
        return next((p for p in self.ig_pins if p["username"] == username), None)

    def pin_ig_user(self, text, name=""):
        """Pin someone by username or profile link.  Returns (pin, new); ValueError if it isn't one."""
        username = ig_username(text)
        if not username:
            raise ValueError("That isn't an Instagram username")
        pin = self.get_ig_pin(username)
        if pin:
            return pin, False
        if len(self.ig_pins) >= MAX_IG_PINS:
            raise ValueError(f"You can pin up to {MAX_IG_PINS} people")
        pin = {"username": username, "id": "", "name": name or "", "followers": None, "following": None,
               "posts": None, "private": False, "checked": None, "error": None, "prev": None, "pinned": now_str()}
        self.ig_pins.append(pin)
        self.changed()
        return pin, True

    def unpin_ig_user(self, username):
        """Unpin someone.  Returns (index, pin) for restore_ig_pin, or None."""
        pin = self.get_ig_pin(username)
        if not pin:
            return None
        i = self.ig_pins.index(pin)
        self.ig_pins.remove(pin)
        self.changed()
        return i, pin

    def restore_ig_pin(self, index, pin):
        if not self.get_ig_pin(pin["username"]):
            self.ig_pins.insert(min(index, len(self.ig_pins)), pin)
            self.changed()

    def _update_ig_pins(self, results, when):
        """Take in the counts read for pinned people; the reading they replace is kept as "prev".
        Returns the pins whose counts changed since that reading."""
        changed = []
        for r in results:
            pin = self.get_ig_pin(r.get("pin"))
            if not pin:                             # unpinned while it was being read
                continue
            if not r.get("ok"):
                pin["error"] = r.get("error") or "Couldn't read it"
                continue
            if pin.get("followers") is not None:
                pin["prev"] = {"followers": pin["followers"], "following": pin["following"], "checked": pin["checked"]}
            pin.update(followers=r["followers"], following=r["following"], posts=r.get("posts"),
                       name=r.get("name") or pin.get("name") or "", private=bool(r.get("private")),
                       id=r.get("id") or pin.get("id") or "", checked=when, error=None)
            renamed = ig_username(r.get("username"))
            if renamed and renamed != pin["username"] and not self.get_ig_pin(renamed):
                pin["username"] = renamed
            delta = ig_delta(pin)
            if delta and any(delta):
                changed.append(pin)
        return changed

    # -- wallet

    def wallet_months(self, list_id):
        """[("2026-11", [items newest first])] for the Wallet, newest month first."""
        months = {}
        for it in self.items:
            if it["list_id"] == list_id:
                months.setdefault(expense_day(it)[:7], []).append(it)
        out = []
        for month in sorted(months, reverse=True):
            order = {it["id"]: i for i, it in enumerate(self.items)}       # later in the file = added later
            its = sorted(months[month], key=lambda it: (expense_day(it), it.get("created") or "", order[it["id"]]),
                         reverse=True)
            out.append((month, its))
        return out

    def wallet_has_password(self):
        return bool(self.settings.get("wallet_lock"))

    def set_wallet_password(self, password):
        """Lock the Wallet behind a password, or with None take the lock off.  Only a salted hash is kept."""
        if password:
            salt = os.urandom(16)
            self.settings["wallet_lock"] = {"salt": salt.hex(), "hash": _hash_password(password, salt).hex()}
        else:
            self.settings.pop("wallet_lock", None)
        self.changed()

    def check_wallet_password(self, password):
        lock = self.settings.get("wallet_lock")
        if not lock:
            return True
        try:
            want = bytes.fromhex(lock["hash"])
            got = _hash_password(password or "", bytes.fromhex(lock["salt"]))
        except (KeyError, TypeError, ValueError):
            return False
        return hmac.compare_digest(want, got)

    def month_totals(self, list_id, month=None):
        """(income, spent) in one month (this month by default)."""
        month = month or dt.date.today().isoformat()[:7]
        mine = [it for it in self.items if it["list_id"] == list_id and expense_day(it)[:7] == month]
        return totals(mine)

    # -- packages

    def get_package(self, pid):
        return next((p for p in self.packages if p["id"] == pid), None)

    def find_package(self, number):
        n = track.normalize(number)
        if not n:
            return None
        return next((p for p in self.packages if p["number"] == n), None)

    def add_package(self, number, name="", carrier=None):
        """Track a package.  Returns (package, is_new); a number already tracked isn't added twice."""
        n = track.normalize(number)
        have = self.find_package(n)
        if have:
            return have, False
        p = dict(PACKAGE_DEFAULTS, id=new_id(), number=n, name=name.strip(), created=now_str(),
                 carrier=carrier or track.detect_carrier(n) or "other", events=[])
        self.packages.insert(0, p)
        self.changed()
        return p, True

    def update_package(self, pid, **changes):
        p = self.get_package(pid)
        if p:
            if "number" in changes:
                changes["number"] = track.normalize(changes["number"])
            if changes.get("carrier") and changes["carrier"] != p["carrier"] or changes.get("number", p["number"]) != p["number"]:
                changes.update(state=None, status="", detail="", where="", eta=None, delivered_at=None,
                               events=[], checked=None, error=None)
            p.update(changes)
            self.changed()

    def set_tracking(self, pid, result=None, error=None):
        """Record what a status check found (ideas_track.fetch) or why it failed."""
        p = self.get_package(pid)
        if not p:
            return
        if result:
            p.update({k: result.get(k, PACKAGE_DEFAULTS[k]) for k in
                      ("state", "status", "detail", "where", "eta", "delivered_at")})
            p["events"] = list(result.get("events") or [])
        p["error"] = error
        p["checked"] = now_str()
        self.changed()

    def package_done(self, p):
        return p.get("state") == "delivered" or bool(p.get("received"))

    def delete_package(self, pid):
        p = self.get_package(pid)
        if not p:
            return None
        i = self.packages.index(p)
        self.packages.remove(p)
        self.changed()
        return i, p

    def restore_package(self, saved):
        i, p = saved
        if not self.get_package(p["id"]):
            self.packages.insert(min(i, len(self.packages)), p)
            self.changed()

    def clear_done_packages(self):
        removed = [(i, p) for i, p in enumerate(self.packages) if self.package_done(p)]
        if removed:
            self.packages = [p for p in self.packages if not self.package_done(p)]
            self.changed()
        return removed

    def sync_orders(self, result):
        """Bring the packages in line with what Fetch All read (ideas_orders.run).

        Each undelivered order is matched to a package by its tracking number, else by store + order
        number, and updated or added.  A package fetched from a store before that the store no longer
        lists as on its way (delivered, cancelled) is removed.  A store that couldn't be read is left
        exactly as it was.  Returns {"added", "updated", "removed": [package...], "errors": {store: why}}.
        """
        out = {"added": [], "updated": [], "removed": [], "errors": {}}
        when = now_str()
        for store, res in (result.get("stores") or {}).items():
            if not res.get("ok"):
                out["errors"][store] = res.get("error") or "Couldn't be read"
                continue
            seen = set()
            for o in res.get("orders") or []:
                n = track.normalize(o.get("tracking"))
                p = self.find_package(n) or next(
                    (q for q in self.packages if q.get("store") == store and q.get("order") == o.get("order")), None)
                fields = {"store": store, "order": o.get("order") or "", "url": o.get("url") or "",
                          "track_url": o.get("tracking_url") or "", "order_status": o.get("status") or "",
                          "order_state": o.get("state"), "order_eta": o.get("eta"), "fetched": when}
                name = order_name(o.get("items"))
                if p:
                    if name and (not p["name"] or p.get("store")):     # never over a name the user typed
                        fields["name"] = name
                    if n and n != p["number"]:
                        fields.update(number=n, carrier=order_carrier(n, o.get("service")), state=None,
                                      status="", detail="", where="", eta=None, delivered_at=None, events=[],
                                      checked=None, error=None)
                    p.update(fields)
                    out["updated"].append(p)
                else:
                    p = dict(PACKAGE_DEFAULTS, id=new_id(), number=n, name=name, created=when,
                             carrier=order_carrier(n, o.get("service")), events=[], **fields)
                    self.packages.insert(0, p)
                    out["added"].append(p)
                seen.add(p["id"])
            gone = [p for p in self.packages if p.get("store") == store and p["id"] not in seen]
            if gone:
                self.packages = [p for p in self.packages if p not in gone]
                out["removed"].extend(gone)
        self.settings["orders_fetched"] = when
        self.changed()
        return out

    def restore_packages(self, removed):
        for saved in removed:
            i, p = saved
            if not self.get_package(p["id"]):
                self.packages.insert(min(i, len(self.packages)), p)
        self.changed()
