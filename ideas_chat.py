"""Claude Code conversations as a chat, for Remote Access (ideas_remote).

Claude Code writes every conversation to a file as it goes (~/.claude/projects/<folder>/<id>.jsonl) and
keeps a small file for each running session (~/.claude/sessions/<pid>.json).  From those this reads what
was said, the conversation's title, and whether Claude is working or waiting for you: no screen needed.

It can also type into a Claude Code that runs in an ordinary terminal window, so the phone continues the
very session that's open on the computer: the keys go into that window, as if typed there.  That works
by borrowing the window's end of the terminal from the terminal app (pidfd_getfd), which Linux allows a
program to do to another program of the same user unless ptrace is restricted; where it is, can_type()
says no and the phone offers to move the session instead.
"""

import ctypes
import datetime as dt
import json
import os
import re
import secrets
import threading
import time

CLAUDE_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
KEEP = 400                  # messages kept per conversation (the newest)
MAX_TEXT = 6000             # characters of one message sent to the phone
PAGE = 60                   # messages per answer
PAGE_BYTES = 120 * 1024

# What an escape key is, typed into a terminal.
KEY_BYTES = {"enter": b"\r", "esc": b"\x1b", "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C",
             "left": b"\x1b[D", "tab": b"\t", "shift-tab": b"\x1b[Z", "backspace": b"\x7f", "ctrl-c": b"\x03",
             "space": b" ", "pageup": b"\x1b[5~", "pagedown": b"\x1b[6~", "y": b"y", "n": b"n",
             **{str(i): str(i).encode() for i in range(1, 10)}}


# --------------------------------------------------------------------------- which conversation

def session_info(pid):
    """What Claude Code says about the session running as `pid` ({} if it keeps no file for it)."""
    try:
        with open(os.path.join(CLAUDE_DIR, "sessions", f"{int(pid)}.json"), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict) or d.get("pid") != int(pid):
        return {}
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", d.get("sessionId") or ""):
        return {}
    return d


def transcript_path(info):
    """Where Claude Code keeps this conversation.  A new one has no file until its first message: it gets
    the path the file will have, so it reads as a conversation with nothing said yet."""
    sid, cwd = info.get("sessionId"), info.get("cwd") or ""
    if not sid:
        return None
    usual = os.path.join(CLAUDE_DIR, "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd), sid + ".jsonl")
    if os.path.exists(usual):
        return usual
    try:
        for d in os.listdir(os.path.join(CLAUDE_DIR, "projects")):
            path = os.path.join(CLAUDE_DIR, "projects", d, sid + ".jsonl")
            if os.path.exists(path):
                return path
    except OSError:
        pass
    return usual


# --------------------------------------------------------------------------- reading it

WANTED = (b"user", b"assistant", b"system", b"attachment", b"ai-title", b"custom-title", b"summary")
STDOUT = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.S)
ANSI = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]")
MODELS = ("fable", "opus", "sonnet", "haiku")       # what "/model <name>" takes
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # what "/effort <level>" takes
NOT_TYPED = re.compile(r"^\s*<(task-notification|local-command-|system-reminder|command-message|bash-|user-prompt-"
                       r"submit-hook)|^\s*This session is being continued from a previous conversation|"
                       r"^\s*\[Request interrupted|^\s*Caveat: The messages below", re.I)
UPLOAD = re.compile(r"\S*/phone-\d{8}-\d{6}-[0-9a-f]{6}\.jpg\s*")     # an image the phone sent, as typed in
COMMAND = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)


def _clip(text, n=MAX_TEXT):
    text = text.strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def tool_line(name, a):
    """A tool call in a few words: ("Bash", "List files in the current directory")."""
    a = a if isinstance(a, dict) else {}

    def base(key):
        return os.path.basename(str(a.get(key) or "").rstrip("/")) or str(a.get(key) or "")
    if name == "Bash":
        return "Ran", _clip(str(a.get("description") or a.get("command") or ""), 160)
    if name in ("Read", "NotebookRead"):
        return "Read", base("file_path")
    if name in ("Edit", "MultiEdit", "NotebookEdit"):
        return "Edited", base("file_path") or base("notebook_path")
    if name == "Write":
        return "Wrote", base("file_path")
    if name in ("Grep", "Glob"):
        return "Searched", _clip(str(a.get("pattern") or ""), 100)
    if name in ("Task", "Agent"):
        return "Agent", _clip(str(a.get("description") or ""), 120)
    if name in ("WebFetch", "WebSearch"):
        return "Web", _clip(str(a.get("url") or a.get("query") or ""), 120)
    if name == "TodoWrite":
        todo = [t for t in a.get("todos") or () if isinstance(t, dict)]
        doing = next((t.get("content") for t in todo if t.get("status") == "in_progress"), None)
        return "Plan", _clip(doing or f"{len(todo)} steps", 120)
    if name == "AskUserQuestion":
        qs = [q.get("question") or "" for q in a.get("questions") or () if isinstance(q, dict)]
        return "Asks", _clip(" · ".join(qs), 300)
    if name == "ExitPlanMode":
        return "Plan", "Ready: waiting for your OK"
    short = name.split("__")[-1] if name.startswith("mcp__") else name
    hint = next((str(v) for v in a.values() if isinstance(v, str) and v.strip()), "")
    return short, _clip(hint, 100)


