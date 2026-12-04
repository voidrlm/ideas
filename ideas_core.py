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
    "remote": False,          # Remote Access (ideas_remote): reach the agents from your phone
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
    "group": None,            # the group of its list it's in (see Store.list_groups), if any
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
    "url": "",                # its page: in Canvas, or a Teams chat's newest unread message
    # Filled for an unread Teams chat (ideas_teams):
    "teams_chat": None,         # the chat's conversation id
    "teams_last": "",         # id of its newest unread message (a newer one reopens a chat you ticked off)
    "teams_kind": "",         # chat, meeting or channel
    "unread": 0,              # how many messages in it you haven't read
    "teams_time": None,       # when the newest of them arrived, local time (YYYY-MM-DDTHH:MM)
    "teams_messages": [],     # those messages, oldest first: {"from", "time" (local), "text", "quote"}
    # The same for an unread WhatsApp chat (ideas_whatsapp); `unread` is shared:
    "whatsapp_chat": None,    # "<account>|<the chat's id in WhatsApp>" (ideas_whatsapp.join_id)
    "whatsapp_account": "",   # which of your WhatsApp accounts it's in (an id in the setting whatsapp_accounts)
    "whatsapp_last": "",      # when its newest unread message arrived, in seconds (a newer one reopens it)
    "whatsapp_kind": "",      # chat or group
    "whatsapp_time": None,
    "whatsapp_messages": [],
    "chat_reply": None,       # what you last answered from Ideas, Teams or WhatsApp: {"text", "time" (local)},
                              # until something newer arrives in that chat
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
    "whatsapp": {"name": "WhatsApp", "color": "green"},
    "icloud": {"name": "Reminders", "color": "yellow"},
}
# Built-in lists that stay off until they're turned on in Preferences (few people use them).
OPT_IN_MODULES = ("canvas", "teams", "whatsapp", "icloud")
CHAT_KINDS = ("teams", "whatsapp")      # lists of unread chats: an item of one has <kind>_chat, _time, _messages…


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
    "received_at": None,      # YYYY-MM-DD it was ticked off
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

# Money lent or borrowed, kept in the Wallet until it's paid back.
LOAN_DEFAULTS = {
    "name": "",               # who
    "amount": 0.0,
    "get": False,             # True: they owe you (to get); False: you owe them (to give)
    "created": None,
}

RECENT_DAYS = 7           # Shopping shows packages delivered this many days ago or less

STORE_NAMES = {"walmart": "Walmart", "aliexpress": "AliExpress", "amazon": "Amazon"}

# Left over from readers that were removed (the old Teams reader, Marketplace, Instagram): dropped when the
# data is loaded, along with the Marketplace and Instagram lists and what was fetched into them.
OLD_ITEM_KEYS = ("teams_id", "teams_url", "market_chat", "market_last", "market_time", "market_messages",
                 "ig_kind", "ig_id", "ig_chat", "ig_last", "ig_time", "ig_messages", "ig_user")
OLD_SETTINGS = ("remote_reach", "remote_host", "teams_checked", "canvas_url", "canvas_token",
                "marketplace_fetched", "instagram_fetched", "ig_seen", "ig_pins", "ig_viewer")
OLD_KINDS = ("marketplace", "instagram", "loans")      # Loans was a list for a while; it's a Wallet tab now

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


def chat_kind(item):
    """Which reader an unread chat came from: "teams", "whatsapp", or None for anything else."""
    return next((k for k in CHAT_KINDS if item.get(f"{k}_chat")), None)


def chat_messages(item):
    """The unread messages of a Teams or WhatsApp chat, oldest first ([] for anything else)."""
    kind = chat_kind(item)
    return item.get(f"{kind}_messages") or [] if kind else []


def chat_time(item):
    """When the newest unread message of a chat arrived, local time (None for anything else)."""
    kind = chat_kind(item)
    return item.get(f"{kind}_time") if kind else None


