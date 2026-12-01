"""List your unread Facebook Marketplace chats without marking anything as read.

Run as a script in the same Python as ideas_orders (its runtime, with Playwright) and prints one JSON
object.  No GTK in here.

How it signs in: like ideas_orders, it doesn't.  It copies the cookies of the Chrome profile that is
signed in to Messenger into a private profile of its own (~/.cache/ideas/chrome-marketplace), where
Chrome runs with no window, and opens messenger.com's Marketplace folder there.

Why nothing is marked as read.  Messenger's web app talks to Facebook over one websocket (the
"lightspeed" gateway): the page sends tasks (mark this chat read, send a delivery receipt, fetch more
chats, ...) and Facebook answers with rows to store (chats, messages, contacts).  Here:
  * Every task the page sends is refused except one: fetch a range of chats (label 145).  Marking a
    chat read, delivery receipts and typing are all tasks, so none of them leave the browser.  Sync
    requests (which only ask for what changed) and the gateway's own acks and pings go through.
  * Every HTTP request but GET/HEAD/OPTIONS is refused, and the other websockets (presence, calls,
    the MQTT chat channel) are closed, so you don't show up as active either.
  * The page is told it is hidden and has no focus, and nothing is ever clicked or opened.
Messenger shows the first few Marketplace chats; older ones are asked for with the same fetch-a-range
task the page sends when you scroll, a few pages at most.

Output: {"ok": true, "chats": [chat, ...]} | {"ok": false, "error": "..."}
chat:    {"id", "title", "url", "time", "last", "unread", "messages": [message, ...]}   newest chat first
         title: "Name · Listing", as Messenger shows it; last: the newest message's time in ms
message: {"id", "from", "time", "text", "quote": null}                                  oldest first

    ~/.local/share/ideas/orders-runtime/bin/python ideas_marketplace.py [--show]
"""

import asyncio
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402
from ideas_orders import Problem  # noqa: E402

PROFILE = os.path.join(orders.CACHE, "chrome-marketplace")
COOKIE_DOMAINS = {"messenger": "%messenger.com", "facebook": "%facebook.com"}
MESSENGER = "https://www.messenger.com"
INBOX_URL = MESSENGER + "/marketplace/"
READ_ONLY = ("GET", "HEAD", "OPTIONS")

MARKETPLACE = -12           # the Marketplace folder: the parent thread key of every Marketplace chat
SYNC_GROUP = 1              # the sync group of ordinary chats (95 is end-to-end encrypted ones)
LIST_TASK = "145"           # "fetch a range of chats": the only task that may leave the browser
EXTRA_PAGES = 5             # older pages of Marketplace chats asked for, at most
LOAD_WAIT = 45              # seconds for Messenger to load the first page
QUIET = 2.0                 # seconds with nothing new before the answer counts as complete
OWN_STREAMS = 0x7000        # gateway stream ids used for our own page requests (the page counts up from 0)

LABELS = re.compile(rb'label\\*"\s*:\s*\\*"(\d+)')


# --------------------------------------------------------------------------- the gateway's frames

def split_frames(data):
    """The gateway frames in one websocket message: [(kind, stream, body)].

    0x0f opens a stream, 0x0d carries data on it (its body starts with two bytes: a sequence number
    and 0x80), 0x0c acks, 0x0e closes it; 0x09-0x0b are pings.  Stream ids are 2 bytes and lengths 3,
    both little-endian.
    """
    out, i = [], 0
    while i < len(data):
        kind = data[i]
        if kind in (0x0c, 0x0d, 0x0f) and i + 6 <= len(data):
            stream = int.from_bytes(data[i + 1:i + 3], "little")
            n = int.from_bytes(data[i + 3:i + 6], "little")
            out.append((kind, stream, data[i + 6:i + 6 + n]))
            i += 6 + n
        elif kind == 0x0e and i + 3 <= len(data):
            out.append((kind, int.from_bytes(data[i + 1:i + 3], "little"), b""))
            i += 3
        elif kind in (0x09, 0x0a, 0x0b):
            out.append((kind, None, b""))
            i += 1
        else:
            out.append((None, None, data[i:]))
            break
    return out


