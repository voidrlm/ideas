"""Remote Access: watch and type into your Claude Code and Codex sessions from your phone, anywhere.

Like WhatsApp Web the other way round.  Ideas shows a QR code; scanning it with your phone opens a
small web page that is linked to this computer from then on.  The page lists the coding agents
running here, shows each one's screen as it updates, and sends what you type (a prompt, Enter, Esc,
the arrow keys, 1/2/3 for Claude's questions...).  It can also start a new agent in one of your
project folders.

How it reaches the agents.  With Remote Access on, the agents Ideas opens run inside tmux (on a tmux
server of their own, `tmux -L ideas`, so your own tmux isn't touched).  tmux lets this service read
each agent's screen and type into it while the terminal window shows it as usual; closing that window
leaves the agent running, and `tmux -L ideas attach` brings it back.  Agents you started yourself
inside your own tmux show up too.  Agents started in a plain terminal are listed, but can't be read
or typed into: no program can do that to another terminal.

How the phone reaches this computer.  This computer is the server: nothing in between.  The service is
a small HTTPS server on port 47800, with a certificate this computer makes for itself (so phones warn
once before opening it).  "Anywhere" asks your router to open that port to this computer (UPnP) and
tells linked phones the router's public address.  If the router won't (no UPnP) but this computer has a
public IPv6 address of its own, linked phones use that: no port to open, and it works wherever the phone
has IPv6 (mobile data usually does), as long as the router's firewall lets incoming IPv6 in.  Otherwise
forward the port yourself and enter your public address or a dynamic DNS name.  A phone on your Wi-Fi
that comes over IPv6 counts as on your network (its address is in your Wi-Fi's prefix).  "Same Wi-Fi
only" uses the local address only.

Who can use it.  Only linked devices, like WhatsApp Web.  Linking: scan the QR code (its one-time code sits
after the "#", which browsers never send; it works for PAIR_SECONDS, only while the Link a Device dialog is
open), then press Allow in Ideas.  The phone keeps the random key it got when it asked (192 bits, stored
only hashed here) in its browser and sends it with every request (Authorization header, so no other
website can make the phone's browser send it); each request is matched to a device still linked here,
so unlinking takes effect at once.  Everything goes over TLS 1.3.  What linked devices do is written to audit.log.

The app runs the service as the systemd user unit ideas-remote, so it keeps going when Ideas is
closed, until you turn Remote Access off.

    python3 -I ideas_remote.py --serve --data=… [--reach=anywhere|lan] [--host=my.dyndns.org]
    python3 -I ideas_remote.py             its status, as JSON
"""

import base64
import contextlib
import fcntl
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_agents
import ideas_agents as agents_mod  # noqa: E402  (standard library only)

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "remote_web")
DATA_HOME = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
REMOTE_DIR = os.path.join(DATA_HOME, "ideas", "remote")
CONFIG = os.path.join(REMOTE_DIR, "remote.json")      # linked devices, linking requests, the open code
STATUS = os.path.join(REMOTE_DIR, "status.json")      # written by the service: its address, or what's wrong
TMUX_CONF = os.path.join(REMOTE_DIR, "tmux.conf")
UNIT = "ideas-remote"
SOCKET = "ideas"            # the tmux server the agents Ideas opens run in
PAIR_SECONDS = 90           # how long a pairing code works
PORT = 47800                # the port it serves on (another one if that's taken, kept from then on)
MAX_BODY = 256 * 1024

REACHES = {"anywhere": "Anywhere", "cloudflare": "Anywhere, through Cloudflare", "lan": "Same Wi-Fi only"}
RELAY = os.path.join(REMOTE_DIR, "relay.json")        # your Cloudflare Worker: {"url", "secret"}
RELAY_TOKEN = secrets.token_hex(16)   # the relay client's requests to this process's own server carry it


class Problem(Exception):
    """Something the person can do something about; the message says what."""


# --------------------------------------------------------------------------- config (devices, pairing)

def _hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read_json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@contextlib.contextmanager
def _locked():
    """The app and the service both change remote.json: one at a time."""
    os.makedirs(REMOTE_DIR, mode=0o700, exist_ok=True)
    fd = os.open(CONFIG + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def update_config(change):
    """Read remote.json, let change(config) edit it, write it back; returns what change returned."""
    with _locked():
        conf = _read_json(CONFIG)
        result = change(conf)
        _write_json(CONFIG, conf)
        return result


DEVICE_FIELDS = ("id", "name", "added", "seen", "ip")


def devices():
    """The linked devices, newest first: {"id", "name", "added", "seen", "ip" (where it was last seen from)}."""
    devs = _read_json(CONFIG).get("devices") or []
    return sorted(({k: d.get(k) for k in DEVICE_FIELDS} for d in devs), key=lambda d: -(d["added"] or 0))


def unlink(device_id):
    """Forget a device: its key stops working at once."""
    def change(conf):
        conf["devices"] = [d for d in conf.get("devices") or () if d.get("id") != device_id]
        for r in conf.get("requests") or ():
            if r.get("device") == device_id:
                r["status"] = "denied"
    update_config(change)
    audit(None, "", "unlinked", device_id)


def unlink_all():
    def change(conf):
        conf["devices"] = []
        conf["requests"] = []
    update_config(change)
    audit(None, "", "unlinked every device")


def open_pairing():
    """A fresh one-time pairing code, good for PAIR_SECONDS (an older one stops working)."""
    code = secrets.token_urlsafe(16)
    update_config(lambda c: c.__setitem__("pair", {"hash": _hash(code), "expires": time.time() + PAIR_SECONDS}))
    return code


def close_pairing():
    update_config(lambda c: c.pop("pair", None))


def pairing_link(url, code):
    return f"{url.rstrip('/')}/#p={code}"


# -- linking a phone: it scans the code, you allow it in Ideas, and it's linked

REQUEST_SECONDS = 600       # how long a request waits for you, and an allowed one for the phone to start using it


def _prune(conf):
    """Drop requests that ran out; an allowed device that never came to use it goes with its request."""
    now, keep = time.time(), []
    for r in conf.get("requests") or ():
        if r.get("expires", 0) > now and r.get("status") != "done":
            keep.append(r)
            continue
        if r.get("status") == "approved":
            conf["devices"] = [d for d in conf.get("devices") or () if d.get("id") != r.get("device")]
    conf["requests"] = keep


def request_link(code, name, ip):
    """A phone that scanned the open code asks to be linked (the code is used up).  (id, secret) or None."""
    def change(conf):
        _prune(conf)
        pair = conf.get("pair") or {}
        if not code or pair.get("expires", 0) < time.time() or not hmac.compare_digest(pair.get("hash", ""),
                                                                                         _hash(code)):
            return None
        conf.pop("pair", None)
        rid, secret, now = secrets.token_hex(6), secrets.token_urlsafe(24), time.time()
        conf.setdefault("requests", []).append({
            "id": rid, "hash": _hash(secret), "name": (name or "Phone")[:60], "ip": ip, "at": now,
            "expires": now + REQUEST_SECONDS, "status": "pending"})
        conf["requests"] = conf["requests"][-6:]
        return rid, secret
    found = update_config(change)
    audit(None, ip, "asked to link", name[:60] if found else "with a wrong or expired code")
    return found


def link_requests():
    """For the app: requests waiting for you to allow them, and allowed ones the phone hasn't used yet.
    Each: {"id", "name", "ip", "status" ("pending" / "approved")}."""
    def change(conf):
        _prune(conf)
        return [{"id": r["id"], "name": r["name"], "ip": r.get("ip", ""), "status": r["status"]}
                for r in conf.get("requests") or ()]
    return update_config(change)


def deny_request(rid):
    def change(conf):
        for r in conf.get("requests") or ():
            if r["id"] == rid and r["status"] == "pending":
                r["status"] = "denied"
                r["expires"] = time.time() + 60      # long enough for the phone to hear it
    update_config(change)


def approve_request(rid):
    """Allow a request: the phone that made it is linked, with the key it got when it asked (only its hash
    is kept here).  The phone notices on its next look and goes straight on."""
    def change(conf):
        for r in conf.get("requests") or ():
            if r["id"] == rid and r["status"] == "pending" and r.get("expires", 0) > time.time():
                now, device_id = time.time(), secrets.token_hex(6)
                r.update(status="approved", device=device_id, expires=now + REQUEST_SECONDS)
                conf.setdefault("devices", []).append({"id": device_id, "name": r["name"], "key": r["hash"],
                                                       "added": now, "seen": None, "ip": r.get("ip", "")})
                return r
        return None
    req = update_config(change)
    if not req:
        raise Problem("That request has expired. Scan the code again")
    audit(None, req.get("ip", ""), "allowed to link", req["name"])


def forget_certificate_devices():
    """Phones linked with a certificate (before linking needed none) can't get in any more: drop them, so
    the dialog doesn't list them as linked.  Scanning the code again links them the new way."""
    def change(conf):
        old = [d for d in conf.get("devices") or () if not d.get("key")]
        conf["devices"] = [d for d in conf.get("devices") or () if d.get("key")]
        conf["requests"] = [r for r in conf.get("requests") or () if "password" not in r]
        return old
    if update_config(change):
        audit(None, "", "unlinked the devices linked with a certificate (scan the code again)")
    for name in os.listdir(REMOTE_DIR):
        if name.startswith("device-") and name.endswith(".p12"):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(REMOTE_DIR, name))


