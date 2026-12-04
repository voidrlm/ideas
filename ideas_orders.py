"""Fetch the orders still on their way from Walmart, AliExpress and Amazon.

Run as a script by Ideas (in its own Python with Playwright, see ensure_runtime) and prints one JSON
object.  No GTK in here.

How it signs in: it doesn't.  It copies the sign-in cookies of the Chrome profile that has them into
a private profile of its own (~/.cache/ideas/chrome-orders), starts Chrome there with no window, and
reads each store's own order data — Walmart's page data, AliExpress's order-list call, Amazon's
order cards.  Your Chrome is never touched and can stay open.  A store you aren't signed in to in
Chrome comes back as an error saying so.

Output: {"stores": {"walmart": {"ok": true, "orders": [order, ...]} | {"ok": false, "error": "..."}, ...}}
order:  {"store", "order", "url", "items": [...], "status", "state", "eta", "tracking", "tracking_url"}
        state: pending | transit | out | delayed.  Delivered, cancelled and in-store orders are left out.
"""

import asyncio
import datetime as dt
import glob
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

STORES = ("walmart", "aliexpress", "amazon")
STORE_NAMES = {"walmart": "Walmart", "aliexpress": "AliExpress", "amazon": "Amazon"}
COOKIE_DOMAINS = {"walmart": "%walmart.com", "aliexpress": "%aliexpress%", "amazon": "%amazon.com"}

CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "ideas")
PROFILE = os.path.join(CACHE, "chrome-orders")
CHROME_DIRS = ("~/.config/google-chrome", "~/.config/google-chrome-beta", "~/.config/chromium",
               "~/.config/BraveSoftware/Brave-Browser", "~/.config/microsoft-edge")
CHROME_BINS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser",
               "microsoft-edge")
PAGE_WAIT = 60000


class Problem(Exception):
    pass


# --------------------------------------------------------------------------- Chrome and its sign-ins

def _cookie_file(profile_dir):
    for rel in ("Network/Cookies", "Cookies"):
        path = os.path.join(profile_dir, rel)
        if os.path.exists(path):
            return path
    return None


def _store_cookies(cookie_file, domains=COOKIE_DOMAINS):
    """How many cookies a profile holds for each site (read from a copy: Chrome locks its own)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "c.db")
        shutil.copyfile(cookie_file, copy)
        con = sqlite3.connect(copy)
        try:
            return {s: con.execute("select count(*) from cookies where host_key like ?", (d,)).fetchone()[0]
                    for s, d in domains.items()}
        finally:
            con.close()


def pick_profile(domains=COOKIE_DOMAINS, missing="No Chrome profile found. Sign in to the stores in Google Chrome first."):
    """(browser dir, profile dir) of the Chrome profile signed in to the most of the sites in domains."""
    best, best_score = None, -1
    for root in CHROME_DIRS:
        root = os.path.expanduser(root)
        if not os.path.exists(os.path.join(root, "Local State")):
            continue
        for prof in [os.path.join(root, "Default")] + sorted(glob.glob(os.path.join(root, "Profile *"))):
            cf = _cookie_file(prof)
            if not cf:
                continue
            try:
                counts = _store_cookies(cf, domains)
            except (OSError, sqlite3.Error):
                continue
            score = sum(1 for n in counts.values() if n > 3) * 1000 + sum(counts.values())
            if score > best_score:
                best, best_score = (root, prof), score
    if not best:
        raise Problem(missing)
    return best


def prepare_profile(root, prof, profile=PROFILE):
    """Our own profile with a fresh copy of the chosen profile's cookies."""
    dest = os.path.join(profile, "Default")
    os.makedirs(dest, exist_ok=True)
    os.chmod(profile, 0o700)
    shutil.copyfile(os.path.join(root, "Local State"), os.path.join(profile, "Local State"))
    src = _cookie_file(prof)
    rel = os.path.relpath(src, prof)
    for old in ("Cookies", "Cookies-journal", "Network/Cookies", "Network/Cookies-journal"):
        try:
            os.remove(os.path.join(dest, old))
        except FileNotFoundError:
            pass
    os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
    shutil.copyfile(src, os.path.join(dest, rel))
    if os.path.exists(src + "-journal"):
        shutil.copyfile(src + "-journal", os.path.join(dest, rel) + "-journal")
    for name in ("Preferences",):
        if os.path.exists(os.path.join(prof, name)) and not os.path.exists(os.path.join(dest, name)):
            shutil.copyfile(os.path.join(prof, name), os.path.join(dest, name))


