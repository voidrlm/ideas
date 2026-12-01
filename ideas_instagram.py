"""Read your Instagram follow requests, unread messages and recent activity, and the follower and
following counts of the people you pin, without marking anything as seen.

Run as a script in the same Python as ideas_orders (its runtime, with Playwright) and prints one JSON
object.  No GTK in here.

How it signs in: like ideas_orders, it doesn't.  It copies the cookies of the Chrome profile that is
signed in to Instagram into a private profile of its own (~/.cache/ideas/chrome-instagram), where
Chrome runs with no window.

Why nothing is marked as seen.  Instagram's own code never runs: a blank page is served locally on
the Instagram address, and the inbox, follow requests, activity and profiles are read from there
with plain GET requests, the way Instagram's web app reads them.  Seeing a message, clearing the
activity badge or answering a follow request are all other kinds of request, and every request
that isn't a GET is refused.  Websockets (Instagram's live connection) are closed.

Output: {"ok": true, "viewer", "requests", "threads", "activity", "pins", "problems", "fetched"}
        | {"ok": false, "error": "..."}
requests: [{"id", "username", "name", "url"}] | null (couldn't be read: leave what you have)
threads:  [{"id", "kind", "title", "url", "time", "last", "unread", "messages": [message, ...]}] | null
          kind: message | message_request                                    newest thread first
message:  {"id", "from", "time", "text", "quote": {"from", "text"} | null}    oldest first
activity: [{"id", "kind", "text", "username", "time", "url"}] | null         kind: follower | activity
pins:     [{"pin", "ok", "id", "username", "name", "followers", "following", "posts", "private", "error"}]

    ~/.local/share/ideas/orders-runtime/bin/python ideas_instagram.py [--pins=user[:id],...] [--pins-only] [--show]
"""

import asyncio
import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402
from ideas_orders import Problem  # noqa: E402

PROFILE = os.path.join(orders.CACHE, "chrome-instagram")
COOKIE_DOMAINS = {"instagram": "%instagram.com"}

ORIGIN = "https://www.instagram.com"
HOSTS = {"www.instagram.com", "instagram.com", "i.instagram.com"}
BLANK_PATH = "/ideas-blank"             # answered locally, never requested from Instagram
READ_ONLY = ("GET", "HEAD", "OPTIONS")
APP_ID = "936619743392459"              # the id Instagram's web app sends with its own requests

THREADS = 20                            # newest conversations read from the inbox
THREAD_MESSAGES = 10                    # newest messages read per conversation
REQUEST_PAGES = 3                       # pages of follow requests (about 200 each)
MAX_PINS = 50
PIN_GAP = 600                           # ms between profile reads, to stay gentle

USERNAME = re.compile(r"[a-z0-9._]{1,30}")

# Kinds of message that aren't someone saying something: reactions, "liked a message", ...
SKIP_ITEMS = {"action_log", "expired_placeholder"}
ITEM_LABELS = {
    "media": "[photo]", "raven_media": "[photo]", "voice_media": "[voice message]", "animated_media": "[GIF]",
    "media_share": "[post]", "xma_media_share": "[post]", "clip": "[reel]", "xma_clip": "[reel]",
    "felix_share": "[video]", "story_share": "[story]", "xma_story_share": "[story]",
    "reel_share": "[replied to your story]", "xma_reel_share": "[replied to your story]",
    "like": "❤️", "location": "[location]", "profile": "[profile]", "hashtag": "[hashtag]",
    "link": "[link]", "xma_link": "[link]", "generic_xma": "[shared]", "video_call_event": "[call]",
}


# --------------------------------------------------------------------------- reading the answers

def utc_iso(ts):
    """Instagram's times (seconds, ms or µs since 1970) -> '2026-11-30T15:04:05Z' ("" if unreadable)."""
    try:
        t = float(ts)
    except (TypeError, ValueError):
        return ""
    if t > 1e14:
        t /= 1e6
    elif t > 1e11:
        t /= 1e3
    if t <= 0:
        return ""
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def profile_url(username):
    return f"{ORIGIN}/{urllib.parse.quote(username)}/" if username else ORIGIN + "/"


def normalize_username(text):
    """'@Jane.Doe', 'instagram.com/jane.doe/' or 'jane.doe' -> 'jane.doe' (None if it isn't one)."""
    s = (text or "").strip()
    m = re.search(r"instagram\.com/([^/?#\s]+)", s, re.I)
    if m:
        s = m.group(1)
    s = s.lstrip("@").strip().lower()
    return s if USERNAME.fullmatch(s) else None