def link_state(rid, secret):
    """For the phone that asked: "pending", "approved", "denied" or "gone"."""
    for r in _read_json(CONFIG).get("requests") or ():
        if r["id"] == rid and hmac.compare_digest(r.get("hash", ""), _hash(secret or "")):
            return "gone" if r.get("expires", 0) < time.time() else r["status"]
    return "gone"


# -- certificates (made with openssl)

SERVER_CERT = os.path.join(REMOTE_DIR, "cert.pem")
SERVER_KEY = os.path.join(REMOTE_DIR, "key.pem")


def _openssl(args, env=None, what="openssl failed"):
    openssl = shutil.which("openssl")
    if not openssl:
        raise Problem("Install openssl: Remote Access needs it for its certificates")
    old = os.umask(0o077)                   # keys are readable by you alone
    try:
        r = subprocess.run([openssl, *args], capture_output=True, env=env, timeout=60)
    finally:
        os.umask(old)
    if r.returncode:
        raise Problem(f"{what}: " + (r.stderr.decode(errors="replace").strip().splitlines() or ["?"])[-1])
    return r.stdout


def _still_good(cert, days=30):
    if not os.path.exists(cert):
        return False
    try:
        _openssl(["x509", "-checkend", str(days * 86400), "-noout", "-in", cert])
        return True
    except Problem:
        return False


EC = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]


def ensure_certificate():
    """This computer's own certificate, so what the phone and this computer say is encrypted.  Phones
    don't know it, so they warn before opening the page; that's fine, because it isn't what keeps others
    out: every request also carries a linked phone's own key (see Devices).
    Returns (certificate file, key file, SHA-256 fingerprint "AB:CD:…")."""
    os.makedirs(REMOTE_DIR, mode=0o700, exist_ok=True)
    if not (_still_good(SERVER_CERT) and os.path.exists(SERVER_KEY)):
        _openssl(["req", "-x509", *EC, "-days", "825", "-subj", f"/CN=Ideas on {socket.gethostname()}"[:64],
                  "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-addext", "extendedKeyUsage=serverAuth",
                  "-keyout", SERVER_KEY, "-out", SERVER_CERT], what="Couldn't make a certificate")
    out = _openssl(["x509", "-noout", "-fingerprint", "-sha256", "-in", SERVER_CERT]).decode()
    return SERVER_CERT, SERVER_KEY, out.strip().split("=", 1)[-1]


# -- what linked devices did, for you to look back at

AUDIT = os.path.join(REMOTE_DIR, "audit.log")
_audit_lock = threading.Lock()


def audit(device, ip, action, detail=""):
    """One line in audit.log (yours alone): when, which device, from where, what."""
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "device": (device or {}).get("name", ""),
                       "ip": ip, "action": action, "detail": str(detail)[:200]}, ensure_ascii=False)
    with _audit_lock, contextlib.suppress(OSError):
        os.makedirs(REMOTE_DIR, mode=0o700, exist_ok=True)
        if os.path.exists(AUDIT) and os.path.getsize(AUDIT) > 1_000_000:
            os.replace(AUDIT, AUDIT + ".1")
        fd = os.open(AUDIT, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def is_local_address(host):
    """True for an address on your own network (where linking is allowed); False for the internet and for
    your provider's shared addresses (CGNAT)."""
    import ipaddress
    try:
        a = ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"):
        return False
    if a.is_private or a.is_loopback or a.is_link_local:
        return True
    # A phone on your Wi-Fi often comes over IPv6 with a public address: it is on your network when that
    # address is in one of the prefixes this computer reaches directly (your Wi-Fi's /64), not via a router.
    return a.version == 6 and any(a in net for net in _onlink_v6())


_V6_CACHE = {"at": 0.0, "nets": (), "addr": ""}


def _ipv6_state():
    """(the IPv6 networks on this computer's own links, its public IPv6 address or ""), from `ip`;
    re-read at most every 30 s (the server asks on every connection)."""
    import ipaddress
    if time.time() - _V6_CACHE["at"] < 30:
        return _V6_CACHE["nets"], _V6_CACHE["addr"]
    nets, best = [], ""
    try:
        routes = json.loads(subprocess.run(["ip", "-6", "-j", "route", "show"], capture_output=True, text=True,
                                           timeout=5).stdout or "[]")
        links = json.loads(subprocess.run(["ip", "-6", "-j", "addr", "show", "scope", "global"],
                                          capture_output=True, text=True, timeout=5).stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        routes, links = [], []
    for r in routes:
        dst = r.get("dst") or ""
        if r.get("gateway") or dst == "default" or not dst:
            continue
        try:
            net = ipaddress.ip_network(dst if "/" in dst else dst + "/128", strict=False)
        except ValueError:
            continue
        if net.is_global and net.prefixlen >= 48:        # a link's prefix, not something routed far away
            nets.append(net)
    # The address phones reach from outside: global, not temporary (those change daily), still preferred.
    # A DHCPv6 address (/128) first: it stays the same as long as the router keeps this computer's lease.
    found = []
    for link in links:
        for a in link.get("addr_info") or ():
            if a.get("family") != "inet6" or a.get("temporary") or a.get("deprecated") or a.get("tentative") \
                    or a.get("preferred_life_time") == 0:
                continue
            try:
                ip = ipaddress.ip_address(a.get("local", ""))
            except ValueError:
                continue
            if ip.is_global:
                found.append((a.get("prefixlen") != 128, str(ip)))
    if found:
        best = sorted(found)[0][1]
    _V6_CACHE.update(at=time.time(), nets=tuple(nets), addr=best)
    return _V6_CACHE["nets"], best


def _onlink_v6():
    return _ipv6_state()[0]


def public_ipv6():
    """This computer's own public IPv6 address, or "": phones with IPv6 (most on mobile data) can reach
    it from anywhere without the router forwarding a port, if the router's firewall lets them in."""
    return _ipv6_state()[1]


# --------------------------------------------------------------------------- the service's status

def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def status():
    """For the app: {"running", "url" (the one in the QR code), "lan_url", "public" (url works from outside),
    "reach", "host", "phase", "error" (it can't run), "note" (what limits it), "fingerprint", "port",
    "via" (how it's reached from outside: "upnp", "host" (Public Address), "ipv6" or "")}."""
    st = _read_json(STATUS)
    running = bool(st.get("running")) and _alive(st.get("pid"))
    return {"running": running, "url": st.get("url") if running else None,
            "lan_url": st.get("lan_url") if running else None, "public": bool(running and st.get("public")),
            "reach": st.get("reach"), "host": st.get("host") or "", "phase": st.get("phase") if running else "",
            "error": st.get("error") or "", "note": (st.get("note") or "") if running else "",
            "via": (st.get("via") or "") if running else "",
            "fingerprint": st.get("fingerprint") or "", "port": st.get("port")}


# --------------------------------------------------------------------------- run by the app

def tmux_program():
    return shutil.which("tmux")


def unit_active():
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT]).returncode == 0
    except OSError:
        return False