def frame(kind, stream, body):
    return bytes([kind]) + stream.to_bytes(2, "little") + len(body).to_bytes(3, "little") + body


def send_allowed(data):
    """May this websocket message from the page reach Facebook?  The rule that keeps it read-only.

    Anything carrying tasks only if every task is "fetch a range of chats".  Messages without tasks
    are sync requests (which only ask what changed), acks and pings.
    """
    if b"tasks" not in data:
        return True
    labels = set(LABELS.findall(data))
    return bool(labels) and labels <= {LIST_TASK.encode()}


def _value(a):
    """Lightspeed's encoded arguments: [19, "123"] is a 64-bit number, [9] is null."""
    if isinstance(a, list) and a:
        if a[0] == 19 and len(a) > 1:
            return int(a[1])
        if a[0] == 9:
            return None
    return a


def ls_calls(step, out=None):
    """The stored procedures in a Lightspeed answer, in order: [(name, [args])]."""
    out = [] if out is None else out
    if isinstance(step, list):
        if len(step) >= 2 and step[0] == 5 and isinstance(step[1], str):
            out.append((step[1], [_value(a) for a in step[2:]]))
        else:
            for s in step:
                ls_calls(s, out)
    return out


def answer_calls(body):
    """The stored procedures in one 0x0d frame's body (empty if it isn't a Lightspeed answer)."""
    if len(body) < 3 or body[1] != 0x80:
        return []
    try:
        payload = json.loads(body[2:]).get("payload")
        return ls_calls(json.loads(payload).get("step")) if payload else []
    except (ValueError, AttributeError):
        return []


def _arg(args, i):
    return args[i] if i < len(args) else None


# --------------------------------------------------------------------------- what came back

class Inbox:
    """Chats, messages and names, as Facebook's answers store them."""

    def __init__(self):
        self.threads = {}       # thread key -> {"last", "read", "snippet", "name", "folder"}
        self.messages = {}      # message id -> {"thread", "time", "from", "text", "admin"}
        self.names = {}         # contact id -> name
        self.cards = {}         # message id -> title of the card it carries (a shared listing, a prompt)
        self.range = None       # (oldest activity ms, more to fetch?, oldest thread key) of the folder
        self.changed = time.time()

    def feed(self, calls):
        for name, a in calls:
            if name in ("deleteThenInsertThread", "updateOrInsertThread") and _arg(a, 7):
                self.threads[a[7]] = {"last": _arg(a, 0) or 0, "read": _arg(a, 1) or 0, "snippet": _arg(a, 2) or "",
                                      "name": _arg(a, 3) or "", "folder": _arg(a, 35)}
            elif name == "upsertMessage" and _arg(a, 8):
                self.messages[a[8]] = {"thread": _arg(a, 3), "time": _arg(a, 5) or 0, "from": _arg(a, 10),
                                       "text": _arg(a, 0), "admin": bool(_arg(a, 12))}
            elif name == "verifyContactRowExists" and _arg(a, 0) and _arg(a, 3):
                self.names[a[0]] = a[3]
            elif name == "insertXmaAttachment" and isinstance(_arg(a, 30), str) and _arg(a, 58):
                self.cards[a[30]] = a[58]
            elif name == "upsertSyncGroupThreadsRange" and _arg(a, 0) == SYNC_GROUP and _arg(a, 1) == MARKETPLACE:
                self.range = (_arg(a, 2), bool(_arg(a, 3)), _arg(a, 5))
            else:
                continue
            self.changed = time.time()

    def unread_chats(self, me):
        chats = []
        for key, t in self.threads.items():
            if t["folder"] != MARKETPLACE or t["last"] <= t["read"]:
                continue
            here = sorted((m | {"id": mid} for mid, m in self.messages.items() if m["thread"] == key),
                          key=lambda m: m["time"])
            if here and here[-1]["from"] == me:
                continue                # you wrote last
            msgs = [m for m in here if m["time"] > t["read"] and m["from"] != me and not m["admin"]]
            out = [{"id": m["id"], "from": self.names.get(m["from"], ""), "time": iso(m["time"]),
                    "text": (m["text"] or "").strip() or self.cards.get(m["id"]) or "Sent an attachment",
                    "quote": None} for m in msgs]
            if not out:                 # unread, but nothing here to show: what the chat list shows
                out = [{"id": "", "from": "", "time": iso(t["last"]), "text": t["snippet"] or "New message",
                        "quote": None}]
            chats.append({"id": str(key), "title": t["name"] or "Marketplace chat",
                          "url": f"{MESSENGER}/marketplace/t/{key}/", "time": iso(t["last"]),
                          "last": str(t["last"]), "unread": len(out), "messages": out})
        chats.sort(key=lambda c: int(c["last"]), reverse=True)
        return chats


