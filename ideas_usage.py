"""How much of your Cloudflare plan Remote Access has used, and how much is left.

Every request your phone makes is one request to your Worker and one to the relay object inside it, and
Cloudflare's plans allow so many of each: per day on the free plan (when they run out the page stops
answering until midnight UTC), per month on the paid one (more is charged for).

Two sources:
  - Ideas counts what passes through this computer.  Always there, and exact for Remote Access itself.
  - Cloudflare's own figure, asked for with the sign-in that Set Up made.  It covers every Worker on the
    account (the limits are for the account), and what this computer never saw.  Best effort: when it can't
    be had, Ideas' count is what's shown.

Standard library only.
"""

import datetime as dt
import json
import os
import threading
import time
import urllib.error
import urllib.request

# What each plan includes (developers.cloudflare.com/workers/platform/pricing, …/durable-objects/platform/pricing).
PLANS = {
    "free": {"name": "Free", "period": "day", "requests": 100_000, "object_requests": 100_000},
    "paid": {"name": "Paid", "period": "month", "requests": 10_000_000, "object_requests": 1_000_000},
}
SCRIPT = "ideas-relay"              # the Worker's name (relay/wrangler.toml)
GRAPHQL = "https://api.cloudflare.com/client/v4/graphql"
MESSAGES_PER_REQUEST = 20           # Cloudflare bills 20 WebSocket messages to the object as one request
FRESH = 10 * 60                     # seconds Cloudflare's figure is good for
RETRY = 30 * 60                     # seconds before asking again after it couldn't be had
KEEP_DAYS = 70

UTC = dt.timezone.utc


class Problem(Exception):
    pass


