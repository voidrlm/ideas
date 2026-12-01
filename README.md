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
- **Canvas.** Turn it on in Preferences and your pending Canvas assignments, quizzes and discussions come in as to-dos, soonest due first, each linked to its page in Canvas. Nothing to set up: it uses your Chrome sign-in. [More below](#canvas).
- **Teams.** Turn it on in Preferences and every Teams chat with unread messages shows up, with what was said, **without being marked as read**, and a **Keep Me Available** switch stops Teams showing you as Away. [More below](#teams).
- **Marketplace.** Turn it on in Preferences and every Facebook Marketplace chat with unread messages shows up, buyer or seller, with what they said, **without being marked as read**. [More below](#marketplace).
- **Instagram.** Turn it on in Preferences to see new follow requests, followers and other activity, and every conversation with unread messages, **without anything being marked as seen**. Pin people to see how many followers and following they gain or lose from one fetch to the next. [More below](#instagram).
- **iCloud Reminders.** Turn it on in Preferences and the reminders still to do on your iPhone come in, grouped by their iCloud list, with due dates. A reminder you complete on your phone is ticked off here. It uses your Chrome sign-in and only reads. [More below](#icloud-reminders).
- **Undo** for deletes and completions, and a full set of keyboard shortcuts.
- **Private.** Everything is kept in one JSON file on your computer. No account, no cloud. Ideas only goes online when you press a button: Fetch All for your Walmart, AliExpress and Amazon orders, the refresh button for OnTrac package status, and Fetch in Canvas, Teams, Marketplace, Instagram or Reminders. Nothing is fetched on its own, and nothing keeps running once Ideas is closed, except Keep Me Available in the Teams list while you have it on.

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

Shopping and Wallet are built in (and Canvas, Teams, Marketplace, Instagram and Reminders, once you turn them on); they can't be deleted or renamed (an existing list called
Shopping or Wallet becomes the built-in one). If you don't use one, turn it off under
**Preferences → Modules** (<kbd>Ctrl</kbd>+<kbd>,</kbd>): it leaves the sidebar and search, and
everything in it is kept for when you turn it back on.

In **Shopping**, paste a tracking number into the add box, or press **+** next to **Packages**. The
carrier is worked out from the number, and you can change it.

- **OnTrac** (including LaserShip numbers): Ideas reads the status from OnTrac itself when you press the refresh button beside **Packages**. It shows where the package is and when it's due, and says when it's out for delivery, delayed or delivered.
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

## Marketplace

Marketplace is off until you turn it on under **Preferences → Modules**. Sign in to
[messenger.com](https://www.messenger.com) in Google Chrome; there's nothing to fill in.

The Marketplace list shows one entry per Marketplace chat with messages you haven't read, newest first:
who it's with and the listing (“Wyle · E Bike”), how many are unread and when the last came, and the
messages themselves in its notes. Its link button opens the chat in Messenger. It's fetched only when
you press **Fetch**.

- **Nothing is marked as read**, and you don't show up as active. Ideas opens Messenger's Marketplace
  folder in a copy of Chrome's sign-in (`~/.cache/ideas/chrome-marketplace`, no window, your own Chrome
  untouched), told it's in the background. Of everything Messenger tries to send, only “fetch a list of
  chats” goes out: marking a chat read, delivery receipts, presence and every other request that could
  change something are refused.
- It reads your newest Marketplace chats, a few pages back. A chat you read in Messenger or Facebook
  leaves the list at the next fetch, as does one where you wrote last. Ticking one off here hides it
  until a new message comes in that chat.
- From a terminal: `~/.local/share/ideas/orders-runtime/bin/python ideas_marketplace.py` prints what
  Ideas sees.

## Instagram

Instagram is off until you turn it on under **Preferences → Modules**. Sign in to
[instagram.com](https://www.instagram.com) in Google Chrome; there's nothing to fill in. It's fetched
only when you press **Fetch**, and the list is laid out in sections:

- **Follow Requests**: everyone asking to follow you, each linked to their profile. Accept or decline
  them in Instagram; an answered one leaves the list at the next fetch.
- **Messages** and **Message Requests**: one entry per conversation with messages you haven't seen,
  newest first, with the messages themselves (photos, reels and the like show as “[reel]”). Ticking one
  off hides it until a new message comes in that conversation.
- **New Followers** and **Activity**: what's new in your activity that you haven't looked at in
  Instagram yet: who started following you, likes, comments and mentions.
- **Pinned**: people you keep an eye on, with their followers and following, and in green or red how
  many they gained or lost since the fetch before. Pin someone by typing `@username` in the add box,
  with the **+** beside Pinned, or by right-clicking a follow request, follower or conversation. A
  private account's counts show too. Pins follow a change of username.

Ticking a follow request or a bit of activity off, or deleting it, sticks: it isn't brought back while
Instagram still lists it. You can add to-dos of your own to the list too; they go under **To-dos**.

- **Nothing is marked as seen.** Instagram's own code never runs: Ideas opens a blank page on
  Instagram's address in a copy of Chrome's sign-in (`~/.cache/ideas/chrome-instagram`, no window, your
  own Chrome untouched) and reads your inbox, follow requests, activity and pinned profiles from there
  with plain read requests. Every request that could change something (seeing a message, clearing the
  activity badge, answering a request) is refused before it leaves the browser.
- It's light: one fetch is four requests, plus one per pinned person (at most 50), spaced out. Instagram
  doesn't offer this officially, so don't fetch over and over; if it asks you to slow down or to confirm
  it's you, Ideas says so, and you do that in Chrome.
- From a terminal: `~/.local/share/ideas/orders-runtime/bin/python ideas_instagram.py [--pins=nasa,bob]`
  prints what Ideas sees.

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
`ideas_core.py` holds the data model (no GTK), `ideas.py` the interface, `ideas_git.py` the
commit-and-push feature, `ideas_canvas.py` the Canvas reader, `ideas_teams.py` the Teams reader, `ideas_presence.py` Keep Me Available, `ideas_marketplace.py` the Marketplace reader, `ideas_instagram.py` the Instagram reader, `ideas_icloud.py` the iCloud Reminders reader, `ideas_track.py` carrier detection and package tracking
(`python3 ideas_track.py <number>` shows what Ideas sees for a package). Run `./ideas` from a clone to try your changes.

If Ideas is useful to you, please ⭐ **star the repo**. It helps other people find it.

## License

[MIT](LICENSE)