def follow_requests(data):
    out = []
    for u in (data or {}).get("users") or []:
        name = (u.get("username") or "").strip()
        if not name:
            continue
        out.append({"id": str(u.get("pk") or u.get("pk_id") or name), "username": name,
                    "name": (u.get("full_name") or "").strip(), "url": profile_url(name)})
    return out


def item_text(item):
    """Plain text of one message in a conversation ("" for ones that aren't messages)."""
    kind = item.get("item_type") or ""
    if kind in SKIP_ITEMS:
        return ""
    text = (item.get("text") or "").strip()
    sub = item.get(kind) if isinstance(item.get(kind), dict) else {}
    if not text:
        text = (sub.get("text") or sub.get("message") or sub.get("description") or "").strip()
    if kind == "media":
        label = "[video]" if (sub.get("media_type") == 2) else "[photo]"
    else:
        label = ITEM_LABELS.get(kind, f"[{kind.replace('_', ' ')}]" if kind and kind != "text" else "")
    if kind in ("text", "") or not label:
        return text
    return f"{label} {text}" if text and text != label else label


def _quote(item, names):
    r = item.get("replied_to_message")
    if not isinstance(r, dict):
        return None
    text = item_text(r)
    if len(text) > 240:
        text = text[:239] + "…"
    who = names.get(str(r.get("user_id") or ""), "")
    return {"from": who, "text": text} if text or who else None


def thread_entry(thread, viewer, kind="message"):
    """A conversation with messages you haven't seen (and didn't write), or None."""
    viewer = str(thread.get("viewer_id") or viewer or "")
    users = thread.get("users") or []
    names = {str(u.get("pk") or u.get("pk_id")): (u.get("full_name") or u.get("username") or "").strip()
             for u in users}
    if viewer:
        names.setdefault(viewer, "You")
    seen = (thread.get("last_seen_at") or {}).get(viewer) or {}
    seen_at = _num(seen.get("timestamp"))
    read_state = thread.get("read_state")
    if read_state == 0 and kind == "message":       # Instagram says it's read
        return None
    theirs = [it for it in thread.get("items") or [] if str(it.get("user_id") or "") != viewer and item_text(it)]
    new = [it for it in theirs if _num(it.get("timestamp")) > seen_at]
    if not new and read_state == 1 and theirs:      # marked unread by hand
        new = theirs[:1]
    if not new:
        return None
    new.sort(key=lambda it: _num(it.get("timestamp")))
    tid = str(thread.get("thread_id") or "")
    messages = [{"id": str(it.get("item_id") or ""), "from": names.get(str(it.get("user_id") or ""), ""),
                 "time": utc_iso(it.get("timestamp")), "text": item_text(it), "quote": _quote(it, names)}
                for it in new]
    title = (thread.get("thread_title") or "").strip() or ", ".join(
        n for n in (names.get(str(u.get("pk") or u.get("pk_id"))) for u in users) if n) or "Instagram chat"
    last = new[-1]
    return {"id": tid, "kind": kind, "title": title, "url": f"{ORIGIN}/direct/t/{tid}/",
            "time": utc_iso(last.get("timestamp")), "last": str(_num(last.get("timestamp"))),
            "unread": len(messages), "users": [u.get("username") for u in users if u.get("username")],
            "messages": messages}


def unread_threads(inbox, kind="message"):
    viewer = str(((inbox or {}).get("viewer") or {}).get("pk") or "")
    out = []
    for t in ((inbox or {}).get("inbox") or {}).get("threads") or []:
        e = thread_entry(t, viewer, kind)
        if e and e["id"]:
            out.append(e)
    return out


RICH = re.compile(r"\{([^|{}]*)\|[^{}]*\}")     # {jane|000000|1|user?id=1} -> jane


def activity(news):
    """What's new in your activity (what Instagram hasn't shown you yet): new followers and the rest.

    Follow requests are left out (they're read on their own, with who's still asking)."""
    out = []
    for s in (news or {}).get("new_stories") or []:
        a = s.get("args") or {}
        text = (a.get("text") or RICH.sub(r"\1", a.get("rich_text") or "")).strip()
        if not text or re.search(r"requested to follow you|follow requests?", text, re.I):
            continue
        user = (a.get("profile_name") or "").strip()
        kind = "follower" if re.search(r"started following you", text, re.I) else "activity"
        sid = str(s.get("pk") or a.get("tuuid") or f"{a.get('profile_id')}:{a.get('timestamp')}:{s.get('story_type')}")
        out.append({"id": sid, "kind": kind, "text": text.rstrip("."), "username": user,
                    "time": utc_iso(a.get("timestamp")), "url": profile_url(user)})
    return out


