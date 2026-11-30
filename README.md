<div align="center">

<img src="io.github.voidrlm.Ideas.svg" width="112" alt="Ideas icon">

# Ideas

**A to-do list for GNOME that hands your tasks to Claude Code.**

Jot down ideas and to-dos, attach screenshots, link a list to a project folder, and send any task
to [Claude Code](https://claude.com/claude-code) with one click. It's ticked off when Claude is done.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![GTK 4 + libadwaita](https://img.shields.io/badge/GTK%204-libadwaita-4a86cf)
![Linux](https://img.shields.io/badge/platform-Linux-informational)
[![Latest release](https://img.shields.io/github/v/release/voidrlm/ideas)](https://github.com/voidrlm/ideas/releases)

[Install](#install) · [Features](#features) · [Claude Code](#send-to-claude-code) · [Keyboard](#keyboard-and-command-line) · [FAQ](#faq)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/ideas-dark.png">
  <img src="screenshots/ideas.png" alt="Ideas showing a project list linked to a folder, with priorities, notes, an attached image and a task Claude Code is working on" width="860">
</picture>

</div>

## Install

Paste this into a terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/voidrlm/ideas/main/install.sh | bash
```

That's it. Ideas appears in your app grid. The installer:

- installs the few system packages it needs (it asks for your password once),
- puts the app in `~/.local/opt/ideas` and adds a launcher. Nothing is installed system-wide,
- can be run again at any time to update to the latest release.

**Runs on:** Fedora 43+, Ubuntu 25.10+, Arch Linux and other distributions with libadwaita 1.8 or newer.

<details>
<summary>Other ways to install</summary>

**From a clone** (handy if you want to hack on it — the app runs straight from the folder):

```sh
git clone https://github.com/voidrlm/ideas.git
cd ideas && ./install.sh
```

**By hand:** install Python 3, PyGObject, GTK 4 and libadwaita ≥ 1.8, then run `./ideas`.

| Distribution | Packages |
|---|---|
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita git` |
| Ubuntu / Debian | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 git` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita git` |

</details>

## Features

- **Lists with colours.** Tick to-dos off; show or clear completed ones per list; search everything.
- **Fast capture.** Type and press <kbd>Enter</kbd>. `!`, `!!` or `!!!` set the priority, and `#ListName` files the to-do in another list.
- **Notes and images.** Paste screenshots with <kbd>Ctrl</kbd>+<kbd>V</kbd>, drag and drop images, or add them from a folder.
- **Send to Claude Code, Codex or OpenRouter.** Link a list to a project folder, pick an agent in the header, and every to-do gets a button that sends it there. [More below](#send-to-claude-code).
- **Commit and push.** A list whose folder holds a git repository (the folder itself or any subfolder) shows a push button, highlighted when there is work to push. It commits with a generated message and pushes, even across several repositories in one folder.
- **Shopping, with package tracking.** A built-in Shopping list holds what to buy and the packages on their way. **Fetch All** brings in your Walmart, AliExpress and Amazon orders that haven't arrived yet; or paste a tracking number and it's recognised (OnTrac, UPS, USPS, FedEx, DHL, Amazon). [More below](#shopping-and-packages).
- **Wallet.** A built-in list of money in and out: type “Lunch 12.50” for spending or “Salary +2000” for income. It shows this month's income, spending and balance above the entries.
- **Undo** for deletes and completions, and a full set of keyboard shortcuts.
- **Private.** Everything is kept in one JSON file on your computer. No account, no cloud. Ideas only goes online to read an OnTrac tracking number's status from OnTrac, and, when you press Fetch All, your own orders from Walmart, AliExpress and Amazon.

## Send to Claude Code

1. Open a list's menu → **Edit List…** and pick a project folder.
2. Each to-do in that list now has a round Claude button. Click it and a terminal opens in the
   folder with `claude` already working on the to-do: its title, notes and any attached images.
3. While Claude works, the to-do shows a spinner. When Claude finishes its reply, the to-do is
   ticked off, with **Undo** in case you want another round.

### Codex and OpenRouter

Ideas shows a button for every agent it finds, next to the Claude one:

| Button | Shown when | Runs |
|---|---|---|
| **Claude Code** | the `claude` command is installed | `claude` |
| **Codex** | the `codex` command is installed | `codex`, with the to-do's images attached |
| **OpenRouter** | `claude` is installed and `OPENROUTER_API_KEY` is set (in your environment or `~/.profile`) | Claude Code using OpenRouter as its model provider |

All of them work the same way: a terminal opens in the folder, a spinner shows while the agent works,
and the to-do is ticked off when it finishes its reply. To pick the OpenRouter model, set
`IDEAS_OPENROUTER_MODEL`, for example `export IDEAS_OPENROUTER_MODEL=openai/gpt-5` in `~/.profile`;
otherwise OpenRouter's default for Claude Code is used. Your OpenRouter key is read in the terminal and never put on a command line.

The button at the left of the header bar opens the chosen agent in the folder with nothing to do yet;
its arrow picks the agent, and each to-do then shows a button for that agent only (right-click a to-do
to send it to any of them). [OpenCode](https://opencode.ai) is listed there too when the `opencode`
command is installed; it can't be sent to-dos, so with it chosen the to-dos offer Claude Code.

Use the list menu to send all open to-dos at once. If you close Claude Code before it finishes, the
to-do simply stays open. Sessions that finish while Ideas is closed are picked up the next time it opens.

This needs the [`claude`](https://claude.com/claude-code) command and a terminal: Ptyxis, GNOME Terminal,
Console, kitty, foot, WezTerm, Alacritty, Konsole or xterm.

## Commit and push

When a list's folder is a git repository, or has repositories in its subfolders (up to four levels down,
skipping hidden folders and `node_modules`, `venv`, `dist` and the like), a push button appears in the
sidebar. It is highlighted when there is uncommitted or unpushed work and dimmed when everything is up to
date. Clicking it shows what changed, then commits everything with a message written by the bundled
[`smart-commit`](smart-commit) script, in the repository's own commit style, and runs `git push`. A folder
holding several repositories, say `apps/web` and `apps/api`, is handled in one go; a repository nested
inside another is committed on its own and never swallowed into the outer one. If a push fails, the
commit is kept and the button pushes it next time.

`smart-commit` works on its own from a terminal too: `./smart-commit --help`.

## Shopping and packages

Shopping and Wallet are built in; they can't be deleted or renamed (an existing list called
Shopping or Wallet becomes the built-in one). If you don't use one, turn it off under
**Preferences → Modules** (<kbd>Ctrl</kbd>+<kbd>,</kbd>): it leaves the sidebar and search, and
everything in it is kept for when you turn it back on.

In **Shopping**, paste a tracking number into the add box, or press **+** next to **Packages**. The
carrier is worked out from the number, and you can change it.

- **OnTrac** (including LaserShip numbers): Ideas reads the status from OnTrac itself, shortly after the app opens and then every half hour. It shows where the package is and when it's due, and says when it's out for delivery, delayed or delivered.
- **UPS, USPS, FedEx, DHL and Amazon** don't publish tracking without an account, so their packages open on the carrier's website. Tick them off as **Received** when they arrive.

**Clear Delivered Packages** in the list menu removes the ones that have arrived.

### Fetch All: your orders from Walmart, AliExpress and Amazon

Press **Fetch All** beside **Packages**. Ideas reads every order that hasn't been delivered yet and
lists it with what's in it, the store's own status and arrival date, and its tracking number once
it has one. An order fetched earlier that has since been delivered (or cancelled) is removed.

- **No passwords in Ideas.** It uses the sign-ins of your Google Chrome: the cookies of the Chrome
  profile that is signed in to the stores are copied into a private profile of its own
  (`~/.cache/ideas/chrome-orders`), and Chrome reads the order pages there with no window. Your own
  Chrome is never touched and can stay open. Sign in to a store in Chrome first; a store you aren't
  signed in to is named in the message after a fetch.
- **The first Fetch All sets itself up** (`~/.local/share/ideas/orders-runtime`: a Python with
  [Playwright](https://playwright.dev/python/) to drive Chrome; no browser is downloaded).
- Walmart and AliExpress are read from the data their own order pages load; Amazon from its order
  cards. A store that changes its pages can break its part until Ideas is updated.
- From a terminal: `python3 ideas_orders.py [walmart|aliexpress|amazon] [--show]` prints what it
  finds as JSON (run it with `~/.local/share/ideas/orders-runtime/bin/python`; `--show` opens a window).

## Wallet

Pick **Spent** or **Income** next to the add box, then type what it was and how much: `Lunch 12.50`,
`$45 groceries`, `Salary 2000`. The last number is the amount. A `+` or `-` in front of it
(`Refund +30`) picks income or spending whatever the switch says.

The top of the Wallet shows this month's income, spending and balance, with every entry below it,
newest first; the sidebar shows this month's balance. Open an entry to change its title,
type or amount.

## Keyboard and command line

Press <kbd>Ctrl</kbd>+<kbd>?</kbd> in the app for every shortcut.

```sh
ideas                                 # open the window
ideas --add "Try a dark theme !!"     # add a to-do without opening the window
ideas --new                           # open with the add box focused
```

Tip: bind `ideas --new` to a keyboard shortcut in GNOME Settings to capture an idea from anywhere.

## FAQ

**Where is my data?**
In `~/.local/share/ideas/data.json`, saved after every change, with attached images in `images/` next
to it. Back up that folder to keep everything. Set `IDEAS_DATA=/path/to/file.json` to use another file.

**Do I need Claude Code?**
No. Ideas is a complete to-do app on its own. The Claude button only appears on lists you link to a folder.

**Does it have due dates or notifications?**
No, on purpose. Ideas is for capturing and working through ideas, not for nagging you.

**How do I uninstall it?**

```sh
curl -fsSL https://raw.githubusercontent.com/voidrlm/ideas/main/install.sh | bash -s -- --uninstall
```

Your lists are kept in `~/.local/share/ideas` unless you delete that folder.

## Contributing

Bug reports and pull requests are welcome. Ideas is plain Python with no build step:
`ideas_core.py` holds the data model (no GTK), `ideas.py` the interface, `ideas_git.py` the
commit-and-push feature and `ideas_track.py` carrier detection and package tracking
(`python3 ideas_track.py <number>` shows what Ideas sees for a package). Run `./ideas` from a clone to try your changes.

If Ideas is useful to you, please ⭐ **star the repo**. It helps other people find it.

## License

[MIT](LICENSE)
