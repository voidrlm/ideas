"""List your unread Microsoft Teams messages without marking anything as read.

Run as a script in the same Python as ideas_orders (its runtime, with Playwright) and prints one JSON
object.  No GTK in here.

How it signs in: like ideas_orders, it doesn't.  It copies the cookies of the Chrome profile that is
signed in to Microsoft into a private profile of its own (~/.cache/ideas/chrome-teams), where Chrome
runs with no window.

Why nothing is marked as read.  A chat becomes read when a client moves its "consumption horizon"
(the last message you've seen); reading conversations and messages never moves it.  And:
  * Normally Teams' own code doesn't run at all.  A blank page is served locally on the Teams
    address, the chat-service token Teams left in that origin's storage is picked up, and the chats
    are read with plain GET requests.
  * When that token has expired (and on the first run), Teams is loaded just long enough to renew
    it.  Every request that could change something (anything but GET, except to the sign-in
    service and Teams' token exchange) is refused, websockets, service workers and shared workers
    are off, and the page is told it is hidden, which is when Teams leaves chats unread.

Output: {"ok": true, "chats": [chat, ...]} | {"ok": false, "error": "..."}
chat:    {"id", "kind", "title", "url", "time", "unread", "messages": [message, ...]}   newest chat first
         kind: chat | meeting | channel
message: {"id", "from", "time", "text", "quote": {"from", "text"} | null, "url"}       oldest first

    ~/.local/share/ideas/orders-runtime/bin/python ideas_teams.py [--chats] [--show]
"""

import asyncio
import base64
import contextlib
import datetime as dt
import fcntl
import html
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

PROFILE = os.path.join(orders.CACHE, "chrome-teams")
COOKIE_DOMAINS = {"login": "%login.microsoftonline.com", "teams": "%teams.microsoft.com",
                  "cloud": "%teams.cloud.microsoft"}

TEAMS_URL = "https://teams.microsoft.com/v2/"
# Where Teams web may live; its token is kept in the storage of whichever one it used last.
ORIGINS = ("https://teams.cloud.microsoft", "https://teams.microsoft.com")
TEAMS_HOSTS = {urllib.parse.urlsplit(o).hostname for o in ORIGINS} | {"teams.live.com"}
SIGNIN_HOSTS = orders.MS_SIGNIN_HOSTS
BLANK_PATH = "/v2/ideas-blank"          # answered locally, never requested from Teams
READ_ONLY = ("GET", "HEAD", "OPTIONS")

RENEW_WAIT = 75          # seconds for Teams to renew its token
SIGNIN_GRACE = 6         # seconds on Microsoft's sign-in page before it counts as signed out
PAGE_SIZE = 50           # newest messages read per unread conversation
MAX_CHATS = 60

# Conversations that aren't chats: 48:notifications (Activity), 48:calllogs, 48:mentions, 48:saved…
SYSTEM_PREFIX = "48:"
MESSAGE_TYPES = ("Text", "RichText")     # RichText/Html, RichText/Media_Card…; not ThreadActivity/*, Event/*


# --------------------------------------------------------------------------- reading the answers

def token_claims(token):
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, AttributeError):
        return {}


def _from_me(msg, me):
    """Messages carry the sender as …/contacts/8:orgid:<your object id>."""
    return bool(me) and (msg.get("from") or "").lower().rstrip("/").endswith(me.lower())