def profile_counts(data):
    """{"id", "username", "name", "followers", "following", "posts", "private"} from either profile
    answer (web_profile_info or users/<id>/info), or None."""
    u = ((data or {}).get("data") or {}).get("user") or (data or {}).get("user")
    if not isinstance(u, dict):
        return None
    if "edge_followed_by" in u:
        followers = (u.get("edge_followed_by") or {}).get("count")
        following = (u.get("edge_follow") or {}).get("count")
        posts = (u.get("edge_owner_to_timeline_media") or {}).get("count")
    else:
        followers, following, posts = u.get("follower_count"), u.get("following_count"), u.get("media_count")
    if followers is None or following is None:
        return None
    return {"id": str(u.get("id") or u.get("pk") or ""), "username": u.get("username") or "",
            "name": (u.get("full_name") or "").strip(), "followers": int(followers), "following": int(following),
            "posts": int(posts) if posts is not None else None, "private": bool(u.get("is_private"))}


def trouble(answer):
    """Why a request failed, in words; or None if it didn't.  Raises when it means you're signed out."""
    status, data = answer.get("status"), answer.get("data")
    msg = (data or {}).get("message") if isinstance(data, dict) else None
    if status in (301, 302) or msg == "login_required" or (isinstance(data, dict) and data.get("require_login")):
        raise Problem("Not signed in to Instagram in Chrome. Open instagram.com in Chrome and sign in, "
                      "then try again")
    if msg in ("checkpoint_required", "challenge_required"):
        raise Problem("Instagram wants to check it's you. Open instagram.com in Chrome, do what it asks, "
                      "then try again")
    if status == 429 or (msg and "wait a few minutes" in msg.lower()):
        raise Problem("Instagram asked to slow down. Try again in a few minutes")
    if status == 200 and isinstance(data, dict) and data.get("status", "ok") == "ok":
        return None
    if status == 404:
        return "not found"
    return msg or (f"Instagram answered {status}" if status else answer.get("error") or "no answer")


# --------------------------------------------------------------------------- Instagram in Chrome

# In the blank page: GET requests to Instagram's web API with your cookies, nothing else.
GET_JS = r"""async ({urls, appId}) => {
  const csrf = (/(?:^|;\s*)csrftoken=([^;]+)/.exec(document.cookie) || [])[1] || '';
  const headers = {'X-IG-App-ID': appId, 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': csrf,
                   'Accept': 'application/json'};
  return Promise.all(urls.map(async url => {
    try {
      const r = await fetch(url, {headers, credentials: 'include', redirect: 'manual'});
      if (r.type === 'opaqueredirect') return {status: 302};
      const text = await r.text();
      let data = null;
      try { data = JSON.parse(text); } catch (e) {}
      return {status: r.status, data};
    } catch (e) {
      return {status: 0, error: String(e)};
    }
  }));
}"""


def request_allowed(method, url):
    """May this request leave the browser?  Only reads, and only to Instagram."""
    host = urllib.parse.urlsplit(url).hostname or ""
    return method in READ_ONLY and (host in HOSTS or host.endswith(".instagram.com"))


class Instagram:
    def __init__(self, ctx):
        self.ctx = ctx
        self.page = None
        self.refused = []

    async def start(self):
        await self.ctx.route("**/*", self._route)
        await self.ctx.route_web_socket("**/*", lambda ws: ws.close())
        self.page = await self.ctx.new_page()
        await self.page.goto(ORIGIN + BLANK_PATH)

    async def _route(self, route):
        req = route.request
        u = urllib.parse.urlsplit(req.url)
        if u.hostname in HOSTS and u.path == BLANK_PATH:
            await route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>Ideas</title>")
        elif request_allowed(req.method, req.url):
            await route.continue_()
        else:
            self.refused.append(f"{req.method} {u.hostname}{u.path[:70]}")
            await route.abort()

    async def get(self, *paths):
        return await self.page.evaluate(GET_JS, {"urls": [ORIGIN + p for p in paths], "appId": APP_ID})


