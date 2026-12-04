"""List your unread Microsoft Teams messages without marking anything as read, and send a reply you wrote.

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

The one thing it writes.  A reply: words you typed, to a chat that's in your list.  That one request (a
POST of the message to that chat, and no other) is let through once, while it's being made; the rule
that refuses everything else stays as it is, and the chat's "read up to here" is never moved.

Output: {"ok": true, "chats": [chat, ...]} | {"ok": false, "error": "..."}
chat:    {"id", "kind", "title", "url", "time", "unread", "messages": [message, ...]}   newest chat first
         kind: chat | meeting | channel
message: {"id", "from", "time", "text", "quote": {"from", "text"} | null, "url"}       oldest first

    ~/.local/share/ideas/orders-runtime/bin/python ideas_teams.py [--chats] [--show]

--send reads {"chat", "text"} from stdin and sends that reply.

--serve keeps the same read-only Chrome open for a while and answers questions, a line of JSON each, for
choosing messages on the phone: your recent chats, a chat's latest messages (yours too, with their
pictures and the names of their files), and the pictures themselves.  See serve().

The documents of the messages you choose are fetched too.  They're kept in SharePoint or OneDrive, which
wants a session of its own: Microsoft's sign-in hands the browser one (you're signed in already, so there
is nothing to type), and the one request that finishes that is the only thing ever sent to SharePoint
that isn't a plain read.
"""

import asyncio
import base64
import contextlib
import datetime as dt
import fcntl
import hashlib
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
REPLY_MAX = 4000         # characters in a reply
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


def html_text(body, image="[image]"):
    """Plain text of some HTML: tags dropped, entities decoded, whitespace tidied.  image: what stands
    for a picture, or a function of the <img> tag that says."""
    body = body or ""
    body = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", body)
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|li|blockquote)>", "\n", body)
    body = re.sub(r"(?i)<img\b[^>]*>", (lambda m: image(m.group(0))) if callable(image) else image, body)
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


# --------------------------------------------------------------------------- a chat, to choose messages from

RECENT_CHATS = 200       # chats offered, newest first (Teams lists that many)
THREAD_SIZE = 60         # newest messages of the chat you open
NAME_PAGE = 20           # messages read from a chat only to learn who it's with
IDLE = 100               # seconds --serve stays open with nothing asked
MEDIA_HOSTS = (".asm.skype.com", ".asyncgw.teams.microsoft.com")       # where Teams keeps a chat's pictures
MEDIA_LIMIT = 12 << 20
MEDIA_KINDS = ((b"\xff\xd8\xff", "jpg", "image/jpeg"), (b"\x89PNG\r\n", "png", "image/png"),
               (b"GIF8", "gif", "image/gif"), (b"RIFF", "webp", "image/webp"))
NOT_SHOWN = ("RichText/Media_Call",)        # recordings and voicemail: nothing to read
DOC_LIMIT = 25 << 20     # a document bigger than this isn't fetched
DOCS_AT_ONCE = 6         # documents fetched for the messages chosen at one time
DOC_SIGNIN_WAIT = 40     # seconds for Microsoft's sign-in to hand over a SharePoint session
SHAREPOINT_SIGNIN = "/_forms/default.aspx"      # where it's handed over
SHAREPOINT_COOKIES = ("FedAuth", "rtFa")        # the session
GUID = re.compile(r"^\{?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?$")


def is_sharepoint(url):
    """Is this an address in SharePoint or OneDrive for work (where Teams keeps a chat's documents)?"""
    u = urllib.parse.urlsplit(url if isinstance(url, str) else "")
    return u.scheme == "https" and bool(u.hostname) and u.hostname.endswith(".sharepoint.com")


def document_addresses(f):
    """Where a document attached to a message can be fetched from, best first; [] if it isn't kept in
    SharePoint.  The site's own download page is asked by the document's id, then by where it is."""
    info = f.get("fileInfo") if isinstance(f.get("fileInfo"), dict) else {}
    site = next((u for u in (info.get("siteUrl"), f.get("baseUrl")) if is_sharepoint(u)), "").rstrip("/")
    item = next((i.strip("{}") for i in (info.get("itemId"), f.get("itemid"), f.get("id"))
                 if isinstance(i, str) and GUID.match(i)), "")
    direct = next((u for u in (info.get("fileUrl"), f.get("objectUrl")) if is_sharepoint(u)), "")
    out = []
    if site and item:
        out.append(f"{site}/_layouts/15/download.aspx?UniqueId={item}")
    if site and direct:
        out.append(f"{site}/_layouts/15/download.aspx?SourceUrl={urllib.parse.quote(direct, safe='')}")
    if direct:
        out.append(direct)
    return out


