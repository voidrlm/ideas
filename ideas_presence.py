"""Keep your Microsoft Teams status Available, so Teams doesn't switch you to Away.

Light on purpose: no browser runs while it works.  A small loop in plain Python (standard library
only, about 15 MB) tells Teams' presence service every two minutes that a device of yours is in use,
the way Teams on the web does while you move the mouse.  Teams shows the most available of your
devices, so you stay Available even when your own Teams has gone idle.  Turning it off tells the
service this device is no longer in use, and Teams goes back to your other devices.

How it signs in.  Teams on the web keeps a Microsoft refresh token in its storage.  The loop trades
it for a presence token (valid about an hour) with one request to Microsoft's sign-in service, and
keeps the new refresh token it gets back.  Tokens of this kind last a day, so about once a day it
starts Chrome with no window for a few seconds, in the same private profile Teams fetching uses
(ideas_teams, ~/.cache/ideas/chrome-teams), to pick up a fresh one.  Teams itself only loads there
when that profile's own token has run out too, read-only and hidden as when fetching chats.

The app runs the loop as the systemd user unit ideas-teams-active, so it keeps going after Ideas is
closed, until you turn it off.  Its state, with the tokens, is in ~/.cache/ideas/teams-active.json
(readable by you alone).

    python3 -I ideas_presence.py --keep [--account=…]               the loop
    <runtime python> -I ideas_presence.py --signin [--account=…]    one JSON line: {"ok", "rt", ...}
"""

import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402  (standard library only at import)
from ideas_orders import Problem  # noqa: E402

UNIT = "ideas-teams-active"
STATE = os.path.join(orders.CACHE, "teams-active.json")

TICK = 120                  # seconds between "still here" reports
RETRY = 300                 # after a failed sign-in
REGISTER_EVERY = 8          # ticks between re-registering the device (it would expire otherwise)
TOKEN_MARGIN = 300          # renew the presence token this long before it runs out

PRESENCE_SCOPE = "https://presence.teams.microsoft.com/.default openid profile offline_access"
# The presence service, by region; only your own region answers (others: 401 or 405).
UPS = "https://teams.cloud.microsoft/ups/{region}/v1/"
REGIONS = ("apac", "emea", "amer", "noam", "in", "au", "uk", "jp", "ca", "fr", "de", "ch", "no", "za", "ae", "kr")
CLIENT_VERSION = "1415/26110100716"


# --------------------------------------------------------------------------- state

def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(orders.CACHE, exist_ok=True)
    tmp = STATE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


def token_claims(token):
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, AttributeError):
        return {}


# --------------------------------------------------------------------------- talking to Microsoft

def _request(url, method="GET", body=None, headers=None, form=False):
    """(status, parsed JSON or None).  Network trouble raises Problem."""
    data = None
    if body is not None:
        data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    h = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        raise Problem("No connection to Teams") from e
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


class SignedOut(Problem):
    """The refresh token is no good any more: pick up a fresh one from Chrome."""


def redeem(st):
    """Trade the refresh token for a presence token (and the next refresh token)."""
    if not st.get("rt"):
        raise SignedOut("no refresh token")
    status, j = _request(
        f"https://login.microsoftonline.com/{st['tid']}/oauth2/v2.0/token", "POST", form=True,
        # A single-page app's tokens may only be redeemed cross-origin, from the app's own origin.
        headers={"Origin": st.get("origin") or "https://teams.cloud.microsoft"},
        body={"client_id": st["cid"], "grant_type": "refresh_token", "refresh_token": st["rt"],
              "scope": PRESENCE_SCOPE})
    j = j or {}
    if status != 200 or not j.get("access_token"):
        if status in (400, 401) and j.get("error") in ("invalid_grant", "interaction_required", "invalid_client"):
            st.pop("rt", None)
            raise SignedOut(j.get("error"))
        raise Problem(f"Microsoft sign-in answered {status}")
    st["token"] = j["access_token"]
    st["token_exp"] = time.time() + int(j.get("expires_in") or 3600)
    if j.get("refresh_token"):
        st["rt"] = j["refresh_token"]


