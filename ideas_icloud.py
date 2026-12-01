"""Read the reminders still to do in iCloud Reminders (Apple's Reminders app, on your iPhone and Mac).

No GTK in here.  Run as a script in the same Python as ideas_orders (its runtime, with Playwright).

How it signs in: like ideas_orders, it doesn't, and there's nothing to set up.  It copies the cookies
of the Chrome profile signed in to icloud.com into a private profile of its own
(~/.cache/ideas/chrome-icloud), opens iCloud's Reminders there with no window, and waits for the page
to start talking to iCloud.  Then it asks the same iCloud service the page uses (CloudKit, Apple's
database, container com.apple.reminders), as you, for your lists and the reminders in each that
aren't completed.  It only reads: nothing is changed in iCloud.

A reminder's title and notes are stored as Apple's shared-editing documents: base64 of a zlib (or
gzip) packed protocol buffer, versioned_document.Document -> version[0].data -> topotext.String,
whose field 2 is the plain text.  See text_of().

    ~/.local/share/ideas/orders-runtime/bin/python ideas_icloud.py [--show]

prints what Ideas sees, as JSON: {"ok": true, "lists": [name, ...], "reminders": [...]} | {"ok": false, "error"}.
reminder: {"id", "title", "notes", "list", "due" (local YYYY-MM-DDTHH:MM, or YYYY-MM-DD for a whole day),
           "priority" (0-3), "flagged"}
"""

import asyncio
import base64
import datetime as dt
import gzip
import json
import os
import subprocess
import sys
import time
import urllib.parse
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402
from ideas_orders import Problem  # noqa: E402

PROFILE = os.path.join(orders.CACHE, "chrome-icloud")
COOKIE_DOMAINS = {"icloud": "%icloud.com"}
REMINDERS_URL = "https://www.icloud.com/reminders/"
CONTAINER = "/database/1/com.apple.reminders/production/private"
ZONE = {"zoneName": "Reminders", "zoneType": "REGULAR_CUSTOM_ZONE"}
LOAD_WAIT = 45              # seconds for iCloud's page to sign in and start reading Reminders
MAX_PAGES = 25              # pages of records asked for, at most, per question
SIGNED_OUT = ("Not signed in to iCloud in Chrome. Open icloud.com in Chrome, sign in (tick \"Keep me "
              "signed in\"), then try again")
# Apple's priorities: 1 high, 5 medium, 9 low (anything in between rounds to the nearest).
PRIORITY = ((1, 3), (5, 2), (9, 1))


# --------------------------------------------------------------------------- Apple's text documents

def _varint(buf, i):
    n = shift = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def fields(buf):
    """The fields of a protocol buffer message: [(number, value)], value an int or bytes."""
    out, i = [], 0
    while i < len(buf):
        key, i = _varint(buf, i)
        num, wire = key >> 3, key & 7
        if num == 0:
            raise ValueError("field 0")
        if wire == 0:
            val, i = _varint(buf, i)
        elif wire == 1:
            val, i = buf[i:i + 8], i + 8
        elif wire == 2:
            size, i = _varint(buf, i)
            if i + size > len(buf):
                raise ValueError("truncated field")
            val, i = buf[i:i + size], i + size
        elif wire == 5:
            val, i = buf[i:i + 4], i + 4
        else:
            raise ValueError(f"wire type {wire}")
        out.append((num, val))
    if i != len(buf):
        raise ValueError("truncated message")
    return out


def _field(buf, num):
    """The first length-delimited field `num` of a message, or None."""
    return next((v for n, v in fields(buf) if n == num and isinstance(v, bytes)), None)


def _string_text(buf):
    """topotext.String -> its text (field 2)."""
    text = _field(buf, 2)
    if text is None:
        raise ValueError("no text")
    return text.decode("utf-8")


def text_of(value):
    """A TitleDocument / NotesDocument (base64 str, or bytes) -> its plain text ('' if there is none)."""
    if not value:
        return ""
    data = value
    if isinstance(data, str):
        data = base64.b64decode(data + "=" * (-len(data) % 4))
    try:
        data = zlib.decompress(data)
    except zlib.error:
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
    # Document{2: Version{3: String bytes}}, or a bare Version, or a bare String.
    for path in ((2, 3), (3,), ()):
        try:
            buf = data
            for num in path:
                buf = _field(buf, num)
                if buf is None:
                    raise ValueError("missing")
            return _string_text(buf).strip()
        except (ValueError, UnicodeDecodeError):
            continue
    return ""