def safe_name(name):
    """A document's name as part of a file's name here."""
    name = re.sub(r"[^\w.\- ]", "_", name).strip(" .")
    return name[-90:] or "document"

IMG_TAG = re.compile(r"(?is)<img\b[^>]*>")
ATTRIBUTE = re.compile(r'([a-zA-Z_:-]+)\s*=\s*"([^"]*)"')


def _attributes(tag):
    return {k.lower(): html.unescape(v) for k, v in ATTRIBUTE.findall(tag)}


def _is_media(url):
    u = urllib.parse.urlsplit(url or "")
    return u.scheme == "https" and (u.hostname or "").endswith(MEDIA_HOSTS)


def message_pictures(content):
    """The pictures pasted into a message: [{"url", "w", "h"}].  Emoji aren't pictures."""
    out = []
    for tag in IMG_TAG.findall(content or ""):
        a = _attributes(tag)
        if "emoji" not in a.get("itemtype", "").lower() and _is_media(a.get("src")):
            out.append({"url": a["src"], "w": _num(a.get("width")), "h": _num(a.get("height"))})
    return out


def _picture_word(tag):
    """What an <img> reads as: an emoji is itself, a picture that message_pictures() found is nothing."""
    a = _attributes(tag)
    if "emoji" in a.get("itemtype", "").lower():
        return a.get("alt") or ""
    return "" if _is_media(a.get("src")) else "[image]"


def message_files(msg):
    """The documents attached to a message: [{"name", "type", "url", "get": where to fetch it from}]."""
    raw = (msg.get("properties") or {}).get("files")
    try:
        files = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    out = []
    for f in files if isinstance(files, list) else ():
        if not isinstance(f, dict):
            continue
        info = f.get("fileInfo") if isinstance(f.get("fileInfo"), dict) else {}
        name = str(f.get("fileName") or f.get("title") or "").strip()
        url = next((u for u in (info.get("shareUrl"), f.get("objectUrl"), info.get("fileUrl"))
                    if isinstance(u, str) and u.startswith("https://")), "")
        if name:
            out.append({"name": name[:200], "type": str(f.get("fileType") or f.get("type") or "")[:12].lower(),
                        "url": url, "get": document_addresses(f)})
    return out


def sender_id(msg):
    """Who wrote a message: the object id at the end of …/contacts/8:orgid:<id>."""
    return (msg.get("from") or "").rstrip("/").rsplit(":", 1)[-1].lower()


def thread_messages(messages, me):
    """A chat's messages as they're shown for choosing, oldest first, yours too:
    {"id", "from", "mine", "time", "text", "quote", "pictures": [{"url", "w", "h"}], "files": [...]}"""
    out = []
    for m in messages:
        kind = m.get("messagetype") or ""
        if not kind.startswith(MESSAGE_TYPES) or kind.startswith(NOT_SHOWN):
            continue
        if (m.get("properties") or {}).get("deletetime"):
            continue
        own, quote = split_quote(m.get("content") or "")
        text, pictures, files = html_text(own, _picture_word), message_pictures(own), message_files(m)
        if not (text or pictures or files):
            continue
        out.append({"id": str(m["id"]), "from": (m.get("imdisplayname") or "").strip(), "mine": _from_me(m, me),
                    "time": m.get("originalarrivaltime") or m.get("composetime") or "",
                    "text": text, "quote": quote, "pictures": pictures, "files": files})
    out.sort(key=lambda m: _num(m["id"]))
    return out


def _last_time(conv):
    last = conv.get("lastMessage") or {}
    return last.get("originalarrivaltime") or last.get("composetime") or ""


def recent_conversations(convs):
    """The chats and meeting chats you could open in Teams, newest first."""
    found = [c for c in convs
             if c.get("id") and not c["id"].startswith(SYSTEM_PREFIX) and not _hidden(c)
             and conversation_kind(c) != "channel" and (c.get("lastMessage") or {}).get("id")]
    found.sort(key=_last_time, reverse=True)
    return found[:RECENT_CHATS]