def chrome_signin(st, account=None):
    """Pick up a fresh refresh token from Teams' storage in Chrome with no window (see signin())."""
    py = orders.ensure_runtime()
    args = [py, "-I", os.path.abspath(__file__), "--signin"] + ([f"--account={account}"] if account else [])
    res = orders.run_child(args, 180, "Signing in to Teams failed")
    if not res.get("ok"):
        if res.get("accounts"):
            raise Problem("Pick your Microsoft account: press Fetch in the Teams list once")
        raise Problem(res.get("error") or "Signing in to Teams failed")
    for k in ("rt", "tid", "cid", "origin"):
        st[k] = res[k]
    st["token"], st["token_exp"] = res["token"], time.time() + int(res.get("expires_in") or 3600)


def ensure_token(st, account=None, force=False):
    if not force and st.get("token") and st.get("token_exp", 0) > time.time() + TOKEN_MARGIN:
        return
    try:
        redeem(st)
    except SignedOut:
        chrome_signin(st, account)


def presence_call(st, method, path, body):
    me = st.get("endpoint")
    return _request(UPS.format(region=st["region"]) + path, method, body, headers={
        "Authorization": "Bearer " + st["token"], "x-ms-endpoint-id": me,
        "x-ms-client-type": "web", "x-ms-client-version": CLIENT_VERSION})


def me_mri(st):
    return "8:orgid:" + (token_claims(st.get("token")).get("oid") or "")


def find_region(st):
    """The region whose presence service answers for you (it's the only one that does)."""
    for region in ([st["region"]] if st.get("region") else []) + list(REGIONS):
        status, _ = _request(UPS.format(region=region) + "presence/getpresence/", "POST", [{"mri": me_mri(st)}],
                             headers={"Authorization": "Bearer " + st["token"]})
        if status == 200:
            st["region"] = region
            return
    raise Problem("Teams' presence service didn't answer for your account")


def register(st):
    """Tell the presence service about this device, Available, reporting its own activity."""
    status, _ = presence_call(st, "PUT", "me/endpoints/", {
        "id": st["endpoint"], "availability": "Available", "activity": "Available",
        "activityReporting": "Direct", "deviceType": "Web"})
    return status


def report(st, active=True):
    status, _ = presence_call(st, "POST", "me/reportmyactivity/", {"endpointId": st["endpoint"], "isActive": active})
    return status


def shown_as(st):
    """What Teams shows you as right now ("Available", "Away", "Busy"...), or ""."""
    status, j = presence_call(st, "POST", "presence/getpresence/", [{"mri": me_mri(st)}])
    if status == 200 and j:
        return ((j[0].get("presence") or {}).get("availability")) or ""
    return ""


# --------------------------------------------------------------------------- the loop

def keep(account=None):
    st = load_state()
    st.setdefault("endpoint", str(uuid.uuid4()))
    st.update(running=True, error="", ok_at=None, shown="", started=time.time())
    save_state(st)

    def on_term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, on_term)

    tick = 0
    try:
        while True:
            wait = TICK
            try:
                ensure_token(st, account)
                if not st.get("region"):
                    find_region(st)
                if tick % REGISTER_EVERY == 0 and register(st) == 401:
                    ensure_token(st, account, force=True)
                    register(st)
                status = report(st)
                if status == 401:
                    ensure_token(st, account, force=True)
                    status = report(st)
                if status in (400, 404):            # the device was forgotten: register it again
                    register(st)
                    status = report(st)
                if status != 200:
                    raise Problem(f"Teams' presence service answered {status}")
                st.update(error="", ok_at=time.time(), shown=shown_as(st))
                tick += 1
            except Problem as e:
                st["error"] = str(e)
                tick = 0                            # register again once it works
                wait = RETRY if not st.get("rt") else TICK
            except Exception as e:                  # noqa: BLE001 — keep going whatever happens
                st["error"] = f"Teams: {e}"[:200]
                wait = RETRY
            save_state(st)
            time.sleep(wait)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        try:
            if st.get("token") and st.get("region") and st.get("token_exp", 0) > time.time():
                report(st, active=False)            # Teams goes back to your other devices
        except Exception:                           # noqa: BLE001
            pass
        st.update(running=False, shown="")
        save_state(st)


# --------------------------------------------------------------------------- run by the app

def unit_active():
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT]).returncode == 0