def chrome_binary(root):
    order = list(CHROME_BINS)
    if "chromium" in root:
        order.sort(key=lambda b: "chromium" not in b)
    for b in order:
        path = shutil.which(b)
        if path:
            return path
    raise Problem("Google Chrome isn't installed.")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_chrome(binary, show=False, profile=PROFILE, extra=()):
    version = subprocess.run([binary, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"(\d+)\.", version)
    major = m.group(1) if m else "140"
    port = free_port()
    args = [binary, f"--user-data-dir={profile}", "--profile-directory=Default",
            f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
            "--no-first-run", "--no-default-browser-check", "--disable-sync", "--mute-audio",
            # an ordinary browser's name: stores turn away one that says "HeadlessChrome"
            f"--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{major}.0.0.0 Safari/537.36"]
    args += list(extra)
    if not show:
        args += ["--headless=new", "--window-size=1366,900"]
    proc = subprocess.Popen(args + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1).read()
            return proc, port
        except OSError:
            if proc.poll() is not None:
                raise Problem("Chrome didn't start.")
            time.sleep(0.25)
    proc.kill()
    raise Problem("Chrome didn't start.")


def keep_session_cookies(profile):
    """Chrome drops session-only cookies when it starts unless it is restoring the last session, and
    Messenger's sign-in cookies (c_user, xs) can be session-only: start as if restoring."""
    path = os.path.join(profile, "Default", "Preferences")
    try:
        with open(path, encoding="utf-8") as f:
            prefs = json.load(f)
    except (OSError, ValueError):
        prefs = {}
    prefs.setdefault("session", {})["restore_on_startup"] = 1
    prefs.setdefault("profile", {})["exit_type"] = "Normal"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(prefs, f)


# --------------------------------------------------------------------------- Microsoft's sign-in

MS_SIGNIN_HOSTS = {"login.microsoftonline.com", "login.live.com", "login.microsoft.com"}


class NeedAccount(Problem):
    """Chrome is signed in to more than one Microsoft account, and which to use isn't known yet."""

    def __init__(self, accounts):
        super().__init__("Chrome is signed in to more than one Microsoft account. Pick the one to use")
        self.accounts = accounts


# What Microsoft's sign-in page is showing: the account picker (its accounts), "Stay signed in?",
# or a password box.
MS_PAGE_JS = r"""() => {
  const re = /[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
  const text = document.body ? document.body.innerText : '';
  const accounts = [];
  for (const el of document.querySelectorAll('[data-test-id], [data-testid], #tilesHolder [role="button"], [role="listitem"]')) {
    if (el.closest('#otherTile, [data-test-id="otherTile"]')) continue;
    const m = re.exec((el.getAttribute('data-test-id') || '') + ' ' + (el.getAttribute('data-testid') || '') + ' ' + (el.innerText || ''));
    if (m && !accounts.includes(m[0].toLowerCase())) accounts.push(m[0].toLowerCase());
  }
  const picker = !!document.querySelector('#tilesHolder, #otherTile, [data-test-id="otherTile"]') || /pick an account/i.test(text);
  const stay = /stay signed in\?/i.test(text) && !!document.querySelector('#idSIButton9, input[type=submit], button[type=submit]');
  return {picker, accounts: picker ? accounts : [], stay,
          password: !!document.querySelector('input[type=password]:not([aria-hidden=true])')};
}"""

# Click the account's own tile: the button named after it.  The row around it names the account too
# but ignores clicks, and so does its "..." menu, so those are passed over.
MS_PICK_JS = r"""(email) => {
  const name = el => (el.getAttribute('data-test-id') || el.getAttribute('data-testid') || '').toLowerCase();
  const all = [...document.querySelectorAll('[data-test-id], [data-testid], #tilesHolder [role="button"], [role="listitem"]')]
    .filter(el => !el.closest('#otherTile, [data-test-id="otherTile"]') && !name(el).endsWith('-menu-dots')
                  && (name(el) + ' ' + (el.innerText || '')).toLowerCase().includes(email));
  const el = all.find(el => name(el) === email) || all.find(el => !all.some(o => o !== el && el.contains(o)));
  if (el) el.click();
  return !!el;
}"""

MS_STAY_JS = r"""() => { const b = document.querySelector('#idSIButton9, input[type=submit], button[type=submit]'); if (b) b.click(); return !!b; }"""


async def microsoft_step(page, account=None):
    """On Microsoft's sign-in page: pick the account (`account`, or the only one there is), or say yes
    to "Stay signed in?".  True if it did something.  Raises NeedAccount when there's a choice to make,
    and Problem when the account needs its password typed.
    """
    try:
        info = await page.evaluate(MS_PAGE_JS)
    except Exception:                   # noqa: BLE001 — the page is navigating
        return False
    if info.get("stay"):
        return bool(await page.evaluate(MS_STAY_JS))
    accounts = info.get("accounts") or []
    if info.get("picker") and accounts:
        account = (account or "").strip().lower()
        choice = account if account in accounts else (accounts[0] if len(accounts) == 1 else None)
        if not choice:
            raise NeedAccount(accounts)
        return bool(await page.evaluate(MS_PICK_JS, choice))
    if info.get("password"):
        raise Problem(f"Microsoft wants the password{' for ' + account if account else ''}. "
                      "Sign in to it in Chrome, then try again")
    return False


# --------------------------------------------------------------------------- dates

MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def parse_eta(text, today=None):
    """The (last) day in 'Arrives by Wed, Dec 2', 'Delivery: Dec 03 - 09', 'Arriving tomorrow' -> YYYY-MM-DD."""
    if not text:
        return None
    today = today or dt.date.today()
    t = text.lower()
    if "today" in t:
        return today.isoformat()
    if "tomorrow" in t:
        return (today + dt.timedelta(days=1)).isoformat()
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})"
                  r"(?:\s*[-–]\s*(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?(\d{1,2}))?", t)
    if m:
        month = MONTHS[m.group(3) or m.group(1)]
        day = int(m.group(4) or m.group(2))
        year = today.year
        try:
            d = dt.date(year, month, day)
        except ValueError:
            return None
        if d < today - dt.timedelta(days=60):       # "Jan 3" seen in December
            d = d.replace(year=year + 1)
        return d.isoformat()
    for i, name in enumerate(WEEKDAYS):
        if re.search(rf"\b{name}\b", t):
            return (today + dt.timedelta(days=(i - today.weekday()) % 7 or 7)).isoformat()
    return None