def _chat_line(msg):
    """One unread chat message as a line of notes: 'Dana: Can you look at this?'."""
    text = " ".join((msg.get("text") or "").split())
    if len(text) > 400:
        text = text[:399] + "…"
    return f"{msg['from']}: {text}" if msg.get("from") else text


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

    def __init__(self, path, cleanup=True):
        """cleanup=False: don't delete image files no to-do uses (for a second program reading the same
        file, like Remote Access: the app may have images staged that aren't in a to-do yet)."""
        self.path = path
        self.lists = []
        self.items = []
        self.packages = []
        self.loans = []
        self.settings = dict(DEFAULT_SETTINGS)
        self._listeners = []
        self._stamp = None
        self.load(cleanup=cleanup)

    # -- persistence

    def _file_stamp(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size, st.st_ino
        except OSError:
            return None

    def stale(self):
        """True if the file isn't the one this Store last read or wrote: another program changed it."""
        return self._file_stamp() != self._stamp

    def reload(self):
        """Take in what another program wrote (Ideas and Remote Access share the file).  True if it did."""
        if not self.stale():
            return False
        self.load(cleanup=False)
        for cb in list(self._listeners):
            cb()
        return True

    def load(self, cleanup=True):
        data = {}
        self._stamp = self._file_stamp()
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
        gone = {lst["id"] for lst in self.lists if lst["kind"] in OLD_KINDS}
        self.lists = [lst for lst in self.lists if lst["id"] not in gone]
        self.items = [dict(ITEM_DEFAULTS, **it) for it in data.get("items", []) if it.get("id")
                      and not (it.get("list_id") in gone and (it.get("market_chat") or it.get("ig_kind")))]
        dropped = bool(gone)        # your own to-dos in those lists move to the first list (below)
        for it in self.items:
            it["images"] = list(it["images"] or ())
            for key in OLD_ITEM_KEYS:
                it.pop(key, None)
        self.settings = dict(DEFAULT_SETTINGS, **data.get("settings", {}))
        for key in OLD_SETTINGS:
            self.settings.pop(key, None)
        for key in ("modules_on", "modules_off"):
            self.settings[key] = [k for k in self.settings.get(key) or () if k not in OLD_KINDS]
        self.packages = [dict(PACKAGE_DEFAULTS, **p) for p in data.get("packages", []) if p.get("id")]
        self.loans = [dict(LOAN_DEFAULTS, **x) for x in data.get("loans", []) if x.get("id")]
        if not self.lists:
            self.lists = [{"id": new_id(), "name": "Ideas", "color": "blue", "folder": None, "kind": None}]
        added = self._ensure_builtin_lists()
        ids = {lst["id"] for lst in self.lists}
        for it in self.items:
            if it["list_id"] not in ids:
                it["list_id"] = self.lists[0]["id"]
        if fresh or added or dropped:
            try:
                self.save()
            except OSError:
                pass
        if cleanup:
            self._cleanup_images()

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        # Readable by you alone: it holds the Wallet and your messages from Teams.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "lists": self.lists, "items": self.items, "packages": self.packages,
                       "loans": self.loans, "settings": self.settings}, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self._stamp = self._file_stamp()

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
            if changes.get("list_id", item["list_id"]) != item["list_id"]:
                changes.setdefault("group", None)       # a group belongs to its list
            item.update(changes)
            self.changed()
        return item

    # -- groups: a list of your own can be split into named groups ("Backend", "Later"…).  The list keeps
    #    them, in order, as "groups": [{"id", "name"}]; a to-do says which one it's in with "group".

    def list_groups(self, list_id):
        lst = self.get_list(list_id)
        return [g for g in (lst or {}).get("groups") or () if isinstance(g, dict) and g.get("id")] \
            if lst and not lst.get("kind") else []

    def item_group(self, item):
        """The id of the group a to-do is in, or None (also when that group has since been deleted)."""
        gid = item.get("group")
        return gid if gid and any(g["id"] == gid for g in self.list_groups(item["list_id"])) else None

    def add_group(self, list_id, name):
        lst, name = self.get_list(list_id), " ".join(str(name).split())[:80]
        if not lst or lst.get("kind") or not name:
            return None
        group = {"id": new_id(), "name": name}
        lst["groups"] = self.list_groups(list_id) + [group]
        self.changed()
        return group

    def rename_group(self, list_id, group_id, name):
        name = " ".join(str(name).split())[:80]
        group = next((g for g in self.list_groups(list_id) if g["id"] == group_id), None)
        if group and name:
            group["name"] = name
            self.changed()
        return group

    def delete_group(self, list_id, group_id):
        """Take a group away; what was in it stays in the list, in no group."""
        lst = self.get_list(list_id)
        if not lst or not any(g["id"] == group_id for g in self.list_groups(list_id)):
            return False
        lst["groups"] = [g for g in self.list_groups(list_id) if g["id"] != group_id]
        for it in self.items:
            if it["list_id"] == list_id and it.get("group") == group_id:
                it["group"] = None
        self.changed()
        return True

    def place_item(self, item_id, group_id=None, before_id=None):
        """Put a to-do in a group of its list (None: in none), just above the to-do `before_id`, or at the
        end of the group when that's None."""
        item = self.get_item(item_id)
        if not item:
            return None
        groups = {g["id"] for g in self.list_groups(item["list_id"])}
        item["group"] = group_id if group_id in groups else None
        before = self.get_item(before_id) if before_id and before_id != item_id else None
        self.items.remove(item)
        if before and before["list_id"] == item["list_id"]:
            self.items.insert(self.items.index(before), item)
        else:                                   # after the last one that's in that group now
            same = [i for i, it in enumerate(self.items)
                    if it["list_id"] == item["list_id"] and self.item_group(it) == item["group"]]
            self.items.insert(same[-1] + 1 if same else len(self.items), item)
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
        elif self.list_kind(list_id) in CHAT_KINDS:     # the newest message first
            open_.sort(key=lambda it: chat_time(it) or "", reverse=True)
        if self.list_kind(list_id) == "icloud":     # a section per iCloud list, in iCloud's order; yours last
            order = list(self.settings.get("icloud_lists") or ())
            names = order + sorted({it["icloud_list"] for it in open_ if it.get("icloud_id")} - set(order))
            fetched = [(name, [it for it in open_ if it.get("icloud_id") and it["icloud_list"] == name])
                       for name in names]
            own = [it for it in open_ if not it.get("icloud_id")]
            secs = fetched + [("To-dos" if any(its for _h, its in fetched) else None, own)]
        elif self.list_groups(list_id):         # your groups, in your order; what's in none of them first
            groups = self.list_groups(list_id)
            secs = [(None, [it for it in open_ if not self.item_group(it)])]
            secs += [(g["name"], [it for it in open_ if self.item_group(it) == g["id"]]) for g in groups]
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

    # -- Teams

    def sync_teams(self, chats):
        """Bring the Teams list in line with your unread chats (ideas_teams.run).  See _sync_chats."""
        return self._sync_chats("teams", "teams", chats, "Teams chat",
                                lambda c: {"teams_kind": c.get("kind") or "chat"})

    def sync_whatsapp(self, chats, unread_in=None):
        """Bring the WhatsApp list in line with your unread chats (ideas_whatsapp.run).  See _sync_chats.
        unread_in: the ids of the accounts that were read just now (None: whatever the chats are from).
        The chats of an account that couldn't be read this time stay as they are."""
        for it in self.items:           # from before there were accounts: the first one's
            if it.get("whatsapp_chat") and "|" not in it["whatsapp_chat"]:
                it["whatsapp_chat"] = "main|" + it["whatsapp_chat"]
            if it.get("whatsapp_chat") and not it.get("whatsapp_account"):
                it["whatsapp_account"] = it["whatsapp_chat"].split("|", 1)[0]
        keep = None if unread_in is None else (lambda it: it.get("whatsapp_account") not in unread_in)
        return self._sync_chats("whatsapp", "whatsapp", chats, "WhatsApp chat",
                                lambda c: {"whatsapp_kind": c.get("kind") or "chat",
                                           "whatsapp_account": c.get("account") or str(c["id"]).split("|", 1)[0]},
                                keep=keep)

    def forget_whatsapp_account(self, account):
        """An account was removed from Ideas: its unread chats leave the list."""
        before = len(self.items)
        self.items = [it for it in self.items if not (it.get("whatsapp_chat") and it.get("whatsapp_account") == account)]
        if len(self.items) != before:
            self.changed()

    def set_chat_reply(self, item_id, text):
        """Remember what you answered a Teams or WhatsApp chat from Ideas (shown under its messages)."""
        it = self.get_item(item_id)
        if it and chat_kind(it):
            it["chat_reply"] = {"text": str(text)[:4000], "time": now_str()[:16]}
            self.changed()

    def _sync_chats(self, kind, prefix, chats, untitled, extra=None, notify=True, keep=None):
        """Bring the list of `kind` in line with the unread chats a reader returned.

        One to-do per chat with unread messages: titled with the chat's name, its notes the unread
        messages, oldest first, one line each; its fields are <prefix>_chat, _last, _time and _messages.
        A chat you've since read leaves the list (but not one that keep(item) says wasn't looked at).
        Ticking one off hides it until a newer message comes in that chat.
        Returns {"added", "reopened", "removed": [item...]}.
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
            if it.get(last) != fields[last]:
                it["chat_reply"] = None         # something newer than your answer
            it.update(fields)
        gone = {it["id"] for cid, it in have.items() if cid not in unread and not (keep and keep(it))}
        out["removed"] = [it for it in self.items if it["id"] in gone]
        self.items = [it for it in self.items if it["id"] not in gone]
        self.settings[f"{kind}_fetched"] = when
        if notify:
            self.changed()
        return out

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

    def wallet_entries(self, list_id, month=None):
        """The Wallet's entries newest first: all of them, or one month's ("2026-11")."""
        return [it for m, its in self.wallet_months(list_id) if month is None or m == month for it in its]

    # -- loans (money to give back or to get back)

    def get_loan(self, lid):
        return next((x for x in self.loans if x["id"] == lid), None)

    def add_loan(self, name, amount, get=False):
        x = dict(LOAN_DEFAULTS, id=new_id(), name=name.strip(), amount=float(amount), get=bool(get),
                 created=now_str())
        self.loans.append(x)
        self.changed()
        return x

    def update_loan(self, lid, **changes):
        x = self.get_loan(lid)
        if x:
            if "amount" in changes:
                changes["amount"] = float(changes["amount"])
            x.update(changes)
            self.changed()
        return x

    def delete_loan(self, lid):
        x = self.get_loan(lid)
        if not x:
            return None
        i = self.loans.index(x)
        self.loans.remove(x)
        self.changed()
        return i, x

    def restore_loan(self, saved):
        i, x = saved
        if not self.get_loan(x["id"]):
            self.loans.insert(min(i, len(self.loans)), x)
            self.changed()

    def loan_totals(self):
        """(to get, to give)."""
        return (sum(x["amount"] for x in self.loans if x["get"]),
                sum(x["amount"] for x in self.loans if not x["get"]))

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
        """(income, spent) of the Wallet: every entry, or only one month's ("2026-11") if given."""
        mine = [it for it in self.items if it["list_id"] == list_id
                and (month is None or expense_day(it)[:7] == month)]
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

    def package_shown(self, p, today=None):
        """Shopping shows packages on their way, and those delivered (or ticked Received) in the last week."""
        if not self.package_done(p):
            return True
        day = p.get("delivered_at") or p.get("received_at")
        if not day:
            return True           # no day to go by: kept until you clear it
        today = today or dt.date.today()
        try:
            return dt.date.fromisoformat(day[:10]) >= today - dt.timedelta(days=RECENT_DAYS)
        except ValueError:
            return True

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
                    if o.get("state") == "delivered":
                        p.update(state="delivered", delivered_at=o.get("delivered") or p.get("delivered_at"))
                    out["updated"].append(p)
                else:
                    p = dict(PACKAGE_DEFAULTS, id=new_id(), number=n, name=name, created=when,
                             carrier=order_carrier(n, o.get("service")), events=[], **fields)
                    if o.get("state") == "delivered":
                        p.update(state="delivered", delivered_at=o.get("delivered"))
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