# What an agent is doing, in one word, for the eyes on its tile on the phone (remote_web/app.js: LOOKS).
_SKIP = {"cd", "echo", "export", "source", ".", "set", "pwd", "true", "unset", "printf", "pushd", "popd"}
_WRAP = {"sudo", "time", "nohup", "setsid", "env", "command", "exec", "npx", "bunx", "pnpx", "xvfb-run", "nice"}
_BY_NAME = {
    "test": "pytest jest vitest tox rspec phpunit ctest playwright nosetests",
    "build": "make cmake ninja meson gradle gradlew mvn gcc g++ clang cc rustc javac webpack rollup esbuild",
    "types": "tsc mypy pyright",
    "lint": "eslint flake8 pylint shellcheck clippy stylelint",
    "format": "prettier black gofmt rustfmt isort",
    "delete": "rm rmdir shred unlink",
    "kill": "kill pkill killall",
    "list": "ls find tree fd du stat wc file which locate",
    "read": "cat head tail less bat sed awk jq cut sort uniq diff",
    "search": "grep rg ag ack",
    "net": "curl wget ping dig nslookup nc http ssh telnet",
    "push": "scp rsync",
    "ship": "docker podman kubectl helm docker-compose wrangler terraform vercel fly flyctl",
    "wait": "sleep wait",
    "watch": "watch",
    "inspect": "systemctl journalctl ps top htop pgrep df free uname lsblk dmesg id whoami date lsof ss ip",
    "tidy": "mv cp mkdir touch chmod chown ln tar zip unzip gzip gunzip",
    "db": "psql sqlite3 mysql mongosh redis-cli",
    "install": "pip pip3 dnf apt apt-get yum brew flatpak pacman conda",
    "serve": "uvicorn gunicorn flask vite next nodemon",
}
_NAMED = {name: act for act, names in _BY_NAME.items() for name in names.split()}
_GIT = {"status": "gitlook", "diff": "gitlook", "log": "gitlook", "show": "gitlook", "blame": "gitlook",
        "branch": "gitlook", "remote": "gitlook", "ls-files": "gitlook", "describe": "gitlook",
        "commit": "commit", "add": "commit", "push": "push", "pull": "pull", "fetch": "pull", "clone": "pull",
        "clean": "delete"}
_SCRIPTS = (("test", "test"), ("build", "build"), ("dev", "serve"), ("start", "serve"), ("serve", "serve"),
            ("preview", "serve"), ("lint", "lint"), ("format", "format"), ("fmt", "format"), ("type", "types"),
            ("check", "lint"))
RISKY = {"delete", "kill", "push", "install", "ship", "db"}       # worth a worried look when it asks first