RECENT_DAYS = 7       # orders delivered this many days ago or less are read too, to show as delivered


def parse_past_day(text, today=None):
    """The day in 'Delivered November 30', 'Delivered yesterday', 'Delivered Monday' -> YYYY-MM-DD (in the past)."""
    if not text:
        return None
    today = today or dt.date.today()
    t = str(text).lower()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", t)
    if m:
        return m.group(1)
    if "today" in t:
        return today.isoformat()
    if "yesterday" in t:
        return (today - dt.timedelta(days=1)).isoformat()
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", t)
    if m:
        try:
            d = dt.date(today.year, MONTHS[m.group(1)], int(m.group(2)))
        except ValueError:
            return None
        return (d.replace(year=d.year - 1) if d > today else d).isoformat()
    for i, name in enumerate(WEEKDAYS):
        if re.search(rf"\b{name}\b", t):
            return (today - dt.timedelta(days=(today.weekday() - i) % 7)).isoformat()
    return None


def recent(day, today=None):
    """True if day (YYYY-MM-DD) is within the last RECENT_DAYS days."""
    today = today or dt.date.today()
    try:
        return dt.date.fromisoformat(day) >= today - dt.timedelta(days=RECENT_DAYS)
    except (TypeError, ValueError):
        return False


def _signed_out(url):
    return bool(re.search(r"/(ap/signin|account/login|login\.htm|passport)|login\.aliexpress", url))