def iso(ms):
    """Milliseconds since 1970 -> '2026-11-30T17:10:15.123Z'."""
    d = dt.datetime.fromtimestamp((ms or 0) / 1000, dt.timezone.utc)
    return d.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------- Messenger in Chrome

# Runs before any page script: no shared or service workers (their traffic can't be filtered), and the
# page believes it's in the background with no focus.
INIT_JS = """(() => {
  try { delete window.SharedWorker; window.SharedWorker = undefined; } catch (e) {}
  try { Object.defineProperty(Navigator.prototype, 'serviceWorker', {get: () => undefined, configurable: true}); } catch (e) {}
  try {
    Object.defineProperty(Document.prototype, 'visibilityState', {get: () => 'hidden', configurable: true});
    Object.defineProperty(Document.prototype, 'hidden', {get: () => true, configurable: true});
    Document.prototype.hasFocus = () => false;
  } catch (e) {}
})();"""

SIGNED_OUT_JS = """() => !!document.querySelector('input[name=pass], input[type=password], form[action*="login"]')"""


class Messenger:
    def __init__(self, ctx):
        self.ctx = ctx
        self.inbox = Inbox()
        self.page = None
        self.server = None          # Facebook's end of the chat websocket
        self.template = None        # app id, version and cursor from the page's own fetch-a-range task
        self.asked = set()          # ranges already asked for
        self.stream = OWN_STREAMS
        self.mine = set()           # our streams: their answers aren't passed to the page
        self.refused = []

    async def start(self):
        await self.ctx.route("**/*", self._route)
        await self.ctx.route_web_socket("**/*", self._socket)
        await self.ctx.add_init_script(INIT_JS)
        self.page = await self.ctx.new_page()

    async def _route(self, route):
        req = route.request
        if req.method in READ_ONLY:
            await route.continue_()
        else:
            u = urllib.parse.urlsplit(req.url)
            self.refused.append(f"{req.method} {u.hostname}{u.path[:60]}")
            await route.abort()

    async def _socket(self, ws):
        if not urllib.parse.urlsplit(ws.url).path.startswith("/ws/lightspeed"):
            await ws.close()            # presence, calls, the realtime channel
            return
        server = ws.connect_to_server()
        self.server = server

        def from_page(msg):
            data = msg if isinstance(msg, bytes) else msg.encode()
            if not send_allowed(data):
                self.refused.append("task " + ",".join(sorted(x.decode() for x in set(LABELS.findall(data)))))
                return
            self._learn(data)
            server.send(msg)

        def from_facebook(msg):
            data = msg if isinstance(msg, bytes) else msg.encode()
            to_page = True
            for kind, stream, body in split_frames(data):
                if stream in self.mine:
                    to_page = False
                    if kind == 0x0d and body:
                        server.send(frame(0x0c, stream, body[:1] + b"\x00"))       # ack it
                    elif kind == 0x0e:
                        server.send(bytes([0x0e]) + stream.to_bytes(2, "little"))
                if kind == 0x0d:
                    self.inbox.feed(answer_calls(body))
            if to_page:
                ws.send(msg)
        ws.on_message(from_page)
        server.on_message(from_facebook)

    def _learn(self, data):
        """Keep what the page's own fetch of the Marketplace folder carries, to ask for older pages."""
        if self.template or LIST_TASK.encode() not in data:
            return
        for kind, _stream, body in split_frames(data):
            if kind != 0x0d or body[1:2] != b"\x80":
                continue
            try:
                outer = json.loads(body[2:])
                payload = json.loads(outer["payload"])
                for t in payload.get("tasks") or ():
                    task = json.loads(t["payload"])
                    if task.get("parent_thread_key") == MARKETPLACE and task.get("sync_group") == SYNC_GROUP:
                        self.template = {"app_id": outer["app_id"], "version_id": payload["version_id"],
                                         "cursor": task.get("cursor")}
            except (ValueError, KeyError, TypeError):
                continue

    def ask_older(self):
        """Ask for the Marketplace chats older than those loaded, as the page does when you scroll."""
        oldest, more, key = self.inbox.range or (None, False, None)
        if not (more and self.template and self.server) or (oldest, key) in self.asked:
            return False
        self.asked.add((oldest, key))
        self.stream += 1
        self.mine.add(self.stream)
        n = len(self.asked)
        task = {"is_after": 0, "parent_thread_key": MARKETPLACE, "reference_thread_key": key,
                "reference_activity_timestamp": oldest, "additional_pages_to_fetch": 0,
                "cursor": self.template["cursor"], "messaging_tag": None, "sync_group": SYNC_GROUP}
        payload = {"epoch_id": int(time.time() * 1000) << 22, "version_id": self.template["version_id"],
                   "tasks": [{"failure_count": None, "label": LIST_TASK, "payload": json.dumps(task),
                              "queue_name": "trq", "task_id": 90000 + n}]}
        body = json.dumps({"app_id": self.template["app_id"], "payload": json.dumps(payload),
                           "request_id": 90000 + n, "type": 3}).encode()
        self.server.send(frame(0x0f, self.stream, b"{}") + frame(0x0d, self.stream, b"\x00\x80" + body))
        return True

    async def signed_out(self):
        u = urllib.parse.urlsplit(self.page.url)
        if "/login" in u.path or "/checkpoint" in u.path:
            return True
        try:
            return await self.page.evaluate(SIGNED_OUT_JS)
        except Exception:               # noqa: BLE001 — the page is navigating
            return False