def _one_command(part):
    words = part.split("|")[0].split()
    while words and (words[0] in _WRAP or re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]) or words[0].startswith("-")
                     or words[0].isdigit()):
        words.pop(0)
    if words[:1] == ["timeout"] or words[:2] in (["uv", "run"], ["poetry", "run"]):
        return _one_command(" ".join(words[2:]))
    if not words or words[0] in _SKIP:
        return ""
    w, rest = os.path.basename(words[0]), words[1:]
    sub = next((x for x in rest if not x.startswith("-")), "")
    if w == "git":
        for flag in ("-c", "-C"):               # git -c user.name=… commit: the option's value isn't the command
            while flag in rest:
                del rest[rest.index(flag):rest.index(flag) + 2]
        return _GIT.get(next((x for x in rest if not x.startswith("-")), ""), "git")
    if w == "gh":
        return "push" if sub in ("pr", "release") and "create" in rest else "pull" if "clone" in rest else "gitlook"
    if w in ("npm", "yarn", "pnpm", "bun") and sub in ("install", "i", "ci", "add", "update", "upgrade"):
        return "install"
    if w in ("npm", "yarn", "pnpm", "bun"):
        script = next((x for x in rest if not x.startswith("-") and x != "run"), "")
        return next((act for key, act in _SCRIPTS if key in script), "run")
    if w in ("cargo", "go"):
        return {"test": "test", "build": "build", "check": "build", "install": "install", "add": "install",
                "get": "install", "clippy": "lint", "vet": "lint", "fmt": "format"}.get(sub, "run")
    if w in ("make", "ninja", "meson", "gradle", "gradlew", "mvn") and any(x in ("test", "check") for x in rest):
        return "test"
    if w in ("uv", "poetry"):
        return "install" if sub in ("pip", "sync", "add", "install", "lock") else "run"
    if w == "ruff":
        return "format" if sub == "format" else "lint"
    if w == "tail" and any(x.startswith("-") and "f" in x for x in rest):
        return "watch"
    if w in ("pip", "pip3", "dnf", "apt", "apt-get", "yum", "brew", "flatpak", "pacman", "conda") and not (
            {"install", "add", "update", "upgrade", "remove", "uninstall"} & set(rest)):
        return "inspect"
    if w in _NAMED:
        return _NAMED[w]
    if re.fullmatch(r"python[\d.]*|node|deno|ruby|php|java|bash|sh|zsh", w):
        text = " ".join(rest)
        if re.search(r"-m (pytest|unittest)|\btest", text):
            return "test"
        if "-m pip" in text:
            return "install"
        if "http.server" in text:
            return "serve"
        if "py_compile" in text or "--check" in rest:
            return "lint"
    return "run"


def bash_act(command):
    """What a shell command is for, in one word: "npm test" -> "test", "git push" -> "push"."""
    for part in re.split(r"&&|\|\||;|\n", str(command or "")[:2000]):
        act = _one_command(part.strip())
        if act:
            return act
    return "run"


def tool_act(name, a):
    """What a tool call is, in one word: ("Read", {...}) -> "read"."""
    a = a if isinstance(a, dict) else {}
    if name == "Bash":
        return bash_act(a.get("command"))
    if name in ("Read", "NotebookRead"):
        path = str(a.get("file_path") or "").lower()
        return "look" if path.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf")) else "read"
    if name.startswith("mcp__"):
        return "plug"
    return {"Edit": "edit", "MultiEdit": "edit", "NotebookEdit": "edit", "Write": "write", "Grep": "search",
            "Glob": "list", "ToolSearch": "list", "WebSearch": "websearch", "WebFetch": "webread",
            "Task": "delegate", "Agent": "delegate", "TodoWrite": "plan", "EnterPlanMode": "plan",
            "ExitPlanMode": "planready", "AskUserQuestion": "question", "Skill": "skill",
            "BashOutput": "watch", "TaskOutput": "watch", "Monitor": "watch", "KillShell": "kill",
            "TaskStop": "kill", "ScheduleWakeup": "wait"}.get(name, "run")


def _ago(stamp):
    """Seconds since a transcript's time ("2026-12-03T11:38:27", UTC); 0 when there's no telling."""
    try:
        then = dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return 0
    return max(0, time.time() - then.timestamp())