# --------------------------------------------------------------------------- Walmart

WALMART_DONE = {"DELIVERED", "IN_STORE", "PICKED_UP", "CANCELLED", "CANCELED", "RETURNED", "REFUNDED",
                "COMPLETE", "COMPLETED"}
WALMART_STATE = {"PLACED": "pending", "PREPARING": "pending", "PROCESSING": "pending", "DELAYED": "delayed",
                 "OUT_FOR_DELIVERY": "out", "ARRIVING_TODAY": "out"}


def _walmart_text(parts):
    return "".join(p.get("text") or "" for p in (parts or {}).get("parts") or []).strip()


def walmart_orders(data):
    """Undelivered shipments in Walmart's purchase-history page data (__NEXT_DATA__)."""
    try:
        ph = data["props"]["pageProps"]["phRedesignInitialData"]["data"]["purchaseHistory"]
    except (KeyError, TypeError):
        return None
    out = []
    for o in ph.get("orders") or []:
        for g in o.get("groups") or []:
            st = g.get("status") or {}
            kind = (st.get("statusType") or "").upper()
            message = _walmart_text(st.get("message"))
            delivered = None
            if (kind == "DELIVERED" or g.get("deliveredDate")) and not o.get("isInStore"):
                when = g.get("deliveredDate")
                if isinstance(when, (int, float)):          # milliseconds since 1970
                    when = dt.datetime.fromtimestamp(when / 1000).date().isoformat()
                delivered = parse_past_day(when) or parse_past_day(message)
                if not recent(delivered):                   # delivered a while ago (or no day to go by)
                    continue
            elif kind in WALMART_DONE or o.get("isInStore"):
                continue
            ship = g.get("shipment") or {}
            out.append({
                "store": "walmart",
                "order": o.get("displayId") or o.get("id"),
                "url": f"https://www.walmart.com/orders/{o.get('id')}"
                       + (f"?groupId={g['groupId']}" if g.get("groupId") else ""),
                "items": [i.get("name") for i in g.get("items") or [] if i.get("name")],
                "status": message or (kind.replace("_", " ").capitalize()),
                "state": "delivered" if delivered else WALMART_STATE.get(kind, "transit"),
                "delivered": delivered,
                "eta": None if delivered else parse_eta(message),
                "tracking": (ship.get("trackingNumber") or "").strip(),
                "tracking_url": ship.get("trackingUrl") or "",
            })
    return out


async def fetch_walmart(ctx):
    pg = await ctx.new_page()
    try:
        await pg.goto("https://www.walmart.com/orders", wait_until="domcontentloaded", timeout=PAGE_WAIT)
        raw = None
        for _ in range(20):
            raw = await pg.evaluate("() => document.getElementById('__NEXT_DATA__')?.textContent || null")
            if raw or _signed_out(pg.url):
                break
            await pg.wait_for_timeout(500)
        if _signed_out(pg.url):
            raise Problem("Not signed in to Walmart in Chrome")
        if not raw:
            text = (await pg.inner_text("body"))[:400].lower()
            if "robot or human" in text or "press & hold" in text:
                raise Problem("Walmart asked for a robot check. Open walmart.com in Chrome once, then try again")
            raise Problem("Walmart's orders page didn't load")
        orders = walmart_orders(json.loads(raw))
        if orders is None:
            raise Problem("Not signed in to Walmart in Chrome")
        return orders
    finally:
        await pg.close()