# --------------------------------------------------------------------------- records -> reminders

def _val(rec, name):
    f = (rec.get("fields") or {}).get(name)
    return f.get("value") if isinstance(f, dict) else None


def _on(rec, name):
    return bool(_val(rec, name))


def priority(n):
    """Apple's 0/1/5/9 -> Ideas' 0 (none) to 3 (high)."""
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    return min(PRIORITY, key=lambda p: abs(p[0] - n))[1]


def due_of(rec):
    """When a reminder is due: local 'YYYY-MM-DDTHH:MM', 'YYYY-MM-DD' for a whole day, or None."""
    ms = _val(rec, "DueDate")
    if not isinstance(ms, (int, float)):
        return None
    when = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)
    if _on(rec, "AllDay"):
        # A day, not a moment: kept as midnight in the zone it was set in (UTC when there's none).
        tz = _val(rec, "TimeZone")
        if tz:
            try:
                from zoneinfo import ZoneInfo
                when = when.astimezone(ZoneInfo(tz))
            except Exception:           # noqa: BLE001 — an unknown zone name
                pass
        return when.date().isoformat()
    return when.astimezone().replace(tzinfo=None).isoformat(timespec="minutes")


def lists_of(records):
    """{record name: list name} of the lists among CloudKit records (groups and deleted ones left out)."""
    out = {}
    for rec in records:
        if rec.get("recordType") != "List" or rec.get("deleted") or _on(rec, "Deleted") or _on(rec, "IsGroup"):
            continue
        name = (_val(rec, "Name") or "").strip()
        out[rec["recordName"]] = name or "Reminders"
    return out


def reminders_of(records, lists):
    """The reminders to do among CloudKit records, in the lists `lists` ({record name: name})."""
    out, seen = [], set()
    for rec in records:
        if rec.get("recordType") != "Reminder" or rec.get("deleted") or rec["recordName"] in seen:
            continue
        if _on(rec, "Completed") or _on(rec, "Deleted"):
            continue
        ref = _val(rec, "List") or {}
        lst = lists.get(ref.get("recordName") if isinstance(ref, dict) else None)
        if lst is None:
            continue
        try:
            title = text_of(_val(rec, "TitleDocument"))
        except (ValueError, TypeError):
            title = ""
        try:
            notes = text_of(_val(rec, "NotesDocument"))
        except (ValueError, TypeError):
            notes = ""
        if not title and not notes:
            continue
        seen.add(rec["recordName"])
        out.append({"id": rec["recordName"], "title": title or "Untitled reminder", "notes": notes, "list": lst,
                    "due": due_of(rec), "priority": priority(_val(rec, "Priority")),
                    "flagged": _on(rec, "Flagged")})
    return out


# --------------------------------------------------------------------------- asking iCloud

# A POST from iCloud's own page, as its scripts make them (text/plain, so no preflight).
POST_JS = r"""async ([url, body]) => {
  const r = await fetch(url, {method: 'POST', credentials: 'include', headers: {'Content-Type': 'text/plain'},
                              body: JSON.stringify(body)});
  return {status: r.status, text: await r.text()};
}"""


