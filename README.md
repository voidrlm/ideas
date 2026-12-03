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

[Install](#install) · [Features](#features) · [Claude Code](#send-to-claude-code) · [Remote Access](#remote-access) · [Keyboard](#keyboard-and-command-line) · [FAQ](#faq)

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
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita git tmux openssl` |
| Ubuntu / Debian | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 git tmux openssl` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita git tmux openssl` |

</details>

## Features

- **Lists with colours.** Tick to-dos off; show or clear completed ones per list; search everything.
- **Fast capture.** Type and press <kbd>Enter</kbd>. `!`, `!!` or `!!!` set the priority, and `#ListName` files the to-do in another list.
- **Notes and images.** Paste screenshots with <kbd>Ctrl</kbd>+<kbd>V</kbd>, drag and drop images, or add them from a folder.
- **Send to Claude Code, Codex or OpenRouter.** Link a list to a project folder, pick an agent in the header, and every to-do gets a button that sends it there. [More below](#send-to-claude-code).
- **Remote Access: your agents on your phone.** Scan a QR code, like WhatsApp Web, and your phone can watch Claude Code and Codex work and type to them from anywhere: prompts, Enter, Esc, the arrow keys, answers to their questions. It can start a new agent in any of your projects too. [More below](#remote-access).
- **Commit and push.** A list whose folder holds a git repository (the folder itself or any subfolder) shows a push button, highlighted when there is work to push. It commits with a generated message and pushes, even across several repositories in one folder.
- **Shopping, with package tracking.** A built-in Shopping list holds what to buy and the packages on their way. **Fetch All** brings in your Walmart, AliExpress and Amazon orders that haven't arrived yet; or paste a tracking number and it's recognised (OnTrac, UPS, USPS, FedEx, DHL, Amazon). [More below](#shopping-and-packages).
- **Wallet.** A built-in list of money in and out: type “Lunch 12.50” for spending or “Salary +2000” for income. It shows your total income, spending and balance above the entries.
- **Loans.** A tab in the Wallet for money you owe and money owed to you: pick **To Get** or **To Give** and type “Kashif 250”.
- **Canvas.** Turn it on in Preferences and your pending Canvas assignments, quizzes and discussions come in as to-dos, soonest due first, each linked to its page in Canvas. Nothing to set up: it uses your Chrome sign-in. [More below](#canvas).
- **Teams.** Turn it on in Preferences and every Teams chat with unread messages shows up, with what was said, **without being marked as read**, and a **Keep Me Available** switch stops Teams showing you as Away. [More below](#teams).
- **iCloud Reminders.** Turn it on in Preferences and the reminders still to do on your iPhone come in, grouped by their iCloud list, with due dates. A reminder you complete on your phone is ticked off here. It uses your Chrome sign-in and only reads. [More below](#icloud-reminders).
- **Undo** for deletes and completions, and a full set of keyboard shortcuts.
- **Private.** Everything is kept in one JSON file on your computer. No account, no cloud. Ideas only goes online when you press a button: Fetch All for your Walmart, AliExpress and Amazon orders, the refresh button for OnTrac package status, and Fetch in Canvas, Teams or Reminders. Nothing is fetched on its own, and nothing keeps running once Ideas is closed, except Keep Me Available in the Teams list and Remote Access while you have them on.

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

## Remote Access

Watch your coding agents and talk to them from your phone, wherever you are.

1. Press the phone button at the top of the sidebar (or **Main Menu → Remote Access**) and turn on **Remote Access**.
2. Point your phone's camera at the QR code and open the link. When your computer is reachable over IPv6
   ("Ready, from anywhere with IPv6") that works on mobile data too; otherwise be on the same Wi-Fi. The phone warns
   that the connection isn't private (see below): go on.
3. Ideas asks whether to let that phone link: press **Allow**. That's it: the phone is linked from then on,
   wherever it is, like WhatsApp Web. Add the page to your Home Screen to open it like an app.
5. Your phone lists the agents running on your computer. Tap one to see its screen as it changes, type a
   prompt, or use the keys under it: **Esc**, **⏎**, **↑ ↓**, **1 2 3** for Claude's questions, **Tab**, **Ctrl C**.
   **＋** starts Claude Code, Codex or OpenRouter in any list's project folder, with or without a prompt.

**Your computer is the server.** Unless you use your own Cloudflare Worker, nothing sits in between: no
relay, no account, no cloud. Ideas serves
the phone's page itself over HTTPS (TLS 1.3 only) on port 47800, with a certificate your computer makes
for itself with `openssl`. No authority vouches for that certificate, so your phone warns that the connection
isn't private: tap **Advanced** / **Show Details** and go on. That warning isn't what protects you; the
phone's own key is (below).

**Reach.**

- *Anywhere* (the default) asks your router to open port 47800 to your computer (UPnP, which most home
  routers have on) and puts your public address in the QR code, so the link works from any network.
  - If your router doesn't do UPnP but your computer has a public IPv6 address of its own (Xfinity and many
    other providers give one), Ideas uses that: nothing to open, and the QR code works on mobile data too.
    The dialog says **Ready, from anywhere with IPv6**. Networks without IPv6 can't reach it that way.
  - Otherwise, forward TCP port 47800 to your computer in the router's settings
    and type your public IP address, or better a free dynamic DNS name (DuckDNS, No-IP…), under
    **Public Address**. Your provider may change your public IP now and then; a DNS name keeps the link working.
  - If your internet provider shares one public address between customers (CGNAT, common on mobile
    and some fibre connections), nothing from outside can reach your computer; the dialog says so, and
    it works on your Wi-Fi only. Ask your provider for a public IP address to fix that.
  - Some routers can't open their own public address from inside your home: if the page doesn't load
    while your phone is on your Wi-Fi, scan with Wi-Fi off.
- *Anywhere, through Cloudflare* goes through **your own free Cloudflare Worker** (see below): it works
  from any network with no router settings, and the phone sees a proper certificate, so no warning.
- *Same Wi-Fi only* uses your computer's local address and opens nothing on the router.

**Your own Cloudflare Worker.** If your router won't open a port (no UPnP, CGNAT, no IPv6), put a free
Cloudflare Worker in between. It's yours, on your Cloudflare account: Ideas ships the code (`relay/`) and
never uses anyone else's. Your computer keeps one connection open to the Worker; the Worker passes your
phone's requests down it and Ideas answers them, so who may do what is still decided on your computer
(each linked phone's key). In Ideas: **Remote Access → Cloudflare Worker → Connect…**, which shows these
steps with copy buttons:

1. Make a free account at [dash.cloudflare.com](https://dash.cloudflare.com/sign-up) (no card needed).
2. In a terminal (needs [Node.js](https://nodejs.org)), in Ideas' `relay` folder:
   `npx wrangler login && npx wrangler deploy`. The last lines print your Worker's address, like
   `https://ideas-relay.yourname.workers.dev`. (The first time, Cloudflare asks you to pick a
   workers.dev subdomain.)
3. `npx wrangler secret put IDEAS_SECRET`, and paste the secret Ideas shows (copy button). Only your
   Worker and your computer know it; without it the Worker won't take your computer's connection.
4. Paste the Worker's address in Ideas and press **Connect**. The status turns to
   **Ready, from anywhere through Cloudflare**, and the QR code uses the Worker's address.

The free plan is plenty (one Durable Object holds the connection). Cloudflare carries the traffic between
your phone and your computer, so it can see it, as it can for any site behind it; use the direct ways
above if you'd rather nothing sat in between. Try it without an account: `npx wrangler dev` in `relay/`
(with `IDEAS_SECRET="…"` in `relay/.dev.vars`) and connect Ideas to `http://localhost:8787`.

**How it reaches the agents.** With Remote Access on, the agents Ideas opens run inside
[tmux](https://github.com/tmux/tmux), on a tmux server of their own (`tmux -L ideas`, so your own tmux is
untouched): the terminal window looks the same, and the phone can read the screen and type into it. Closing
the window leaves the agent working; `tmux -L ideas attach` brings it back. Agents you start yourself inside
your own tmux show up on the phone too. Agents running in a plain terminal are listed but can't be read
or typed into: no program can do that to another terminal. To scroll in a window, use the mouse wheel; hold
<kbd>Shift</kbd> to select text.

**Security.** Remote Access can type into your terminals, so it's locked down:

- **Every phone proves who it is with a key of its own**: a random 192-bit key it got when it asked to
  link, kept in the page's storage on the phone and sent with every request. Your computer keeps only its
  hash. Without a linked phone's key, nothing but the page itself and the linking step answers.
- **Linking only works while the Remote Access dialog is open**, with a one-time code that changes every
  minute (it sits after the `#` in the address, which browsers never send), and **only when you press
  Allow** on the computer.
- **Unlink** a device in the dialog (or **Unlink All**), or from the phone's own menu, and its key stops
  working at once.
- Only go past the "not private" warning for your own computer's address. If it ever shows up again for an
  address your phone already uses, something else may be pretending to be your computer: don't go on.
- **Everything linked devices do is logged** (what they typed, which keys, what they started, from which
  address) in `~/.local/share/ideas/remote/audit.log`: **Show Activity Log** in the dialog. Failed and
  refused linking attempts are logged too. The dialog shows when and from where each device was last active.
- Too many wrong linking codes pause linking for a while. One address can't hold more than a few
  connections, so flooding it from one place doesn't lock you out. Slow or silent connections are dropped.
- The page itself allows no scripts or connections to anywhere but your computer (a strict Content
  Security Policy) and can't be framed by another site.
- A phone can only reach the agents' terminals: start an agent in a folder you linked to a list, type
  into agents Ideas started or that run in your own tmux, and end the ones Ideas started.

Keep in mind that a linked phone can type anything into those terminals, the same as you at your keyboard,
so treat it like your keyboard: lock it, and unlink it if you lose it.

It keeps running when Ideas is closed (as the systemd user unit `ideas-remote`), until you turn it off.
It needs `tmux` and `openssl`, which the installer adds. From a terminal, `python3 ideas_remote.py` shows its status.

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

Shopping and Wallet are built in (and Canvas, Teams and Reminders, once you turn them on); they can't be deleted or renamed (an existing list called
Shopping or Wallet becomes the built-in one). If you don't use one, turn it off under
**Preferences → Modules** (<kbd>Ctrl</kbd>+<kbd>,</kbd>): it leaves the sidebar and search, and
everything in it is kept for when you turn it back on.

In **Shopping**, paste a tracking number into the add box, or press **+** next to **Packages**. The
carrier is worked out from the number, and you can change it.

- **OnTrac** (including LaserShip numbers): Ideas reads the status from OnTrac itself when you press the refresh button beside **Packages**. It shows where the package is and when it's due, and says when it's out for delivery, delayed or delivered.
- **UPS, USPS, FedEx, DHL and Amazon** don't publish tracking without an account, so their packages open on the carrier's website. Tick them off as **Received** when they arrive.

Packages that arrived in the last week stay in view under **Delivered This Week**; older ones are
no longer shown. **Clear Delivered Packages** in the list menu removes the ones that have arrived.

### Fetch All: your orders from Walmart, AliExpress and Amazon

Press **Fetch All** beside **Packages**. Ideas reads every order that hasn't been delivered yet and
lists it with what's in it, the store's own status and arrival date, and its tracking number once
it has one. Walmart and Amazon orders delivered in the last week come in too, under **Delivered This
Week**. An order that's older than that, or cancelled, is removed.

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

The top of the Wallet shows your total income, spending and balance, with every entry under it,
newest first; the sidebar shows the balance. Open an entry to change its title, type or amount.

## Loans

Loans is the third button on the Wallet's switch (**Spent | Income | Loans**). Pick **To Get** (they owe you) or **To Give**
(you owe them) and type who and how much, like `Kashif 250`; a `+` or `-` in front of the amount picks
for you. The top shows what you're owed, what you owe and the difference.
Click a loan to change the amount after a part is paid, or to mark it **Paid Back**. Loans don't count
in the Wallet's income or spending.

## Canvas

Canvas is off until you turn it on under **Preferences → Modules** (<kbd>Ctrl</kbd>+<kbd>,</kbd>). There's
nothing to fill in: sign in to your school's Canvas in Google Chrome, and Ideas finds it there and reads
it the way Fetch All reads your orders (a copy of Chrome's sign-in in `~/.cache/ideas/chrome-canvas`, no
window, your own Chrome untouched). If your Canvas session has lapsed, it signs back in through your
school the way Chrome would. It only reads.

The Canvas list then brings in everything Canvas's To Do list has that you haven't submitted or marked
done (assignments, quizzes, discussions, peer reviews and your own Canvas to-dos), including overdue
work from the last four weeks. Each shows its course and when it's due, soonest first, and its link button
opens it in Canvas. It's fetched only when you press **Fetch**.

Something you submit in Canvas is ticked off here at the next fetch. Ticking one off or deleting it here
doesn't change Canvas, and it isn't brought back. You can add to-dos of your own to the list too.

From a terminal: `~/.local/share/ideas/orders-runtime/bin/python ideas_canvas.py [school.instructure.com]`
prints what Ideas sees.

## Teams

Teams is off until you turn it on under **Preferences → Modules**. Sign in to Teams in Google Chrome
(teams.microsoft.com, with "Stay signed in"); there's nothing to fill in.

The Teams list shows one entry per chat with messages you haven't read, newest first: who it's with
or the chat's name, how many are unread and when the last came, and the messages themselves in its
notes. Its link button opens the newest message in Teams. It's fetched only when you press **Fetch**.

- **Nothing is marked as read**, and you don't show up as online. Ideas reads with plain GET requests
  using the token Teams keeps for itself, normally without running any of Teams' code. When that token
  needs renewing, Teams is opened with no window just long enough to renew it, told it's in the
  background, and every request it tries that could change something is refused.
- If Chrome is signed in to more than one Microsoft account, the first fetch asks which one Teams
  uses (and Canvas, if your school signs in with Microsoft), and remembers it. Change it later with
  **Microsoft Account…** in the list's menu.
- A chat you read in Teams leaves the list at the next fetch. Ticking one off here hides it until a new
  message comes in that chat.
- From a terminal: `~/.local/share/ideas/orders-runtime/bin/python ideas_teams.py [--chats]` prints what
  Ideas sees (`--chats` leaves out channel posts).
- **Keep Me Available**, the switch at the top of the Teams list, stops Teams switching you to Away
  while you're idle. A small background task (the systemd user unit `ideas-teams-active`, about 16 MB,
  no browser) tells Teams every two minutes that a device of yours is in use; Teams shows the most
  available of your devices, so Busy and Do not disturb still win. It keeps going after Ideas is closed,
  starts again when Ideas opens, and stops when you turn it off. About once a day Chrome runs with no
  window for a few seconds to renew its sign-in.

## iCloud Reminders

iCloud Reminders is off until you turn it on under **Preferences → Modules**; it adds a **Reminders**
list. Sign in to [icloud.com](https://www.icloud.com) in Google Chrome (tick “Keep me signed in”) and
press **Fetch**; there's nothing to fill in.

The reminders that aren't completed come in under a heading per iCloud list (Groceries, Family, …),
soonest due first, with their notes, due date and priority. A reminder completed or deleted in iCloud is
ticked off here at the next fetch. A title or note you change here is kept; one changed in iCloud comes
through while you haven't changed it here. Ticking one off or deleting it here doesn't change iCloud,
and it isn't brought back. You can add to-dos of your own to the list too; they go under **To-dos**.

- **It only reads.** Ideas opens iCloud's Reminders page in a copy of Chrome's sign-in
  (`~/.cache/ideas/chrome-icloud`, no window, your own Chrome untouched) and asks the same iCloud
  service the page uses for your lists and their open reminders. Nothing is written to iCloud.
- Lists shared with you by someone else aren't read yet, only your own.
- With Advanced Data Protection on, turn on **Access iCloud Data on the Web** on your iPhone first.
- From a terminal: `~/.local/share/ideas/orders-runtime/bin/python ideas_icloud.py` prints what Ideas sees.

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
`ideas_core.py` holds the data model (no GTK), `ideas.py` the interface, `ideas_agents.py` finding and starting the coding agents,
`ideas_remote.py` Remote Access (with the phone's page in `remote_web/` and the QR code from `ideas_qr.py`), `ideas_git.py` the
commit-and-push feature, `ideas_canvas.py` the Canvas reader, `ideas_teams.py` the Teams reader, `ideas_presence.py` Keep Me Available, `ideas_icloud.py` the iCloud Reminders reader, `ideas_track.py` carrier detection and package tracking
(`python3 ideas_track.py <number>` shows what Ideas sees for a package). Run `./ideas` from a clone to try your changes.

If Ideas is useful to you, please ⭐ **star the repo**. It helps other people find it.

## License

[MIT](LICENSE)