def start(data_file, reach="anywhere", host=""):
    """Start the service (it outlives Ideas).  Restarts it if it runs with another reach or public address."""
    host = (host or "").strip()
    st = status()
    if st["running"] and st["reach"] == reach and st["host"] == host:
        return
    stop()
    py = shutil.which("python3") or sys.executable
    args = [py, "-I", os.path.abspath(__file__), "--serve", f"--data={data_file}", f"--reach={reach}"]
    if host:
        args.append(f"--host={host}")
    if shutil.which("systemd-run"):
        subprocess.run(["systemctl", "--user", "reset-failed", UNIT], capture_output=True)
        r = subprocess.run(["systemd-run", "--user", "--quiet", f"--unit={UNIT}",
                            "--description=Ideas: Remote Access to your coding agents",
                            "--property=MemoryMax=200M", "--property=Restart=on-failure",
                            "--property=RestartSec=20", *args], capture_output=True, text=True)
        if r.returncode == 0:
            return
    # No systemd user session: run it on its own, apart from Ideas.
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def stop():
    if shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "stop", UNIT], capture_output=True)
    st = _read_json(STATUS)
    if st.get("running") and _alive(st.get("pid")):
        with contextlib.suppress(OSError):
            os.kill(int(st["pid"]), signal.SIGTERM)
        for _ in range(30):
            if not _alive(st["pid"]):
                break
            time.sleep(0.1)


# --------------------------------------------------------------------------- tmux

TMUX_CONF_TEXT = """\
# Written by Ideas for Remote Access: the coding agents Ideas opens run in this tmux server
# (tmux -L ideas), so your phone can see them.  Attach to one with: tmux -L ideas attach
set -g status off
set -g mouse on
set -g history-limit 20000
set -g escape-time 10
set -g focus-events on
set -g set-titles on
set -g set-titles-string "#{pane_title}"
set -g default-terminal "tmux-256color"
set -as terminal-features ",*:RGB"
set -g extended-keys on
set -g allow-passthrough on
"""


def ensure_tmux_conf():
    os.makedirs(REMOTE_DIR, mode=0o700, exist_ok=True)
    try:
        with open(TMUX_CONF) as f:
            if f.read() == TMUX_CONF_TEXT:
                return TMUX_CONF
    except OSError:
        pass
    with open(TMUX_CONF, "w") as f:
        f.write(TMUX_CONF_TEXT)
    return TMUX_CONF


def session_name(agent, folder):
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.basename(folder.rstrip(os.sep)) or "home").strip("-")[:28]
    return f"{agent}-{base or 'project'}-{secrets.token_hex(2)}"


def tmux_new_session(agent, folder, detached=False, size=None):
    """The start of a command line that runs the rest of it in a new session of Ideas' tmux."""
    tmux = tmux_program()
    if not tmux:
        raise Problem("tmux isn't installed")
    cmd = ["env", "-u", "TMUX", tmux, "-L", SOCKET, "-f", ensure_tmux_conf(), "new-session"]
    if detached:
        cmd.append("-d")
        if size:
            cmd += ["-x", str(size[0]), "-y", str(size[1])]
    return cmd + ["-s", session_name(agent, folder), "-c", folder]


def _tmux(socket_name, args, stdin=None):
    tmux = tmux_program()
    if not tmux:
        raise Problem("tmux isn't installed")
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    try:
        return subprocess.run([tmux, "-L", socket_name, *args], input=stdin, capture_output=True, text=True,
                              timeout=10, env=env)
    except subprocess.TimeoutExpired as e:
        raise Problem("tmux didn't answer") from e


PANE_FORMAT = "\t".join(["#{session_name}", "#{pane_id}", "#{pane_pid}", "#{pane_current_path}", "#{pane_width}",
                         "#{pane_height}", "#{session_created}", "#{session_attached}", "#{pane_dead}",
                         "#{session_activity}"])


def _panes(socket_name):
    try:
        r = _tmux(socket_name, ["list-panes", "-a", "-F", PANE_FORMAT])
    except Problem:
        return []
    out = []
    for line in r.stdout.splitlines() if r.returncode == 0 else ():
        f = line.split("\t")
        if len(f) < 10:
            continue
        out.append({"session": f[0], "pane": f[1], "pid": int(f[2] or 0), "path": f[3], "cols": int(f[4] or 80),
                    "rows": int(f[5] or 24), "created": int(f[6] or 0), "attached": int(f[7] or 0) > 0,
                    "dead": f[8] == "1", "activity": int(f[9] or 0)})
    return out


