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

How the phone reaches this computer.  Through your own free Cloudflare Worker (relay/worker.js), set up
with one click (cloudflare_setup: sign in to Cloudflare in the browser, deploy, give it this computer's
secret).  This computer keeps one WebSocket open to the Worker (RelayClient); the Worker passes the
phone's requests down it, and they're answered by a small HTTPS server that listens on this computer
only (127.0.0.1), so nothing on your network or the internet can reach it directly.

Who can use it.  Only linked devices, like WhatsApp Web.  Linking: scan the QR code (its one-time code sits
after the "#", which browsers never send; it works for PAIR_SECONDS, only while the Link a Device dialog is
open), then press Allow in Ideas.  The phone keeps the random key it got when it asked (192 bits, stored
only hashed here) in its browser and sends it with every request (Authorization header, so no other
website can make the phone's browser send it); each request is matched to a device still linked here,
so unlinking takes effect at once.  Everything goes over TLS 1.3.  What linked devices do is written to audit.log.

The app runs the service as the systemd user unit ideas-remote, so it keeps going when Ideas is
closed, until you turn Remote Access off.

    python3 -I ideas_remote.py --serve --data=…
    python3 -I ideas_remote.py             its status, as JSON
"""

import base64
import contextlib
import datetime as dt
import fcntl
import glob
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
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_agents
import ideas_agents as agents_mod  # noqa: E402  (standard library only)
import ideas_chat as chat  # noqa: E402
import ideas_usage as usage  # noqa: E402
import ideas_web as web  # noqa: E402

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


# --------------------------------------------------------------------------- the service's status

def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def status():
    """For the app: {"running", "url" (your Worker's address once connected: the one in the QR code, else
    None), "phase" ("starting" / "ready"), "error" (it can't run), "note" (why it isn't connected)}."""
    st = _read_json(STATUS)
    running = bool(st.get("running")) and _alive(st.get("pid"))
    return {"running": running, "url": st.get("url") if running else None,
            "phase": st.get("phase") if running else "", "error": st.get("error") or "",
            "note": (st.get("note") or "") if running else ""}


# --------------------------------------------------------------------------- run by the app

def tmux_program():
    return shutil.which("tmux")


def unit_active():
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", UNIT]).returncode == 0
    except OSError:
        return False


def start(data_file, restart=False):
    """Start the service (it outlives Ideas); restart=True picks up a new Worker."""
    if status()["running"] and not restart:
        return
    stop()
    py = shutil.which("python3") or sys.executable
    args = [py, "-I", os.path.abspath(__file__), "--serve", f"--data={data_file}"]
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
        # Started by the service, with no window: tmux's server would be the service's own child, held to
        # its memory limit and ended with it (turn Remote Access off, or update Ideas, and every agent
        # started from the phone would die).  It gets a scope of its own instead.
        if shutil.which("systemd-run"):
            cmd = ["systemd-run", "--user", "--scope", "--quiet", "--collect"] + cmd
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
                          "pid": hit[0] if hit and hit[1] == "claude" else 0, "direct": False,
                          "folder": folder, "control": True, "ours": ours, "ended": not hit or p["dead"],
                          "created": p["created"], "activity": p["activity"], "attached": p["attached"],
                          "cols": p["cols"], "rows": p["rows"]})
    # Agents in ordinary terminal windows.  Claude Code can be read (its conversation file) and typed into
    # right where it is ("direct"); where Linux won't allow that it can move to tmux ("resumable").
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
        known = agent == "claude" and bool(claude_conversation(pid))
        found.append({"id": f"pid:{pid}", "agent": agent, "session": "", "control": False, "ours": False,
                      "name": os.path.basename(folder.rstrip(os.sep)) or folder, "folder": folder, "ended": False,
                      "created": 0, "activity": 0, "attached": True, "cols": 0, "rows": 0,
                      "pid": pid if agent == "claude" else 0, "direct": known and chat.can_type(pid),
                      "resumable": known})
    found.sort(key=lambda s: (not (s["control"] or s["direct"]), s["ended"], -(s["created"] or 0)))
    return found


def find_session(session_id, screen=True):
    """The session, if the phone can reach it.  screen=False: one typed into in its own window will do."""
    s = next((s for s in list_sessions() if s["id"] == session_id), None)
    if not s or not (s["control"] or (s["direct"] and not screen)):
        raise Problem("That session isn't running any more")
    return s


def describe(s):
    """A session for the phone's list: what it's called, what was last said, what it's doing."""
    out = _public(s)
    out.update(state="outside", last="", title="", chat=False)
    t = info = None
    if s["pid"] and not s["ended"]:
        t, info = chat.transcript(s["pid"])
    if t is not None:
        out.update(title=t.title, last=t.last, chat=True, state=chat.state(info, t))
    if s["control"]:
        scr = read_screen(s["id"], history=0, s=s)
        out["state"] = scr["state"]             # what's on the screen says it best
        out["last"] = out["last"] or _last_line(scr["text"])
    elif not s["direct"]:
        out["state"] = "outside"
    if t is not None and out["state"] in ("working", "asking", "idle"):
        out.update(t.doing(out["state"]))       # act, what, long: what its eyes show on the phone
    named = GROUPS.name_of(s["id"])
    if named:                                   # you renamed it on the phone
        out.update(title=named, named=True)
    return out


def read_chat(session_id, since=0, before=0):
    """The conversation of a Claude Code session, as messages (see ideas_chat.Transcript.page)."""
    s = find_session(session_id, screen=False)
    t, info = chat.transcript(s["pid"]) if s["pid"] else (None, {})
    d = describe(s)
    if t is None:               # not Claude Code, or it hasn't said which conversation it is yet
        return {"nochat": True, "session": d, "state": d["state"], "title": ""}
    res = t.page(since, before)
    waiting = t.waiting_on() if d["state"] == "asking" else None
    res.update(session=d, state=d["state"], title=d["title"],
               waiting={"verb": waiting.get("verb", ""), "text": waiting["text"],
                        "options": waiting.get("options") or []} if waiting else None)
    return res


WORKING = re.compile(r"esc to interrupt|esc to cancel|ctrl\+c to interrupt", re.I)
ASKING = re.compile(r"do you want to|would you like to|allow command|\bapprove\b|\(y/n\)|\[y/n\]|press enter to "
                    r"confirm|yes, (?:proceed|and)|❯ 1\.", re.I)
CHOICE = re.compile(r"^\s*❯ 1\. ", re.M)        # the first answer of a question Claude Code is showing
ANSI = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def session_state(s, plain):
    """What the session is doing.  Claude Code says so itself, and that's what counts: its screen is full
    of its own writing, and an answer about "the approver" once read as a request for approval.  The
    screen is read for the agents that don't say."""
    if not s["ended"] and s.get("pid"):
        info = chat.session_info(s["pid"])
        if info.get("status"):
            said = chat.state(info)
            # Busy, with a numbered choice up and no spinner: it stopped to ask, whatever it reports.
            lines = [ln for ln in plain.splitlines() if ln.strip()]
            if said == "working" and CHOICE.search("\n".join(lines[-14:])) and not WORKING.search("\n".join(lines[-8:])):
                return "asking"
            return said
    return screen_state(plain, s["ended"])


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
    return {"text": text, "state": session_state(s, plain), "cols": s["cols"], "rows": s["rows"],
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
    out = {k: s.get(k) for k in ("id", "agent", "name", "folder", "control", "ours", "ended", "created", "attached",
                                 "resumable", "direct")}
    out["home"] = bool(s.get("folder")) and os.path.realpath(s["folder"]) == os.path.realpath(os.path.expanduser("~"))
    return out


KEYS = {"enter": "Enter", "esc": "Escape", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
        "tab": "Tab", "shift-tab": "BTab", "backspace": "BSpace", "ctrl-c": "C-c", "space": "Space",
        "pageup": "PPage", "pagedown": "NPage", "y": "y", "n": "n",
        **{str(i): str(i) for i in range(1, 10)}}


UPLOADS = os.path.join(REMOTE_DIR, "uploads")       # images sent from the phone, for the agent to open


class AgentGroups:
    """The groups you sort your agents into on the phone ("Work", "Side projects"…), kept on this
    computer so every linked phone shows the same, and the names you give agents there: agent-groups.json
    holds {"groups": [{"id", "name"}], "of": {an agent's id: its group's id}, "names": {an agent's id: name}}.

    An agent's id lasts as long as it runs.  One that has been gone for a while is forgotten, so whatever
    is given the same id later doesn't turn up in its group."""

    GONE_FOR = 180          # seconds an agent must have been missing before it's forgotten
    MOST = 40               # groups

    def __init__(self, folder=None):
        self.path = os.path.join(folder or REMOTE_DIR, "agent-groups.json")
        self.lock = threading.Lock()
        self.missing = {}       # agent id -> when it was first not listed
        self.names = {}         # as last read
        self.read_at = None     # the file's time when name_of last read it

    def _read(self):
        d = _read_json(self.path)
        groups = [{"id": str(g["id"]), "name": str(g.get("name") or "")[:60]} for g in d.get("groups") or ()
                  if isinstance(g, dict) and g.get("id")]
        ids = {g["id"] for g in groups}
        of = {str(k): v for k, v in (d.get("of") or {}).items() if v in ids} if isinstance(d.get("of"), dict) else {}
        self.names = {str(k): str(v)[:80] for k, v in (d.get("names") or {}).items() if v} \
            if isinstance(d.get("names"), dict) else {}
        return groups, of

    def _write(self, groups, of):
        _write_json(self.path, {"groups": groups, "of": of, "names": self.names})
        self.read_at = None

    def name_of(self, agent):
        """The name you gave this agent on the phone, or ""."""
        with self.lock:
            try:
                at = os.stat(self.path).st_mtime_ns
            except OSError:
                return ""
            if at != self.read_at:
                self._read()
                self.read_at = at
            return self.names.get(agent, "")

    def view(self, sessions):
        """(the groups, {agent id: group id}) for the agents listed now; forgets those long gone."""
        with self.lock:
            groups, of = self._read()
            here, now = {s["id"] for s in sessions}, time.time()
            kept = set(of) | set(self.names)
            for sid in list(self.missing):
                if sid in here or sid not in kept:
                    del self.missing[sid]
            gone = [sid for sid in kept if sid not in here and now - self.missing.setdefault(sid, now) > self.GONE_FOR]
            if gone:
                for sid in gone:
                    of.pop(sid, None)
                    self.names.pop(sid, None)
                    self.missing.pop(sid, None)
                with contextlib.suppress(OSError):
                    self._write(groups, of)
            return groups, of

    def change(self, body):
        """One change from the phone: {"do": "add", "name"} | {"do": "rename", "group", "name"} |
        {"do": "delete", "group"} | {"do": "move", "agent", "group" ("" takes it out of its group)} |
        {"do": "name", "agent", "name" ("" gives it back the name it had)}."""
        do, name = body.get("do"), " ".join(str(body.get("name") or "").split())[:60]
        gid = str(body.get("group") or "")
        with self.lock:
            groups, of = self._read()
            known = {g["id"] for g in groups}
            if do == "add":
                if not name:
                    raise Problem("Give the group a name")
                if len(groups) >= self.MOST:
                    raise Problem("That's a lot of groups already")
                gid = secrets.token_hex(4)
                groups.append({"id": gid, "name": name})
            elif do == "name" and body.get("agent"):
                self.names.pop(str(body["agent"]), None)
                if name:
                    self.names[str(body["agent"])] = name
            elif gid and gid not in known:
                raise Problem("That group isn't there any more")
            elif do == "rename" and gid and name:
                next(g for g in groups if g["id"] == gid)["name"] = name
            elif do == "delete" and gid:
                groups = [g for g in groups if g["id"] != gid]
                of = {k: v for k, v in of.items() if v != gid}
            elif do == "move" and body.get("agent"):
                of.pop(str(body["agent"]), None)
                if gid:
                    of[str(body["agent"])] = gid
            else:
                raise Problem("That can't be done")
            self._write(groups, of)
            return gid

    def carry(self, old, new):
        """An agent got a new id (it was moved into a window the phone can reach): its group goes with it."""
        with self.lock:
            groups, of = self._read()
            if new and new != old and (old in of or old in self.names):
                if old in of:
                    of[new] = of.pop(old)
                if old in self.names:
                    self.names[new] = self.names.pop(old)
                self._write(groups, of)


GROUPS = AgentGroups()
PICTURE_SHOWN = 3 << 20     # a chat's picture bigger than this isn't shown on the phone (it's still sent)


def save_upload(data_b64):
    """Keep an image the phone sent; returns the name it's sent along with a message by."""
    try:
        data = base64.b64decode(data_b64 or "", validate=True)
    except ValueError as e:
        raise Problem("That image didn't arrive whole") from e
    if not data or data[:3] != b"\xff\xd8\xff":
        raise Problem("That isn't an image this can send")
    return os.path.basename(chat.save_upload(UPLOADS, data))


IMAGES_AT_ONCE = 16         # with one message: six from the phone, and those of the Teams or WhatsApp messages
TEAMS_PICTURES = 10         # of them, from the messages chosen at one time


def upload_paths(names):
    """Where the images of those names are: ones the phone sent (save_upload) or that came with Teams or
    WhatsApp messages (the readers' take), and nothing else."""
    paths = [os.path.join(UPLOADS, n) for n in names
             if re.fullmatch(r"(phone|teams|whatsapp)-[0-9a-f-]+\.(jpg|png|gif|webp)", n or "")]
    return [p for p in paths if os.path.exists(p)][:IMAGES_AT_ONCE]


def send_text(session_id, text, enter=True, images=()):
    s = find_session(session_id, screen=False)
    paths = upload_paths(images)
    if not s["control"]:                    # in its own terminal window: typed there
        try:
            chat.type_text(s["pid"], text, enter, pasted=paths)
        except OSError as e:
            raise Problem(str(e)) from e
        return
    sock, pane = session_id.split(":", 1)
    for path in paths:                      # pasted like a file dropped on the terminal: the agent attaches it
        buf = "ideas-" + secrets.token_hex(4)
        _tmux(sock, ["load-buffer", "-b", buf, "-"], stdin=path + " ")
        _tmux(sock, ["paste-buffer", "-p", "-d", "-b", buf, "-t", pane])
        time.sleep(0.3)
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
    s = find_session(session_id, screen=False)
    if not s["control"]:
        try:
            chat.type_key(s["pid"], key)
        except OSError as e:
            raise Problem(str(e)) from e
        return
    sock, pane = session_id.split(":", 1)
    _tmux(sock, ["send-keys", "-t", pane, KEYS[key]])


def end_session(session_id):
    s = find_session(session_id)
    if not s["ours"]:
        raise Problem("Only sessions Ideas started can be ended from here")
    _tmux(SOCKET, ["kill-session", "-t", s["session"]])


# --------------------------------------------------------------------------- projects and agents

HOME_PROJECT = "home"        # the id of "your home folder" among the places an agent can start in


def projects(data_file):
    """Where a new session can start: your home folder, and the lists linked to a folder that exists
    ("where": that folder, as it's shown on the phone)."""
    home = os.path.expanduser("~")
    out, seen = [{"id": HOME_PROJECT, "name": "Home folder", "folder": home, "where": ""}], {home}

    def where(folder):
        return "~" + folder[len(home):] if folder.startswith(home + os.sep) else folder
    try:
        with open(data_file, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    # Two lists can share a folder (BCloud and Teams, say): it's offered once, as your own list rather than
    # as Canvas, Teams or another built-in one.
    lists = [lst for lst in data.get("lists") or () if isinstance(lst, dict)]
    for lst in sorted(lists, key=lambda lst: bool(lst.get("kind"))):
        folder = lst.get("folder")
        if folder and folder not in seen and os.path.isdir(folder):
            seen.add(folder)
            out.append({"id": lst.get("id"), "name": lst.get("name") or os.path.basename(folder), "folder": folder,
                        "where": where(folder), "list": True})
    return out


_launchers = {"at": 0, "found": {}}


def launchers():
    """{agent: program} for the agents installed here (looked up again every few minutes)."""
    if time.time() - _launchers["at"] > 300:
        found = agents_mod.detect_agents(agents_mod.login_shell_facts())
        _launchers.update(at=time.time(), found=agents_mod.detect_launchers(found))
    return _launchers["found"]


def start_session(data_file, project_id, agent, prompt, cols=None, images=()):
    proj = next((p for p in projects(data_file) if p["id"] == project_id), None)
    if not proj:
        raise Problem("That project isn't linked to a folder any more")
    paths = upload_paths(images)
    if paths and agent != "codex":          # Codex takes images when it starts; the others are told where they are
        prompt = (prompt or "").rstrip() + "\n\nThe pictures are in these files:\n" + "\n".join(paths)
    return start_in_folder(agent, proj["folder"], prompt, images=paths, cols=cols)


def start_in_folder(agent, folder, prompt, extra_dirs=(), images=(), marker=None, cols=None):
    """Start `agent` in Ideas' tmux in `folder`, on `prompt` if there is one.  Returns the session's id.
    marker: see ideas_agents.agent_argv (how Ideas learns that a to-do it sent is done)."""
    program = launchers().get(agent)
    if not program:
        raise Problem(f"{agents_mod.LAUNCHERS.get(agent, {}).get('name', agent)} isn't installed on this computer")
    prompt = (prompt or "").strip() or None
    argv = agents_mod.agent_argv(agent, program, prompt, extra_dirs, images, marker)
    cols = max(40, min(int(cols or 100), 220))
    mode = "openrouter" if agent == "openrouter" else "-"
    proj = {"folder": folder}
    cmd = tmux_new_session(agent, proj["folder"], detached=True, size=(cols, 50))
    cmd += ["bash", "-lc", agents_mod.TERMINAL_SCRIPT, f"ideas-{agent}", proj["folder"],
            marker + ".exit" if marker else "", mode, *argv]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=proj["folder"])
    if r.returncode:
        raise Problem((r.stderr.strip().splitlines() or ["tmux couldn't start it"])[-1])
    name = cmd[cmd.index("-s") + 1]
    time.sleep(0.3)
    pane = _tmux(SOCKET, ["display-message", "-p", "-t", name, "#{pane_id}"]).stdout.strip()
    return f"{SOCKET}:{pane}" if pane else None


# -- Claude Code started in a plain terminal: move it where the phone can reach it

def claude_conversation(pid):
    """(conversation id, folder) of the Claude Code running as `pid`, from the file Claude Code keeps for each
    running session (~/.claude/sessions/<pid>.json), or None (older Claude Code doesn't write one)."""
    path = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "sessions",
                        f"{int(pid)}.json")
    d = _read_json(path)
    sid = d.get("sessionId") or ""
    if d.get("pid") != int(pid) or not re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid):
        return None
    return sid, d.get("cwd") or _cwd(int(pid))