# --------------------------------------------------------------------------- AliExpress

ALI_DONE = ("completed", "finished", "expired", "closed", "cancel", "refund", "delivered", "awaiting payment",
            "to pay", "deleted")


def _jsonp(body):
    body = body.strip()
    m = re.match(r"^[\w$.]+\((.*)\)\s*;?$", body, re.S)
    return json.loads(m.group(1) if m else body)


def aliexpress_orders(payload):
    """Undelivered orders in AliExpress's mtop.aliexpress.trade.buyer.order.list answer."""
    out = []
    for key, node in ((payload.get("data") or {}).get("data") or {}).items():
        if not key.startswith("pc_om_list_order_"):
            continue
        f = node.get("fields") or {}
        status = (f.get("statusText") or "").strip()
        if not status or any(w in status.lower() for w in ALI_DONE):
            continue
        oid = str(f.get("orderId") or node.get("id"))
        out.append({
            "store": "aliexpress",
            "order": oid,
            "url": f.get("orderDetailUrl") or f"https://www.aliexpress.com/p/order/detail.html?orderId={oid}",
            "items": [l.get("itemTitle") for l in f.get("orderLines") or [] if l.get("itemTitle")],
            "status": status,
            "state": "pending" if status.lower() in ("processing", "awaiting shipment", "to ship") else "transit",
            "eta": None,
            "tracking": "",
            "tracking_url": f"https://www.aliexpress.com/p/tracking/index.html?tradeOrderId={oid}",
        })
    return out


