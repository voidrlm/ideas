"""Ideas itself on your phone: what Remote Access serves besides the agents.

The lists and their to-dos, Shopping with its packages, the Wallet (income, spending, loans) and the
fetched lists (Canvas, Teams, iCloud Reminders), read from and written to the same data file the app
uses.  The app watches that file and takes changes in as they happen (Store.reload), and every call
here starts by doing the same, so the two never work on an old copy for longer than a moment.

No GTK: this runs inside the Remote Access service (ideas_remote).  GdkPixbuf, when it's there, makes
the small versions of attached images that travel to the phone.
"""

import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find the other modules
import ideas_core as core  # noqa: E402
import ideas_git as gitx  # noqa: E402
import ideas_track as track  # noqa: E402

WALLET_OPEN_SECONDS = 15 * 60       # how long the Wallet stays open on a phone after its password
MAX_IMAGE = 190 * 1024              # an image sent from the phone (it shrinks it first)
GIT_FRESH = 15           # seconds a look at a folder's git is good for
FETCHED = ("canvas", "teams", "whatsapp", "icloud")
FETCH_NAMES = {"canvas": "Canvas", "teams": "Teams", "whatsapp": "WhatsApp", "icloud": "iCloud Reminders", "orders": "your orders",
               "packages": "your packages"}


class Problem(Exception):
    """Something the person can do something about; the message says what."""


def currency_symbol():
    """"$", or whatever money is written with here."""
    import locale
    try:
        locale.setlocale(locale.LC_MONETARY, "")
        return locale.localeconv().get("currency_symbol") or "$"
    except (locale.Error, ValueError):
        return "$"


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def package_summary(p):
    """(status line, tone) for a package, as the app shows it.  tone: "", "good", "warn", "out", "bad"."""
    if p.get("received") and p.get("state") != "delivered":
        return "Received", "good"
    if p.get("order_status") and not (p["carrier"] in track.LIVE and p.get("state")):
        parts = [p["order_status"]]
        if p.get("order_eta") and not re.search(r"\d", p["order_status"]):
            parts.append(f"arriving {track.friendly_date(p['order_eta'])}")
        return " · ".join(parts), {"delayed": "warn", "out": "out", "delivered": "good"}.get(p.get("order_state"), "")
    if p["carrier"] not in track.LIVE:
        return f"Open on {track.carrier_name(p['carrier'])} to see where it is", ""
    if p.get("error") and not p.get("state"):
        return p["error"], "bad"
    state = p.get("state")
    if not state:
        return "Not checked yet", ""
    parts = [p.get("status") or ""]
    if state == "delivered" and p.get("delivered_at"):
        parts = [f"Delivered {track.friendly_date(p['delivered_at'])}"]
    elif p.get("eta"):
        parts.append(f"arriving {track.friendly_date(p['eta'])}")
    if p.get("where") and state != "delivered":
        parts.append(p["where"])
    return " · ".join(x for x in parts if x), {"delivered": "good", "delayed": "warn", "out": "out"}.get(state, "")


def package_site(p):
    if p.get("store") and (not p["number"] or p["carrier"] == "other"):
        return p.get("track_url") or p.get("url") or ""
    return track.tracking_url(p["carrier"], p["number"]) or ""


def looks_like_tracking(text):
    n = track.normalize(text)
    return bool(re.fullmatch(r"[0-9A-Z]{8,34}", n)) and track.detect_carrier(n) is not None