def _open_window(session):
    """Show a session of Ideas' tmux in a terminal window on this computer too (best effort)."""
    term = next(((shutil.which(t), args) for t, args in agents_mod.TERMINALS if shutil.which(t)), None)
    if not term:
        return
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    with contextlib.suppress(OSError):
        subprocess.Popen([term[0], *term[1], tmux_program(), "-L", SOCKET, "attach-session", "-t", session],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, env=env)


def move_to_tmux(session_id, cols=None):
    """A Claude Code session in a plain terminal, continued where the phone can reach it: it's closed there
    (its conversation is saved as it goes) and reopened with `claude --resume`, in Ideas' tmux, in a new
    window on this computer as well.  Returns the new session's id."""
    s = next((s for s in list_sessions() if s["id"] == session_id), None)
    if not s or s["control"] or s["agent"] != "claude" or not session_id.startswith("pid:"):
        raise Problem("That session isn't one that can move")
    pid = int(session_id[4:])
    conv = claude_conversation(pid)
    if not conv:
        raise Problem("This Claude Code is too old to say which conversation it is. Close it in its terminal "
                      "and start it again: from then on your phone can reach it.")
    sid, folder = conv
    program = launchers().get("claude")
    if not program:
        raise Problem("Claude Code isn't installed on this computer")
    os.kill(pid, signal.SIGTERM)
    for _ in range(80):                         # up to 8 s for it to save and quit
        if not _alive(pid):
            break
        time.sleep(0.1)
    else:
        os.kill(pid, signal.SIGKILL)
        time.sleep(0.3)
    cols = max(40, min(int(cols or 100), 220))
    cmd = tmux_new_session("claude", folder, detached=True, size=(cols, 50))
    cmd += ["bash", "-lc", agents_mod.TERMINAL_SCRIPT, "ideas-claude", folder, "", "-", program, "--resume", sid]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=folder)
    if r.returncode:
        raise Problem((r.stderr.strip().splitlines() or ["tmux couldn't start it"])[-1])
    name = cmd[cmd.index("-s") + 1]
    time.sleep(0.3)
    _open_window(name)
    pane = _tmux(SOCKET, ["display-message", "-p", "-t", name, "#{pane_id}"]).stdout.strip()
    return f"{SOCKET}:{pane}" if pane else None