class Transcript:
    """One conversation file, read a bit further each time it's asked about."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self._reset()

    def _reset(self):
        self.offset, self.ino = 0, None
        self.messages = []          # {"n", "role": user/assistant/tool/note, "text", "time", ...}
        self.n = 0
        self.ai_title = self.custom_title = self.first = ""
        self.model = self.effort = ""       # as of Claude's last answer (or the last /model, /effort)
        self.open_tools = {}        # tool_use id -> its message, until its result arrives
        self.used = time.time()

    def _add(self, role, text, when, **more):
        self.n += 1
        m = dict({"n": self.n, "role": role, "text": text, "time": (when or "")[:19]}, **more)
        self.messages.append(m)
        if len(self.messages) > KEEP:
            del self.messages[:len(self.messages) - KEEP]
        return m

    def _user(self, d):
        content = d.get("message", {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
        texts, images = [], 0
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":
                m = self.open_tools.pop(b.get("tool_use_id"), None)
                if m is not None and b.get("is_error"):
                    m["failed"] = True
            elif b.get("type") == "image":
                images += 1
            elif b.get("type") == "text" and not d.get("isMeta"):
                texts.append(b.get("text") or "")
        text = "\n".join(texts).strip()
        out = STDOUT.search(text)
        if out:                                 # what a command like /model answered
            said = " ".join(ANSI.sub("", out.group(1)).replace("`", "").split())
            m = re.search(r"Set model to (.+?)(?: and | \(|$)", said)
            if m:
                self.model = m.group(1).strip()
            m = re.search(r"effort(?: level)?(?: to|:)\s*(\w+)", said, re.I)
            if m and m.group(1).lower() in EFFORTS + ("auto",):
                self.effort = m.group(1).lower()
            if said and len(said) < 240:
                self._add("note", said, d.get("timestamp"))
            return
        cmd = COMMAND.search(text)
        if cmd:
            self._add("note", (cmd.group(1) + " " + (cmd.group(2) or "")).strip(), d.get("timestamp"))
            return
        if NOT_TYPED.search(text):
            return
        text, typed = UPLOAD.subn("", text)
        images += typed
        text = re.sub(r"\[Image #\d+\]\s*", "", text).strip()
        if not text and not images:
            return
        if text and not self.first:
            self.first = " ".join(text.split())[:80]
        self._add("user", _clip(text), d.get("timestamp"), **({"images": images} if images else {}))

    def _assistant(self, d):
        model = str(d.get("message", {}).get("model") or "")
        if model.startswith("claude-"):         # "claude-fable-5-2" -> "Fable 5.2"
            parts = model[7:].split("-")
            self.model = parts[0].capitalize() + (" " + ".".join(parts[1:3]) if parts[1:] else "")
        if d.get("effort"):
            self.effort = str(d["effort"])
        for b in d.get("message", {}).get("content") or ():
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and (b.get("text") or "").strip():
                self._add("note" if d.get("isApiErrorMessage") else "assistant", _clip(b["text"]), d.get("timestamp"))
            elif b.get("type") == "tool_use":
                verb, what = tool_line(b.get("name") or "", b.get("input"))
                m = self._add("tool", what, d.get("timestamp"), verb=verb,
                              act=tool_act(b.get("name") or "", b.get("input")))
                if b.get("name") in ("AskUserQuestion", "ExitPlanMode"):
                    m["ask"] = True
                    if b.get("name") == "AskUserQuestion":
                        q = next((q for q in (b.get("input") or {}).get("questions") or () if isinstance(q, dict)), {})
                        m["options"] = [str(o.get("label") or "")[:80] for o in q.get("options") or ()
                                        if isinstance(o, dict)][:6]
                if b.get("id"):
                    self.open_tools[b["id"]] = m
                    if len(self.open_tools) > 200:
                        self.open_tools.pop(next(iter(self.open_tools)))

    def _line(self, line):
        if line.startswith(b'{"type":"') and line[9:40].split(b'"', 1)[0] not in WANTED:
            return                              # the big bookkeeping records: not worth parsing
        try:
            d = json.loads(line)
        except ValueError:
            return
        if not isinstance(d, dict) or d.get("isSidechain"):
            return
        kind = d.get("type")
        if kind == "ai-title":
            self.ai_title = str(d.get("aiTitle") or "")[:120]
        elif kind == "custom-title":
            self.custom_title = str(d.get("customTitle") or "")[:120]
        elif kind == "summary" and not self.ai_title:
            self.ai_title = str(d.get("summary") or "")[:120]
        elif kind == "user":
            self._user(d)
        elif kind == "assistant":
            self._assistant(d)
        elif kind == "attachment":              # something you typed while Claude was busy
            a = d.get("attachment")
            if isinstance(a, dict) and a.get("type") == "queued_command":
                p = a.get("prompt")
                self._user({"message": {"content": p if isinstance(p, (str, list)) else ""},
                            "timestamp": d.get("timestamp")})
        elif kind == "system" and d.get("subtype") == "compact_boundary":
            self._add("note", "Earlier messages were summarised to make room", d.get("timestamp"))

    def update(self):
        with self.lock:
            self.used = time.time()
            try:
                st = os.stat(self.path)
            except OSError:
                return self
            if st.st_ino != self.ino or st.st_size < self.offset:
                self._reset()
                self.ino = st.st_ino
            if st.st_size == self.offset:
                return self
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                while True:
                    line = f.readline()
                    if not line.endswith(b"\n"):        # a line still being written: next time
                        break
                    self.offset += len(line)
                    self._line(line)
            return self

    @property
    def title(self):
        return self.custom_title or self.ai_title or self.first

    @property
    def last(self):
        """The newest thing said, for the list of sessions."""
        for m in reversed(self.messages):
            if m["role"] in ("assistant", "user") and m["text"]:
                return ("You: " if m["role"] == "user" else "") + " ".join(m["text"].split())[:140]
        return ""

    def doing(self, state):
        """What it's up to right now, for its tile on the phone: {"act": one word (see tool_act; also think,
        say, dizzy, oops, ask, ask-risky, ask-question, ask-plan, done, rest, asleep, new), "what": the file
        or command, "long": 0, or 1 / 2 when it's been at it (or waiting for you) a long while}."""
        with self.lock:
            msgs = list(self.messages[-40:])
            waiting = self.waiting_on()
        last = msgs[-1] if msgs else None
        if state == "asking":
            act = (waiting or {}).get("act") or ""
            kind = ("ask-plan" if act == "planready" else "ask-question" if (waiting or {}).get("ask")
                    else "ask-risky" if act in RISKY else "ask")
            waited = _ago(last["time"]) if last else 0
            return {"act": kind, "what": "", "long": 2 if waited > 1800 else 1 if waited > 300 else 0}
        if state == "working":
            asked = next((m for m in reversed(msgs) if m["role"] == "user"), None)
            at_it = _ago(asked["time"]) if asked else 0
            out = {"act": "think", "what": "", "long": 2 if at_it > 2700 else 1 if at_it > 900 else 0}
            if last is None or last["role"] == "user":
                return out
            if last["role"] == "assistant":
                out["act"] = "say"
            elif last["role"] == "note":
                out["act"] = "dizzy" if "summarised" in last["text"] else "think"
            elif last["role"] == "tool":
                out.update(act="oops" if last.get("failed") else last.get("act") or "run",
                           what=last["text"][:60] if last.get("verb") in ("Read", "Edited", "Wrote") else "")
            return out
        if last is None:
            return {"act": "new", "what": "", "long": 0}
        try:
            quiet = time.time() - os.path.getmtime(self.path)
        except OSError:
            quiet = 0
        return {"act": "done" if quiet < 180 else "asleep" if quiet > 2700 else "rest", "what": "", "long": 0}

    def waiting_on(self):
        """The tool call Claude may be waiting for your OK on: the newest one with no result yet."""
        if not self.open_tools:
            return None
        m = list(self.open_tools.values())[-1]
        return m if self.messages and m["n"] >= self.messages[-1]["n"] - 3 else None

    def page(self, since=0, before=0):
        """Messages newer than `since` (or the newest ones), or the ones just before `before`."""
        with self.lock:
            pool = [m for m in self.messages if m["n"] > since and (not before or m["n"] < before)]
            out, size = [], 0
            for m in reversed(pool):
                size += len(m["text"].encode()) + 80
                if out and (len(out) >= PAGE or size > PAGE_BYTES):
                    break
                out.append(m)
            out.reverse()
            first = self.messages[0]["n"] if self.messages else 0
            return {"messages": out, "last": self.n, "more": bool(out) and out[0]["n"] > first,
                    "reset": bool(since) and since > self.n, "model": self.model, "effort": self.effort,
                    "models": MODELS, "efforts": EFFORTS}


