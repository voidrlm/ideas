"""Read the to-dos still pending in Canvas, the learning platform (Instructure Canvas LMS).

No GTK in here.  Run as a script in the same Python as ideas_orders (its runtime, with Playwright).

How it signs in: like ideas_orders, it doesn't, and there's nothing to set up.  It finds the Canvas
you use in Google Chrome (the site holding a Canvas session cookie), copies that Chrome profile's
cookies into a private profile of its own (~/.cache/ideas/chrome-canvas), and opens Canvas there with
no window, so a lapsed session signs back in through your school the way Chrome would.  Then it asks
Canvas's own API, as you, for the Planner's items that aren't done: everything Canvas's To Do list
shows that hasn't been submitted, excused or marked done, including overdue work from the last four
weeks.  Each comes with the address of its page in Canvas.  It only reads.

    ~/.local/share/ideas/orders-runtime/bin/python ideas_canvas.py [school.instructure.com] [--show]

prints what Ideas sees, as JSON: {"ok": true, "canvas": "https://…", "todos": [...]} | {"ok": false, "error"}.
"""

import asyncio
import datetime as dt
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402
from ideas_orders import Problem  # noqa: E402

PROFILE = os.path.join(orders.CACHE, "chrome-canvas")
# Cookies only Canvas sets: its session, under its current and older names.
SESSION_COOKIES = ("canvas_session", "_normandy_session", "_legacy_normandy_session", "log_session_id")
NOT_CANVAS = ("instructure.com", "www.instructure.com", "community.canvaslms.com", "canvas.instructure.com")
SIGN_IN_WAIT = 20           # seconds for a lapsed session to sign back in through the school
SIGN_IN_MAX = 60            # ... and the most it gets, however many of Microsoft's steps it takes
TIMEOUT = 20
MAX_PAGES = 10
LOOK_BACK_DAYS = 28         # overdue work this far back still counts as pending
# Planner items that are something to do (calendar events and announcements aren't): kind -> name.
KINDS = {"assignment": "Assignment", "sub_assignment": "Assignment", "quiz": "Quiz",
         "discussion_topic": "Discussion", "wiki_page": "Page", "planner_note": "To Do",
         "assessment_request": "Peer Review"}


def normalize_url(text):
    """'school.instructure.com' or 'https://canvas.school.edu/courses/12' -> 'https://canvas.school.edu'.

    '' for something that isn't a web address, or one on plain http.
    """
    t = (text or "").strip()
    if not t:
        return ""
    if not re.match(r"^[a-z][a-z0-9+.-]*://", t, re.I):
        t = "https://" + t
    try:
        u = urllib.parse.urlsplit(t)
        host, port = u.hostname, u.port
    except ValueError:
        return ""
    if u.scheme.lower() != "https" or not host or "." not in host:
        return ""
    return f"https://{host}" + (f":{port}" if port else "")


def _local(iso):
    """Canvas's UTC '2026-12-03T04:59:59Z' -> local '2026-12-02T23:59'."""
    if not iso:
        return None
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo:
        d = d.astimezone().replace(tzinfo=None)
    return d.isoformat(timespec="minutes")


def todos(items, base):
    """The pending to-dos among Planner items: [{"id", "title", "kind", "course", "due", "url"}].

    id is "<kind>:<Canvas id>", the same on every fetch; due is local time (YYYY-MM-DDTHH:MM) or None.
    """
    out, seen = [], set()
    for it in items or ():
        if not isinstance(it, dict):
            continue
        kind = it.get("plannable_type")
        if kind not in KINDS:
            continue
        if (it.get("planner_override") or {}).get("marked_complete"):
            continue
        sub = it.get("submissions")
        if isinstance(sub, dict) and (sub.get("submitted") or sub.get("excused")):
            continue
        p = it.get("plannable") or {}
        title = (p.get("title") or p.get("name") or "").strip()
        pid = it.get("plannable_id") or p.get("id")
        key = f"{kind}:{pid}"
        if not title or not pid or key in seen:
            continue
        seen.add(key)
        path = it.get("html_url") or ""
        if not path or "/api/" in path:     # a note of your own has no page but the Planner
            path = "/"
        url = urllib.parse.urljoin(base + "/", path)
        if urllib.parse.urlsplit(url).scheme != "https":
            url = base + "/"
        out.append({
            "id": key,
            "title": title,
            "kind": KINDS[kind],
            "course": (it.get("context_name") or "").strip(),
            "due": _local(p.get("due_at") or p.get("todo_date") or it.get("plannable_date")),
            "url": url,
        })
    return out


# --------------------------------------------------------------------------- which Canvas, in which Chrome