# -- Claude Code you start in any terminal runs in Ideas' tmux from then on (a shell function)

HOOK = os.path.join(REMOTE_DIR, "claude-in-tmux.sh")
RC_FILES = (".bashrc", ".zshrc")


def _hook_text():
    conf = ensure_tmux_conf()
    return f"""# Ideas Remote Access: Claude Code you start in a terminal runs inside Ideas' own tmux (tmux -L ideas),
# so your phone can reach it.  It looks the same; closing the window leaves it running, and
# `tmux -L ideas attach` brings it back.  Turn it off in Ideas → Remote Access.
claude() {{
  if [ -n "$TMUX" ] || [ ! -t 0 ] || [ ! -t 1 ] || ! command -v tmux >/dev/null 2>&1; then
    command claude "$@"; return
  fi
  local bin name
  bin=$( (unset -f claude; command -v claude) ) || {{ command claude "$@"; return; }}
  name="claude-$(basename "$PWD" | tr -c 'A-Za-z0-9_-' '-' | cut -c1-28)$(printf '%04x' $RANDOM)"
  env -u TMUX tmux -L {SOCKET} -f '{conf}' new-session -s "$name" -c "$PWD" -e "PATH=$PATH" "$bin" "$@"
}}
"""


def terminal_hook_on():
    return os.path.exists(HOOK)