_transcripts, _tlock = {}, threading.Lock()


def transcript(pid):
    """The conversation of the Claude Code running as `pid`, read up to now; None if there's no telling."""
    info = session_info(pid)
    path = transcript_path(info)
    if not path:
        return None, info
    with _tlock:
        t = _transcripts.get(path)
        if t is None:
            t = _transcripts[path] = Transcript(path)
            if len(_transcripts) > 16:
                oldest = min(_transcripts, key=lambda p: _transcripts[p].used)
                if oldest != path:
                    del _transcripts[oldest]
    return t.update(), info


def state(info, t=None):
    """"working", "asking" or "idle", as Claude Code itself reports it (older versions: a guess)."""
    status = info.get("status")
    if info.get("waitingFor") or status in ("waiting", "blocked", "needs_input"):
        return "asking"
    if status == "busy":
        return "working"
    if status:
        return "idle"
    if t is not None:
        try:
            if time.time() - os.path.getmtime(t.path) < 6:
                return "working"
        except OSError:
            pass
        if t.waiting_on():
            return "asking"
    return "idle"


# --------------------------------------------------------------------------- typing into a terminal window

def _tty_index(pid):
    """Which pseudo-terminal `pid` reads its keys from (the N of /dev/pts/N), or None."""
    try:
        m = re.fullmatch(r"/dev/pts/(\d+)", os.readlink(f"/proc/{int(pid)}/fd/0"))
    except OSError:
        return None
    return int(m.group(1)) if m else None