def _canvas_hosts(cookie_file):
    """{host: last use} of the Canvas sites a Chrome profile has cookies for (read from a copy)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "c.db")
        shutil.copyfile(cookie_file, copy)
        con = sqlite3.connect(copy)
        try:
            marks = ",".join("?" * len(SESSION_COOKIES))
            rows = con.execute(f"select host_key, max(last_access_utc), max(name in ({marks})) from cookies "
                               f"where name in ({marks}) or host_key like '%.instructure.com' group by host_key",
                               SESSION_COOKIES * 2).fetchall()
        finally:
            con.close()
    out = {}
    for host, used, session in rows:
        host = host.lstrip(".").lower()
        if host in NOT_CANVAS:
            continue
        # A session cookie outranks an instructure.com site seen only for something else.
        out[host] = max(out.get(host, (0, 0)), (session or 0, used or 0))
    return out


def find_canvas(host=None):
    """(browser dir, profile dir, https://host) of the Canvas you used last in Chrome (or of `host`)."""
    best, best_key = None, None
    for root in orders.CHROME_DIRS:
        root = os.path.expanduser(root)
        if not os.path.exists(os.path.join(root, "Local State")):
            continue
        for prof in [os.path.join(root, "Default")] + sorted(glob.glob(os.path.join(root, "Profile *"))):
            cf = orders._cookie_file(prof)
            if not cf:
                continue
            try:
                hosts = _canvas_hosts(cf)
            except (OSError, sqlite3.Error):
                continue
            for h, key in hosts.items():
                if host and h != host:
                    continue
                if best_key is None or key > best_key:
                    best, best_key = (root, prof, f"https://{h}"), key
    if not best:
        if host:
            raise Problem(f"No Chrome profile has been to {host}. Sign in to Canvas in Google Chrome first")
        raise Problem("Canvas wasn't found in Google Chrome. Sign in to your school's Canvas in Chrome first")
    return best


# --------------------------------------------------------------------------- reading it

def _on_canvas(url, base):
    u = urllib.parse.urlsplit(url)
    return f"{u.scheme}://{u.netloc}" == base and not u.path.startswith("/login")


async def sign_in(ctx, base, account=None):
    """Open Canvas, so a lapsed session signs back in through the school as it would in Chrome.

    A school that signs in with Microsoft may ask which account: `account` is picked (or the only one).
    """
    pg = await ctx.new_page()
    try:
        await pg.goto(base + "/", wait_until="domcontentloaded", timeout=orders.PAGE_WAIT)
        deadline = time.time() + SIGN_IN_WAIT
        latest = time.time() + SIGN_IN_MAX
        while time.time() < deadline:
            if _on_canvas(pg.url, base):
                return
            if (urllib.parse.urlsplit(pg.url).hostname or "") in orders.MS_SIGNIN_HOSTS:
                if await orders.microsoft_step(pg, account):
                    # it moved on: give it time, but not forever if the same step keeps coming back
                    deadline = min(max(deadline, time.time() + 15), latest)
                    await pg.wait_for_timeout(1500)
                    continue
            await pg.wait_for_timeout(500)
        host = urllib.parse.urlsplit(base).netloc
        stuck = urllib.parse.urlsplit(pg.url).hostname or host
        raise Problem(f"Not signed in to Canvas in Chrome (the sign-in stopped at {stuck}). Open {host} "
                      "in Chrome, sign in, then try again")
    finally:
        await pg.close()


async def planner_items(ctx, base, today=None):
    """Every Planner item that isn't done, from LOOK_BACK_DAYS ago on, read as you."""
    start = (today or dt.date.today()) - dt.timedelta(days=LOOK_BACK_DAYS)
    query = urllib.parse.urlencode({"start_date": start.isoformat(), "filter": "incomplete_items",
                                    "per_page": 100})
    url, items = f"{base}/api/v1/planner/items?{query}", []
    host = urllib.parse.urlsplit(base).netloc
    for _ in range(MAX_PAGES):
        r = await ctx.request.get(url, headers={"accept": "application/json"}, timeout=TIMEOUT * 1000)
        if r.status in (401, 403):
            raise Problem(f"Not signed in to Canvas in Chrome. Open {host} in Chrome, sign in, then try again")
        if not r.ok:
            raise Problem(f"Canvas answered with an error ({r.status})")
        body = await r.text()
        if body.startswith("while(1);"):         # Canvas's guard in front of some JSON answers
            body = body[len("while(1);"):]
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, list):
            raise Problem(f"{host} didn't answer like Canvas")
        items += data
        m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("link") or "")
        nxt = m.group(1) if m else ""
        if not nxt.startswith(f"https://{host}/"):
            break
        url = nxt
    return items


async def fetch_all(host=None, show=False, account=None):
    from playwright.async_api import async_playwright
    root, prof, base = find_canvas(host)
    orders.prepare_profile(root, prof, PROFILE)
    proc, port = orders.start_chrome(orders.chrome_binary(root), show=show, profile=PROFILE)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            ctx = browser.contexts[0]
            await sign_in(ctx, base, account)
            items = await planner_items(ctx, base)
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return {"ok": True, "canvas": base, "todos": todos(items, base)}


def run(host=None, account=None, timeout=180):
    """Called by the app: fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result.

    {"ok": false, "error", "accounts": [...]} means: pick one of these Microsoft accounts and pass it.
    """
    py = orders.ensure_runtime()
    args = [py, "-I", os.path.abspath(__file__)] + ([host] if host else []) \
        + ([f"--account={account}"] if account else [])
    return orders.run_child(args, timeout, "Reading Canvas failed")


def main():
    hosts = [urllib.parse.urlsplit(normalize_url(a)).netloc for a in sys.argv[1:] if not a.startswith("-")]
    account = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--account=")), None)
    try:
        out = asyncio.run(fetch_all(next((h for h in hosts if h), None), show="--show" in sys.argv,
                                    account=account))
    except orders.NeedAccount as e:
        out = {"ok": False, "error": str(e), "accounts": e.accounts}
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"Canvas: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