def other_person(conv, me):
    """In a chat between two people (19:<id>_<id>@unq.gbl.spaces): the one who isn't you."""
    m = re.fullmatch(r"19:([0-9a-f-]{36})_([0-9a-f-]{36})@unq\.gbl\.spaces", (conv.get("id") or "").lower())
    if not m or not me:
        return ""
    a, b = m.groups()
    return b if a == me.lower() else a if b == me.lower() else ""


def chat_title(conv, me, names, spoke=()):
    """What a chat goes by: its topic, the person it's with, or the people who wrote in it lately.
    names: object id -> name, from every message seen; spoke: ids of this chat's recent senders."""
    props = conv.get("threadProperties") or {}
    topic = (props.get("topic") or props.get("spaceThreadTopic") or "").strip()
    if topic:
        return topic
    other = other_person(conv, me)
    if other:
        return names.get(other, "")
    people = [names[i] for i in dict.fromkeys(spoke) if i != (me or "").lower() and names.get(i)]
    return ", ".join(people[:3]) + (" and others" if len(people) > 3 else "")


def chat_row(conv, me, title):
    last = conv.get("lastMessage") or {}
    said = ""
    if (last.get("messagetype") or "").startswith(MESSAGE_TYPES):
        own = split_quote(last.get("content") or "")[0]
        said = html_text(own, lambda tag: _picture_word(tag) or " Picture ")
        said = re.sub(r"\s+", " ", said).strip()[:140] or ("Sent a file" if message_files(last) else "")
    return {"id": conv["id"], "kind": conversation_kind(conv), "title": title or "Chat", "time": _last_time(conv),
            "said": said, "by": (last.get("imdisplayname") or "").strip(), "mine": _from_me(last, me),
            "unread": might_be_unread(conv, me)}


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


# In the blank page: the one message you wrote, to the one chat it's for.
SEND_JS = r"""async ({token, url, body}) => {
  const r = await fetch(url, {method: 'POST', body: JSON.stringify(body),
                              headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'}});
  let data = null;
  try { data = await r.json(); } catch (e) {}
  return {status: r.status, data};
}"""


def reply_text(text):
    text = str(text or "").replace("\r\n", "\n").strip()
    if not text:
        raise Problem("Write something first")
    if len(text) > REPLY_MAX:
        raise Problem(f"That's too long for one message ({REPLY_MAX} characters at most)")
    return text


def reply_html(text):
    """Your words as Teams keeps a message: a paragraph a line, nothing in them read as markup."""
    return "".join(f"<p>{html.escape(line, quote=False) or '&nbsp;'}</p>" for line in text.split("\n"))


def is_teams_host(host):
    return bool(host) and (host in TEAMS_HOSTS or host.endswith(".teams.microsoft.com"))


def write_allowed(method, url):
    """May this request leave the browser?  The rule that keeps Teams read-only.

    Reads always may.  Anything else only goes to Microsoft's sign-in service, Teams' own token
    exchange, or the page where the sign-in gives SharePoint its session: they hand out tokens and
    sessions and nothing more.
    """
    if method in READ_ONLY:
        return True
    u = urllib.parse.urlsplit(url)
    if u.hostname in SIGNIN_HOSTS:
        return True
    if method == "POST" and is_sharepoint(url) and u.path == SHAREPOINT_SIGNIN:
        return True                     # the sign-in handing SharePoint its session: nothing else is sent there
    return is_teams_host(u.hostname) and u.path.startswith("/api/authsvc/")


class Teams:
    def __init__(self, ctx, account=None):
        self.ctx = ctx
        self.account = account          # the Microsoft account to pick if Microsoft asks
        self.page = None
        self.refused = []
        self.sending = None             # the one address a reply is being posted to right now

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
        elif req.method == "POST" and self.sending and req.url == self.sending:
            self.sending = None         # your reply, once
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

    async def post_message(self, token, path, body):
        """Post one message to one chat (path: that chat's messages).  Nothing else can be posted."""
        here = urllib.parse.urlsplit(self.page.url)
        if not is_teams_host(here.hostname) or not re.fullmatch(r"/api/chatsvc/[a-z]+/v1/users/ME/conversations/[^/]+/messages", path):
            raise Problem("Teams isn't ready to send. Try again")
        url = f"{here.scheme}://{here.netloc}{path}"
        self.sending = url
        try:
            return await self.page.evaluate(SEND_JS, {"token": token, "url": url, "body": body})
        finally:
            self.sending = None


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