def _processes():
    """{pid: (parent pid, argv)} for this user's processes."""
    me, procs = os.getuid(), {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != me:
                continue
            with open(f"/proc/{d}/stat", "rb") as f:
                ppid = int(f.read().rsplit(b")", 1)[1].split()[1])
            with open(f"/proc/{d}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
        except (OSError, ValueError, IndexError):
            continue
        procs[int(d)] = (ppid, argv)
    return procs


def agent_of(argv):
    """"claude", "codex" or "opencode" if argv runs one of them, else None."""
    for a in argv[:2]:
        name = os.path.basename(a)
        if name in ("claude", "codex", "opencode"):
            return name
        if name == "codex.js" or re.match(r"codex-(x86_64|aarch64)-", name):   # Codex from npm, and its binary
            return "codex"
    joined = " ".join(argv[:3])
    if "@anthropic-ai/claude-code" in joined:
        return "claude"
    if "@openai/codex" in joined:
        return "codex"
    return None


def _children(procs):
    kids = {}
    for pid, (ppid, _argv) in procs.items():
        kids.setdefault(ppid, []).append(pid)
    return kids


def _agent_under(pid, procs, kids):
    """The agent process closest to `pid` among it and what it started: (pid, agent) or None."""
    todo, seen = [pid], set()
    while todo:
        nxt = []
        for p in todo:
            if p in seen or p not in procs:
                continue
            seen.add(p)
            agent = agent_of(procs[p][1])
            if agent:
                return p, agent
            nxt += kids.get(p, ())
        todo = nxt
    return None


def _cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def _label(agent, session):
    if session.startswith("openrouter-"):
        return "openrouter"
    return agent


def list_sessions():
    """Every coding agent here that the phone can see.  Each: {"id", "agent", "name", "folder",
    "control" (False: running in a plain terminal, out of reach), "ended", "created", "attached"}."""
    procs = _processes()
    kids = _children(procs)
    found, covered = [], set()
    for sock in (SOCKET, "default"):
        for p in _panes(sock):
            hit = _agent_under(p["pid"], procs, kids)
            if hit:
                covered.add(hit[0])
            ours = sock == SOCKET
            if not hit and not ours:
                continue                    # your own tmux: only the panes running an agent
            agent = hit[1] if hit else (p["session"].split("-", 1)[0] if ours else "shell")
            folder = _cwd(hit[0]) if hit else p["path"]
            found.append({"id": f"{sock}:{p['pane']}", "agent": _label(agent, p["session"]), "session": p["session"],
                          "name": os.path.basename(folder.rstrip(os.sep)) or folder or p["session"],
                          "folder": folder, "control": True, "ours": ours, "ended": not hit or p["dead"],
                          "created": p["created"], "activity": p["activity"], "attached": p["attached"],
                          "cols": p["cols"], "rows": p["rows"]})
    # Agents in plain terminals: listed so you know they're there, but out of reach.
    for pid, (ppid, argv) in procs.items():
        agent = agent_of(argv)
        if not agent or pid in covered:
            continue
        up, inside = ppid, False
        while up in procs and up > 1:
            if up in covered or agent_of(procs[up][1]):
                inside = True
                break
            up = procs[up][0]
        if inside:
            continue
        folder = _cwd(pid)
        found.append({"id": f"pid:{pid}", "agent": agent, "session": "", "control": False, "ours": False,
                      "name": os.path.basename(folder.rstrip(os.sep)) or folder, "folder": folder, "ended": False,
                      "created": 0, "activity": 0, "attached": True, "cols": 0, "rows": 0})
    found.sort(key=lambda s: (not s["control"], s["ended"], -(s["created"] or 0)))
    return found


def find_session(session_id):
    s = next((s for s in list_sessions() if s["id"] == session_id), None)
    if not s or not s["control"]:
        raise Problem("That session isn't running any more")
    return s


WORKING = re.compile(r"esc to interrupt|esc to cancel|ctrl\+c to interrupt", re.I)
ASKING = re.compile(r"do you want to|would you like to|allow command|approve|\(y/n\)|\[y/n\]|press enter to "
                    r"confirm|yes, (?:proceed|and)|❯ 1\.", re.I)
ANSI = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def screen_state(plain, ended):
    if ended:
        return "ended"
    lines = [ln for ln in plain.splitlines() if ln.strip()]
    if WORKING.search("\n".join(lines[-8:])):     # the spinner sits just above the input box
        return "working"
    if ASKING.search("\n".join(lines[-14:])):
        return "asking"
    return "idle"


def read_screen(session_id, history=400, s=None):
    """The session's screen and some of what scrolled off it, with colours (ANSI), and its state."""
    s = s or find_session(session_id)
    sock, pane = session_id.split(":", 1)
    r = _tmux(sock, ["capture-pane", "-p", "-e", "-t", pane, "-S", f"-{int(history)}"])
    if r.returncode:
        raise Problem("That session isn't running any more")
    lines = [ln.rstrip() for ln in r.stdout.split("\n")]
    while lines and not ANSI.sub("", lines[-1]).strip():
        lines.pop()
    text = "\n".join(lines)
    plain = ANSI.sub("", text)
    return {"text": text, "state": screen_state(plain, s["ended"]), "cols": s["cols"], "rows": s["rows"],
            "hash": hashlib.sha1(text.encode()).hexdigest()[:16], "session": _public(s)}


BORING = re.compile(r"^[\s─━│┃╭╮╰╯┌┐└┘├┤┬┴┼═║>❯›·•*✻✽✶✳✢]*$|^\s*\? for shortcuts|esc to interrupt", re.I)


def _last_line(text):
    """The last line on the screen worth showing in the list (not box drawing or key hints)."""
    for line in reversed(ANSI.sub("", text).splitlines()):
        line = line.strip().strip("│┃").strip()
        if line and not BORING.search(line) and len(line) > 2:
            return line[:140]
    return ""


def _public(s):
    return {k: s[k] for k in ("id", "agent", "name", "folder", "control", "ours", "ended", "created", "attached")}


KEYS = {"enter": "Enter", "esc": "Escape", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
        "tab": "Tab", "shift-tab": "BTab", "backspace": "BSpace", "ctrl-c": "C-c", "space": "Space",
        "pageup": "PPage", "pagedown": "NPage", "y": "y", "n": "n",
        **{str(i): str(i) for i in range(1, 10)}}


def send_text(session_id, text, enter=True):
    find_session(session_id)
    sock, pane = session_id.split(":", 1)
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\n" in text.strip("\n"):            # several lines: paste them, so a newline doesn't send early
        buf = "ideas-" + secrets.token_hex(4)
        _tmux(sock, ["load-buffer", "-b", buf, "-"], stdin=text.strip("\n"))
        _tmux(sock, ["paste-buffer", "-p", "-d", "-b", buf, "-t", pane])
    elif text.strip("\n"):
        _tmux(sock, ["send-keys", "-t", pane, "-l", "--", text.strip("\n")])
    if enter:
        if text.strip():
            time.sleep(0.3)                 # let the agent take the text in before Enter sends it
        _tmux(sock, ["send-keys", "-t", pane, "Enter"])


def send_key(session_id, key):
    if key not in KEYS:
        raise Problem("Unknown key")
    find_session(session_id)
    sock, pane = session_id.split(":", 1)
    _tmux(sock, ["send-keys", "-t", pane, KEYS[key]])


def end_session(session_id):
    s = find_session(session_id)
    if not s["ours"]:
        raise Problem("Only sessions Ideas started can be ended from here")
    _tmux(SOCKET, ["kill-session", "-t", s["session"]])


# --------------------------------------------------------------------------- projects and agents

def projects(data_file):
    """The lists linked to a folder that exists: where a new session can start."""
    try:
        with open(data_file, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for lst in data.get("lists") or ():
        folder = lst.get("folder")
        if folder and folder not in seen and os.path.isdir(folder):
            seen.add(folder)
            out.append({"id": lst.get("id"), "name": lst.get("name") or os.path.basename(folder), "folder": folder})
    return out


_launchers = {"at": 0, "found": {}}


def launchers():
    """{agent: program} for the agents installed here (looked up again every few minutes)."""
    if time.time() - _launchers["at"] > 300:
        found = agents_mod.detect_agents(agents_mod.login_shell_facts())
        _launchers.update(at=time.time(), found=agents_mod.detect_launchers(found))
    return _launchers["found"]


def start_session(data_file, project_id, agent, prompt, cols=None):
    proj = next((p for p in projects(data_file) if p["id"] == project_id), None)
    if not proj:
        raise Problem("That project isn't linked to a folder any more")
    program = launchers().get(agent)
    if not program:
        raise Problem(f"{agents_mod.LAUNCHERS.get(agent, {}).get('name', agent)} isn't installed on this computer")
    prompt = (prompt or "").strip() or None
    argv = agents_mod.agent_argv(agent, program, prompt)
    cols = max(40, min(int(cols or 100), 220))
    mode = "openrouter" if agent == "openrouter" else "-"
    cmd = tmux_new_session(agent, proj["folder"], detached=True, size=(cols, 50))
    cmd += ["bash", "-lc", agents_mod.TERMINAL_SCRIPT, f"ideas-{agent}", proj["folder"], "", mode, *argv]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=proj["folder"])
    if r.returncode:
        raise Problem((r.stderr.strip().splitlines() or ["tmux couldn't start it"])[-1])
    name = cmd[cmd.index("-s") + 1]
    time.sleep(0.3)
    pane = _tmux(SOCKET, ["display-message", "-p", "-t", name, "#{pane_id}"]).stdout.strip()
    return f"{SOCKET}:{pane}" if pane else None


# --------------------------------------------------------------------------- the web server

class Devices:
    """Who is asking: the linked device whose key the request carries (remote.json is read
    again whenever it changes, so unlinking takes effect at once).  Notes when and from where each was
    last seen, and counts failed linking attempts."""

    def __init__(self):
        self.lock = threading.Lock()
        self.mtime = None
        self.by_key = {}
        self.seen = {}
        self.flushed = 0
        self.failures = []

    def _reload(self):
        try:
            mtime = os.stat(CONFIG).st_mtime_ns
        except OSError:
            mtime = None
        if mtime != self.mtime:
            self.mtime = mtime
            self.by_key = {d["key"]: d for d in _read_json(CONFIG).get("devices") or () if d.get("key")}

    def check(self, key, ip):
        """The device whose key this is, or None."""
        if not key:
            return None
        with self.lock:
            self._reload()
            dev = self.by_key.get(_hash(key))
            if not dev:
                return None
            now = time.time()
            first = dev["id"] not in self.seen and not dev.get("seen")
            self.seen[dev["id"]] = (now, ip)
            if first or now - self.flushed > 60:
                self.flushed = now
                threading.Thread(target=self._flush, args=(dict(self.seen),), daemon=True).start()
            return dev

    def guessing(self):
        """Too many failed linking attempts lately: linking waits a while (linked devices aren't affected)."""
        with self.lock:
            now = time.time()
            self.failures = [t for t in self.failures if now - t < 600]
            return len(self.failures) > 20

    def failed(self):
        with self.lock:
            self.failures.append(time.time())

    @staticmethod
    def _flush(seen):
        def change(conf):
            for d in conf.get("devices") or ():
                if d.get("id") in seen:
                    d["seen"], d["ip"] = seen[d["id"]]
            for r in conf.get("requests") or ():           # the phone uses its key: the request is done
                if r.get("status") == "approved" and r.get("device") in seen:
                    r["status"] = "done"
        with contextlib.suppress(OSError):
            update_config(change)


STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon.svg": (os.path.join(HERE, "io.github.voidrlm.Ideas.svg"), "image/svg+xml")}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}


def make_handler(data_file, devs):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Ideas"
        sys_version = ""
        protocol_version = "HTTP/1.1"
        timeout = 30                        # an idle or slow connection is closed after this long

        def setup(self):
            self.request.settimeout(10)
            self.request.do_handshake()     # here, in this connection's own thread (see Server)
            super().setup()

        def log_message(self, *_a):
            pass

        @property
        def ip(self):
            host = self.client_address[0]
            host = host[7:] if host.startswith("::ffff:") else host
            # Through your Cloudflare Worker: the request comes from this process's relay client, which
            # passes on where the phone really is.
            if host in ("127.0.0.1", "::1") and hmac.compare_digest(self.headers.get("X-Ideas-Relay") or "",
                                                                     RELAY_TOKEN):
                return (self.headers.get("X-Ideas-Relay-Ip") or "")[:64] or "Cloudflare"
            return host

        def _send(self, code, body, ctype="application/json", cache="no-store", extra=None):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _error(self, code, message):
            self._send(code, {"error": message})

        def _device(self, quiet=False):
            """The linked device whose key the request carries; answers 401 if there's none."""
            auth = self.headers.get("Authorization") or ""
            dev = devs.check(auth[7:].strip() if auth[:7].lower() == "bearer " else None, self.ip)
            if not dev and not quiet:
                self._error(401, "This phone isn't linked to your computer. Scan the code in Ideas again.")
            return dev

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise Problem("That's too long")
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except ValueError as e:
                raise Problem("Bad request") from e
            return data if isinstance(data, dict) else {}

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            if url.path in STATIC:
                name, ctype = STATIC[url.path]
                try:
                    with open(os.path.join(WEB, name), "rb") as f:
                        self._send(200, f.read(), ctype, cache="no-cache")
                except OSError:
                    self._error(404, "Not found")
                return
            if url.path == "/api/link":             # the phone that asked: has it been allowed yet?
                state = link_state(q.get("id", ""), q.get("s", ""))
                if state == "gone":
                    devs.failed()
                st = _read_json(STATUS)
                self._send(200, {"status": state, "open": st.get("url") or st.get("lan_url") or ""})
                return
            if not url.path.startswith("/api/"):
                self._error(404, "Not found")
                return
            dev = self._device()
            if not dev:
                return
            try:
                if url.path == "/api/me":
                    st = _read_json(STATUS)
                    self._send(200, {"device": dev.get("name"), "host": socket.gethostname(),
                                     "url": st.get("url") or "", "public": bool(st.get("public"))})
                elif url.path == "/api/sessions":
                    found = []
                    for s in list_sessions():
                        state, last = "outside", ""
                        if s["control"]:
                            try:
                                scr = read_screen(s["id"], history=0, s=s)
                                state, last = scr["state"], _last_line(scr["text"])
                            except Problem:
                                continue
                        found.append(_public(s) | {"state": state, "last": last})
                    self._send(200, {"sessions": found,
                                     "projects": [{"id": p["id"], "name": p["name"]} for p in projects(data_file)],
                                     "agents": [{"id": k, "name": agents_mod.LAUNCHERS[k]["name"]}
                                                for k in launchers()],
                                     "host": socket.gethostname(), "device": dev.get("name"),
                                     "tmux": bool(tmux_program())})
                elif url.path == "/api/screen":
                    res = read_screen(q.get("id", ""))
                    if q.get("since") == res["hash"]:
                        res = {"same": True, "hash": res["hash"], "state": res["state"], "session": res["session"]}
                    self._send(200, res)
                else:
                    self._error(404, "Not found")
            except Problem as e:
                self._error(409, str(e))

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            # Only this page may change anything: JSON only (another site can't send that without asking
            # first, and isn't answered), never from another origin, and with the phone's key.
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                self._error(415, "Send JSON")
                return
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc != (self.headers.get("Host") or ""):
                audit(None, self.ip, "refused a request from another website", origin)
                self._error(403, "Not from this page")
                return
            try:
                body = self._body()
            except Problem as e:
                self._error(400, str(e))
                return
            if path == "/api/link":                 # a phone that scanned the code asks to be linked
                if devs.guessing():
                    self._error(429, "Too many tries. Wait a few minutes.")
                    return
                found = request_link(str(body.get("code") or ""), str(body.get("name") or "")[:60], self.ip)
                if not found:
                    devs.failed()
                    self._error(403, "That code has expired. Open Remote Access in Ideas and scan the new one.")
                    return
                self._send(200, {"id": found[0], "secret": found[1], "host": socket.gethostname()})
                return
            dev = self._device()
            if not dev:
                return
            try:
                if path == "/api/send":
                    sid = str(body.get("id"))
                    text = str(body.get("text") or "")
                    send_text(sid, text, bool(body.get("enter", True)))
                    audit(dev, self.ip, "typed", f"{sid}: {text}" + (" ⏎" if body.get("enter", True) else ""))
                    self._send(200, {"ok": True})
                elif path == "/api/key":
                    send_key(str(body.get("id")), str(body.get("key")))
                    audit(dev, self.ip, "pressed", f"{body.get('id')}: {body.get('key')}")
                    self._send(200, {"ok": True})
                elif path == "/api/start":
                    sid = start_session(data_file, str(body.get("project")), str(body.get("agent")),
                                        str(body.get("prompt") or ""), body.get("cols"))
                    audit(dev, self.ip, "started", f"{body.get('agent')} in {body.get('project')}: "
                                                   f"{body.get('prompt') or ''}")
                    self._send(200, {"ok": True, "id": sid})
                elif path == "/api/end":
                    end_session(str(body.get("id")))
                    audit(dev, self.ip, "ended", str(body.get("id")))
                    self._send(200, {"ok": True})
                elif path == "/api/unlink":         # "Unlink This Phone", from the phone
                    unlink(dev["id"])
                    self._send(200, {"ok": True})
                else:
                    self._error(404, "Not found")
            except Problem as e:
                self._error(409, str(e))
            except (OSError, subprocess.SubprocessError, ValueError) as e:
                self._error(500, f"Something went wrong: {e}"[:200])

    return Handler


# --------------------------------------------------------------------------- this computer as the server

def wifi_name():
    """The name of the Wi-Fi network this computer is on, or "" (wired, or NetworkManager isn't there).
    Re-read at most every 10 s: the dialog asks every couple of seconds."""
    if time.time() - _WIFI_CACHE[0] < 10:
        return _WIFI_CACHE[1]
    _WIFI_CACHE[:] = [time.time(), _wifi_name()]
    return _WIFI_CACHE[1]


_WIFI_CACHE = [0.0, ""]


def _wifi_name():
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], capture_output=True, text=True,
                             timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in out.splitlines():
        if line.startswith("yes:"):
            return line[4:].replace("\\:", ":")
    return ""


def lan_address():
    """This computer's address on the local network (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Server(ThreadingHTTPServer):
    """HTTPS on every address of this computer (IPv6 and IPv4), TLS 1.3 only.

    Who may do what is decided per request (Devices, by the phone's key).  The handshake happens in each
    connection's own thread, and at most MAX_CONNECTIONS are served at once."""

    daemon_threads = True
    request_queue_size = 32
    MAX_CONNECTIONS = 48
    PER_ADDRESS = 8             # so one address can't take every connection (your phone needs about 4)

    def __init__(self, port, handler, context):
        self.context = context
        self.slots = threading.BoundedSemaphore(self.MAX_CONNECTIONS)
        self.per_ip, self.per_ip_lock = {}, threading.Lock()
        try:
            self.address_family = socket.AF_INET6
            super().__init__(("::", port), handler, bind_and_activate=False)
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (OSError, AttributeError):
            self.address_family = socket.AF_INET
            super().__init__(("0.0.0.0", port), handler, bind_and_activate=False)
        try:
            self.server_bind()
            self.server_activate()
        except OSError:
            self.server_close()
            raise

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        super().server_bind()

    def get_request(self):
        sock, addr = self.socket.accept()
        ctx = self.context
        return ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr

    def _take(self, ip):
        with self.per_ip_lock:
            if self.per_ip.get(ip, 0) >= self.PER_ADDRESS and ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                return False
            if not self.slots.acquire(blocking=False):
                return False
            self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
            return True

    def _give(self, ip):
        with self.per_ip_lock:
            self.per_ip[ip] -= 1
            if not self.per_ip[ip]:
                del self.per_ip[ip]
            self.slots.release()

    def process_request(self, request, client_address):
        if not self._take(client_address[0]):
            self.shutdown_request(request)      # someone is flooding it
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._give(client_address[0])
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._give(client_address[0])

    def handle_error(self, request, client_address):
        pass                                    # dropped connections, refused handshakes, port scanners...


def tls_context(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(cert, key)
    return ctx


# -- your own Cloudflare Worker (relay/worker.js), so the phone reaches this computer from anywhere

def relay_settings():
    """{"url": your Worker's address or "", "secret": what it and this computer share or ""}."""
    d = _read_json(RELAY)
    return {"url": d.get("url") or "", "secret": d.get("secret") or ""}


def relay_secret():
    """The secret your Worker checks (its IDEAS_SECRET), made the first time it's asked for."""
    d = _read_json(RELAY)
    if not d.get("secret"):
        d["secret"] = secrets.token_urlsafe(32)
        _write_json(RELAY, d)
    return d["secret"]


def normalize_relay_url(text):
    """"ideas-relay.me.workers.dev/" -> "https://ideas-relay.me.workers.dev"; raises Problem if it isn't one."""
    text = (text or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    u = urllib.parse.urlsplit(text)
    if u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"):
        return f"http://{u.netloc}"                 # `wrangler dev`, for trying it out on this computer
    if u.scheme != "https" or not u.hostname or "." not in u.hostname:
        raise Problem("Type your Worker's address, like https://ideas-relay.yourname.workers.dev")
    return f"https://{u.netloc}"


def set_relay_url(url):
    d = _read_json(RELAY)
    d["url"] = normalize_relay_url(url)
    if not d.get("secret"):
        d["secret"] = secrets.token_urlsafe(32)
    _write_json(RELAY, d)
    return d["url"]


class RelayClient(threading.Thread):
    """Keeps one WebSocket open to your Worker and answers what it passes down: each request goes to this
    computer's own server, exactly as if the phone had come straight here.  Standard library only."""

    GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    KEEP = ("authorization", "content-type", "origin", "accept", "user-agent", "if-none-match", "host")
    DROP = ("connection", "keep-alive", "transfer-encoding", "content-length", "server", "date")

    def __init__(self, url, secret, port, changed):
        super().__init__(daemon=True)
        self.url, self.secret, self.port, self.changed = url, secret, port, changed
        self.state, self.error = "connecting", ""
        self.stopping = threading.Event()
        self.sock, self.buf = None, b""
        self.send_lock = threading.Lock()
        self.local = ssl.create_default_context()
        self.local.check_hostname = False
        self.local.verify_mode = ssl.CERT_NONE      # it's this computer's own server, on 127.0.0.1

    def _set(self, state, error=""):
        if (state, error) != (self.state, self.error):
            self.state, self.error = state, error
            self.changed()

    def stop(self):
        self.stopping.set()
        with contextlib.suppress(OSError, AttributeError):
            self._send(8, struct.pack("!H", 1001))     # "going away": the Worker says offline at once
        with contextlib.suppress(OSError, AttributeError):
            self.sock.close()

    def run(self):
        delay = 2
        while not self.stopping.is_set():
            try:
                self._session()
                delay = 2
                if not self.stopping.is_set():
                    self._set("connecting", "")
            except Problem as e:
                self._set("offline", str(e))
                delay = 60                          # wrong secret or address: no point hurrying
            except (OSError, ssl.SSLError, ValueError) as e:
                self._set("offline", f"Can't reach your Cloudflare Worker: {e}")
            self.stopping.wait(delay)
            delay = min(delay * 2, 60)

    # -- the WebSocket, by hand (RFC 6455, client side)

    def _recv(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("the Worker closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    @staticmethod
    def _xor(data, mask):
        n = len(data)
        if not n:
            return b""
        return (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")

    def _send(self, opcode, data):
        n, mask = len(data), os.urandom(4)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        with self.send_lock:
            self.sock.sendall(head + mask + self._xor(data, mask))

    def _message(self):
        """The next text or binary message (control frames are handled on the way); None when it closes."""
        parts, kind = [], None
        while True:
            b1, b2 = self._recv(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._recv(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._recv(8))[0]
            if n > 16 * 1024 * 1024:
                raise OSError("message too large")
            mask = self._recv(4) if b2 & 0x80 else None
            data = self._recv(n)
            if mask:
                data = self._xor(data, mask)
            if op == 8:
                return None
            if op == 9:
                self._send(10, data)
                continue
            if op == 10:
                continue
            if op in (1, 2):
                kind, parts = op, [data]
            elif op == 0 and kind:
                parts.append(data)
            if fin and kind:
                return b"".join(parts)

    def _session(self):
        u = urllib.parse.urlsplit(self.url)
        plain = u.scheme == "http"                  # only `wrangler dev` on this computer (normalize_relay_url)
        raw = socket.create_connection((u.hostname, u.port or (80 if plain else 443)), timeout=20)
        self.sock = raw if plain else ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
        self.buf = b""
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET /__ideas/connect HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                               f"Authorization: Bearer {self.secret}\r\nUser-Agent: Ideas-Remote\r\n\r\n").encode())
            while b"\r\n\r\n" not in self.buf:
                if len(self.buf) > 32768:
                    raise OSError("odd answer")
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise OSError("the Worker closed the connection")
                self.buf += chunk
            head, self.buf = self.buf.split(b"\r\n\r\n", 1)
            lines = head.decode(errors="replace").split("\r\n")
            code = int((lines[0].split() + ["0", "0"])[1]) if lines[0].startswith("HTTP/") else 0
            if code == 403:
                raise Problem("Your Cloudflare Worker refused this computer: its IDEAS_SECRET doesn't match. "
                              "Set it again (Connect to a Cloudflare Worker → step 3).")
            if code != 101:
                raise Problem(f"{self.url} isn't an Ideas relay (it answered {lines[0][9:] or 'nothing'}). "
                              "Check the address, and that the Worker is deployed from Ideas' relay folder.")
            want = base64.b64encode(hashlib.sha1((key + self.GUID).encode()).digest()).decode()
            got = next((ln.split(":", 1)[1].strip() for ln in lines[1:]
                        if ln.lower().startswith("sec-websocket-accept:")), "")
            if got != want:
                raise OSError("the WebSocket handshake didn't check out")
            self.sock.settimeout(75)                # pongs come every 30 s; silence this long means it's gone
            self._set("connected", "")
            pinger = threading.Thread(target=self._ping, daemon=True)
            pinger.start()
            while not self.stopping.is_set():
                msg = self._message()
                if msg is None:
                    return
                try:
                    m = json.loads(msg)
                except ValueError:
                    continue
                if isinstance(m, dict) and m.get("t") == "req":
                    threading.Thread(target=self._answer, args=(m,), daemon=True).start()
        finally:
            with contextlib.suppress(OSError):
                self.sock.close()

    def _ping(self):
        sock = self.sock
        while not self.stopping.wait(30) and self.sock is sock:
            try:
                self._send(1, b'{"t":"ping"}')
            except OSError:
                return

    def _answer(self, m):
        rid = m.get("id")
        try:
            method = m.get("method") if m.get("method") in ("GET", "HEAD", "POST") else None
            path = str(m.get("path") or "")
            if not method or not path.startswith("/") or path.startswith("//"):
                raise ValueError("bad request")
            headers = {k: str(v) for k, v in (m.get("headers") or {}).items() if k.lower() in self.KEEP}
            headers.update({"X-Ideas-Relay": RELAY_TOKEN, "X-Ideas-Relay-Ip": str(m.get("ip") or "")[:64]})
            body = base64.b64decode(m.get("body") or "") if method == "POST" else None
            conn = http.client.HTTPSConnection("127.0.0.1", self.port, context=self.local, timeout=25)
            try:
                conn.request(method, path, body=body, headers=headers)
                r = conn.getresponse()
                data = r.read()
                out = {"t": "res", "id": rid, "status": r.status,
                       "headers": {k: v for k, v in r.getheaders() if k.lower() not in self.DROP},
                       "body": base64.b64encode(data).decode()}
            finally:
                conn.close()
        except (OSError, ValueError, http.client.HTTPException) as e:
            out = {"t": "res", "id": rid, "status": 502, "headers": {"Content-Type": "application/json"},
                   "body": base64.b64encode(json.dumps({"error": f"Your computer couldn't answer: {e}"}).encode()
                                            ).decode()}
        with contextlib.suppress(OSError):
            self._send(1, json.dumps(out).encode())


# -- opening the port on your router (UPnP), standard library only

UPNP_SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1",
                 "urn:schemas-upnp-org:service:WANPPPConnection:1")
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # the router is local: never via a proxy


def _ssdp_locations(lan_ip, wait=2.5):
    """Where the routers on this network that answer UPnP describe themselves."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    found = []
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        with contextlib.suppress(OSError):
            s.bind((lan_ip, 0))
        for st in ("urn:schemas-upnp-org:device:InternetGatewayDevice:1",
                   "urn:schemas-upnp-org:device:InternetGatewayDevice:2", *UPNP_SERVICES):
            msg = (f'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\n'
                   f"ST: {st}\r\n\r\n")
            s.sendto(msg.encode(), ("239.255.255.250", 1900))
        end = time.time() + wait
        while time.time() < end:
            s.settimeout(max(0.05, end - time.time()))
            try:
                data, _ = s.recvfrom(4096)
            except OSError:
                break
            m = re.search(rb"^location:\s*(\S+)", data, re.I | re.M)
            if m and m.group(1).decode(errors="replace") not in found:
                found.append(m.group(1).decode(errors="replace"))
    except OSError:
        pass
    finally:
        s.close()
    return found


def _upnp_control(location):
    """(control URL, service type) of the router's WAN connection service, from its description."""
    import xml.etree.ElementTree as ET
    with _direct.open(location, timeout=5) as r:
        root = ET.fromstring(r.read())
    base = next((e.text for e in root.iter() if e.tag.endswith("URLBase") and e.text), None) or location
    for svc in root.iter():
        if not svc.tag.endswith("service"):
            continue
        kids = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in svc}
        if kids.get("serviceType") in UPNP_SERVICES and kids.get("controlURL"):
            return urllib.parse.urljoin(base, kids["controlURL"]), kids["serviceType"]
    return None


class UPnPError(Exception):
    def __init__(self, code, text):
        super().__init__(f"{code} {text}".strip())
        self.code = code


def _soap(control, stype, action, args=()):
    from xml.sax.saxutils import escape
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{stype}">' + "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in args) +
            f"</u:{action}></s:Body></s:Envelope>")
    req = urllib.request.Request(control, data=body.encode(), method="POST", headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{stype}#{action}"'})
    try:
        with _direct.open(req, timeout=6) as r:
            text = r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        code = re.search(r"<errorCode>(\d+)</errorCode>", text)
        desc = re.search(r"<errorDescription>([^<]*)</errorDescription>", text)
        raise UPnPError(int(code.group(1)) if code else e.code, desc.group(1) if desc else "") from e
    return dict(re.findall(r"<(New\w+)>([^<]*)</New\w+>", text))


class Router:
    """Keeps a port on your router open to this computer (UPnP), and knows the router's public address."""

    def __init__(self):
        self.control = self.stype = None
        self.external_port = None
        self.lease = 3600

    def find(self, lan_ip):
        for loc in _ssdp_locations(lan_ip):
            with contextlib.suppress(OSError, ValueError, Exception):
                found = _upnp_control(loc)
                if found:
                    self.control, self.stype = found
                    return True
        return False

    def open(self, port, lan_ip):
        """Map an outside port to `port` on this computer: the port it got, and the public address."""
        if not self.control and not self.find(lan_ip):
            raise Problem("it doesn't answer UPnP, or UPnP is turned off in its settings")
        last = None
        for ext in [self.external_port or port] + [port + i for i in range(1, 8)]:
            for lease in (self.lease, 0):
                try:
                    _soap(self.control, self.stype, "AddPortMapping", [
                        ("NewRemoteHost", ""), ("NewExternalPort", ext), ("NewProtocol", "TCP"),
                        ("NewInternalPort", port), ("NewInternalClient", lan_ip), ("NewEnabled", 1),
                        ("NewPortMappingDescription", "Ideas Remote Access"), ("NewLeaseDuration", lease)])
                    self.external_port, self.lease = ext, lease
                    ip = _soap(self.control, self.stype, "GetExternalIPAddress").get("NewExternalIPAddress", "")
                    return ext, ip
                except UPnPError as e:
                    last = e
                    if e.code == 725:           # only permanent mappings: try again with lease 0
                        continue
                    break                       # 718: that outside port is taken; try the next one
                except OSError as e:
                    self.control = None
                    raise Problem("the router stopped answering") from e
        raise Problem(f"the router said no ({last})")

    def close(self):
        if self.control and self.external_port:
            with contextlib.suppress(Exception):
                _soap(self.control, self.stype, "DeletePortMapping", [
                    ("NewRemoteHost", ""), ("NewExternalPort", self.external_port), ("NewProtocol", "TCP")])


def reachable_from_outside(ip):
    """False for an address the internet can't reach: private, or your provider's shared one (CGNAT)."""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_unspecified or a in ipaddress.ip_network("100.64.0.0/10"))


def _url(host, port):
    host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"https://{host}" + ("" if port == 443 else f":{port}")


def serve(data_file, reach, public_host=""):
    st = {"running": True, "pid": os.getpid(), "reach": reach, "host": public_host, "url": None, "lan_url": None,
          "public": False, "via": "",
          "phase": "starting", "error": "", "note": "", "fingerprint": "", "port": None, "started": time.time()}

    def save(**changes):
        st.update(changes)
        _write_json(STATUS, st)
    save()
    ensure_tmux_conf()
    try:
        cert, key, fingerprint = ensure_certificate()
        contexts = tls_context(cert, key)
        forget_certificate_devices()
        handler = make_handler(data_file, Devices())
        port = int(_read_json(CONFIG).get("port") or PORT)
        try:
            server = Server(port, handler, contexts)
        except OSError:
            server = Server(0, handler, contexts)
            port = server.server_address[1]
            update_config(lambda c: c.__setitem__("port", port))
    except (Problem, OSError, ssl.SSLError) as e:
        save(running=False, phase="", error=str(e))
        return
    save(port=port, fingerprint=fingerprint)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=launchers, daemon=True).start()       # find the agents before the phone asks

    stopping, wake = threading.Event(), threading.Event()

    def on_term(*_):
        stopping.set()
        wake.set()
        watchdog = threading.Timer(10, os._exit, (0,))     # never hang on the way out
        watchdog.daemon = True
        watchdog.start()
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    router = Router()
    renewed, lan_before, v6_before, upnp_ok = 0, None, None, False
    relay, cf = None, relay_settings() if reach == "cloudflare" else {}
    if cf.get("url") and cf.get("secret"):
        relay = RelayClient(cf["url"], cf["secret"], port, wake.set)
        relay.start()
    try:
        while not stopping.is_set():
            lan = lan_address()
            lan_url = _url(lan, port)
            v6 = public_ipv6() if reach == "anywhere" else ""
            if reach == "lan":
                save(url=lan_url, lan_url=lan_url, public=False, via="", phase="ready", error="", note="")
            elif reach == "cloudflare":
                if not relay:
                    save(url=lan_url, lan_url=lan_url, public=False, via="", phase="ready", error="",
                         note="Connect to a Cloudflare Worker first (the button above). Until then it works on "
                              "your Wi-Fi.")
                elif relay.state == "connected":
                    save(url=cf["url"], lan_url=lan_url, public=True, via="relay", phase="ready", error="", note="")
                else:
                    save(url=lan_url, lan_url=lan_url, public=False, via="", phase="ready", error="",
                         note=(relay.error or "Connecting to your Cloudflare Worker…") +
                              " Until then it works on your Wi-Fi.")
            elif (lan != lan_before or v6 != v6_before or time.time() - renewed > (router.lease or 3600) / 2
                  or not upnp_ok and time.time() - renewed > 300):
                lan_before, v6_before, renewed = lan, v6, time.time()
                try:
                    ext_port, ip = router.open(port, lan)
                    upnp, why = True, ""
                except Problem as e:
                    ext_port, ip, upnp, why = port, "", False, str(e)
                upnp_ok = upnp
                forward = (f"To use it where there's no IPv6 too, forward TCP port {port} to {lan} in your "
                           "router's settings (on Xfinity: the Xfinity app → WiFi → Port forwarding), or turn on "
                           "UPnP there.")
                if public_host:
                    note = "" if upnp else (f"Make sure your router forwards TCP port {port} to {lan} "
                                            f"(its UPnP didn't answer).")
                    save(url=_url(public_host, ext_port), lan_url=lan_url, public=True, via="host", phase="ready",
                         error="", note=note)
                elif upnp and reachable_from_outside(ip):
                    save(url=_url(ip, ext_port), lan_url=lan_url, public=True, via="upnp", phase="ready", error="",
                         note="")
                elif v6:
                    # No port to open: this computer has a public IPv6 address of its own, so phones with IPv6
                    # (most phones on mobile data) come straight here.
                    cgnat = (f" Your router's IPv4 address ({ip}) is shared with other customers (CGNAT)."
                             if upnp else "")
                    save(url=_url(v6, port), lan_url=lan_url, public=True, via="ipv6", phase="ready", error="",
                         note=f"Reached from outside over IPv6 ({v6}), which works where your phone has IPv6 "
                              f"(mobile data usually does).{cgnat} {forward}")
                elif upnp:
                    save(url=lan_url, lan_url=lan_url, public=False, via="", phase="ready", error="",
                         note=f"Your router's outside address ({ip}) is shared with other customers of your internet "
                              "provider (CGNAT), so this computer can't be reached from outside. It works on your "
                              "Wi-Fi; ask your provider for a public IP address to use it anywhere.")
                else:
                    save(url=lan_url, lan_url=lan_url, public=False, via="", phase="ready", error="",
                         note=f"Your router didn't open port {port} to this computer: {why}. "
                              f"In your router's settings, forward TCP port {port} to {lan}, then enter your "
                              "public address or a dynamic DNS name under Public Address. Until then it works on "
                              "your Wi-Fi.")
            wake.wait(60)
            wake.clear()
    finally:
        if relay:
            relay.stop()
        router.close()
        server.shutdown()
        server.server_close()
        save(running=False, url=None, phase="")


def main():
    opts = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    if "--serve" in sys.argv:
        data = opts.get("data") or os.path.join(DATA_HOME, "ideas", "data.json")
        serve(data, opts.get("reach") if opts.get("reach") in REACHES else "anywhere", opts.get("host", "").strip())
        return
    print(json.dumps(status()))


if __name__ == "__main__":
    main()