def _read(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def period(kind, now=None):
    """(start, end) of the day or month `now` is in, as Cloudflare counts them: in UTC."""
    now = now or dt.datetime.now(UTC)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if kind == "month":
        start = start.replace(day=1)
        end = (start + dt.timedelta(days=32)).replace(day=1)
    else:
        end = start + dt.timedelta(days=1)
    return start, end


# --------------------------------------------------------------------------- Ideas' own count

class Counter:
    """Counts what goes through the relay, a day (UTC) at a time, in usage.json.  One writer: the service."""

    def __init__(self, folder):
        self.path = os.path.join(folder, "usage.json")
        self.lock = threading.Lock()
        self.days = {k: v for k, v in (_read(self.path).get("days") or {}).items() if isinstance(v, dict)}
        self.dirty = False

    def add(self, requests=0, messages=0):
        day = dt.datetime.now(UTC).strftime("%Y-%m-%d")
        with self.lock:
            d = self.days.setdefault(day, {"r": 0, "m": 0})
            d["r"] = int(d.get("r") or 0) + requests
            d["m"] = int(d.get("m") or 0) + messages
            self.dirty = True

    def flush(self):
        with self.lock:
            if not self.dirty:
                return
            for day in sorted(self.days)[:-KEEP_DAYS]:
                del self.days[day]
            data, self.dirty = {"days": dict(self.days)}, False
        try:
            _write(self.path, data)
        except OSError:
            self.dirty = True

    def keep(self, stopping, every=5):
        """Write the count down every few seconds until `stopping` (a threading.Event) is set."""
        def run():
            while not stopping.wait(every):
                self.flush()
            self.flush()
        threading.Thread(target=run, daemon=True).start()


def counted(folder, start, end):
    """{"r": requests, "m": messages} Ideas counted from `start` up to `end` (UTC days)."""
    out = {"r": 0, "m": 0}
    first, last = start.strftime("%Y-%m-%d"), (end - dt.timedelta(seconds=1)).strftime("%Y-%m-%d")
    for day, d in (_read(os.path.join(folder, "usage.json")).get("days") or {}).items():
        if first <= day <= last and isinstance(d, dict):
            out["r"] += int(d.get("r") or 0)
            out["m"] += int(d.get("m") or 0)
    return out


# --------------------------------------------------------------------------- Cloudflare's figure

QUERY = """query Usage($accountTag: string, $datetimeStart: string, $datetimeEnd: string) {
  viewer {
    accounts(filter: {accountTag: $accountTag}) {
      workersInvocationsAdaptive(limit: 10000, filter: {datetime_geq: $datetimeStart, datetime_leq: $datetimeEnd}) {
        sum { requests }
        dimensions { scriptName }
      }
    }
  }
}"""


def ask_cloudflare(token, account, start, end, url=GRAPHQL):
    """{"requests": every Worker on the account, "relay": Remote Access's own Worker} between start and end."""
    body = json.dumps({"query": QUERY, "variables": {
        "accountTag": account,
        "datetimeStart": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "datetimeEnd": end.strftime("%Y-%m-%dT%H:%M:%S.000Z")}}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "Ideas-Remote"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read(4 << 20))
    except urllib.error.HTTPError as e:
        raise Problem(f"Cloudflare said {e.code}") from e
    except (OSError, ValueError) as e:
        raise Problem("Cloudflare couldn't be reached") from e
    if not isinstance(d, dict) or d.get("errors"):
        first = ((d.get("errors") or [{}])[0] if isinstance(d, dict) else {})
        raise Problem(str(first.get("message") or "Cloudflare gave no figures")[:200])
    try:
        accounts = d["data"]["viewer"]["accounts"]
        rows = accounts[0]["workersInvocationsAdaptive"] if accounts else []
        total = relay = 0
        for row in rows:
            n = int(row["sum"]["requests"])
            total += n
            if row["dimensions"]["scriptName"] == SCRIPT:
                relay += n
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise Problem("Cloudflare gave no figures") from e
    return {"requests": total, "relay": relay}


_asking = threading.Lock()


def refresh(folder, plan, credentials):
    """Ask Cloudflare for this period's figure and keep it (usage-cloudflare.json) with what Ideas had
    counted by then.  credentials() -> (token, account id), or raises Problem.  Blocking: use a thread."""
    if not _asking.acquire(blocking=False):
        return
    path = os.path.join(folder, "usage-cloudflare.json")
    try:
        start, end = period(PLANS[plan]["period"])
        note = {"at": time.time(), "period": PLANS[plan]["period"], "start": start.isoformat()}
        try:
            token, account = credentials()
            note.update(ask_cloudflare(token, account, start, min(end, dt.datetime.now(UTC))))
            note["counted"] = counted(folder, start, end)["r"]
        except Problem as e:
            note["error"] = str(e)
        _write(path, note)
    except OSError:
        pass
    finally:
        _asking.release()


def due(folder, plan, fresh=FRESH):
    """Is it time to ask Cloudflare again?  fresh: how many seconds old its figure may be."""
    note = _read(os.path.join(folder, "usage-cloudflare.json"))
    start, _ = period(PLANS[plan]["period"])
    age = time.time() - float(note.get("at") or 0)
    if note.get("error"):
        return age > RETRY
    return age > fresh or note.get("start") != start.isoformat()


# --------------------------------------------------------------------------- what's shown

def report(folder, plan):
    """What the app and the phone show:
    {"plan", "plan_name", "period": "day"|"month", "resets": when the count starts again (seconds since
     1970), "source": "cloudflare"|"ideas", "checked": when Cloudflare was asked, "others": requests by the
     account's other Workers, "worst": the fullest meter (0..1 and beyond),
     "rows": [{"id", "name", "about", "used", "limit", "left"}]}"""
    plan = plan if plan in PLANS else "free"
    p = PLANS[plan]
    start, end = period(p["period"])
    mine = counted(folder, start, end)
    note = _read(os.path.join(folder, "usage-cloudflare.json"))
    ok = not note.get("error") and note.get("start") == start.isoformat() and "requests" in note
    requests, relay, others = mine["r"], mine["r"], 0
    if ok:
        since = max(0, mine["r"] - int(note.get("counted") or 0))       # what came after Cloudflare was asked
        relay = max(mine["r"], int(note.get("relay") or 0) + since)
        others = max(0, int(note["requests"]) - int(note.get("relay") or 0))
        requests = relay + others
    objects = relay + -(-mine["m"] // MESSAGES_PER_REQUEST)
    rows = [
        {"id": "requests", "name": "Worker requests", "used": requests, "limit": p["requests"],
         "about": "Every time your phone asks for something" +
                  (", and what your other Workers answered" if others else "")},
        {"id": "object_requests", "name": "Relay requests", "used": objects, "limit": p["object_requests"],
         "about": "The same requests reaching the relay inside your Worker (a Durable Object), plus its "
                  "answers from this computer"},
    ]
    for r in rows:
        r["left"] = max(0, r["limit"] - r["used"])
    return {"plan": plan, "plan_name": p["name"], "period": p["period"], "resets": end.timestamp(),
            "source": "cloudflare" if ok else "ideas", "checked": float(note.get("at") or 0) if ok else 0,
            "others": others, "worst": max(r["used"] / r["limit"] for r in rows), "rows": rows}