class Reader:
    """What --serve answers with: your recent chats, a chat's messages, their pictures.  Reads only."""

    def __init__(self, ctx, account=None):
        self.teams = Teams(ctx, account)
        self.ctx = ctx
        self.token = self.base = self.me = ""
        self.convs = {}             # the chats that were listed: nothing else is ever asked for
        self.names = {}             # object id -> name
        self.threads = {}           # chat id -> its messages as last read
        self.signed = {}            # SharePoint site -> did the sign-in hand over a session there
        self.cache = os.path.join(orders.CACHE, "teams-media")

    async def start(self):
        t = self.teams
        await t.start()
        info = await t.stored_token() or await t.renewed_token()
        self.token = info["token"]
        self.me = (token_claims(self.token).get("oid") or "").lower()
        self.base = f"/api/chatsvc/{info.get('region') or 'amer'}/v1/users/ME/conversations"
        os.makedirs(self.cache, mode=0o700, exist_ok=True)
        for name in os.listdir(self.cache):         # pictures looked at on the phone: a day is plenty
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(os.path.join(self.cache, name)) > 86400:
                    os.remove(os.path.join(self.cache, name))

    def _learn(self, messages):
        for m in messages:
            who, name = sender_id(m), (m.get("imdisplayname") or "").strip()
            if who and name:
                self.names[who] = name

    async def _messages(self, convs, size):
        """The newest `size` messages of each of `convs`, six chats at a time."""
        out = {}
        for i in range(0, len(convs), 6):
            batch = convs[i:i + 6]
            answers = await self.teams.get(self.token, [
                f"{self.base}/{urllib.parse.quote(c['id'], safe='')}/messages?view=msnp24Equivalent&pageSize={size}"
                for c in batch])
            for conv, a in zip(batch, answers):
                if a.get("status") in (401, 403):
                    raise Problem("Teams refused the sign-in. Open Teams in Chrome once, then try again")
                out[conv["id"]] = (a.get("data") or {}).get("messages") or []
                self._learn(out[conv["id"]])
        return out

    async def chats(self):
        (listing,) = await self.teams.get(self.token, [f"{self.base}?view=msnp24Equivalent&pageSize=200"])
        if listing["status"] in (401, 403):
            raise Problem("Teams refused the sign-in. Open Teams in Chrome once, then try again")
        if listing["status"] != 200:
            raise Problem(f"Teams answered {listing['status']} for your chats")
        every = listing["data"].get("conversations") or []
        self._learn(c.get("lastMessage") or {} for c in every)
        convs = recent_conversations(every)
        self.convs = {c["id"]: c for c in convs}
        # A chat with no topic is named after who's in it, and the list of chats doesn't say: the chats
        # whose newest message doesn't give it away are looked into.
        unnamed = [c for c in convs if not chat_title(c, self.me, self.names)]
        seen = await self._messages(unnamed, NAME_PAGE) if unnamed else {}
        rows = []
        for c in convs:
            spoke = [sender_id(m) for m in reversed(seen.get(c["id"]) or [c.get("lastMessage") or {}])]
            rows.append(chat_row(c, self.me, chat_title(c, self.me, self.names, spoke)))
        return {"chats": rows}

    async def messages(self, chat):
        if chat not in self.convs:          # this reader was opened after the chats were listed
            await self.chats()
        conv = self.convs.get(chat)
        if not conv:
            raise Problem("That chat isn't in the list any more. Close this and open it again")
        raw = (await self._messages([conv], THREAD_SIZE))[chat]
        self.threads[chat] = thread_messages(raw, self.me)
        spoke = [sender_id(m) for m in reversed(raw)]
        return {"chat": chat, "title": chat_title(conv, self.me, self.names, spoke) or "Chat",
                "kind": conversation_kind(conv), "messages": self.threads[chat]}

    async def send(self, chat, text, nonce=""):
        """Send a reply you wrote to one of your chats: {"sent": True, "time"}.  The chat isn't marked as
        read.  nonce: the same one for the same reply, so one sent twice arrives once."""
        text = reply_text(text)
        if chat not in self.convs:
            await self.chats()
        conv = self.convs.get(chat)
        if not conv:
            raise Problem("That chat isn't in the list any more. Close this and open it again")
        if conversation_kind(conv) == "channel":
            raise Problem("A channel's posts are answered in their own thread: open this one in Teams.")
        seed = hashlib.sha256(f"{chat} {nonce}".encode()).digest() if nonce else os.urandom(8)
        body = {"content": reply_html(text), "messagetype": "RichText/Html", "contenttype": "text",
                "clientmessageid": str(int.from_bytes(seed[:8], "big") >> 2),
                "imdisplayname": str(token_claims(self.token).get("name") or "")}
        try:
            res = await self.teams.post_message(
                self.token, f"{self.base}/{urllib.parse.quote(chat, safe='')}/messages", body)
        except Problem:
            raise
        except Exception as e:      # noqa: BLE001
            raise Problem("Teams didn't answer. Look in Teams before you send it again.") from e
        if res.get("status") in (401, 403):
            raise Problem("Teams refused the sign-in. Open Teams in Chrome once, then try again. Nothing was sent.")
        if res.get("status") not in (200, 201):
            raise Problem(f"Teams didn't take it (it answered {res.get('status')}). Nothing was sent.")
        return {"sent": True, "time": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}

    async def _picture(self, url):
        """(bytes, extension, content type) of one of a chat's pictures, or None."""
        if not _is_media(url):
            return None
        for headers in ({}, {"Authorization": "Bearer " + self.token}):
            try:
                r = await self.ctx.request.get(url, headers=headers, max_redirects=2, timeout=25000)
            except Exception:           # noqa: BLE001 — a picture that can't be had is left out
                return None
            if r.status in (401, 403):
                continue
            if r.status != 200:
                return None
            data = await r.body()
            kind = next(((ext, ctype) for magic, ext, ctype in MEDIA_KINDS if data.startswith(magic)), None)
            return (data, *kind) if kind and len(data) <= MEDIA_LIMIT else None
        return None

    # -- documents

    async def _has_session(self, url):
        u = urllib.parse.urlsplit(url)
        names = {c["name"] for c in await self.ctx.cookies(f"{u.scheme}://{u.netloc}/")}
        return any(n in names for n in SHAREPOINT_COOKIES)

    async def _sharepoint_signin(self, url):
        """Have Microsoft's sign-in give the browser a session on the SharePoint site `url` is on (once
        for each site).  A page is sent to the document's address: SharePoint sends it to the sign-in, which
        knows you and sends it straight back with the session.  True if there's a session afterwards."""
        site = urllib.parse.urlsplit(url).netloc
        if site in self.signed:
            return self.signed[site]
        ok, page = False, await self.ctx.new_page()
        try:
            # After signing in the page is sent back to the document.  It isn't downloaded by the page
            # (that would leave a copy in Downloads): it's fetched afterwards, by _document.
            for target, how in ((self.ctx.browser.new_browser_cdp_session, "Browser.setDownloadBehavior"),
                                (lambda: self.ctx.new_cdp_session(page), "Page.setDownloadBehavior")):
                with contextlib.suppress(Exception):
                    await (await target()).send(how, {"behavior": "deny"})
            with contextlib.suppress(Exception):
                await page.goto(url, wait_until="commit", timeout=30000)
            deadline, stuck = time.time() + DOC_SIGNIN_WAIT, None
            while time.time() < deadline:
                if await self._has_session(url):
                    ok = True
                    break
                if (urllib.parse.urlsplit(page.url).hostname or "") in SIGNIN_HOSTS:
                    if await orders.microsoft_step(page, self.teams.account):
                        stuck = None
                    else:
                        stuck = stuck or time.time()
                        if time.time() - stuck > SIGNIN_GRACE + 6:      # it's asking for something
                            break
                await page.wait_for_timeout(400)
        except Problem:                 # a password or an account to choose: that's for Chrome, not here
            pass
        except Exception:               # noqa: BLE001 — the page went away
            pass
        finally:
            with contextlib.suppress(Exception):
                await page.close()
        self.signed[site] = ok
        return ok

    async def _document_at(self, url):
        """A document's bytes from one address: bytes | "big" | None (None: not to be had there, or not yet)."""
        try:
            # One byte first, to be told how big it is before all of it is asked for.
            r = await self.ctx.request.get(url, headers={"Range": "bytes=0-0"}, max_redirects=5, timeout=30000)
            if r.status == 206:
                total = (r.headers.get("content-range") or "").rpartition("/")[2]
                if total.isdigit() and int(total) > DOC_LIMIT:
                    return "big"
                r = await self.ctx.request.get(url, max_redirects=5, timeout=120000)
            if r.status != 200 or urllib.parse.urlsplit(r.url).netloc != urllib.parse.urlsplit(url).netloc:
                return None             # refused, or sent off to sign in
            kind = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            if kind == "text/html" and "attachment" not in (r.headers.get("content-disposition") or "").lower():
                return None             # a page (to sign in, or saying no), not the document
            data = await r.body()
        except Exception:               # noqa: BLE001 — a document that can't be had is left out
            return None
        return data if len(data) <= DOC_LIMIT else "big"

    async def _document(self, f):
        """(bytes, "") for a document attached to a message, or (None, why not in a few words)."""
        if not f.get("get"):
            return None, "it isn't kept in SharePoint"
        signed = None
        for url in f["get"]:
            got = await self._document_at(url)
            if got is None and signed is None:
                signed = await self._sharepoint_signin(url)
                got = await self._document_at(url) if signed else None
            if got == "big":
                return None, f"it's bigger than {DOC_LIMIT >> 20} MB"
            if got:
                return got, ""
        return None, "SharePoint didn't give it" if signed else "SharePoint wanted a sign-in"

    async def _find(self, chat, mid):
        if chat not in self.threads:
            await self.messages(chat)
        m = next((m for m in self.threads.get(chat) or () if m["id"] == str(mid)), None)
        if not m:
            raise Problem("That message isn't there any more. Close this and open the chat again")
        return m

    async def picture(self, chat, mid, n):
        """One picture, kept in a file for the phone to be shown: {"path", "type"}."""
        pictures = (await self._find(chat, mid))["pictures"]
        if not 0 <= n < len(pictures):
            raise Problem("No such picture")
        url = pictures[n]["url"]
        stem = os.path.join(self.cache, hashlib.sha256(url.encode()).hexdigest()[:32])
        for _, ext, ctype in MEDIA_KINDS:
            if os.path.exists(f"{stem}.{ext}"):
                return {"path": f"{stem}.{ext}", "type": ctype}
        got = await self._picture(url)
        if not got:
            raise Problem("That picture couldn't be read")
        data, ext, ctype = got
        _write_private(f"{stem}.{ext}", data)
        return {"path": f"{stem}.{ext}", "type": ctype}

    async def take(self, chat, ids, into):
        """The messages you chose, their pictures and documents saved in `into` for an agent to open
        ("saved": the pictures' file names, in order; one that couldn't be read is left out.  A document
        that was fetched has "saved": its file's name; one that wasn't has "why")."""
        if not os.path.isdir(into):
            raise Problem("Nowhere to keep the pictures")
        chosen = [await self._find(chat, i) for i in dict.fromkeys(str(i) for i in ids)]
        chosen.sort(key=lambda m: _num(m["id"]))
        out, fetched = [], 0
        for m in chosen:
            saved = []
            for p in m["pictures"]:
                got = await self._picture(p["url"])
                if got:
                    name = f"teams-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}.{got[1]}"
                    _write_private(os.path.join(into, name), got[0])
                    saved.append(name)
            files = []
            for f in m["files"]:
                doc = {k: v for k, v in f.items() if k != "get"}
                if fetched < DOCS_AT_ONCE:
                    data, why = await self._document(f)
                else:
                    data, why = None, f"only {DOCS_AT_ONCE} documents are fetched at a time"
                if data:
                    fetched += 1
                    doc["saved"] = f"teams-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}-{safe_name(f['name'])}"
                    _write_private(os.path.join(into, doc["saved"]), data)
                else:
                    doc["why"] = why
                files.append(doc)
            out.append({**{k: v for k, v in m.items() if k != "pictures"}, "files": files, "saved": saved,
                        "missed": len(m["pictures"]) - len(saved)})
        conv = self.convs.get(chat) or {}
        return {"chat": chat, "messages": out}

    async def answer(self, q):
        do = q.get("do")
        if do == "chats":
            return await self.chats()
        if do == "messages":
            res = await self.messages(str(q.get("chat") or ""))
            # The phone is told how big a picture is, not where Teams keeps it.
            return {**res, "messages": [{**m, "pictures": [{"w": p["w"], "h": p["h"]} for p in m["pictures"]],
                                         "files": [{"name": f["name"], "type": f["type"]} for f in m["files"]]}
                                        for m in res["messages"]]}
        if do == "picture":
            return await self.picture(str(q.get("chat") or ""), q.get("id"), _num(q.get("i")))
        if do == "take":
            return await self.take(str(q.get("chat") or ""), list(q.get("ids") or ())[:THREAD_SIZE],
                                   str(q.get("into") or ""))
        if do == "send":
            return await self.send(str(q.get("chat") or ""), q.get("text"), str(q.get("nonce") or ""))
        raise Problem("Unknown question")


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