async def read_requests(ig):
    out, max_id = [], ""
    for _ in range(REQUEST_PAGES):
        (a,) = await ig.get("/api/v1/friendships/pending/" + (f"?max_id={urllib.parse.quote(max_id)}" if max_id else ""))
        why = trouble(a)
        if why:
            return None, f"Follow requests: {why}"
        out += follow_requests(a["data"])
        max_id = str(a["data"].get("next_max_id") or "")
        if not max_id:
            break
    return out, None


async def read_pin(ig, pin):
    """One pinned account's counts: by its id when known (it survives a change of username)."""
    username, _, uid = pin.partition(":")
    tries = ([f"/api/v1/users/{urllib.parse.quote(uid)}/info/"] if uid.isdigit() else []) \
        + [f"/api/v1/users/web_profile_info/?username={urllib.parse.quote(username)}"]
    why = "no answer"
    for path in tries:
        (a,) = await ig.get(path)
        why = trouble(a)
        counts = None if why else profile_counts(a["data"])
        if counts:
            return {"pin": username, "ok": True, "error": None, **counts}
        why = why or "no counts in Instagram's answer"
    return {"pin": username, "ok": False, "error": "No such account" if why == "not found" else why}


async def fetch_everything(ctx, pins=(), pins_only=False):
    ig = Instagram(ctx)
    await ig.start()
    out = {"viewer": "", "requests": None, "threads": None, "activity": None, "pins": [], "problems": []}
    if not pins_only:
        inbox, pending, news = await ig.get(
            f"/api/v1/direct_v2/inbox/?persistentBadging=true&folder=&limit={THREADS}"
            f"&thread_message_limit={THREAD_MESSAGES}",
            f"/api/v1/direct_v2/pending_inbox/?persistentBadging=true&limit={THREADS}"
            f"&thread_message_limit={THREAD_MESSAGES}",
            "/api/v1/news/inbox/")
        why = trouble(inbox)           # signed out, or asked to slow down: stop here
        if why:
            out["problems"].append(f"Messages: {why}")
        else:
            out["viewer"] = ((inbox["data"].get("viewer") or {}).get("username")) or ""
            threads = unread_threads(inbox["data"])
            why = trouble(pending)
            if why:
                out["problems"].append(f"Message requests: {why}")
                threads = None          # can't tell which requests are still there
            else:
                threads += unread_threads(pending["data"], "message_request")
            if threads is not None:
                out["threads"] = sorted(threads, key=lambda t: t["time"], reverse=True)
        why = trouble(news)
        if why:
            out["problems"].append(f"Activity: {why}")
        else:
            out["activity"] = activity(news["data"])
        out["requests"], why = await read_requests(ig)
        if why:
            out["problems"].append(why)
    for i, pin in enumerate(list(pins)[:MAX_PINS]):
        if i:
            await ig.page.wait_for_timeout(PIN_GAP)
        out["pins"].append(await read_pin(ig, pin))
    out["refused"] = sorted(set(ig.refused))
    return out


async def fetch_all(pins=(), pins_only=False, show=False):
    from playwright.async_api import async_playwright
    root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to Instagram in "
                                                     "Google Chrome first.")
    orders.prepare_profile(root, prof, PROFILE)
    proc, port = orders.start_chrome(orders.chrome_binary(root), show=show, profile=PROFILE)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            out = await fetch_everything(browser.contexts[0], pins, pins_only)
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return {"ok": True, **out, "profile": os.path.basename(prof),
            "fetched": dt.datetime.now().astimezone().isoformat(timespec="seconds")}


def pin_args(pins):
    """[{"username", "id"}] -> "--pins=jane:123,bob" (usernames and ids can't hold ',' or ':')."""
    parts = []
    for p in pins or ():
        name = normalize_username(p.get("username"))
        if name:
            uid = str(p.get("id") or "")
            parts.append(name + (f":{uid}" if uid.isdigit() else ""))
    return "--pins=" + ",".join(parts)


def run(pins=(), pins_only=False, timeout=180):
    """Called by the app: fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result.

    pins: the accounts to read the counts of, [{"username", "id"}].  pins_only: read nothing else."""
    py = orders.ensure_runtime()
    args = [py, "-I", os.path.abspath(__file__), pin_args(pins)] + (["--pins-only"] if pins_only else [])
    return orders.run_child(args, timeout, "Reading Instagram failed")


def main():
    raw = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--pins=")), "")
    pins = [p for p in raw.split(",") if p and normalize_username(p.partition(":")[0])]
    try:
        out = asyncio.run(fetch_all(pins, pins_only="--pins-only" in sys.argv, show="--show" in sys.argv))
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"Instagram: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
