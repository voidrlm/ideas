"""The coding agents Ideas can start (Claude Code, Codex, OpenRouter, OpenCode): finding them and
building their command lines.  No GTK in here: the Remote Access service uses it too."""

import glob
import json
import os
import shlex
import shutil
import subprocess


# The coding agents a to-do can be sent to.  Each runs in a terminal in the list's folder.
AGENTS = {
    "claude": {"name": "Claude Code", "icon": "claude-symbolic", "color": "#d97757"},
    "codex": {"name": "Codex", "icon": "codex-symbolic", "color": "#10a37f"},
    # Claude Code, with OpenRouter as the model provider (any OpenRouter model: IDEAS_OPENROUTER_MODEL)
    "openrouter": {"name": "OpenRouter", "icon": "openrouter-symbolic", "color": "#6467f2"},
}
OPENROUTER_URL = "https://openrouter.ai/api"

# What the header buttons can open in a list's folder: the agents above, plus ones that to-dos
# can't be sent to (yet).  In the order the buttons are shown.
LAUNCHERS = {
    "claude": AGENTS["claude"],
    "opencode": {"name": "OpenCode", "icon": "opencode-symbolic", "color": None},
    "codex": AGENTS["codex"],
    "openrouter": AGENTS["openrouter"],
}


def find_program(name, extra=()):
    """A program on PATH or in the usual per-user install places (apps started from the desktop
    often don't have ~/.local/bin and friends on PATH)."""
    home = os.path.expanduser("~")
    places = [shutil.which(name), *extra,
              *(os.path.join(home, d, name) for d in (".local/bin", ".npm-global/bin", ".bun/bin", ".volta/bin",
                                                      ".cargo/bin", "bin")),
              *sorted(glob.glob(os.path.join(home, ".nvm/versions/node/*/bin", name)), reverse=True),
              os.path.join("/usr/local/bin", name)]
    return next((p for p in places if p and os.access(p, os.X_OK)), None)


def find_claude():
    return find_program("claude", [os.path.expanduser("~/.claude/local/claude")])


def find_codex():
    return find_program("codex")


def find_opencode():
    return find_program("opencode", [os.path.expanduser("~/.opencode/bin/opencode")])


def detect_launchers(agents):
    """{launcher: program path} for what can be opened in a folder.  agents: detect_agents()."""
    found = dict(agents)
    opencode = find_opencode()
    if opencode:
        found["opencode"] = opencode
    return {key: found[key] for key in LAUNCHERS if key in found}


def login_shell_facts():
    """What a login shell knows that the desktop may not: where codex is, and whether an
    OpenRouter key is set (only whether: the key itself isn't read here).  Slow-ish: run it in the background."""
    try:
        r = subprocess.run(["bash", "-lc", 'command -v codex; echo "--"; [ -n "$OPENROUTER_API_KEY" ] && echo key'],
                           capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        before, _, after = r.stdout.partition("--")
        codex = before.strip().splitlines()[-1] if before.strip() else None
        return {"codex": codex if codex and os.access(codex, os.X_OK) else None, "openrouter_key": "key" in after}
    except Exception:
        return {"codex": None, "openrouter_key": False}


def detect_agents(shell=None):
    """{agent: program path} for the agents that can be used.  shell: login_shell_facts(), if known."""
    shell = shell or {}
    found = {}
    claude = find_claude()
    if claude:
        found["claude"] = claude
    codex = find_codex() or shell.get("codex")
    if codex:
        found["codex"] = codex
    if claude and (os.environ.get("OPENROUTER_API_KEY") or shell.get("openrouter_key")):
        found["openrouter"] = claude
    return found


# How to run a command in a new window, per terminal.  The command itself cds into the
# folder, so terminals without a working-directory option work too.
TERMINALS = [
    ("ptyxis", ["--new-window", "--"]),
    ("gnome-terminal", ["--"]),
    ("kgx", ["--"]),
    ("kitty", []),
    ("foot", []),
    ("wezterm", ["start", "--"]),
    ("alacritty", ["-e"]),
    ("konsole", ["-e"]),
    ("xterm", ["-e"]),
    ("xdg-terminal-exec", []),
]

# Runs in the terminal: cd into the folder, set up OpenRouter if asked, run the agent, note when it
# exits (also if the window is closed), then stay in a shell in that folder instead of closing.
# Remote Access runs the same script inside tmux (ideas_remote).
# The OpenRouter key is taken from the environment here, so it never appears on a command line.
TERMINAL_SCRIPT = (
    'cd "$1" || exit 1; m="$2"; mode="$3"; shift 3; '
    'if [ "$mode" = openrouter ]; then '
    '  if [ -z "$OPENROUTER_API_KEY" ]; then echo "OPENROUTER_API_KEY is not set in this shell."; '
    '  else export ANTHROPIC_BASE_URL=' + OPENROUTER_URL + ' ANTHROPIC_AUTH_TOKEN="$OPENROUTER_API_KEY" ANTHROPIC_API_KEY=""; '
    '    [ -n "$IDEAS_OPENROUTER_MODEL" ] && export ANTHROPIC_MODEL="$IDEAS_OPENROUTER_MODEL" '
    'ANTHROPIC_DEFAULT_SONNET_MODEL="$IDEAS_OPENROUTER_MODEL" ANTHROPIC_DEFAULT_OPUS_MODEL="$IDEAS_OPENROUTER_MODEL" '
    'ANTHROPIC_DEFAULT_HAIKU_MODEL="$IDEAS_OPENROUTER_MODEL" ANTHROPIC_SMALL_FAST_MODEL="$IDEAS_OPENROUTER_MODEL"; fi; '
    'fi; '
    'trap \'[ -n "$m" ] && touch "$m"; exit 129\' HUP TERM; '
    '"$@"; [ -n "$m" ] && touch "$m"; trap - HUP TERM; '
    # In Remote Access's tmux with no window showing it: nobody needs the shell, so the session ends.
    '[ -n "$TMUX" ] && [ "$(tmux display-message -p "#{session_attached}" 2>/dev/null)" = 0 ] && exit 0; '
    'exec "${SHELL:-bash}" -l'
)


def agent_argv(agent, program, prompt, extra_dirs=(), images=(), marker=None):
    """The command line that starts `agent` on `prompt`.

    marker: path prefix; "<marker>.done" is touched when the agent finishes its turn.
    prompt None: just open the agent, with nothing to do yet.
    """
    if prompt is None:
        return [program]
    done = marker + ".done" if marker else None
    if agent == "codex":
        argv = [program]
        if done:    # Codex runs `notify` after each turn, with a JSON description as the last argument
            argv += ["-c", "notify=" + json.dumps(["bash", "-c", 'touch "$0"', done])]
        if images:
            argv += ["--image", ",".join(images)]
        return argv + ["--", prompt]
    argv = [program]        # Claude Code (directly, or through OpenRouter)
    if done:
        hook = {"type": "command", "command": "touch " + shlex.quote(done)}
        argv += ["--settings", json.dumps({"hooks": {"Stop": [{"hooks": [hook]}]}})]
    for d in extra_dirs:
        argv += ["--add-dir", d]
    return argv + ["--", prompt]      # "--" ends options: --add-dir takes several values, and prompts may start with "-"