def aliexpress_tracking(text):
    """(tracking number, carrier service, eta, latest event) read off the order's tracking page."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    number = service = eta = latest = ""
    for i, line in enumerate(lines):
        if line.lower().startswith("delivery:") and not eta:
            eta = line
        if line.lower() == "tracking number":
            if i + 1 < len(lines) and re.fullmatch(r"[A-Z0-9]{8,34}", lines[i + 1].replace(" ", "")):
                number = lines[i + 1].replace(" ", "")
            for back in range(i - 1, max(i - 4, -1), -1):
                if re.search(r"shipping|express|post|logistics|cainiao|delivery", lines[back], re.I) \
                        and not lines[back].lower().startswith(("delivery:", "refund", "apply")):
                    service = lines[back]
                    break
            if i + 1 < len(lines) and not number:
                latest = lines[i + 1]
            elif i + 2 < len(lines):
                latest = lines[i + 2]
    return number, service, parse_eta(eta), latest


async def fetch_aliexpress(ctx):
    pg = await ctx.new_page()
    got = asyncio.get_running_loop().create_future()

    refused = []

    # The page calls the list more than once: the first call often comes back FAIL_SYS_TOKEN_EMPTY
    # while it gets its security token, and is then repeated.  The first SUCCESS is the answer.
    async def on_response(r):
        if "mtop.aliexpress.trade.buyer.order.list" not in r.url or got.done():
            return
        try:
            payload = _jsonp(await r.text())
        except Exception:               # noqa: BLE001 — an unreadable answer: wait for the next
            return
        ret = payload.get("ret") or []
        if any("SUCCESS" in x for x in ret):
            if not got.done():
                got.set_result(payload)
        else:
            refused.extend(ret)
    pg.on("response", on_response)
    try:
        await pg.goto("https://www.aliexpress.com/p/order/index.html", wait_until="domcontentloaded",
                      timeout=PAGE_WAIT)
        try:
            payload = await asyncio.wait_for(got, 30)
        except asyncio.TimeoutError:
            if _signed_out(pg.url) or any("SESSION" in x or "LOGIN" in x for x in refused):
                raise Problem("Not signed in to AliExpress in Chrome")
            raise Problem("AliExpress's orders page didn't load"
                          + (f" ({refused[-1].split('::')[0]})" if refused else ""))
        orders = aliexpress_orders(payload)
    finally:
        await pg.close()
    for o in orders:
        t = await ctx.new_page()
        try:
            await t.goto(o["tracking_url"], wait_until="domcontentloaded", timeout=PAGE_WAIT)
            await t.wait_for_timeout(5000)
            number, service, eta, latest = aliexpress_tracking(await t.inner_text("body"))
            o["tracking"] = number
            o["eta"] = eta
            if latest:
                o["status"] = latest
            if service:
                o["service"] = service
        except Exception:               # noqa: BLE001 — the order is still listed without tracking
            pass
        finally:
            await t.close()
    return orders


# --------------------------------------------------------------------------- Amazon

AMAZON_CARDS = r"""() => [...document.querySelectorAll('.order-card, .js-order-card')].map(card => {
  const text = card.innerText || '';
  const status = card.querySelector('.delivery-box__primary-text, .yohtmlc-shipment-status-primaryText, '
                                    + '.js-shipment-info-container .a-text-bold')?.innerText || '';
  const items = [...card.querySelectorAll('.yohtmlc-product-title, .yohtmlc-item a.a-link-normal, '
                                          + 'a[href*="/dp/"].a-link-normal, a[href*="/gp/product/"]')]
                  .map(a => a.innerText.trim()).filter(t => t.length > 3);
  const track = [...card.querySelectorAll('a')].find(a => /ship-track|track package/i.test(a.href + ' ' + a.innerText));
  const order = (text.match(/\b\d{3}-\d{7}-\d{7}\b/) || [''])[0];
  return {status: status.trim(), items: [...new Set(items)], track: track ? track.href : '', order};
})"""
AMAZON_DONE = ("delivered", "return", "refund", "cancel", "picked up", "was handed")


async def fetch_amazon(ctx):
    pg = await ctx.new_page()
    try:
        await pg.goto("https://www.amazon.com/gp/css/order-history", wait_until="domcontentloaded",
                      timeout=PAGE_WAIT)
        await pg.wait_for_timeout(3000)
        if _signed_out(pg.url):
            raise Problem("Not signed in to Amazon in Chrome")
        cards = await pg.evaluate(AMAZON_CARDS)
    finally:
        await pg.close()
    out = []
    for c in cards:
        status = c.get("status") or ""
        delivered = parse_past_day(status) if status.lower().startswith("delivered") else None
        if delivered and recent(delivered):
            out.append({"store": "amazon", "order": c.get("order") or "",
                        "url": f"https://www.amazon.com/gp/your-account/order-details?orderID={c['order']}"
                               if c.get("order") else "https://www.amazon.com/gp/css/order-history",
                        "items": c.get("items") or [], "status": status, "state": "delivered",
                        "delivered": delivered, "eta": None, "tracking": "", "tracking_url": c.get("track") or ""})
            continue
        if not status or any(w in status.lower() for w in AMAZON_DONE):
            continue
        o = {"store": "amazon", "order": c.get("order") or "",
             "url": f"https://www.amazon.com/gp/your-account/order-details?orderID={c['order']}" if c.get("order")
                    else "https://www.amazon.com/gp/css/order-history",
             "items": c.get("items") or [], "status": status,
             "state": "out" if "out for delivery" in status.lower()
                      else "delayed" if "delay" in status.lower() or "late" in status.lower()
                      else "transit" if "shipped" in status.lower() or "arriving" in status.lower()
                      else "pending",
             "eta": parse_eta(status), "tracking": "", "tracking_url": c.get("track") or ""}
        if o["tracking_url"]:
            t = await ctx.new_page()
            try:
                await t.goto(o["tracking_url"], wait_until="domcontentloaded", timeout=PAGE_WAIT)
                await t.wait_for_timeout(2500)
                text = await t.inner_text("body")
                m = re.search(r"Tracking ID[:\s]*([A-Z0-9]{8,34})", text)
                if m:
                    o["tracking"] = m.group(1)
                m = re.search(r"(?:Shipped with|Delivery by|Carrier)[:\s]+([A-Za-z][\w .&-]{1,30})", text)
                if m:
                    o["service"] = m.group(1).strip()
            except Exception:           # noqa: BLE001
                pass
            finally:
                await t.close()
        out.append(o)
    return out


# --------------------------------------------------------------------------- all together

FETCHERS = {"walmart": fetch_walmart, "aliexpress": fetch_aliexpress, "amazon": fetch_amazon}


async def fetch_all(stores=STORES, show=False):
    from playwright.async_api import async_playwright
    root, prof = pick_profile()
    prepare_profile(root, prof)
    proc, port = start_chrome(chrome_binary(root), show=show)
    result = {"stores": {}, "profile": os.path.basename(prof)}
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            ctx = browser.contexts[0]

            async def one(store):
                try:
                    result["stores"][store] = {"ok": True, "orders": await FETCHERS[store](ctx)}
                except Problem as e:
                    result["stores"][store] = {"ok": False, "error": str(e)}
                except Exception as e:  # noqa: BLE001 — one store failing never hides the others
                    result["stores"][store] = {"ok": False, "error": f"{STORE_NAMES[store]}: {e}"[:300]}
            await asyncio.gather(*(one(s) for s in stores))
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return result


# --------------------------------------------------------------------------- the Python it runs in

RUNTIME = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                       "ideas", "orders-runtime")
PLAYWRIGHT = "playwright>=1.48,<2"


def runtime_python():
    return os.path.join(RUNTIME, "bin", "python")


def runtime_ready():
    py = runtime_python()
    return os.path.exists(py) and subprocess.run(
        [py, "-c", "import playwright.async_api"], capture_output=True).returncode == 0


def ensure_runtime():
    """A Python of our own with Playwright in it (made once, ~50 MB; no browser is downloaded —
    the system's Chrome is used)."""
    if runtime_ready():
        return runtime_python()
    shutil.rmtree(RUNTIME, ignore_errors=True)
    r = subprocess.run([sys.executable, "-m", "venv", RUNTIME], capture_output=True, text=True)
    if r.returncode:
        raise Problem("Couldn't set up order fetching: " + (r.stderr.strip().splitlines() or ["venv failed"])[-1])
    r = subprocess.run([runtime_python(), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        PLAYWRIGHT], capture_output=True, text=True)
    if r.returncode:
        raise Problem("Couldn't install Playwright: " + (r.stderr.strip().splitlines() or ["pip failed"])[-1])
    return runtime_python()


CHILDREN = set()        # fetchers running right now (in the app), each in a process group of its own


def run_child(args, timeout, failed, said=None):
    """Run a fetcher script and return the JSON object it prints.

    It runs in a process group of its own, with the Chrome it starts, so stop_children() (when Ideas
    quits) ends both: nothing is left running once Ideas is closed.
    """
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                         stdin=subprocess.PIPE if said is not None else None)
    CHILDREN.add(p)
    try:
        out, err = p.communicate(said, timeout=timeout)       # said: what it's told on its stdin
    except subprocess.TimeoutExpired:
        _stop(p)
        p.communicate()
        raise Problem(f"{failed}: it took too long")
    finally:
        CHILDREN.discard(p)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Problem((err.strip().splitlines() or [failed])[-1][:300])


def _stop(p):
    try:
        os.killpg(p.pid, 15)
    except (ProcessLookupError, PermissionError):
        pass


def stop_children():
    """End every fetcher still running, and its Chrome (called when Ideas quits)."""
    for p in list(CHILDREN):
        _stop(p)


def run(timeout=300):
    """Called by the app: fetch every store in the runtime's Python and return the parsed result."""
    return run_child([ensure_runtime(), "-I", os.path.abspath(__file__)], timeout, "Fetching orders failed")


def main():
    show = "--show" in sys.argv
    stores = [a for a in sys.argv[1:] if a in STORES] or list(STORES)
    try:
        out = asyncio.run(fetch_all(stores, show=show))
    except Problem as e:
        out = {"error": str(e), "stores": {}}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