def set_terminal_hook(on):
    """Turn on or off: `claude` typed in a terminal starts inside Ideas' tmux.  The first time, one line is
    added to ~/.bashrc (and ~/.zshrc if you have one) that loads HOOK if it's there; off removes HOOK."""
    if not on:
        with contextlib.suppress(OSError):
            os.remove(HOOK)
        return
    os.makedirs(REMOTE_DIR, mode=0o700, exist_ok=True)
    with open(HOOK, "w") as f:
        f.write(_hook_text())
    line = f'[ -f "{HOOK}" ] && . "{HOOK}"  # Ideas Remote Access: Claude in any terminal'
    home = os.path.expanduser("~")
    for name in RC_FILES:
        rc = os.path.join(home, name)
        if name != ".bashrc" and not os.path.exists(rc):
            continue
        try:
            with open(rc) as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        if HOOK not in text:
            with open(rc, "a") as f:
                f.write(("" if not text or text.endswith("\n") else "\n") + line + "\n")


# --------------------------------------------------------------------------- the web server

# --------------------------------------------------------------------------- Teams and WhatsApp chats, to choose messages from

class Waiting(Exception):
    """The reader hasn't answered yet: ask again."""


def teams_reader_command(account=None):
    """How the Teams reader is started (ideas_teams --serve): in the Python that has Playwright, and with
    systemd as a unit of its own, since Chrome needs far more memory than this service is allowed."""
    import ideas_orders as orders       # standard library only
    if not orders.runtime_ready():
        raise Problem("Press Fetch in the Teams list in Ideas on your computer once, then try again.")
    args = [orders.runtime_python(), "-I", os.path.join(HERE, "ideas_teams.py"), "--serve"]
    if account:
        args.append(f"--account={account}")
    if shutil.which("systemd-run"):
        args = ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
                "--description=Ideas: Teams for your phone", *args]
    return args


def whatsapp_reader_command(account=None):
    """How the WhatsApp reader is started (ideas_whatsapp --serve), the same way."""
    import ideas_orders as orders
    if not orders.runtime_ready():
        raise Problem("Open the WhatsApp list in Ideas on your computer and press Fetch once, then try again.")
    args = [orders.runtime_python(), "-I", os.path.join(HERE, "ideas_whatsapp.py"), "--serve"]
    if shutil.which("systemd-run"):
        args = ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
                "--description=Ideas: WhatsApp for your phone", *args]
    return args