async def serve(account=None):
    """--serve: answer questions until nothing has been asked for IDLE seconds, or stdin closes.

    In, a line each:  {"n": 1, "do": "chats"} | {"do": "messages", "chat"} | {"do": "picture", "chat", "id", "i"}
                      | {"do": "take", "chat", "ids": [...], "into": folder} | {"do": "send", "chat", "text"}
    Out, a line each: {"n": 1, "ok": true, ...} | {"n": 1, "ok": false, "error"}
    The first line out is {"ready": true}, or {"ready": false, "error"} and that's the end.
    """
    from playwright.async_api import async_playwright

    def say(out):
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()

    loop = asyncio.get_running_loop()
    lines = asyncio.StreamReader(limit=1 << 20)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    proc = None
    with profile_lock(timeout=60):
        try:
            root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to Teams in "
                                                             "Google Chrome first.")
            orders.prepare_profile(root, prof, PROFILE)
            proc, port = orders.start_chrome(orders.chrome_binary(root), show=False, profile=PROFILE,
                                             extra=["--disable-shared-workers"])
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                reader = Reader(browser.contexts[0], account)
                try:
                    await reader.start()
                except orders.NeedAccount:
                    say({"ready": False, "error": "Pick your Microsoft account in Ideas on your computer first "
                                                  "(open the Teams list and press Fetch)."})
                    return
                except Problem as e:
                    say({"ready": False, "error": str(e)})
                    return
                say({"ready": True})
                while True:
                    try:
                        line = await asyncio.wait_for(lines.readline(), IDLE)
                    except asyncio.TimeoutError:
                        break
                    if not line:
                        break
                    try:
                        q = json.loads(line)
                        n = q.get("n")
                    except (ValueError, AttributeError):
                        continue
                    try:
                        say({"n": n, "ok": True, **(await reader.answer(q))})
                    except Problem as e:
                        say({"n": n, "ok": False, "error": str(e)})
                    except Exception as e:      # noqa: BLE001 — one question going wrong doesn't end the rest
                        say({"n": n, "ok": False, "error": f"Teams: {e}"[:300]})
                with contextlib.suppress(Exception):
                    await browser.close()
        finally:
            if proc:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()