def start(account=None):
    """Start the loop as a systemd user unit (it outlives Ideas).  Does nothing if it's running."""
    if unit_active():
        return
    subprocess.run(["systemctl", "--user", "reset-failed", UNIT], capture_output=True)
    py = shutil.which("python3") or sys.executable
    args = ["systemd-run", "--user", "--quiet", f"--unit={UNIT}", "--description=Ideas: keep Teams status Available",
            "--property=MemoryMax=80M", "--property=Restart=on-failure", "--property=RestartSec=60",
            py, "-I", os.path.abspath(__file__), "--keep"] + ([f"--account={account}"] if account else [])
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        raise Problem((r.stderr.strip().splitlines() or ["Couldn't start it"])[-1])


def stop():
    subprocess.run(["systemctl", "--user", "stop", UNIT], capture_output=True)


# How Teams names its states, for people.
SHOWN = {"AvailableIdle": "Available", "BusyIdle": "Busy", "DoNotDisturb": "Do Not Disturb",
         "BeRightBack": "Be Right Back", "PresenceUnknown": "Unknown", "Offline": "Offline"}


def status(check_unit=True):
    """{"running", "ok_at", "error", "shown"} for the app (no tokens).  check_unit=False: from the
    state file alone, without asking systemd (cheap enough to call while drawing)."""
    st = load_state()
    return {"running": unit_active() if check_unit else bool(st.get("running")), "ok_at": st.get("ok_at"),
            "error": st.get("error") or "", "shown": st.get("shown") or ""}


# --------------------------------------------------------------------------- --signin, in Chrome

# In a blank page on Teams' own address: trade the refresh token Teams left in this origin's storage
# for a presence token.  The request comes from Teams' origin, as Microsoft requires for these tokens.
REDEEM_JS = r"""async (scope) => {
  const now = Date.now() / 1000;
  let best = null;
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (!/\|refreshtoken\|/i.test(k)) continue;
    try {
      const o = JSON.parse(localStorage.getItem(k));
      if (o.secret && (!o.expiresOn || Number(o.expiresOn) > now) && (!best || Number(o.lastUpdatedAt || 0) > Number(best.lastUpdatedAt || 0)))
        best = o;
    } catch (e) {}
  }
  if (!best) return {error: 'none'};
  const tid = (best.homeAccountId || '').split('.')[1] || 'organizations';
  const body = new URLSearchParams({client_id: best.clientId, grant_type: 'refresh_token', refresh_token: best.secret, scope});
  const r = await fetch(`https://login.microsoftonline.com/${tid}/oauth2/v2.0/token`, {method: 'POST', body});
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.access_token || !j.refresh_token) return {error: j.error || String(r.status)};
  return {rt: j.refresh_token, token: j.access_token, expires_in: j.expires_in, tid, cid: best.clientId, origin: location.origin};
}"""


async def signin(account=None):
    from playwright.async_api import async_playwright
    import ideas_teams as teams

    async def redeem_here(t):
        for origin in teams.ORIGINS:
            await t.page.goto(origin + teams.BLANK_PATH)
            r = await t.page.evaluate(REDEEM_JS, PRESENCE_SCOPE)
            if r.get("rt"):
                return r
        return None

    with teams.profile_lock():
        root, prof = orders.pick_profile(teams.COOKIE_DOMAINS, "No Chrome profile found. Sign in to Teams in "
                                                               "Google Chrome first.")
        orders.prepare_profile(root, prof, teams.PROFILE)
        proc, port = orders.start_chrome(orders.chrome_binary(root), profile=teams.PROFILE,
                                         extra=["--disable-shared-workers"])
        try:
            async with async_playwright() as p:
                browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                t = teams.Teams(browser.contexts[0], account)
                await t.start()
                r = await redeem_here(t)
                if not r:                       # its token ran out too: let Teams sign in again
                    await t.renewed_token()
                    r = await redeem_here(t)
                await browser.close()
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
    if not r:
        raise Problem("Teams didn't hand out a sign-in. Open Teams in Chrome once, then try again")
    return {"ok": True, **r}


def main():
    account = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--account=")), None)
    if "--keep" in sys.argv:
        keep(account)
        return
    if "--signin" in sys.argv:
        import asyncio
        try:
            out = asyncio.run(signin(account))
        except orders.NeedAccount as e:
            out = {"ok": False, "error": str(e), "accounts": e.accounts}
        except Problem as e:
            out = {"ok": False, "error": str(e)}
        except Exception as e:          # noqa: BLE001 — always one line of JSON
            out = {"ok": False, "error": f"Teams: {e}"[:300]}
        print(json.dumps(out))
        return
    print(json.dumps(status()))


if __name__ == "__main__":
    main()