def _num(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def read_up_to(conv):
    """The id of the last message you've read in a conversation (0: never opened)."""
    horizon = ((conv.get("properties") or {}).get("consumptionhorizon") or "").split(";")
    return _num(horizon[0]) or (_num(horizon[1]) if len(horizon) > 1 else 0)


def conversation_kind(conv):
    t = ((conv.get("threadProperties") or {}).get("productThreadType") or "").lower()
    if "channel" in t or "space" in t or conv.get("id", "").endswith("@thread.tacv2"):
        return "channel"
    return "meeting" if "meeting" in t else "chat"


def _hidden(conv):
    props = {**(conv.get("threadProperties") or {}), **(conv.get("properties") or {})}
    return any(str(props.get(k, "")).lower() == "true" for k in ("hidden", "ishidden", "isdeleted"))


def might_be_unread(conv, me):
    """Whether the conversation's newest message is one you haven't read (and didn't write)."""
    cid = conv.get("id") or ""
    last = conv.get("lastMessage") or {}
    if not cid or cid.startswith(SYSTEM_PREFIX) or _hidden(conv) or not last.get("id"):
        return False
    if _from_me(last, me):
        return False
    return _num(last["id"]) > read_up_to(conv)


QUOTE = re.compile(r"(?is)<blockquote\b[^>]*>(.*?)</blockquote>")
QUOTE_AUTHOR = re.compile(r"(?is)<strong\b[^>]*>(.*?)</strong>")


def split_quote(content):
    """(the message's own HTML, {"from", "text"} of the message it replies to, or None).

    A reply carries the message it answers as <blockquote itemtype=".../Reply"><strong>Author</strong>
    <span itemprop="time"></span><p itemprop="preview">text</p></blockquote> in front of its own text.
    """
    m = QUOTE.search(content or "")
    if not m:
        return content or "", None
    inner = m.group(1)
    a = QUOTE_AUTHOR.search(inner)
    author = html_text(a.group(1)) if a else ""
    text = html_text(QUOTE_AUTHOR.sub("", inner, count=1) if a else inner)
    if len(text) > 240:
        text = text[:239] + "…"
    rest = (content[:m.start()] + content[m.end():]).strip()
    return rest, ({"from": author, "text": text} if text or author else None)


def message_text(msg):
    """Plain text of a message (without the message it replies to)."""
    return html_text(split_quote(msg.get("content") or "")[0])


def html_text(body):
    """Plain text of some HTML: tags dropped, entities decoded, whitespace tidied."""
    body = body or ""
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", body)
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|li|blockquote)>", "\n", body)
    body = re.sub(r"(?i)<img\b[^>]*>", "[image]", body)
    body = html.unescape(re.sub(r"<[^>]+>", "", body))
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in body.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def message_link(cid, mid):
    q = urllib.parse.quote
    return f"https://teams.microsoft.com/l/message/{q(cid, safe='')}/{q(str(mid), safe='')}"


def unread_messages(conv, messages, me):
    """The messages of a conversation after the last one you read, oldest first."""
    seen = read_up_to(conv)
    out = []
    for m in messages:
        if _num(m.get("id")) <= seen or _from_me(m, me):
            continue
        if not (m.get("messagetype") or "").startswith(MESSAGE_TYPES):
            continue
        if (m.get("properties") or {}).get("deletetime"):
            continue
        own, quote = split_quote(m.get("content") or "")
        text = html_text(own)
        if not text:
            continue
        out.append({"id": str(m["id"]), "from": (m.get("imdisplayname") or "").strip(),
                    "time": m.get("originalarrivaltime") or m.get("composetime") or "",
                    "text": text, "quote": quote, "url": message_link(conv["id"], m["id"])})
    out.sort(key=lambda m: _num(m["id"]))
    return out


def chat_entry(conv, messages):
    props = conv.get("threadProperties") or {}
    senders = list(dict.fromkeys(m["from"] for m in messages if m["from"]))
    title = (props.get("topic") or props.get("spaceThreadTopic") or ", ".join(senders)
             or (conv.get("lastMessage") or {}).get("imdisplayname") or "Chat")
    last = messages[-1]
    return {"id": conv["id"], "kind": conversation_kind(conv), "title": title.strip(),
            "url": last["url"], "time": last["time"], "unread": len(messages), "messages": messages}


# --------------------------------------------------------------------------- Teams in Chrome

# Runs before any page script.  On Teams' own pages: no shared or service workers (their requests
# can't be filtered), and the page believes it is in the background, which is when Teams leaves
# chats unread.
INIT_JS = """(() => {
  if (!/(^|\\.)teams\\.(microsoft\\.com|cloud\\.microsoft|live\\.com)$/.test(location.hostname)) return;
  try { delete window.SharedWorker; window.SharedWorker = undefined; } catch (e) {}
  try { Object.defineProperty(Navigator.prototype, 'serviceWorker', {get: () => undefined, configurable: true}); } catch (e) {}
  try {
    Object.defineProperty(Document.prototype, 'visibilityState', {get: () => 'hidden', configurable: true});
    Object.defineProperty(Document.prototype, 'hidden', {get: () => true, configurable: true});
    Document.prototype.hasFocus = () => false;
  } catch (e) {}
})();"""