class TeamsReader:
    """Your recent Teams (or WhatsApp) chats and their messages, read while the phone is choosing some.

    The reader (ideas_teams.serve or ideas_whatsapp.serve: Chrome with no window, reading only, nothing
    marked as read) is started by the first question and closes by itself when no more come.  A question
    it is slow to answer raises Waiting; asked again, it gets the answer that came in the meantime."""

    # Seconds an answer is good for.  A reply's is kept for an hour, whatever it was: asked again (the
    # phone asks again while it waits), the same reply is never sent a second time.
    FRESH = {"chats": 40, "messages": 15, "picture": 3600, "take": 300, "send": 3600}

    def __init__(self, name="Teams", command=None):
        self.name = name
        self.command = command      # how its program is started; None: teams_reader_command, as it is now
        self.lock = threading.Lock()
        self.proc = None
        self.jobs = {}              # question -> {"n", "done", "res", "proc"}
        self.kept = {}              # question -> (when, answer)
        self.n = 0

    def _start(self, account):
        try:
            proc = subprocess.Popen((self.command or teams_reader_command)(account), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError as e:
            raise Problem(f"{self.name} couldn't be opened on your computer") from e
        self.proc = proc
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()

    def _read(self, proc):
        why = f"{self.name} closed on your computer. Try again"
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if "ready" in m:
                if not m["ready"]:
                    why = str(m.get("error") or why)
                    break
                continue
            with self.lock:
                key = next((k for k, j in self.jobs.items() if j["n"] == m.get("n") and j["proc"] is proc), None)
                if key:
                    self._done(key, m)
        with self.lock:
            if self.proc is proc:
                self.proc = None
            for key in [k for k, j in self.jobs.items() if j["proc"] is proc]:
                self._done(key, {"ok": False, "error": why})
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            proc.stdin.close()
            proc.wait(timeout=20)

    def _done(self, key, res):
        job = self.jobs.pop(key)
        self.kept[key] = (time.time(), res)
        job["res"] = res
        job["done"].set()

    def ask(self, what, account=None, wait=15):
        key = json.dumps(what, sort_keys=True)
        now = time.time()
        with self.lock:
            for k in [k for k, (at, _) in self.kept.items() if now - at > 3600]:
                del self.kept[k]
            hit = self.kept.get(key)
            # An answer is kept a while (a refusal a few seconds: long enough for whoever was waiting for it).
            if hit and now - hit[0] < (self.FRESH.get(what.get("do"), 0)
                                       if hit[1].get("ok") or what.get("do") == "send" else 4):
                job, res = None, hit[1]
            else:
                job = self.jobs.get(key)
                if not job:
                    if not self.proc or self.proc.poll() is not None:
                        self._start(account)
                    self.n += 1
                    job = self.jobs[key] = {"n": self.n, "done": threading.Event(), "res": None, "proc": self.proc}
                    try:
                        self.proc.stdin.write(json.dumps({**what, "n": job["n"]}) + "\n")
                        self.proc.stdin.flush()
                    except (OSError, ValueError) as e:
                        del self.jobs[key]
                        raise Problem(f"{self.name} closed on your computer. Try again") from e
        if job:
            if not job["done"].wait(wait):
                raise Waiting()
            res = job["res"]
        if not res.get("ok"):
            raise Problem(str(res.get("error") or f"{self.name} couldn't be read"))
        return res

    def asked(self, what):
        """Has this very question been put already (answered or not)?"""
        key = json.dumps(what, sort_keys=True)
        with self.lock:
            return key in self.jobs or key in self.kept

    def forget(self, do):
        """Drop the kept answers to questions of one kind: they're out of date."""
        with self.lock:
            for key in [k for k in self.kept if json.loads(k).get("do") == do]:
                del self.kept[key]

    def close(self):
        with self.lock:
            proc, self.proc = self.proc, None
        if proc:
            with contextlib.suppress(OSError):
                proc.stdin.close()          # the reader ends when its questions do


def _local_time(stamp):
    """"3 Dec, 10:02" for a time as the readers give it (2026-12-03T09:02:11.5Z), in this computer's time zone."""
    try:
        t = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return f"{t.day} {t.strftime('%b, %H:%M')}"


def teams_text(title, messages, where="Teams"):
    """The messages you chose (ideas_teams.Reader.take, or ideas_whatsapp's), as an agent reads them:
    (text, names of the pictures that go with it, what it is in a few words)."""
    lines, pictures, files, kept = [], [], 0, 0
    for m in messages:
        who = (m.get("from") or "Someone") + (" (me)" if m.get("mine") else "")
        quote = m.get("quote") if isinstance(m.get("quote"), dict) else None
        said = " ".join((quote.get("text") or "").split())[:200] if quote else ""
        words = [f"(replying to “{said}”)" if said else "", (m.get("text") or "").strip(),
                 *["[picture]"] * len(m.get("saved") or ()),
                 *["[a picture that couldn't be read]"] * int(m.get("missed") or 0)]
        when, mine = _local_time(m.get("time")), m.get("files") or ()
        said = " ".join(w for w in words if w) or ("sent a file" if len(mine) == 1 else "sent files" if mine else "")
        lines.append((f"[{when}] " if when else "") + f"{who}: {said}")
        for f in mine:
            files += 1
            if f.get("saved"):          # the document itself, fetched from SharePoint or WhatsApp
                kept += 1
                lines.append(f"    file: {f.get('name')}, saved at {os.path.join(UPLOADS, f['saved'])}")
            else:
                lines.append(f"    file: {f.get('name')}" + (f" ({f['url']})" if f.get("url") else "") +
                             (f" [not fetched: {f['why']}]" if f.get("why") else ""))
        pictures += m.get("saved") or []
    n, sent = len(messages), pictures[:TEAMS_PICTURES]
    link, links = (" and link", " and links") if where == "Teams" else ("", "")      # WhatsApp's files have no links
    count = lambda k, word: f"{k} {word}{'' if k == 1 else 's'}"       # noqa: E731
    text = f"From my {where} chat “{title}” ({'one message' if n == 1 else f'{n} messages'}):\n\n" + "\n".join(lines)
    if sent:
        text += ("\n\n" + ("The picture from these messages is attached." if len(pictures) == 1 else
                            f"The {len(sent)} pictures from these messages are attached, in the order they appear."
                            if len(sent) == len(pictures) else
                            f"The first {len(sent)} of the {len(pictures)} pictures in these messages are attached, "
                            "in the order they appear."))
    if kept:
        text += ("\n\n" if not sent else " ") + (
            "The file is saved on this computer at the path given: read it from there." if files == 1 else
            "The files are saved on this computer at the paths given: read them from there." if kept == files else
            f"{kept} of the {files} files {'is' if kept == 1 else 'are'} saved on this computer at the "
            f"path{'' if kept == 1 else 's'} given: read {'it' if kept == 1 else 'them'} from there. "
            f"The rest couldn't be fetched: only their names{links}.")
    elif files:
        text += ("\n\n" if not sent else " ") + (f"The file couldn't be fetched: only its name{link}."
                                                 if files == 1 else f"The files couldn't be fetched: only their names{links}.")
    sub = ", ".join(x for x in (count(n, "message"), count(len(sent), "picture") if sent else "",
                                count(files, "file") + ("" if kept == files else f" ({kept} fetched)") if files else "")
                    if x)
    return text, sent, sub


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
          "/lists.js": ("lists.js", "text/javascript; charset=utf-8"),
          "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),      # keeps the page on the phone, for offline
          "/jsqr.js": ("jsqr.js", "text/javascript; charset=utf-8"),  # reads the QR code, on the linking screen
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon.svg": (os.path.join(HERE, "io.github.voidrlm.Ideas.svg"), "image/svg+xml")}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
    # the camera: only this page itself, to scan the code that links the phone
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=(), usb=()",
}