async def send_once(account=None):
    """--send: {"chat", "text"} on stdin; that reply, sent."""
    from playwright.async_api import async_playwright
    try:
        q = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        q = {}
    text = reply_text(q.get("text"))
    with profile_lock(timeout=120):
        root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to Teams in "
                                                         "Google Chrome first.")
        orders.prepare_profile(root, prof, PROFILE)
        proc, port = orders.start_chrome(orders.chrome_binary(root), show=False, profile=PROFILE,
                                         extra=["--disable-shared-workers"])
        try:
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                reader = Reader(browser.contexts[0], account)
                await reader.start()
                out = await reader.send(str(q.get("chat") or ""), text)
                with contextlib.suppress(Exception):
                    await browser.close()
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
    return {"ok": True, **out}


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


def run_send(chat, text, account=None, timeout=150):
    """Send a reply (see Reader.send): {"ok": true, "sent": true, "time"} | {"ok": false, "error"}."""
    args = [orders.ensure_runtime(), "-I", os.path.abspath(__file__), "--send"] + ([f"--account={account}"] if account else [])
    return orders.run_child(args, timeout, "Sending to Teams failed", said=json.dumps({"chat": chat, "text": text}))


def main():
    account = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--account=")), None)
    if "--serve" in sys.argv:
        try:
            asyncio.run(serve(account))
        except Problem as e:
            print(json.dumps({"ready": False, "error": str(e)}), flush=True)
        except Exception as e:      # noqa: BLE001
            print(json.dumps({"ready": False, "error": f"Teams: {e}"[:300]}), flush=True)
        return
    try:
        out = asyncio.run(send_once(account) if "--send" in sys.argv else
                          fetch_all(show="--show" in sys.argv, chats_only="--chats" in sys.argv, account=account))
    except orders.NeedAccount as e:
        out = {"ok": False, "error": str(e), "accounts": e.accounts}
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"Teams: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