# In the page: a chat-service token Teams left in this origin's storage, if still valid.
PROBE_JS = r"""() => {
  const now = Date.now() / 1000;
  let token = null, region = null;
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i), v = localStorage.getItem(k) || '';
    if (/accesstoken/i.test(k) && /ic3\.teams\.office\.com/.test(k)) {
      try {
        const o = JSON.parse(v);
        if (o.secret && Number(o.expiresOn) > now + 120) token = o.secret;
      } catch (e) {}
    }
    if (!region) {
      const m = /\/api\/chatsvc\/([a-z]+)\b/.exec(v);
      if (m) region = m[1];
    }
  }
  return {token, region};
}"""

# In the blank page: GET requests to the chat service, nothing else.
GET_JS = r"""async ({token, urls}) => Promise.all(urls.map(async url => {
  const r = await fetch(url, {headers: {Authorization: 'Bearer ' + token}});
  if (!r.ok) return {status: r.status};
  return {status: r.status, data: await r.json()};
}))"""


def is_teams_host(host):
    return bool(host) and (host in TEAMS_HOSTS or host.endswith(".teams.microsoft.com"))


def write_allowed(method, url):
    """May this request leave the browser?  The rule that keeps Teams read-only.

    Reads always may.  Anything else only goes to Microsoft's sign-in service or Teams' own token
    exchange, which hand out tokens and nothing more.
    """
    if method in READ_ONLY:
        return True
    u = urllib.parse.urlsplit(url)
    if u.hostname in SIGNIN_HOSTS:
        return True
    return is_teams_host(u.hostname) and u.path.startswith("/api/authsvc/")


class Teams:
    def __init__(self, ctx, account=None):
        self.ctx = ctx
        self.account = account          # the Microsoft account to pick if Microsoft asks
        self.page = None
        self.refused = []

    async def start(self):
        await self.ctx.route("**/*", self._route)
        await self.ctx.route_web_socket("**/*", lambda ws: ws.close())
        await self.ctx.add_init_script(INIT_JS)
        self.page = await self.ctx.new_page()

    async def _route(self, route):
        req = route.request
        u = urllib.parse.urlsplit(req.url)
        if is_teams_host(u.hostname) and u.path == BLANK_PATH:
            await route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>Ideas</title>")
        elif write_allowed(req.method, req.url):
            await route.continue_()
        else:
            self.refused.append(f"{req.method} {u.hostname}{u.path[:70]}")
            await route.abort()

    async def probe(self):
        try:
            return await self.page.evaluate(PROBE_JS)
        except Exception:               # noqa: BLE001 — the page is navigating
            return {}

    async def stored_token(self):
        """A valid token from an earlier run, picked up from a blank page.  No Teams code runs."""
        for origin in ORIGINS:
            await self.page.goto(origin + BLANK_PATH)
            p = await self.probe()
            if p.get("token"):
                return p
        return None

    async def renewed_token(self):
        """Load Teams so it renews its token, then leave for a blank page."""
        await self.page.goto(TEAMS_URL, wait_until="commit", timeout=orders.PAGE_WAIT)
        deadline, on_signin_since = time.time() + RENEW_WAIT, None
        while time.time() < deadline:
            host = urllib.parse.urlsplit(self.page.url).hostname or ""
            if host in SIGNIN_HOSTS:
                if await orders.microsoft_step(self.page, self.account):
                    on_signin_since = None                          # it moved on
                    await self.page.wait_for_timeout(1500)
                    continue
                on_signin_since = on_signin_since or time.time()
                if time.time() - on_signin_since > SIGNIN_GRACE:      # not just passing through
                    raise Problem("Not signed in to Teams in Chrome. Open teams.microsoft.com in Chrome, "
                                  "sign in with \"Stay signed in\", then try again")
            else:
                on_signin_since = None
                if is_teams_host(host):
                    p = await self.probe()
                    if p.get("token"):
                        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(self.page.url))
                        await self.page.goto(origin + BLANK_PATH)      # Teams' code stops here
                        again = await self.probe()
                        return again if again.get("token") else p
            await self.page.wait_for_timeout(400)
        raise Problem("Teams didn't load in time. Try again")

    async def get(self, token, urls):
        return await self.page.evaluate(GET_JS, {"token": token, "urls": urls})