def make_handler(data_file, devs, teams=None, groups=None, whatsapp=None):
    app = web.App(data_file, start_agent=start_in_folder, agents=launchers)
    groups = groups or GROUPS
    readers = {"teams": teams or TeamsReader(),
               "whatsapp": whatsapp or TeamsReader("WhatsApp", lambda account=None: whatsapp_reader_command())}

    def ask_reader(kind, what, wait=15):
        """Ask the Teams or WhatsApp reader, if that list is turned on in Ideas."""
        reader = readers[kind]
        with app.lock:
            app.store.reload()
            if not (app.store.list_of_kind(kind) and app.store.module_on(kind)):
                raise Problem(f"{reader.name} isn’t turned on in Ideas on your computer.")
            account = app.store.settings.get("teams_account") if kind == "teams" else None
        return reader.ask(what, account, wait)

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
                self._send(200, {"status": state, "open": st.get("url") or ""})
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
                                     "url": st.get("url") or ""})
                elif url.path == "/api/sessions":
                    found = []
                    for s in list_sessions():
                        with contextlib.suppress(Problem):
                            found.append(describe(s))
                    made, of = groups.view(found)
                    for s in found:
                        s["group"] = of.get(s["id"], "")
                    self._send(200, {"sessions": found, "groups": made,
                                     "projects": [{"id": p["id"], "name": p["name"], "where": p.get("where", ""),
                                                   "list": bool(p.get("list"))} for p in projects(data_file)],
                                     "agents": [{"id": k, "name": agents_mod.LAUNCHERS[k]["name"]}
                                                for k in launchers()],
                                     "host": socket.gethostname(), "device": dev.get("name"),
                                     "tmux": bool(tmux_program())})
                elif url.path == "/api/screen":
                    res = read_screen(q.get("id", ""))
                    if q.get("since") == res["hash"]:
                        res = {"same": True, "hash": res["hash"], "state": res["state"], "session": res["session"]}
                    self._send(200, res)
                elif url.path == "/api/chat":
                    self._send(200, read_chat(q.get("id", ""), int(q.get("since") or 0), int(q.get("before") or 0)))
                elif url.path == "/api/usage":          # how much of the Cloudflare plan is used
                    # The phone's own look every few minutes makes do with an hour-old figure from
                    # Cloudflare (plus what Ideas counted since); opening the usage sheet asks afresh.
                    self._send(200, usage_report(usage.FRESH if q.get("fresh") == "1" else 3600) or {"rows": []})
                elif url.path == "/api/app":            # Ideas itself: the lists…
                    self._send(200, app.overview(dev["id"]))
                elif url.path == "/api/list":           # …what's in one (or what a search finds)…
                    self._send(200, app.list_view(dev["id"], q.get("id", ""), q.get("done") == "1", q.get("q", "")))
                elif url.path == "/api/image":          # …and an attached image
                    data, ctype = app.image(dev["id"], q.get("name", ""), q.get("small") == "1")
                    self._send(200, data, ctype, cache="private, max-age=86400")
                elif url.path in ("/api/teams/chats", "/api/whatsapp/chats"):
                    # Teams or WhatsApp, to choose messages from: your recent chats…
                    self._send(200, {"chats": ask_reader(url.path.split("/")[2], {"do": "chats"})["chats"]})
                elif url.path in ("/api/teams/messages", "/api/whatsapp/messages"):     # …the newest messages of one…
                    res = ask_reader(url.path.split("/")[2], {"do": "messages", "chat": q.get("chat", "")})
                    self._send(200, {k: res[k] for k in ("chat", "title", "kind", "messages")})
                elif url.path in ("/api/teams/picture", "/api/whatsapp/picture"):       # …and a picture in one of them
                    res = ask_reader(url.path.split("/")[2], {"do": "picture", "chat": q.get("chat", ""),
                                                              "id": q.get("id", ""), "i": int(q.get("i") or 0)}, wait=20)
                    if os.path.getsize(res["path"]) > PICTURE_SHOWN:
                        raise Problem("That picture is too big to show here. It still goes to the agent")
                    with open(res["path"], "rb") as f:
                        self._send(200, f.read(), res["type"], cache="private, max-age=3600")
                else:
                    self._error(404, "Not found")
            except Waiting:
                self._send(200, {"wait": True})
            except (Problem, web.Problem) as e:
                self._error(409, str(e))
            except (OSError, ValueError, KeyError) as e:
                self._error(500, f"Something went wrong: {e}"[:200])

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
                    images = [str(n) for n in body.get("images") or ()][:IMAGES_AT_ONCE]
                    send_text(sid, text, bool(body.get("enter", True)), images)
                    audit(dev, self.ip, "typed", f"{sid}: {text}" + (" ⏎" if body.get("enter", True) else "")
                          + (f" (+{len(images)} image{'s' if len(images) > 1 else ''})" if images else ""))
                    self._send(200, {"ok": True})
                elif path == "/api/attach":         # an image to send along with the next message
                    find_session(str(body.get("id")), screen=False)
                    self._send(200, {"ok": True, "name": save_upload(str(body.get("data") or ""))})
                elif path == "/api/op":             # a change to the lists (ideas_web)
                    name = str(body.get("op") or "")
                    res = app.op(dev["id"], name, body)
                    if name == "send":
                        audit(dev, self.ip, "sent a to-do to an agent", f"{body.get('agent')}: {body.get('id')}")
                    elif name == "push":
                        audit(dev, self.ip, "committed and pushed a list's folder", str(body.get("id")))
                    self._send(200, res)
                elif path == "/api/key":
                    send_key(str(body.get("id")), str(body.get("key")))
                    audit(dev, self.ip, "pressed", f"{body.get('id')}: {body.get('key')}")
                    self._send(200, {"ok": True})
                elif path in ("/api/teams/send", "/api/whatsapp/send"):     # your answer to a chat in the list
                    kind = path.split("/")[2]
                    text = str(body.get("text") or "").strip()
                    nonce = str(body.get("nonce") or "")
                    if not text or not re.fullmatch(r"[0-9a-z]{8,40}", nonce):
                        raise Problem("Write something first")
                    chat, title = app.chat_to_answer(body.get("item"), kind)
                    first = not readers[kind].asked({"do": "send", "chat": chat, "text": text, "nonce": nonce})
                    if first:
                        audit(dev, self.ip, f"answered in {readers[kind].name}", f"{title}: {text[:200]}")
                    ask_reader(kind, {"do": "send", "chat": chat, "text": text, "nonce": nonce}, wait=22)
                    app.chat_answered(body.get("item"), text)
                    readers[kind].forget("messages")        # the chat has one more message now
                    self._send(200, {"ok": True})
                elif path in ("/api/teams/take", "/api/whatsapp/take"):     # the messages chosen, for an agent
                    kind = path.split("/")[2]
                    where = readers[kind].name
                    ids = [str(i) for i in body.get("ids") or ()][:80]
                    os.makedirs(UPLOADS, mode=0o700, exist_ok=True)
                    res = ask_reader(kind, {"do": "take", "chat": str(body.get("chat") or ""), "ids": ids,
                                            "into": UPLOADS}, wait=20)
                    title = str(body.get("title") or "")[:160] or where
                    text, images, sub = teams_text(title, res["messages"], where)
                    audit(dev, self.ip, f"took {where} messages for an agent", f"{title}: {sub}")
                    self._send(200, {"text": text, "images": images, "label": title, "sub": sub})
                elif path == "/api/start":
                    sid = start_session(data_file, str(body.get("project")), str(body.get("agent")),
                                        str(body.get("prompt") or ""), body.get("cols"),
                                        [str(n) for n in body.get("images") or ()])
                    audit(dev, self.ip, "started", f"{body.get('agent')} in {body.get('project')}: "
                                                   f"{body.get('prompt') or ''}")
                    self._send(200, {"ok": True, "id": sid})
                elif path == "/api/takeover":       # a Claude Code in a plain terminal: continue it here
                    sid = move_to_tmux(str(body.get("id")), body.get("cols"))
                    with contextlib.suppress(OSError):
                        groups.carry(str(body.get("id")), sid)
                    audit(dev, self.ip, "moved to the phone", str(body.get("id")))
                    self._send(200, {"ok": True, "id": sid})
                elif path == "/api/group":          # the groups agents are sorted into, on the phone
                    self._send(200, {"ok": True, "group": groups.change(body)})
                elif path == "/api/end":
                    end_session(str(body.get("id")))
                    audit(dev, self.ip, "ended", str(body.get("id")))
                    self._send(200, {"ok": True})
                elif path == "/api/unlink":         # "Unlink This Phone", from the phone
                    unlink(dev["id"])
                    self._send(200, {"ok": True})
                else:
                    self._error(404, "Not found")
            except Waiting:
                self._send(200, {"wait": True})
            except (Problem, web.Problem) as e:
                self._error(409, str(e))
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
                self._error(500, f"Something went wrong: {e}"[:200])

    return Handler