class ICloud:
    def __init__(self, ctx):
        self.ctx = ctx
        self.page = None
        self.base = None            # https://pNN-ckdatabasews.icloud.com:443 + the query the page sends
        self.query = ""
        self.signed_in = None       # what iCloud's sign-in check said: True, False, or None for not yet

    def _on_response(self, resp):
        u = urllib.parse.urlsplit(resp.url)
        host = u.hostname or ""
        if host.startswith("setup.icloud.") and u.path.endswith(("/validate", "/accountLogin")):
            if resp.status == 200:
                self.signed_in = True
            elif resp.status in (401, 403, 421) and self.signed_in is None:
                self.signed_in = False

    def _on_request(self, req):
        u = urllib.parse.urlsplit(req.url)
        if (u.hostname or "").endswith("-ckdatabasews.icloud.com") and "/com.apple.reminders/" in u.path \
                and not self.base:
            self.base = f"{u.scheme}://{u.netloc}"
            q = {k: v for k, v in urllib.parse.parse_qsl(u.query) if k in
                 ("clientBuildNumber", "clientMasteringNumber", "clientId", "dsid")}
            q.update({"remapEnums": "true", "getCurrentSyncToken": "true"})
            self.query = urllib.parse.urlencode(q)

    async def open(self):
        self.page = await self.ctx.new_page()
        self.page.on("response", self._on_response)
        self.page.on("request", self._on_request)
        await self.page.goto(REMINDERS_URL, wait_until="domcontentloaded", timeout=orders.PAGE_WAIT)
        deadline = time.time() + LOAD_WAIT
        while time.time() < deadline:
            if self.base:
                return
            if self.signed_in is False:
                raise Problem(SIGNED_OUT)
            await self.page.wait_for_timeout(250)
        if not self.signed_in:
            raise Problem(SIGNED_OUT)
        raise Problem("iCloud Reminders didn't load. If Advanced Data Protection is on, turn on "
                      "\"Access iCloud Data on the Web\" on your iPhone, then try again")

    async def post(self, path, body):
        r = await self.page.evaluate(POST_JS, [f"{self.base}{CONTAINER}{path}?{self.query}", body])
        if r["status"] in (401, 403, 421):
            raise Problem(SIGNED_OUT)
        try:
            data = json.loads(r["text"])
        except ValueError:
            data = None
        if r["status"] != 200 or not isinstance(data, dict):
            reason = (data or {}).get("reason") if isinstance(data, dict) else ""
            raise Problem(f"iCloud answered with an error ({r['status']}{': ' + reason if reason else ''})")
        return data

    async def lists(self):
        """Every List record in the Reminders zone (read as changes since the beginning)."""
        records, token = [], None
        for _ in range(MAX_PAGES):
            zone = {"zoneID": ZONE, "desiredRecordTypes": ["List"]}
            if token:
                zone["syncToken"] = token
            data = await self.post("/changes/zone", {"zones": [zone]})
            zones = data.get("zones") or []
            if not zones:
                break
            z = zones[0]
            if z.get("serverErrorCode"):
                raise Problem(f"iCloud couldn't read your lists ({z.get('reason') or z['serverErrorCode']})")
            records += z.get("records") or []
            token = z.get("syncToken")
            if not z.get("moreComing") or not token:
                break
        return records

    async def reminders(self, list_id):
        """The records of one list's reminders that aren't completed."""
        records, marker = [], None
        for _ in range(MAX_PAGES):
            body = {"query": {"recordType": "reminderList", "filterBy": [
                        {"comparator": "EQUALS", "fieldName": "List",
                         "fieldValue": {"type": "REFERENCE", "value": {"recordName": list_id, "action": "VALIDATE"}}},
                        {"comparator": "EQUALS", "fieldName": "includeCompleted",
                         "fieldValue": {"type": "INT64", "value": 0}},
                        {"comparator": "EQUALS", "fieldName": "LookupValidatingReference",
                         "fieldValue": {"type": "INT64", "value": 1}}]},
                    "zoneID": ZONE, "resultsLimit": 200}
            if marker:
                body["continuationMarker"] = marker
            data = await self.post("/records/query", body)
            records += data.get("records") or []
            marker = data.get("continuationMarker")
            if not marker:
                break
        return records


async def fetch_all(show=False):
    from playwright.async_api import async_playwright
    root, prof = orders.pick_profile(COOKIE_DOMAINS, "No Chrome profile found. Sign in to icloud.com in "
                                                     "Google Chrome first.")
    orders.prepare_profile(root, prof, PROFILE)
    orders.keep_session_cookies(PROFILE)
    proc, port = orders.start_chrome(orders.chrome_binary(root), show=show, profile=PROFILE)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            ic = ICloud(browser.contexts[0])
            await ic.open()
            lists = lists_of(await ic.lists())
            records = []
            for list_id in lists:
                records += await ic.reminders(list_id)
            await browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return {"ok": True, "lists": list(lists.values()), "reminders": reminders_of(records, lists)}


def run(timeout=180):
    """Called by the app: fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result."""
    return orders.run_child([orders.ensure_runtime(), "-I", os.path.abspath(__file__)], timeout,
                            "Reading iCloud Reminders failed")


def main():
    try:
        out = asyncio.run(fetch_all(show="--show" in sys.argv))
    except Problem as e:
        out = {"ok": False, "error": str(e)}
    except Exception as e:      # noqa: BLE001 — always one line of JSON for run()
        out = {"ok": False, "error": f"iCloud: {e}"[:300]}
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
