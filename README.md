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
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita git tmux openssl nodejs-npm` |
| Ubuntu / Debian | `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 git tmux openssl nodejs npm` |
| Arch | `sudo pacman -S python-gobject gtk4 libadwaita git tmux openssl nodejs npm` |

</details>

## Features

- **Lists with colours.** Tick to-dos off; show or clear completed ones per list; search everything.
- **Fast capture.** Type and press <kbd>Enter</kbd>. `!`, `!!` or `!!!` set the priority, and `#ListName` files the to-do in another list.
- **Notes and images.** Paste screenshots with <kbd>Ctrl</kbd>+<kbd>V</kbd>, drag and drop images, or add them from a folder.
- **Send to Claude Code, Codex or OpenRouter.** Link a list to a project folder, pick an agent in the header, and every to-do gets a button that sends it there. [More below](#send-to-claude-code).
- **Remote Access: Ideas and your agents on your phone.** Scan a QR code, like WhatsApp Web, and your phone has all your lists (to-dos, Shopping, the Wallet, Canvas, Teams, Reminders) and every Claude Code and Codex session as a chat, from anywhere: read along, answer, send images, switch model, start a new agent. [More below](#remote-access).
- **Commit and push.** A list whose folder holds a git repository (the folder itself or any subfolder) shows a push button, highlighted when there is work to push. It commits with a generated message and pushes, even across several repositories in one folder.
- **Shopping, with package tracking.** A built-in Shopping list holds what to buy and the packages on their way. **Fetch All** brings in your Walmart, AliExpress and Amazon orders that haven't arrived yet; or paste a tracking number and it's recognised (OnTrac, UPS, USPS, FedEx, DHL, Amazon). [More below](#shopping-and-packages).
- **Wallet.** A built-in list of money in and out: type “Lunch 12.50” for spending or “Salary +2000” for income. It shows your total income, spending and balance above the entries.
- **Loans.** A tab in the Wallet for money you owe and money owed to you: pick **To Get** or **To Give** and type “Kashif 250”.
- **Canvas.** Turn it on in Preferences and your pending Canvas assignments, quizzes and discussions come in as to-dos, soonest due first, each linked to its page in Canvas. Nothing to set up: it uses your Chrome sign-in. [More below](#canvas).
- **Teams.** Turn it on in Preferences and every Teams chat with unread messages shows up, with what was said, **without being marked as read**, and a **Keep Me Available** switch stops Teams showing you as Away. [More below](#teams).
- **WhatsApp.** Turn it on in Preferences and add your WhatsApp: one press if you're signed in to WhatsApp Web on this computer, one scan with your phone if you're not. Add as many accounts as you have. Every chat with unread messages shows up, with what was said, **without being marked as read**, and you can answer a chat from Ideas or from your phone. [More below](#whatsapp).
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

Use Ideas, and talk to your coding agents, from your phone, wherever you are.

1. Press the phone button at the top of the sidebar (or **Main Menu → Remote Access**) and press **Set Up**
   next to **Cloudflare**. That's the one click: if you aren't signed in to Cloudflare yet, your browser
   opens to sign in (a free account is enough, no card), and Ideas puts your own Worker on your account,
   gives it this computer's secret and connects. The status turns to **Ready, from anywhere**.
2. Point your phone's camera at the QR code and open the link, on Wi-Fi or mobile data. Or open your
   Worker's address on the phone first and press **Scan the Code** there: the page reads the code itself
   (with [jsQR](https://github.com/cozmo/jsQR), Apache 2.0, kept in `remote_web/jsqr.js`).
3. Ideas asks, in a prompt over the Remote Access window, whether to let that phone link: press **Allow**. That's it: the phone is linked from then on,
   wherever it is, like WhatsApp Web. Add the page to your Home Screen to open it like an app.
4. The page on your phone is Ideas itself, with two tabs:
   - **Lists**: every list, as on your computer. Add, edit, tick off and delete to-dos; attach photos; Shopping
     with its packages; the Wallet with Spent, Income and Loans (it asks for the Wallet's password if you set
     one); Canvas, Teams, WhatsApp and Reminders, each with its Fetch button. An unread Teams or WhatsApp chat can be
     answered from its sheet, and with more than one WhatsApp account a switch shows them all or one at a time. A to-do in a list linked to a folder can be
     sent to a coding agent from there. Changes show up in the app on your computer as you make them, and the
     other way round.
   - **Agents**: every Claude Code and Codex session on your computer, by the conversation's own title. Tap one
     to read it as a chat and answer it. Paste or pick images to send along. **Model** and **Effort** above
     the message box switch Claude's model and how hard it thinks; **Stop** interrupts it. When Claude asks
     for your OK, the answers are buttons. The keyboard button brings up **Esc**, **Return**, the arrows and
     **Ctrl C**, and for sessions in tmux you can switch to the terminal screen itself.
     **+** starts Claude Code, Codex or OpenRouter in your home folder or any list's project folder, with or
     without a prompt.

**How your phone reaches this computer.** Through **your own** free Cloudflare Worker (the code is in
`relay/`; Ideas never uses anyone else's). Your computer keeps one connection open to the Worker; the
Worker passes your phone's requests down it and Ideas answers them, so who may do what is still decided
on your computer. Ideas' own server listens on this computer only (127.0.0.1): nothing on your network or
the internet can reach it directly, and there's no router to set up. Cloudflare carries the traffic
between your phone and your computer, so it can see it, as it can for any site behind it. Set Up needs
[Node.js](https://nodejs.org) (it runs Cloudflare's own tool, `wrangler`); the installer adds it. If Set Up
says to, pick your free workers.dev subdomain once in the Cloudflare dashboard (Workers & Pages) and press
it again. **Set Up Again** redeploys the Worker, for example after an update.

**How much of your Cloudflare plan it uses.** Every time the phone's page asks for something, that's one
request to your Worker and one to the relay inside it (a Durable Object). The free plan allows 100,000 of
each a day, starting again at midnight UTC; past that the phone can't reach your computer until then. The
paid plan includes 10 million Worker requests and 1 million relay requests a month, and charges for more.
The Remote Access dialog shows a meter for each under **Cloudflare Usage**, with how many are left and when
the count starts again; the phone has the same under **⋯ → Cloudflare Usage**. Tell Ideas which plan you're
on in the dialog. Ideas counts what passes through your computer, and also asks Cloudflare for its own
figure (with the sign-in that Set Up made), which includes your other Workers if you have any: the limits
are for the whole account. On the free plan, the phone warns you at 80% and checks for news less often so
what's left lasts. A page left open on a chat makes about 1,400 requests an hour, twice that while the
agent is working.

**Without your computer.** When your computer is off, or the phone has no signal, the page still opens and
your lists show as they were last seen: the phone keeps the page and a copy of each list. What you add,
tick, edit or delete waits on the phone, marked "Not sent yet", and is sent when your computer is back.
The Wallet isn't kept when it has a password, images aren't kept, and the agents need your computer.
Unlinking the phone clears what it kept.

**On a tablet.** There's room for two, so the page uses it. The two tabs are a rail on the left edge.
Open a list or an agent and it takes most of the screen, while the tiles step aside into a shelf and stay
in reach: a row across the top when the tablet is upright, a column down the side when it's on its side.
Press another tile and it takes the place of what's open; press the other tab and the shelf changes while
what's open stays (a list beside your agents, a chat beside your lists); Back, or the tab you're on, gives
the tiles the whole screen again. Sheets are cards in the middle instead of rising from the bottom.

**Groups of agents.** On the phone's Agents screen, **New Group…** in the menu makes a group ("Work",
"Side projects"…). Hold an agent for a moment and it comes loose: drag it over a group and let go, or back
up among the others to take it out. An agent's own menu has **Move to Group…** too, and a group's menu
renames or deletes it (its agents keep running). Your computer keeps the groups, so every linked phone
shows the same.

**Your own name for an agent.** **Rename…** in an agent's menu on the phone gives it a name of yours in
place of the one its conversation gave it; an empty name brings that one back. The name is shown on the
phone only: the session itself isn't touched.

**Groups in a list.** On the phone, a list of your own can be split into groups: **New Group…** in the
list's menu makes one ("Backend", "Later"…). Hold a to-do for a moment and it comes loose: drag it into a
group, out of them all, or just up and down to put the list in your order. A to-do's sheet has a **Group**
field too, and a group's own menu renames or deletes it (its to-dos stay in the list). The app on your
computer shows the same groups as headings, and its Details dialog has the Group field.

**Commit and push, from the phone.** A list linked to a folder shows a push button at the top when a
repository in that folder has something uncommitted or unpushed. It opens what would go (each repository,
its branch, the files), and **Commit and Push** does what the app's own menu does: commits with a message
written from the changes, then pushes. The phone says how it went.

**Teams messages, for an agent.** In an agent's chat on the phone, the **+** button offers **Teams
Messages**. Your computer opens Teams then (the same Chrome with no window that Fetch uses, so
nothing is marked as read) and the phone shows your recent chats, newest first, with a search box. Open
one and its latest messages are there as in Teams, yours too, with their pictures and files. Tap a message
to tick it; tap another and everything between comes too. **Attach** puts them by the message box so you
can say what to do with them; **Send** sends them as they are. A chat in the Teams list has **Send Messages
to an Agent**, which opens that chat the same way with the unread ones ticked, for a running agent or a new
one. The agent gets the messages as text (who, when, what they replied to) and the pictures attached.
Documents go too (up to six at a time, 25 MB each): they're kept in SharePoint or OneDrive, so the first
time Microsoft's sign-in hands the reader a session there (you're signed in already: nothing to type), then
each document is saved on your computer beside the pictures and the agent is given its path. One that
can't be fetched still goes as its name and link, with the reason.

**WhatsApp messages, for an agent.** With the WhatsApp list turned on and reading a WhatsApp (see below),
the **+** button offers **WhatsApp Messages** too, and a chat in the WhatsApp list has **Send Messages to
an Agent**: the same picker, reading the same way Fetch does, with nothing marked as read. Pictures go
attached, documents (up to six at a time, 25 MB each) are saved on your computer and the agent is given
their paths; voice messages, videos and stickers go as a word saying what they were.

**How it reaches the agents.** Claude Code writes each conversation to a file as it goes, and that's what the
phone shows as a chat. What you type on the phone is typed into the session where it already runs, in the
same terminal window, with nothing closed or restarted: Ideas borrows the window's end of the terminal from
the terminal app (Linux lets a program do that to another program of yours unless ptrace is restricted, as
on Ubuntu by default; there the phone offers to continue the session in a new window instead). Agents Ideas
opens itself run inside [tmux](https://github.com/tmux/tmux), on a tmux server of their own (`tmux -L ideas`,
so your own tmux is untouched), where the phone can also show the terminal screen as it is. Closing such a
window leaves the agent working; `tmux -L ideas attach` brings it back. To scroll in one, use the mouse
wheel; hold <kbd>Shift</kbd> to select text. Images you send from the phone are kept for a week in
`~/.local/share/ideas/remote/uploads`.

**Security.** Remote Access can type into your terminals, so it's locked down:

- **Every phone proves who it is with a key of its own**: a random 192-bit key it got when it asked to
  link, kept in the page's storage on the phone and sent with every request. Your computer keeps only its
  hash. Without a linked phone's key, nothing but the page itself and the linking step answers.
- **Linking only works while the Remote Access dialog is open**, with a one-time code that changes every
  minute (it sits after the `#` in the address, which browsers never send), and **only when you press
  Allow** on the computer.
- **Unlink** a device in the dialog (or **Unlink All**), or from the phone's own menu, and its key stops
  working at once.
- **Everything linked devices do is logged** (what they typed, which keys, what they started, from which
  address) in `~/.local/share/ideas/remote/audit.log`: **Show Activity Log** in the dialog. Failed and
  refused linking attempts are logged too. The dialog shows when and from where each device was last active.
- Too many wrong linking codes pause linking for a while. Slow or silent connections are dropped.
- Only your Worker can pass requests to your computer: it has to show the secret only it and your
  computer know (made by Ideas, kept in `~/.local/share/ideas/remote/relay.json`, readable by you alone).
- The page itself allows no scripts or connections to anywhere but your computer (a strict Content
  Security Policy) and can't be framed by another site.
- A linked phone can read and change your lists (the Wallet only with its password, if it has one), start
  an agent in your home folder or a folder you linked to a list, type into the coding agents running on
  your computer, and end the ones Ideas started.

Keep in mind that a linked phone can type anything into those agents, the same as you at your keyboard,
so treat it like your keyboard: lock it, and unlink it if you lose it.

It keeps running when Ideas is closed (as the systemd user unit `ideas-remote`), until you turn it off.
It needs `tmux`, `openssl` and Node.js, which the installer adds. From a terminal, `python3 ideas_remote.py` shows its status.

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

Shopping and Wallet are built in (and Canvas, Teams, WhatsApp and Reminders, once you turn them on); they can't be deleted or renamed (an existing list called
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
- **Answering.** An unread chat's details have a box under its messages; what you write there and send is
  posted in that chat (not in channels), once. That one request is the only thing Ideas lets through
  that changes anything in Teams, and only at the moment you press Send. The chat stays unread. The same
  box is in the chat's sheet on your phone.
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

## WhatsApp

WhatsApp is off until you turn it on under **Preferences → Modules**. The first time you open the
WhatsApp list it offers the ways to add your WhatsApp; pick one:

- **Use *the WhatsApp you're signed in to***: if WhatsApp Web is signed in somewhere on this computer (a
  WhatsApp app made from Chrome, such as "WhatsApp 2", or Chrome itself), Ideas finds it and it's one
  press. Nothing else to set up.
- **Link with Your Phone**: Ideas shows the code WhatsApp Web would, and you scan it with your phone
  (WhatsApp → Settings → Linked Devices → Link a Device). That's once. Ideas then has a linked device of
  its own and reads any time without touching your other windows, like WhatsApp Web on a second
  computer. The first fetch after linking takes up to a minute for your chats to come over.

**More than one account.** The **Accounts** button in the list's heading adds another the same two ways,
and renames, links again or removes the ones you have. With several, the heading has a switch: **All**,
and each account with how many chats are unread in it; in All, every chat says which account it's in.
The phone has the same switch at the top of its WhatsApp list.

The WhatsApp list shows one entry per chat with messages you haven't read, newest first: who it's with (or
the group's name), how many are unread, and the unread messages themselves as the entry's notes, a picture
or a file as a word in its place. Archived chats, channels and status updates are left out. It's fetched
only when you press **Fetch**; every account is read, and one that can't be says why without stopping
the others.

- **An account in a WhatsApp app** (like WhatsApp 2): there's nothing for you to do when you fetch, from
  the computer or from your phone. If the app is closed, Ideas reads its session in the background. If
  it's open, Ideas closes it for a few seconds, reads, and opens it again (two copies at once would get
  one logged out), and doesn't finish until the app is back. Ideas never signs that account out or
  deletes anything of it.
  - *Without closing it at all:* the account's menu has **Read It Without Closing It…**. The app is then
    started with Chrome's debugging port, and Ideas reads its open window in place. The port is reachable
    only from this computer, but any program running here as you could use it to read and control that
    window, so it's off until you turn it on.
- **An account in your everyday Chrome**: Ideas won't close your browser, so that account can only be
  read while Chrome is shut. To have it at any time, add it with **Link with Your Phone** instead.
- **Nothing is marked as read.** WhatsApp tells people you've read their messages when a chat is opened in
  a window you're looking at. Ideas runs WhatsApp Web in a Chrome with no window, never opens a chat (the
  messages are read from what WhatsApp Web keeps on this computer), tells the page it's in the background,
  and replaces WhatsApp Web's own functions for "seen", "played", "online" and "typing" with ones that do
  nothing. Nothing is typed or clicked. One thing no linked device can avoid: a message that arrives
  while it's reading counts as *delivered* (two grey ticks), as it does when it reaches your phone.
- **Answering.** An unread chat's details have a box under its messages; what you write there and send is
  sent in that chat, and that is the one thing Ideas ever sends on WhatsApp. It's sent once, the chat
  stays unread, nothing shows you as typing, and Ideas only says "sent" when WhatsApp has taken the
  message; if it hasn't, it says so and keeps your words. The same box is in the chat's sheet on your
  phone.
- Unlike Teams, there are no separate requests to watch and refuse here (everything WhatsApp says goes down
  one encrypted connection), so the points above are the whole of it. If WhatsApp changes its web app so
  that Ideas can't find those functions any more, it still never opens a chat.
- A device Ideas linked itself lives in a Chrome profile of its own (under `~/.local/share/ideas/`),
  separate from the browsers you use. Under Linked Devices on your phone it shows up as Google Chrome;
  WhatsApp signs a linked device out by itself when your phone hasn't been online for two weeks, and
  Ideas then offers **Link Again…**.
- A chat you read on your phone leaves the list at the next fetch. Ticking one off here hides it until a new
  message arrives in it.
- **Remove…** takes an account out of Ideas. For a device Ideas linked itself, that signs the device out
  and deletes its profile. For an account in an app or browser of yours, Ideas only forgets it: your
  sign-in there isn't touched.
- WhatsApp Web's insides aren't a public interface and change now and then. If a fetch or an answer stops
  working after one of their updates, `~/.local/share/ideas/orders-runtime/bin/python ideas_whatsapp.py
  --probe` prints what Ideas finds in there, in counts and names of WhatsApp's own code only: no names
  of people, no messages.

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
`ideas_remote.py` Remote Access (`ideas_web.py` the lists for the phone, `ideas_chat.py` Claude Code conversations as a chat, `ideas_usage.py` how much of the Cloudflare plan is used; the phone's page in `remote_web/` and the QR code from `ideas_qr.py`), `ideas_git.py` the
commit-and-push feature, `ideas_canvas.py` the Canvas reader, `ideas_teams.py` the Teams reader, `ideas_whatsapp.py` the WhatsApp reader, `ideas_presence.py` Keep Me Available, `ideas_icloud.py` the iCloud Reminders reader, `ideas_track.py` carrier detection and package tracking
(`python3 ideas_track.py <number>` shows what Ideas sees for a package). Run `./ideas` from a clone to try your changes.

If Ideas is useful to you, please ⭐ **star the repo**. It helps other people find it.

## License

[MIT](LICENSE)