def _master(index):
    """(pid, fd) of the program holding the other end of /dev/pts/<index>: the terminal app."""
    me = os.getuid()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != me:
                continue
            for fd in os.listdir(f"/proc/{d}/fd"):
                try:
                    if not os.readlink(f"/proc/{d}/fd/{fd}").startswith("/dev/pt"):
                        continue
                    with open(f"/proc/{d}/fdinfo/{fd}") as f:
                        m = re.search(r"^tty-index:\s*(\d+)", f.read(), re.M)
                except OSError:
                    continue
                if m and int(m.group(1)) == index:
                    return int(d), int(fd)
        except OSError:
            continue
    return None


_libc = None
_holders = {}       # tty index -> ((pid, fd), when found)


def _borrow(index):
    """Our own handle on the terminal app's end of /dev/pts/<index>, or None if Linux won't allow it."""
    global _libc
    hit, when = _holders.get(index, (None, 0))
    if not hit or time.time() - when > 20:
        hit = _master(index)
        _holders[index] = (hit, time.time())
    if not hit or not hasattr(os, "pidfd_open"):
        return None
    try:
        pidfd = os.pidfd_open(hit[0])
    except OSError:
        _holders.pop(index, None)
        return None
    try:
        if _libc is None:
            _libc = ctypes.CDLL(None, use_errno=True)
        fd = _libc.syscall(438, pidfd, hit[1], 0)          # pidfd_getfd
    finally:
        os.close(pidfd)
    if fd < 0:
        return None
    try:                                    # make sure it's still that terminal (fd numbers get reused)
        with open(f"/proc/self/fdinfo/{fd}") as f:
            m = re.search(r"^tty-index:\s*(\d+)", f.read(), re.M)
    except OSError:
        m = None
    if not m or int(m.group(1)) != index:
        os.close(fd)
        _holders.pop(index, None)
        return None
    return fd


_can = {}


def can_type(pid):
    """True if keys can be typed into the terminal window `pid` runs in."""
    index = _tty_index(pid)
    if index is None:
        return False
    ok, when = _can.get(index, (False, 0))
    if time.time() - when > 30:
        fd = _borrow(index)
        ok = fd is not None
        if ok:
            os.close(fd)
        _can[index] = (ok, time.time())
        if len(_can) > 64:
            _can.pop(next(iter(_can)))
    return ok


def _write(pid, chunks):
    index = _tty_index(pid)
    fd = _borrow(index) if index is not None else None
    if fd is None:
        raise OSError("That terminal window can't be typed into from here")
    try:
        for i, data in enumerate(chunks):
            if i:
                time.sleep(0.3)             # let the agent take the text in before Enter sends it
            while data:
                data = data[os.write(fd, data[:1024]):]
    finally:
        os.close(fd)


def paste(text):
    """`text` as a paste (so a newline in it doesn't send early), for an app that asked for marked pastes."""
    return b"\x1b[200~" + text.replace("\x1b", "").encode() + b"\x1b[201~"


def type_text(pid, text, enter=True, pasted=()):
    """Type `text` into the terminal `pid` runs in; `pasted`: things to paste first (image paths)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    chunks = [paste(p) + b" " for p in pasted]
    if "\n" in text:
        chunks.append(paste(text))
    elif text:
        chunks.append(text.replace("\x1b", "").encode())
    if enter:
        chunks.append(b"\r")
    _write(pid, chunks)


def type_key(pid, key):
    _write(pid, [KEY_BYTES[key]])


# --------------------------------------------------------------------------- images sent from the phone

def save_upload(folder, data):
    """Keep an image the phone sent (JPEG bytes) where the agent can open it; returns its path."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    now = time.time()
    for name in os.listdir(folder):             # a week is plenty: the agent reads it when it's sent
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > 7 * 86400:
                os.remove(path)
        except OSError:
            pass
    path = os.path.join(folder, time.strftime("phone-%Y%m%d-%H%M%S-") + secrets.token_hex(3) + ".jpg")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path