# --------------------------------------------------------------------------- this computer as the server

class Server(ThreadingHTTPServer):
    """HTTPS on this computer only (127.0.0.1), TLS 1.3: your Worker's requests come in through RelayClient.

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
        super().__init__(("127.0.0.1", port), handler, bind_and_activate=False)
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
    """{"url": your Worker's address or "", "secret": what it and this computer share or "",
    "plan": "free" or "paid" (your Cloudflare Workers plan), "account": your Cloudflare account's id or ""}."""
    d = _read_json(RELAY)
    return {"url": d.get("url") or "", "secret": d.get("secret") or "",
            "plan": d.get("plan") if d.get("plan") in usage.PLANS else "free", "account": d.get("account") or ""}


def set_relay_plan(plan):
    """Which Cloudflare Workers plan you're on: it decides what the usage is measured against."""
    if plan not in usage.PLANS:
        raise Problem("No such plan")
    d = _read_json(RELAY)
    d["plan"] = plan
    _write_json(RELAY, d)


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


WRANGLER = "wrangler@4"
ANSI_CODES = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


IN_SERVICE = False          # serve() says so: this is the background service, not the app


def wrangler_runner():
    """A function that runs Cloudflare's own tool: run(*args, stdin=None, timeout=300) -> (exit code, what
    it printed).  Raises Problem if Node.js isn't there."""
    # Apps opened from the app grid may not have ~/.local/bin and the like on their PATH: look there too.
    home = os.path.expanduser("~")
    extra = [os.path.join(home, d) for d in (".local/bin", "bin", ".volta/bin", ".npm-global/bin")] + \
        sorted(glob.glob(os.path.join(home, ".nvm/versions/node/*/bin")))[-1:] + ["/usr/local/bin"]
    path = os.pathsep.join([os.environ.get("PATH", "")] + extra)
    npx = shutil.which("npx", path=path)
    if not npx:
        raise Problem("Install Node.js first (it runs Cloudflare's own tool), then press Set Up again.")
    work = os.path.join(REMOTE_DIR, "worker")           # wrangler writes its state next to the code
    os.makedirs(work, mode=0o700, exist_ok=True)
    for name in ("worker.js", "wrangler.toml"):
        shutil.copyfile(os.path.join(HERE, "relay", name), os.path.join(work, name))
    env = dict(os.environ, NO_COLOR="1", FORCE_COLOR="0", WRANGLER_SEND_METRICS="false",
               PATH=os.pathsep.join([os.path.dirname(npx), path]))    # npx starts `node` from the PATH
    # Inside the service (little memory allowed, on purpose) Node gets a scope of its own.
    scope = ["systemd-run", "--user", "--scope", "--quiet", "--collect"] \
        if IN_SERVICE and shutil.which("systemd-run") else []

    def run(*args, stdin=None, timeout=300):
        try:
            r = subprocess.run([*scope, npx, "-y", WRANGLER, *args], cwd=work, env=env, input=stdin, text=True,
                               capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise Problem("Cloudflare took too long. Press Set Up again.") from e
        return r.returncode, ANSI_CODES.sub("", (r.stdout or "") + (r.stderr or ""))
    run.env = env
    return run


def cloudflare_setup(progress=lambda text: None):
    """One click: sign in to Cloudflare (in the browser, if not signed in yet), deploy relay/ to your account
    as the Worker "ideas-relay", give it this computer's secret, and remember its address.  progress(text)
    hears each step.  Returns the Worker's address; raises Problem with what to do if a step fails."""
    wrangler = wrangler_runner()
    env = wrangler.env

    def why(out):
        lines = [ln.strip(" ▲✘[]") for ln in out.splitlines() if ln.strip() and not ln.startswith(("npm ", " ⛅", "─"))]
        return (lines[-1] if lines else "no answer")[:300]

    progress("Checking your Cloudflare sign-in…")
    code, out = wrangler("whoami", timeout=180)
    if code or "not authenticated" in out.lower():
        progress("Sign in to Cloudflare in your browser, then come back here…")
        code, out = wrangler("login", timeout=600)
        if code:
            raise Problem(f"Signing in to Cloudflare didn't finish ({why(out)}). Press Set Up again.")
        code, out = wrangler("whoami", timeout=180)
    accounts = list(dict.fromkeys(re.findall(r"\b[0-9a-f]{32}\b", out)))
    if accounts:
        env["CLOUDFLARE_ACCOUNT_ID"] = accounts[0]      # more than one: the first, wrangler can't ask here
        d = _read_json(RELAY)
        d["account"] = accounts[0]                      # whose usage to ask Cloudflare about
        _write_json(RELAY, d)

    progress("Putting your Worker on Cloudflare…")
    code, out = wrangler("deploy")
    if code:
        if "workers.dev" in out and "subdomain" in out.lower():
            raise Problem("Pick your free workers.dev subdomain first: dash.cloudflare.com → Workers & Pages "
                          "(it asks the first time). Then press Set Up again.")
        raise Problem(f"Cloudflare didn't take the Worker: {why(out)}")
    found = re.findall(r"https://[A-Za-z0-9.-]+\.workers\.dev", out)
    if not found:
        raise Problem("The Worker is on Cloudflare, but its address didn't show up. Turn on its workers.dev "
                      "route in the Cloudflare dashboard, then press Set Up again.")
    url = found[-1]

    progress("Giving it this computer's secret…")
    code, out = wrangler("secret", "put", "IDEAS_SECRET", stdin=relay_secret() + "\n")
    if code:
        raise Problem(f"Cloudflare didn't take the secret: {why(out)}")
    progress("Connecting…")
    return set_relay_url(url)


def cloudflare_credentials():
    """(token, account id) to ask Cloudflare about your usage: the sign-in that Set Up made, as its own
    tool hands it out.  Raises usage.Problem when there isn't one."""
    try:
        run = wrangler_runner()
        code, out = run("whoami", timeout=180)      # this also renews the sign-in when it has run out
        if code or "not authenticated" in out.lower():
            raise Problem("not signed in to Cloudflare on this computer")
        account = relay_settings()["account"]
        if not account:
            accounts = list(dict.fromkeys(re.findall(r"\b[0-9a-f]{32}\b", out)))
            if not accounts:
                raise Problem("Cloudflare didn't say which account this is")
            account = accounts[0]
            d = _read_json(RELAY)
            d["account"] = account
            _write_json(RELAY, d)
        code, out = run("auth", "token", "--json", timeout=180)
        found = re.search(r'"token"\s*:\s*"([^"\\]+)"', out)
        if code or not found:
            raise Problem("Cloudflare's tool didn't hand out the sign-in")
        return found.group(1), account
    except (Problem, OSError) as e:
        raise usage.Problem(str(e)) from e


def usage_report(fresh=usage.FRESH):
    """How much of your Cloudflare plan is used (see ideas_usage.report), or None before Set Up.
    Cloudflare is asked for its own figure, in the background, when the one at hand is older than `fresh`
    seconds (asking starts Cloudflare's tool, so not too often)."""
    cf = relay_settings()
    if not cf["url"]:
        return None
    if usage.due(REMOTE_DIR, cf["plan"], fresh) and not cf["url"].startswith("http://"):
        threading.Thread(target=usage.refresh, args=(REMOTE_DIR, cf["plan"], cloudflare_credentials),
                         daemon=True).start()
    return usage.report(REMOTE_DIR, cf["plan"])


class RelayClient(threading.Thread):
    """Keeps one WebSocket open to your Worker and answers what it passes down: each request goes to this
    computer's own server, exactly as if the phone had come straight here.  Standard library only."""

    GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    KEEP = ("authorization", "content-type", "origin", "accept", "user-agent", "if-none-match", "host")
    DROP = ("connection", "keep-alive", "transfer-encoding", "content-length", "server", "date")

    def __init__(self, url, secret, port, changed, count=lambda **what: None):
        super().__init__(daemon=True)
        self.url, self.secret, self.port, self.changed = url, secret, port, changed
        self.count = count          # count(requests=…, messages=…): what this costs of your Cloudflare plan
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
            self.count(requests=1)                  # connecting is a request to the Worker too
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
                    self.count(requests=1)
                    threading.Thread(target=self._answer, args=(m,), daemon=True).start()
        finally:
            with contextlib.suppress(OSError):
                self.sock.close()

    def _ping(self):
        sock = self.sock
        while not self.stopping.wait(30) and self.sock is sock:
            try:
                self._send(1, b'{"t":"ping"}')
                self.count(messages=1)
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
            self.count(messages=1)


def serve(data_file):
    global IN_SERVICE
    IN_SERVICE = True
    st = {"running": True, "pid": os.getpid(), "url": None, "phase": "starting", "error": "", "note": "",
          "started": time.time()}

    def save(**changes):
        st.update(changes)
        _write_json(STATUS, st)
    save()
    ensure_tmux_conf()
    try:
        cert, key, _fingerprint = ensure_certificate()
        context = tls_context(cert, key)
        forget_certificate_devices()
        handler = make_handler(data_file, Devices())
        port = int(_read_json(CONFIG).get("port") or PORT)
        try:
            server = Server(port, handler, context)
        except OSError:
            server = Server(0, handler, context)
            port = server.server_address[1]
            update_config(lambda c: c.__setitem__("port", port))
    except (Problem, OSError, ssl.SSLError) as e:
        save(running=False, phase="", error=str(e))
        return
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
    cf = relay_settings()
    relay = None
    counter = usage.Counter(REMOTE_DIR)
    counter.keep(stopping)
    if cf["url"] and cf["secret"]:
        relay = RelayClient(cf["url"], cf["secret"], port, wake.set, counter.add)
        relay.start()
    try:
        while not stopping.is_set():
            if not relay:
                save(url=None, phase="ready", error="", note="Set up Cloudflare first.")
            elif relay.state == "connected":
                save(url=cf["url"], phase="ready", error="", note="")
            else:
                save(url=None, phase="ready", error="", note=relay.error or "Connecting to your Cloudflare Worker…")
            wake.wait(60)
            wake.clear()
    finally:
        if relay:
            relay.stop()
        counter.flush()
        server.shutdown()
        server.server_close()
        save(running=False, url=None, phase="")


def main():
    opts = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    if "--serve" in sys.argv:
        data = opts.get("data") or os.path.join(DATA_HOME, "ideas", "data.json")
        serve(data)
        return
    print(json.dumps(status()))


if __name__ == "__main__":
    main()