async def fetch_unread(ctx, chats_only=False, account=None):
    t = Teams(ctx, account)
    await t.start()
    info = await t.stored_token() or await t.renewed_token()
    token, region = info["token"], info.get("region") or "amer"
    me = token_claims(token).get("oid") or ""
    base = f"/api/chatsvc/{region}/v1/users/ME/conversations"

    (listing,) = await t.get(token, [f"{base}?view=msnp24Equivalent&pageSize=200"])
    if listing["status"] in (401, 403):
        raise Problem("Teams refused the sign-in. Open Teams in Chrome once, then try again")
    if listing["status"] != 200:
        raise Problem(f"Teams answered {listing['status']} for your chats")
    convs = [c for c in listing["data"].get("conversations") or [] if might_be_unread(c, me)]
    if chats_only:
        convs = [c for c in convs if conversation_kind(c) != "channel"]
    convs = convs[:MAX_CHATS]

    chats = []
    for i in range(0, len(convs), 6):
        batch = convs[i:i + 6]
        answers = await t.get(token, [f"{base}/{urllib.parse.quote(c['id'], safe='')}/messages"
                                      f"?view=msnp24Equivalent&pageSize={PAGE_SIZE}" for c in batch])
        for conv, a in zip(batch, answers):
            msgs = unread_messages(conv, (a.get("data") or {}).get("messages") or [], me)
            if msgs:
                chats.append(chat_entry(conv, msgs))
    chats.sort(key=lambda c: c["time"], reverse=True)
    return chats, sorted(set(t.refused))


@contextlib.contextmanager
def profile_lock(timeout=240):
    """One Chrome at a time in PROFILE: fetching chats and ideas_presence's sign-in share it."""
    os.makedirs(orders.CACHE, exist_ok=True)
    with open(PROFILE + ".lock", "w") as f:
        deadline = time.time() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() > deadline:
                    raise Problem("Teams is busy in another fetch. Try again in a minute")
                time.sleep(1)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


async def fetch_all(show=False, chats_only=False, account=None):
    with profile_lock():
        return await _fetch_all(show, chats_only, account)


async def _fetch_all(show=False, chats_only=False, account=None):
    from playwright.async_api import async_playwright
    root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to Teams in "
                                                     "Google Chrome first.")
    orders.prepare_profile(root, prof, PROFILE)
    proc, port = orders.start_chrome(orders.chrome_binary(root), show=show, profile=PROFILE,
                                     extra=["--disable-shared-workers"])
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            chats, refused = await fetch_unread(browser.contexts[0], chats_only=chats_only, account=account)
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return {"ok": True, "chats": chats, "refused": refused, "profile": os.path.basename(prof),
            "fetched": dt.datetime.now().astimezone().isoformat(timespec="seconds")}


def run(account=None, timeout=180, chats_only=False):
    """Called by the app: fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result.

    {"ok": false, "error", "accounts": [...]} means: pick one of these Microsoft accounts and pass it.
    """
    py = orders.ensure_runtime()
    args = [py, "-I", os.path.abspath(__file__)] + (["--chats"] if chats_only else []) \
        + ([f"--account={account}"] if account else [])
    return orders.run_child(args, timeout, "Reading Teams failed")


def main():
    account = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--account=")), None)
    try:
        out = asyncio.run(fetch_all(show="--show" in sys.argv, chats_only="--chats" in sys.argv, account=account))
    except orders.NeedAccount as e:
        out = {"ok": False, "error": str(e), "accounts": e.accounts}
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"Teams: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