async def fetch_unread(ctx):
    me = next((c["value"] for c in await ctx.cookies(MESSENGER) if c["name"] == "c_user"), None)
    if not me:
        raise Problem("Not signed in to Messenger in Chrome. Open messenger.com in Chrome, sign in, then try again")
    m = Messenger(ctx)
    await m.start()
    await m.page.goto(INBOX_URL, wait_until="domcontentloaded", timeout=orders.PAGE_WAIT)
    deadline = time.time() + LOAD_WAIT
    while time.time() < deadline:
        if await m.signed_out():
            raise Problem("Not signed in to Messenger in Chrome. Open messenger.com in Chrome, sign in, "
                          "then try again")
        if m.inbox.range:
            if len(m.asked) < EXTRA_PAGES and m.ask_older():
                deadline = max(deadline, time.time() + 15)
            elif time.time() - m.inbox.changed > QUIET:
                break
        await m.page.wait_for_timeout(250)
    else:
        if not m.inbox.range:
            raise Problem("Messenger didn't load your Marketplace chats. Try again")
    return m.inbox.unread_chats(int(me)), sorted(set(m.refused))


keep_session_cookies = orders.keep_session_cookies


async def fetch_all(show=False):
    from playwright.async_api import async_playwright
    root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to messenger.com in "
                                                     "Google Chrome first.")
    orders.prepare_profile(root, prof, PROFILE)
    keep_session_cookies(PROFILE)
    proc, port = orders.start_chrome(orders.chrome_binary(root), show=show, profile=PROFILE,
                                     extra=["--disable-shared-workers"])
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            chats, refused = await fetch_unread(browser.contexts[0])
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return {"ok": True, "chats": chats, "refused": refused, "profile": os.path.basename(prof),
            "fetched": dt.datetime.now().astimezone().isoformat(timespec="seconds")}


def run(timeout=150):
    """Called by the app: fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result."""
    return orders.run_child([orders.ensure_runtime(), "-I", os.path.abspath(__file__)], timeout,
                            "Reading Marketplace failed")


def main():
    try:
        out = asyncio.run(fetch_all(show="--show" in sys.argv))
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"Marketplace: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