class App:
    """One per service.  Every method is one request from a linked phone (`device`: its id)."""

    def __init__(self, data_file, start_agent=None, agents=lambda: {}):
        self.lock = threading.RLock()
        self.store = core.Store(data_file, cleanup=False)
        self.start_agent = start_agent      # (agent, folder, argv prompt parts…) -> session id; set by ideas_remote
        self.agents = agents                # () -> {agent: program}
        self.unlocked = {}                  # device -> when the Wallet locks again
        self.undo = {}                      # device -> function that takes back its last delete
        self.busy = set()                   # what's being fetched right now
        self.notes = {}                     # kind -> (what the last fetch said, when)
        self.git = {}                       # folder -> {"at", "repos"}: what's uncommitted or unpushed there
        self.git_looking = set()
        self.sent = {}                      # ids of changes made offline that have arrived (so none lands twice)

    # ------------------------------------------------------------------ what's shown

    def _colors(self):
        return dict(core.COLORS)

    def _wallet_open(self, device):
        s = self.store
        if not s.wallet_has_password():
            return True
        if self.unlocked.get(device, 0) > time.time():
            self.unlocked[device] = time.time() + WALLET_OPEN_SECONDS
            return True
        return False

    def overview(self, device):
        """The sidebar: every shown list with how much is open in it."""
        with self.lock:
            s = self.store
            s.reload()
            counts, colors, out = s.open_counts(), self._colors(), []
            for lst in s.shown_lists:
                kind = lst.get("kind")
                row = {"id": lst["id"], "name": lst["name"], "kind": kind or "",
                       "color": colors.get(lst.get("color"), "#3584e4"), "count": counts.get(lst["id"], 0),
                       "folder": bool(lst.get("folder"))}
                if kind == "wallet":
                    row["count"] = 0
                    row["locked"] = not self._wallet_open(device)
                    if not row["locked"]:
                        income, spent = s.month_totals(lst["id"])
                        row["balance"] = round(income - spent, 2)
                        row["spent"] = round(spent, 2)
                else:
                    # What's on top of the list: it shows on the folder, so you needn't open it to know.
                    top = next((it for _h, its in s.sections(lst["id"]) for it in its if not it["done"]), None)
                    if top:
                        row["peek"] = top["title"][:120]
                        if top.get("due"):
                            row["peek_due"] = top["due"]
                if kind == "shopping":
                    row["packages"] = sum(1 for p in s.packages if not s.package_done(p))
                out.append(row)
            return {"lists": out, "busy": sorted(self.busy), "currency": currency_symbol(),
                    "colors": core.COLOR_NAMES}

    def _item(self, it, kind):
        d = {"id": it["id"], "group": it.get("group") or "", "title": it["title"], "notes": it["notes"], "priority": it["priority"],
             "done": it["done"], "images": list(it["images"]), "working": bool(it.get("claude_run")),
             "agent": it.get("agent") or "", "created": it.get("created") or ""}
        if kind == "wallet":
            d.update(amount=it.get("amount") or 0, income=bool(it.get("income")), day=core.expense_day(it))
        if it.get("due"):
            d["due"] = it["due"]
        if it.get("url"):
            d["url"] = it["url"]
        if it.get("canvas_id"):
            d.update(course=it.get("course") or "", what=it.get("canvas_kind") or "", fetched=True)
        if it.get("icloud_id"):
            d.update(fetched=True)
        chat = core.chat_kind(it)                # an unread Teams or WhatsApp chat
        if chat:
            d.update(fetched=True, unread=it.get("unread") or 0, when=core.chat_time(it) or "", via=chat,
                     what=it.get(f"{chat}_kind") or "", chat=it.get(f"{chat}_chat") or "",
                     account=it.get("whatsapp_account") or ("main" if chat == "whatsapp" else ""),
                     reply=it.get("chat_reply") or None, can_reply=it.get("teams_kind") != "channel",
                     messages=[{"from": m.get("from") or "", "time": m.get("time") or "", "text": m.get("text") or "",
                                "quote": m.get("quote") or ""} for m in core.chat_messages(it)[-40:]])
        return d

    def _package(self, p):
        status, tone = package_summary(p)
        return {"id": p["id"], "name": p["name"] or (core.STORE_NAMES.get(p.get("store") or "", "") + " order"
                                                     if p.get("store") else ""),
                "number": p["number"], "carrier": track.carrier_name(p["carrier"]), "status": status, "tone": tone,
                "done": self.store.package_done(p), "received": bool(p.get("received")),
                "live": p["carrier"] in track.LIVE, "url": package_site(p), "detail": p.get("detail") or "",
                "store": core.STORE_NAMES.get(p.get("store") or "", ""),
                "events": [{"time": e.get("time") or "", "text": e.get("text") or e.get("status") or "",
                            "where": e.get("where") or ""} for e in list(p.get("events") or ())[:12]]}

    def list_view(self, device, list_id, show_done=False, search=""):
        """Everything one list shows (or, with `search`, what matches in every list)."""
        with self.lock:
            s = self.store
            s.reload()
            if search.strip():
                names = {x["id"]: x["name"] for x in s.lists}
                wallet = {x["id"] for x in s.lists if x.get("kind") == "wallet"}
                hide = wallet if not self._wallet_open(device) else set()
                items = [dict(self._item(it, "wallet" if it["list_id"] in wallet else ""), list=names.get(it["list_id"], ""))
                         for _h, its in s.sections(None, search=search) for it in its if it["list_id"] not in hide]
                return {"search": search, "sections": [{"title": "", "items": items[:200]}] if items else []}
            lst = s.get_list(list_id)
            if not lst or not s.list_shown(list_id):
                raise Problem("That list isn't there any more")
            kind = lst.get("kind") or ""
            out = {"id": lst["id"], "name": lst["name"], "kind": kind, "builtin": bool(kind),
                   "color": self._colors().get(lst.get("color"), "#3584e4"),
                   "folder": core.short_path(lst.get("folder") or "") or "", "sections": [],
                   "agents": sorted(a for a in self.agents() if a != "opencode") if lst.get("folder") else []}
            if kind == "wallet":
                if not self._wallet_open(device):
                    out["locked"] = True
                    return out
                income, spent = s.month_totals(list_id)
                get, give = s.loan_totals()
                out["summary"] = {"income": round(income, 2), "spent": round(spent, 2),
                                  "balance": round(income - spent, 2)}
                out["loans"] = [{"id": x["id"], "name": x["name"], "amount": x["amount"], "get": bool(x["get"])}
                                for x in s.loans]
                out["loan_totals"] = {"get": round(get, 2), "give": round(give, 2), "net": round(get - give, 2)}
                out["has_password"] = s.wallet_has_password()
                out["currency"] = currency_symbol()
            mine = [it for it in s.items if it["list_id"] == list_id]
            out["done_count"] = 0 if kind == "wallet" else sum(1 for it in mine if it["done"])
            if kind == "wallet":
                for month, items in s.wallet_months(list_id):
                    inc, sp = core.totals(items)
                    try:
                        title = dt.date.fromisoformat(month + "-01").strftime("%B %Y")
                    except ValueError:
                        title = month
                    out["sections"].append({"title": title, "income": round(inc, 2), "spent": round(sp, 2),
                                            "items": [self._item(it, kind) for it in items]})
            elif not kind:
                # A list of your own: its groups, each with what's in it (an empty one too: it's somewhere
                # to drop a to-do), after the to-dos that are in none.
                groups = s.list_groups(list_id)
                out["groups"] = [{"id": g["id"], "name": g["name"]} for g in groups]
                open_ = [it for it in mine if not it["done"]]
                out["sections"].append({"title": "", "group": "", "items": [self._item(it, kind) for it in open_
                                                                           if not s.item_group(it)]})
                for g in groups:
                    out["sections"].append({"title": g["name"], "group": g["id"],
                                            "items": [self._item(it, kind) for it in open_ if s.item_group(it) == g["id"]]})
                done = sorted((it for it in mine if it["done"]), key=lambda it: it["completed_at"] or "", reverse=True)
                if show_done and done:
                    out["sections"].append({"title": "Completed", "items": [self._item(it, kind) for it in done]})
            else:
                for head, items in s.sections(list_id, show_completed=show_done):
                    out["sections"].append({"title": head or "", "items": [self._item(it, kind) for it in items]})
            if kind == "shopping":
                shown = [p for p in s.packages if s.package_shown(p)]
                out["packages"] = [self._package(p) for p in shown if not s.package_done(p)]
                out["delivered"] = [self._package(p) for p in shown if s.package_done(p)]
            folder = lst.get("folder")
            if folder and os.path.isdir(folder):        # a folder with git in it: what could be committed and pushed
                key = "push:" + lst["id"]
                repos, (note, when) = self._git_look(folder), self.notes.get(key, ("", 0))
                note = note if time.time() - when < 600 else ""
                if repos or key in self.busy or note:
                    out["git"] = {"busy": key in self.busy, "note": note, "repos": [
                        {"name": st["name"], "branch": st["branch"] or "", "ahead": st["ahead"], "count": len(st["files"]),
                         "files": [[code, path] for code, path in st["files"][:30]]} for st in repos or ()]}
            if kind == "whatsapp":          # your accounts: their chats are shown together or one at a time
                import ideas_whatsapp as whatsapp
                counts = {}
                for it in mine:
                    if it.get("whatsapp_chat") and not it["done"]:
                        key = it.get("whatsapp_account") or "main"
                        counts[key] = counts.get(key, 0) + 1
                out["accounts"] = [{"id": a.id, "name": a.name, "count": counts.get(a.id, 0)}
                                   for a in whatsapp.accounts(s.settings)]
            fetch = {"shopping": "orders"}.get(kind, kind if kind in FETCHED else "")
            if fetch:
                note, when = self.notes.get(fetch, ("", 0))
                out["fetch"] = {"kind": fetch, "busy": fetch in self.busy, "note": note if time.time() - when < 600 else "",
                                "label": "Fetch Orders" if fetch == "orders" else "Fetch"}
            return out

    # ------------------------------------------------------------------ what changes

    def op(self, device, name, a):
        """One change asked for by the phone.  Returns what the page needs back ({"ok": True, ...})."""
        fn = getattr(self, "op_" + re.sub(r"[^a-z_]", "", name.replace(".", "_")), None)
        if not fn:
            raise Problem("This page is older than Ideas on your computer. Reload it.")
        # A change made while the phone was offline carries an id of its own ("cid"): if the phone never
        # heard that it arrived, it sends it again, and it mustn't be done twice.
        cid = str(a.get("cid") or "")[:64]
        with self.lock:
            if cid and cid in self.sent:
                return {"ok": True, "again": True}
            self.store.reload()
            out = dict({"ok": True}, **(fn(device, a) or {}))
            if cid:
                self.sent[cid] = time.time()
                for old in list(self.sent)[:-500]:
                    del self.sent[old]
            return out

    def _own_item(self, a, device=None):
        it = self.store.get_item(str(a.get("id") or ""))
        if not it or not self.store.list_shown(it["list_id"]):
            raise Problem("That one isn't there any more")
        if self.store.list_kind(it["list_id"]) == "wallet" and device is not None and not self._wallet_open(device):
            raise Problem("The Wallet is locked")
        return it

    def op_add(self, device, a):
        s, text = self.store, str(a.get("text") or "").strip()
        lst = s.get_list(str(a.get("list") or ""))
        if not lst or not s.list_shown(lst["id"]):
            raise Problem("That list isn't there any more")
        if not text:
            raise Problem("Type something first")
        kind = lst.get("kind")
        if kind == "shopping" and looks_like_tracking(text):
            p, new = s.add_package(text)
            if new and p["carrier"] in track.LIVE:
                self._bg("packages", lambda: self._check_packages([p["id"]]))
            return {"said": (f"Tracking {track.carrier_name(p['carrier'])} package {p['number']}" if new
                             else f"Already tracking {p['name'] or p['number']}")}
        if kind == "wallet":
            if not self._wallet_open(device):
                raise Problem("The Wallet is locked")
            tab = a.get("tab") or "spent"
            title, amount, sign = core.parse_money(text)
            if amount is None:
                raise Problem("Add the amount too, like “Kashif 250”" if tab == "loans" else
                              "Add the amount too, like “Lunch 12.50”")
            if tab == "loans":
                s.add_loan(title[:1].upper() + title[1:] or "Someone", amount,
                           (a.get("side") == "get") if sign is None else sign)
                return {}
            income = (tab == "income") if sign is None else sign
            title = title[:1].upper() + title[1:] or ("Income" if income else "Spent")
            s.add_item(title, lst["id"], amount=amount, income=income, spent_on=dt.date.today().isoformat())
            return {}
        p = core.parse_quick(text, [x["name"] for x in s.shown_lists])
        target = s.list_by_name(p["list_name"]) if p["list_name"] else lst
        if target.get("kind") == "wallet":
            raise Problem("Open the Wallet to add to it")
        s.add_item(p["title"], target["id"], priority=p["priority"])
        return {"said": f"Added to {target['name']}"} if target is not lst else {}

    def op_done(self, device, a):
        it = self._own_item(a, device)
        self.store.set_done(it["id"], bool(a.get("done")))

    def op_update(self, device, a):
        it = self._own_item(a, device)
        ch = {}
        if "title" in a and str(a["title"]).strip():
            ch["title"] = str(a["title"]).strip()[:500]
        if "notes" in a:
            ch["notes"] = str(a["notes"])[:20000]
        if "priority" in a:
            ch["priority"] = max(0, min(3, int(a["priority"] or 0)))
        if self.store.list_kind(it["list_id"]) == "wallet":
            if "amount" in a:
                _t, amount, _s = core.parse_money(str(a["amount"]))
                if amount is None:
                    raise Problem("That isn't an amount")
                ch["amount"] = amount
            if "income" in a:
                ch["income"] = bool(a["income"])
        if "group" in a and not self.store.list_kind(it["list_id"]):
            gid = str(a["group"] or "")
            if gid != (self.store.item_group(it) or ""):
                self.store.place_item(it["id"], gid or None)
        if "list" in a and a["list"] != it["list_id"]:
            target = self.store.get_list(str(a["list"]))
            if not target or target.get("kind") == "wallet" or self.store.list_kind(it["list_id"]) == "wallet":
                raise Problem("It can't move there")
            ch["list_id"] = target["id"]
        if ch:
            self.store.update_item(it["id"], **ch)

    # -- groups in a list of your own

    def _own_list(self, a):
        lst = self.store.get_list(str(a.get("list") or ""))
        if not lst or not self.store.list_shown(lst["id"]):
            raise Problem("That list isn't there any more")
        if lst.get("kind"):
            raise Problem("Only your own lists can have groups")
        return lst

    def op_group_add(self, _device, a):
        group = self.store.add_group(self._own_list(a)["id"], a.get("name") or "")
        if not group:
            raise Problem("Give the group a name")
        return {"group": group["id"]}

    def op_group_rename(self, _device, a):
        if not self.store.rename_group(self._own_list(a)["id"], str(a.get("group") or ""), a.get("name") or ""):
            raise Problem("That group isn't there any more")

    def op_group_delete(self, _device, a):
        if not self.store.delete_group(self._own_list(a)["id"], str(a.get("group") or "")):
            raise Problem("That group isn't there any more")

    def op_place(self, device, a):
        """A to-do dragged somewhere: into a group (or out of them all), above another to-do or at the end."""
        it = self._own_item(a, device)
        if self.store.list_kind(it["list_id"]):
            raise Problem("This list keeps its own order")
        self.store.place_item(it["id"], str(a.get("group") or "") or None, str(a.get("before") or "") or None)

    def op_delete(self, device, a):
        it = self._own_item(a, device)
        removed = self.store.delete_items([it["id"]])
        self.undo[device] = lambda: self.store.restore_items(removed)
        return {"undo": f"Deleted “{it['title'][:40]}”"}

    def op_clear_done(self, device, a):
        s, lid = self.store, str(a.get("list") or "")
        if s.list_kind(lid) == "wallet":
            raise Problem("The Wallet has nothing to clear")
        ids = [it["id"] for it in s.items if it["list_id"] == lid and it["done"]]
        if ids:
            removed = s.delete_items(ids)
            self.undo[device] = lambda: s.restore_items(removed)
            return {"undo": f"Cleared {plural(len(ids), 'completed to-do')}"}

    def op_undo(self, device, _a):
        fn = self.undo.pop(device, None)
        if fn:
            fn()

    # -- lists

    def op_list_add(self, _device, a):
        name = str(a.get("name") or "").strip()[:60]
        if not name:
            raise Problem("Give the list a name")
        color = a.get("color") if a.get("color") in core.COLOR_NAMES else "blue"
        return {"id": self.store.add_list(name, color)["id"]}

    def op_list_rename(self, _device, a):
        name, lst = str(a.get("name") or "").strip()[:60], self.store.get_list(str(a.get("id") or ""))
        if not lst or lst.get("kind"):
            raise Problem("That list keeps its name")
        if name:
            self.store.update_list(lst["id"], name=name)

    def op_list_delete(self, device, a):
        saved = self.store.delete_list(str(a.get("id") or ""))
        if not saved:
            raise Problem("That list can't be deleted")
        self.undo[device] = lambda: self.store.restore_list(saved)
        return {"undo": f"Deleted “{saved[1]['name']}”"}

    # -- images

    def image(self, device, name, small=False):
        """(bytes, content type) of an attached image, shrunk for the phone: at most 1280 px (160 for small)."""
        with self.lock:
            s = self.store
            s.reload()
            if not re.fullmatch(r"[0-9a-f]{16}\.[a-z]{3,4}", name or ""):
                raise Problem("No such image")
            owner = next((it for it in s.items if name in it["images"]), None)
            if not owner or (s.list_kind(owner["list_id"]) == "wallet" and not self._wallet_open(device)):
                raise Problem("No such image")
            path = s.image_path(name)
        side = 160 if small else 1280
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
            _fmt, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
            scale = min(1.0, side / max(w, h, 1))
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, max(1, int(w * scale)), max(1, int(h * scale)), True)
            pb = pb.apply_embedded_orientation() or pb
            if pb.get_has_alpha():      # JPEG has no transparency: put it on white
                pb = pb.composite_color_simple(pb.get_width(), pb.get_height(), GdkPixbuf.InterpType.BILINEAR,
                                               255, 8, 0xffffff, 0xffffff)
            ok, data = pb.save_to_bufferv("jpeg", ["quality"], ["70" if small else "78"])
            if ok:
                return bytes(data), "image/jpeg"
        except Exception:       # no GdkPixbuf, or a file it can't read: send it as it is, if it's small enough
            pass
        try:
            if os.path.getsize(path) > 600 * 1024:
                raise Problem("That image is too big to show here")
            with open(path, "rb") as f:
                ext = os.path.splitext(name)[1].lstrip(".")
                return f.read(), {"jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(ext, f"image/{ext}")
        except OSError as e:
            raise Problem("No such image") from e

    def op_image_add(self, device, a):
        it = self._own_item(a, device)
        try:
            data = base64.b64decode(str(a.get("data") or ""), validate=True)
        except ValueError as e:
            raise Problem("That image didn't arrive whole") from e
        if not data or len(data) > MAX_IMAGE or data[:3] != b"\xff\xd8\xff":
            raise Problem("That image is too big")
        name = self.store.new_image_name(".jpg")
        with open(self.store.image_path(name), "wb") as f:
            f.write(data)
        self.store.add_images(it["id"], [name])

    def op_image_remove(self, device, a):
        it = self._own_item(a, device)
        self.store.remove_image(it["id"], str(a.get("name") or ""))

    # -- Wallet and loans

    def op_wallet_unlock(self, device, a):
        if not self.store.check_wallet_password(str(a.get("password") or "")):
            time.sleep(1)
            raise Problem("That isn't the password")
        self.unlocked[device] = time.time() + WALLET_OPEN_SECONDS

    def op_wallet_lock(self, device, _a):
        self.unlocked.pop(device, None)

    def _loan(self, device, a):
        if not self._wallet_open(device):
            raise Problem("The Wallet is locked")
        x = self.store.get_loan(str(a.get("id") or ""))
        if not x:
            raise Problem("That one isn't there any more")
        return x

    def op_loan_update(self, device, a):
        x, ch = self._loan(device, a), {}
        if str(a.get("name") or "").strip():
            ch["name"] = str(a["name"]).strip()[:80]
        if "amount" in a:
            _t, amount, _s = core.parse_money(str(a["amount"]))
            if amount is None:
                raise Problem("That isn't an amount")
            ch["amount"] = amount
        if "get" in a:
            ch["get"] = bool(a["get"])
        self.store.update_loan(x["id"], **ch)

    def op_loan_delete(self, device, a):
        x = self._loan(device, a)
        saved = self.store.delete_loan(x["id"])
        self.undo[device] = lambda: self.store.restore_loan(saved)
        return {"undo": f"{x['name']}: paid back" if a.get("paid") else f"Deleted “{x['name']}”"}

    # -- packages

    def _pkg(self, a):
        p = self.store.get_package(str(a.get("id") or ""))
        if not p:
            raise Problem("That package isn't there any more")
        return p

    def op_package_update(self, _device, a):
        p, ch = self._pkg(a), {}
        if "name" in a:
            ch["name"] = str(a["name"]).strip()[:120]
        if "received" in a:
            ch["received"] = bool(a["received"])
            ch["received_at"] = dt.date.today().isoformat() if a["received"] else None
        self.store.update_package(p["id"], **ch)

    def op_package_delete(self, device, a):
        p = self._pkg(a)
        saved = self.store.delete_package(p["id"])
        self.undo[device] = lambda: self.store.restore_package(saved)
        return {"undo": f"Stopped tracking {p['name'] or p['number'] or 'it'}"}

    # -- sending a to-do to a coding agent

    def op_send(self, _device, a):
        s, it = self.store, self._own_item(a)
        lst = s.get_list(it["list_id"])
        agent = str(a.get("agent") or "claude")
        if not lst.get("folder") or not os.path.isdir(lst["folder"]):
            raise Problem("Link a folder to this list first (on your computer: Edit List…)")
        if not self.start_agent:
            raise Problem("Agents can't be started right now")
        images = [s.image_path(n) for n in it["images"]]
        run = core.new_id()
        os.makedirs(s.claude_runs_dir, exist_ok=True)
        sid = self.start_agent(agent, lst["folder"], core.claude_prompt([it], lst["name"], s.image_path),
                               [s.images_dir] if images else (), images, os.path.join(s.claude_runs_dir, run),
                               a.get("cols"))
        s.start_claude_run([it["id"]], run, agent)
        return {"session": sid}

    # -- fetching (Canvas, Teams, iCloud Reminders, store orders, package status)

    def _bg(self, kind, work):
        if kind in self.busy:
            return
        self.busy.add(kind)

        def run():
            try:
                said = work()
            except Exception as e:          # say it on the phone instead of dying quietly in a thread
                said = str(e) or f"Couldn't read {FETCH_NAMES.get(kind, kind)}"
            finally:
                self.busy.discard(kind)
            self.notes[kind] = (said or "", time.time())
        threading.Thread(target=run, daemon=True).start()

    def _check_packages(self, ids=None):
        with self.lock:
            self.store.reload()
            todo = [(p["id"], p["carrier"], p["number"]) for p in self.store.packages
                    if p["carrier"] in track.LIVE and (p["id"] in ids if ids else not self.store.package_done(p))]
        for pid, carrier, number in todo:
            try:
                res, err = track.fetch(carrier, number), None
            except Exception as e:
                res, err = None, str(e) or "Couldn't check it"
            with self.lock:
                self.store.reload()
                self.store.set_tracking(pid, res, err)
        return f"Checked {plural(len(todo), 'package')}" if todo else ""

    def _fetch(self, kind):
        s = self.store
        if kind == "packages":
            return self._check_packages()
        res = read_outside(kind, s.settings.get(f"{kind}_account"))
        if kind == "orders":
            if res.get("error"):
                return str(res["error"])
            with self.lock:
                s.reload()
                out = s.sync_orders(res)
            live = [p["id"] for p in out["added"] + out["updated"] if p["carrier"] in track.LIVE]
            if live:
                self._check_packages(live)
            n = len({p["id"] for p in out["added"] + out["updated"]})
            return f"{plural(n, 'order')} on the way" if n else "Nothing on its way"
        if res.get("accounts"):
            return f"Pick your account for {FETCH_NAMES[kind]} in Ideas on your computer first (press Fetch there)."
        if not res.get("ok"):
            return str(res.get("error") or f"Couldn't read {FETCH_NAMES[kind]}")
        with self.lock:
            s.reload()
            if kind == "canvas":
                out = s.sync_canvas(res.get("todos") or [], res.get("canvas") or "")
                n = len(res.get("todos") or [])
                return (f"{plural(len(out['added']), 'new to-do')} from Canvas" if out["added"] else
                        f"{plural(n, 'to-do')} pending in Canvas" if n else "Nothing pending in Canvas")
            if kind in core.CHAT_KINDS:
                missed = ""
                if kind == "teams":
                    out = s.sync_teams(res.get("chats") or [])
                else:                       # an account that couldn't be read keeps its chats, and is named
                    read = [r for r in res.get("read") or () if isinstance(r, dict)]
                    out = s.sync_whatsapp(res.get("chats") or [], unread_in=[r["id"] for r in read if r.get("ok")])
                    missed = " ".join(str(r.get("error") or f"{r.get('name')} couldn't be read") for r in read if not r.get("ok"))
                new = len(out["added"]) + len(out["reopened"])
                n = sum(1 for it in s.items if it.get(f"{kind}_chat") and not it["done"])
                name = FETCH_NAMES[kind]
                said = (f"{plural(new, 'chat')} with new messages in {name}" if new else
                        f"{plural(n, 'unread chat')} in {name}" if n else f"No unread chats in {name}")
                return f"{said}. {missed}" if missed else said
            out = s.sync_icloud(res.get("reminders") or [], res.get("lists") or ())
            n = len(res.get("reminders") or [])
            return (f"{plural(len(out['added']), 'new reminder')} from iCloud" if out["added"] else
                    f"{plural(n, 'reminder')} to do in iCloud" if n else "Nothing to do in iCloud")

    # -- answering a Teams or WhatsApp chat (the sending itself is the readers': ideas_remote)

    def chat_to_answer(self, item_id, kind):
        """The chat an unread-chat item of `kind` is, for a reply to be sent to: only one that's in your list."""
        with self.lock:
            self.store.reload()
            it = self.store.get_item(str(item_id))
            if not it or core.chat_kind(it) != kind or not self.store.module_on(kind):
                raise Problem("That chat isn't in the list any more")
            if it.get("teams_kind") == "channel":
                raise Problem("A channel's posts are answered in their own thread: open this one in Teams.")
            return it[f"{kind}_chat"], it["title"]

    def chat_answered(self, item_id, text):
        with self.lock:
            self.store.reload()
            self.store.set_chat_reply(str(item_id), text)

    # -- git in a list's folder: commit what's there and push it (ideas_git, as the app's own menu does)

    def _git_look(self, folder):
        """The repositories under `folder` with something to commit or push, as last looked; None before
        the first look.  Looking is done on the side, and again when the last look is a while ago: git
        can be slow, and the phone asks for the list every few seconds."""
        seen = self.git.get(folder)
        if (not seen or time.time() - seen["at"] > GIT_FRESH) and folder not in self.git_looking:
            self.git_looking.add(folder)

            def look():
                try:
                    repos = gitx.folder_status(folder)
                except Exception:           # noqa: BLE001 — no git, a folder that went away…
                    repos = []
                finally:
                    self.git_looking.discard(folder)
                self.git[folder] = {"at": time.time(), "repos": repos}
            threading.Thread(target=look, daemon=True).start()
        return seen["repos"] if seen else None

    def _push(self, folder):
        every = gitx.folder_repos(folder)
        repos = [st for st in every if gitx.has_work(st)]
        if not repos:
            return "Nothing to commit or push"
        smart = gitx.find_smart_commit()
        paths = [st["path"] for st in every]
        results = [gitx.commit_and_push(st["path"], smart, st["name"],
                                        [p for p in paths if p != st["path"] and p.startswith(st["path"].rstrip(os.sep) + os.sep)])
                   for st in repos]
        self.git.pop(folder, None)
        ok, failed = [r for r in results if r["pushed"]], [r for r in results if r["error"]]
        said = []
        if len(ok) == 1 and ok[0]["committed"]:
            said.append(f"Pushed {ok[0]['name']}: {ok[0]['committed']}")
        elif ok:
            said.append(("Committed and pushed " if any(r["committed"] for r in ok) else "Pushed ")
                        + ", ".join(r["name"] for r in ok))
        said += [f"{r['name']}: {r['error']}" for r in failed]
        return ". ".join(said)

    def op_push(self, _device, a):
        lst = self.store.get_list(str(a.get("id") or ""))
        if not lst or not self.store.list_shown(lst["id"]):
            raise Problem("That list isn't there any more")
        folder = lst.get("folder")
        if not folder or not os.path.isdir(folder):
            raise Problem("This list has no folder linked")
        key = "push:" + lst["id"]
        if key in self.busy:
            return {"said": "Already on it…"}
        self._bg(key, lambda: self._push(folder))
        return {"said": "Committing and pushing… this takes a moment"}

    def op_fetch(self, _device, a):
        kind = str(a.get("kind") or "")
        if kind not in FETCH_NAMES or (kind in FETCHED and not self.store.module_on(kind)):
            raise Problem("That can't be fetched")
        if kind in self.busy:
            return {"said": "Already fetching…"}
        self._bg(kind, lambda: self._fetch(kind))
        return {"said": f"Reading {FETCH_NAMES[kind]}… this takes a moment"}


# --------------------------------------------------------------------------- reading the outside world

def read_here(kind, account=None):
    """What the app's own Fetch buttons read: the stores' orders, Canvas, Teams, WhatsApp or iCloud Reminders."""
    if kind == "orders":
        import ideas_orders as orders
        return orders.run()
    if kind == "canvas":
        import ideas_canvas as canvas
        return canvas.run(account=account)
    if kind == "teams":
        import ideas_teams as teams
        return teams.run(account=account)
    if kind == "whatsapp":
        import ideas_whatsapp as whatsapp
        return whatsapp.run()
    import ideas_icloud as icloud
    return icloud.run()


def read_outside(kind, account=None):
    """read_here() in a program of its own.  It drives Google Chrome, which needs far more memory than the
    Remote Access service is allowed, so with systemd it runs as its own unit."""
    args = [shutil.which("python3") or sys.executable, "-I", os.path.abspath(__file__), f"--fetch={kind}"]
    if account:
        args.append(f"--account={account}")
    if shutil.which("systemd-run"):
        args = ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
                "--description=Ideas: fetch for your phone", *args]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=420, stdin=subprocess.DEVNULL)
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        return {"error": "It took too long"}
    except (OSError, ValueError, IndexError):
        return {"error": f"Couldn't read {FETCH_NAMES.get(kind, kind)}"}
    return res if isinstance(res, dict) else {"error": f"Couldn't read {FETCH_NAMES.get(kind, kind)}"}


if __name__ == "__main__":
    opts = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    if opts.get("fetch") in ("orders",) + FETCHED:
        try:
            out = read_here(opts["fetch"], opts.get("account"))
        except Exception as e:      # whatever went wrong, the service gets told in words
            out = {"error": str(e) or "It didn't work"}
        print(json.dumps(out))
