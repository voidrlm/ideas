"""List your unread WhatsApp messages without marking anything as read, and send a reply you wrote.

Run as a script in the same Python as ideas_orders (its runtime, with Playwright) and prints one JSON
object.  No GTK in here.

Accounts.  Ideas reads as many WhatsApps as you add (the setting whatsapp_accounts).  Each is one of:
  * a WhatsApp you're already signed in to on this computer: a WhatsApp app with a browser profile of its
    own, or your everyday browser.  Nothing to set up, and Ideas never signs it out or deletes it;
  * a linked device of Ideas' own, in a Chrome profile no window ever shows.  You link it once (--link
    prints the code WhatsApp Web shows, and Ideas draws it for your phone to scan); after that the
    profile holds the keys.  This is the one that works for anybody, whatever else is on the computer.
A linked device can't be copied, two copies of one would break each other, so Ideas never runs a second
Chrome beside one that's open on the same profile (see chrome()).

Why nothing is marked as read.  WhatsApp tells people you've read their messages when a chat is opened
on the screen of a window you're looking at.  Here:
  * No chat is ever opened.  Nothing on the page is clicked or typed into.  The chats and messages are
    read out of what WhatsApp Web keeps in memory, and older ones are loaded with the function it uses
    itself when you scroll up, which reads this computer's copy.
  * The page is told it is hidden and not in focus, which is when WhatsApp marks nothing as seen and
    doesn't show you as online.
  * WhatsApp Web's own functions that send "seen", "played" and "online", and that say you're typing,
    are replaced with ones that do nothing (REFUSE below), so even a chat that did open would stay unread.
Everything WhatsApp says travels down one encrypted connection, so unlike ideas_teams there is no way to
watch the requests and refuse the ones that write: the three things above are what there is.  What a
linked device can't avoid: messages that arrive while it's reading count as delivered (two grey ticks),
as they do on your phone.

The one thing it writes.  A reply: words you typed, to a chat that's in your list, handed to the function
WhatsApp Web's own message box uses.  Nothing else about the chat changes: it isn't opened and isn't
marked as read.

Output: {"ok": true, "chats": [chat, ...], "read": [account, ...]} | {"ok": false, "error": "...",
         "setup": true if no WhatsApp has been added}
chat:    {"id", "account", "kind", "title", "url", "time", "unread", "last", "messages": [message, ...]}
         newest first; kind: chat | group; id: "<account>|<the chat's id in WhatsApp>"
message: {"id", "from", "time", "text", "quote": {"from", "text"} | null, "url"}                oldest first
account: {"id", "name", "ok", "count", "number"} | {"id", "name", "ok": false, "error", "link" | "signin" | "busy": true}

    ~/.local/share/ideas/orders-runtime/bin/python ideas_whatsapp.py [--link | --serve | --unlink | --probe | --send]
                                                                     [--account=ID]

--link    a line of JSON each time the code to scan changes ({"qr": "..."}), then {"linked": true, "name"}
          or {"linked": false, "error"}.  It ends when stdin closes.  (--account: one of Ideas' own, or
          --new: one that isn't in your accounts yet, as JSON.)
--serve   keeps Chrome open for a while and answers questions, a line of JSON each, for choosing messages
          on the phone and replying: the same questions and answers as ideas_teams --serve, for every
          account at once.
--send    reads {"chat", "text"} from stdin and sends that reply.
--unlink  signs one of Ideas' own linked devices out and deletes its profile (--account).
--probe   what WhatsApp Web looks like inside, in counts and names of fields: no names, no messages.
"""

import asyncio
import base64
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I: find ideas_orders
import ideas_orders as orders  # noqa: E402
from ideas_orders import Problem  # noqa: E402

# Where a WhatsApp is signed in: each account is a Chrome user-data-dir (see "your accounts" below).
#   * a browser you already use.  WhatsApp lets one copy of a device run at a time, so Ideas never runs a
#     second one beside it:
#       - it's closed: a Chrome with no window is opened on its profile for the moment (chrome());
#       - a WhatsApp app (a window that is nothing but WhatsApp, with a profile of its own: is_app) that's
#         open is closed, read the same way, and opened again as it was.  Your everyday browser is never
#         closed (Busy);
#       - only if you've turned it on (the setting whatsapp_live): the app is started with LIVE_FLAG, and
#         its open window is read in place over Chrome's debugging port (Cdp).  That port lets any
#         program running as you on this computer drive that window, which is why it's your choice and
#         off until you make it;
#     and it is never signed out or deleted by Ideas.
#   * a linked device of Ideas' own (own: true), set up once with --link.
SELF_PROFILE = os.path.join(os.path.dirname(orders.RUNTIME), "whatsapp-chrome")       # the first of Ideas' own
URL = "https://web.whatsapp.com/"
HOST = "web.whatsapp.com"
HOME = os.path.expanduser("~")
LAUNCHER_DIR = os.path.join(HOME, ".local", "share", "applications")
LIVE_FLAG = "--remote-debugging-port"     # with this, an open window can be read in place (see Cdp)
# Everyday browsers that may be signed in to WhatsApp Web: (name, user-data-dir).  Their "Default" profile.
BROWSERS = (
    ("Google Chrome", os.path.join(HOME, ".config", "google-chrome")),
    ("Chromium", os.path.join(HOME, ".config", "chromium")),
)
FIRST = "main"           # the id of the WhatsApp that was read before there could be several
SEP = "|"                # "<account>|<chat>": a chat's id everywhere outside this file

READY_WAIT = 75          # seconds for WhatsApp Web to connect
SETTLE = 12              # at most this long after connecting for what came while it was closed
LINK_WAIT = 300          # seconds the code to scan is offered
FIRST_SYNC = 90          # seconds, after linking, for your chats to come over from the phone
MAX_CHATS = 60
PAGE_SIZE = 50           # newest unread messages read per chat
RECENT_CHATS = 200       # chats offered to choose from, newest first
THREAD_SIZE = 60         # newest messages of the chat you open
SEND_WAIT = 25           # seconds for WhatsApp to say a reply has gone
REPLY_MAX = 4000         # characters in a reply
IDLE = 100               # seconds --serve stays open with nothing asked
BORROWED_IDLE = 20       # the same, when an app had to be closed for it: it's opened again when this ends
MEDIA_LIMIT = 12 << 20   # a picture
DOC_LIMIT = 25 << 20     # a document bigger than this isn't fetched
DOCS_AT_ONCE = 6         # documents fetched for the messages chosen at one time
CHUNK = 3 << 20          # a file comes out of the page in pieces this big
MEDIA_KINDS = ((b"\xff\xd8\xff", "jpg", "image/jpeg"), (b"\x89PNG\r\n", "png", "image/png"),
               (b"GIF8", "gif", "image/gif"), (b"RIFF", "webp", "image/webp"))
UNPAIRED = ("UNPAIRED", "UNPAIRED_IDLE")
NOT_LINKED = "WhatsApp isn't linked yet. Open the WhatsApp list in Ideas on your computer and press Link."
NO_ACCOUNT = "No WhatsApp has been added yet. Open the WhatsApp list in Ideas on your computer and add yours."


class NotLinked(Problem):
    """WhatsApp Web shows its code to scan: this profile isn't one of your linked devices (any more)."""

    def __init__(self, name=""):
        super().__init__(f"{name} isn't linked to your phone any more. Open the WhatsApp list in Ideas on your "
                         "computer and link it again." if name else NOT_LINKED)


class NotSignedIn(Problem):
    """The browser Ideas was told to read isn't signed in to WhatsApp Web (or was signed out)."""

    def __init__(self, name="WhatsApp"):
        super().__init__(f"{name} isn't signed in to WhatsApp Web. Open {name}, sign in, then try again.")


class Busy(Problem):
    """Your everyday browser is open on that profile, and Ideas doesn't close that: only one Chrome can
    be on a profile, and WhatsApp allows one copy of a device."""

    def __init__(self, name="WhatsApp"):
        super().__init__(f"{name} is open, and Ideas doesn't close your everyday browser to read WhatsApp. To read "
                         "this WhatsApp at any time, link it in Ideas on your computer: the WhatsApp list, then "
                         "Accounts, then Link with Your Phone.")


# What WhatsApp Web's own code is kept from doing, by module and function (see the top of this file).
REFUSE = {
    # a chat counted as seen, by you looking at it or by "Mark as read" / "Mark as unread"
    "WAWebUpdateUnreadChatAction": ["sendSeen", "sendSeenDebounced", "markSeen", "markUnread", "markUnseen"],
    "WAWebChatSendConversationSeen": ["sendConversationSeen"],
    # the blue ticks themselves
    "WAWebSendReadReceiptJob": ["markChatRead", "markEditedMsgsRead", "markStatusRead", "sendAddOnReadReceipts"],
    # a voice message counted as played, a channel's post as viewed
    "WAWebMarkPlayedMsgAction": ["markPlayed"],
    "WAWebNewsletterSendViewReceiptAction": ["sendViewReceipt"],
    # "online", "typing…", "recording…"
    "WAWebPresenceChatAction": ["sendPresenceAvailable", "markComposing", "markRecording"],
    "WAWebContactPresenceBridge": ["setPresenceAvailable"],
    "WAWebChatStateBridge": ["sendChatStateComposing", "sendChatStateRecording"],
}
SEEN_GUARD = "WAWebUpdateUnreadChatAction.sendSeen"

# Runs in WhatsApp Web's page: before its own code in a Chrome of Ideas' (where the page is also told it's
# in the background and the functions of REFUSE are replaced), or, LIVE, in the window of a browser you're
# using, where nothing about the page is changed: it only gets window.__ideas, which reads.
INIT_JS = r"""(() => {
  const LIVE = __LIVE__;
  if (location.hostname !== '__HOST__' || (window.__ideas && !LIVE)) return;
  // The page believes it's in the background.
  if (!LIVE) try {
    Object.defineProperty(Document.prototype, 'visibilityState', { get: () => 'hidden', configurable: true });
    Object.defineProperty(Document.prototype, 'hidden', { get: () => true, configurable: true });
    Document.prototype.hasFocus = () => false;
  } catch (e) {}

  const REFUSE = __REFUSE__;
  const HARD = { 'WAWebChatSendConversationSeen.sendConversationSeen': true };
  const refused = [];
  const map = () => { try { return window.require('__debug').modulesMap || null; } catch (e) { return null; } };
  const req = (name) => { try { return window.require(name) || null; } catch (e) { return null; } };
  // A module WhatsApp has already run itself: asking for one it hasn't would run it before its time.
  const got = (name) => {
    if (typeof window.require !== 'function') return null;
    const m = map();
    if (m && !(m[name] && m[name].factoryFinished)) return null;
    return req(name);
  };

  function refuse(label) {
    const f = function () {
      if (refused.length < 200) refused.push(label);
      return HARD[label] ? Promise.reject(new Error('Ideas only reads')) : Promise.resolve();
    };
    f.__ideas = true;
    return f;
  }
  function put(x, name, f) {
    try { x[name] = f; } catch (e) {}
    if (x[name] !== f) {
      try { Object.defineProperty(x, name, { value: f, writable: true, configurable: true, enumerable: true }); } catch (e) {}
    }
    return x[name] === f;
  }
  // Replace the functions of REFUSE; force: also in modules WhatsApp hasn't run yet.
  function guard(force) {
    const placed = [], missing = [];
    if (LIVE) return { placed, missing };           // your own window keeps working as it does
    if (typeof window.require !== 'function') return { placed, missing: ['require'] };
    for (const mod of Object.keys(REFUSE)) {
      const x = force ? req(mod) : got(mod);
      for (const name of REFUSE[mod]) {
        const label = mod + '.' + name;
        if (x && typeof x[name] === 'function' && (x[name].__ideas || put(x, name, refuse(label)))) placed.push(label);
        else missing.push(label);
      }
    }
    const P = force ? req('WASendPresenceStatusProtocol') : got('WASendPresenceStatusProtocol');
    if (P && typeof P.sendPresenceStatusProtocol === 'function' && !P.sendPresenceStatusProtocol.__ideas) {
      const real = P.sendPresenceStatusProtocol;
      const f = function (a) {
        if (a && a.status === 'available') { if (refused.length < 200) refused.push('online'); return Promise.resolve(); }
        return real.apply(this, arguments);
      };
      f.__ideas = true;
      put(P, 'sendPresenceStatusProtocol', f);
    }
    return { placed, missing };
  }
  const watch = LIVE ? 0 : setInterval(() => { try { if (!guard(false).missing.length) clearInterval(watch); } catch (e) {} }, 150);

  // ---- reading

  const arr = (c) => (!c ? [] : typeof c.getModelsArray === 'function' ? c.getModelsArray()
    : Array.isArray(c.models) ? c.models : Array.isArray(c._models) ? c._models : Array.isArray(c) ? c : []);
  const sid = (id) => {
    if (!id) return '';
    if (typeof id === 'string') return id;
    if (typeof id._serialized === 'string') return id._serialized;
    try { const s = String(id); return s === '[object Object]' ? '' : s; } catch (e) { return ''; }
  };
  const str = (v) => (typeof v === 'string' ? v.trim() : '');
  const first = (...tries) => {
    for (const f of tries) { try { const v = str(f()); if (v) return v; } catch (e) {} }
    return '';
  };
  const within = (p, ms) => Promise.race([Promise.resolve(p), new Promise((_, no) => setTimeout(() => no(new Error('slow')), ms))]);
  const serverOf = (id) => (sid(id).split('@')[1] || '');
  const userOf = (id) => sid(id).split('@')[0].split(':')[0];
  const phone = (id) => (serverOf(id) === 'c.us' && /^\d{6,}$/.test(userOf(id)) ? '+' + userOf(id) : '');

  function contactName(c, msg) {
    const G = req('WAWebFrontendContactGetters');
    return first(() => c.name, () => c.verifiedName, () => c.pushname, () => msg.notifyName,
                 () => G.getFormattedName(c), () => c.formattedName, () => c.shortName);
  }
  // Is this id yours?  (You have two: your number, and the id WhatsApp uses in its place.)
  function isMe(wid) {
    const u = userOf(wid);
    if (!u) return false;
    const mine = [];
    try { mine.push(userOf(req('WAWebConnModel').Conn.wid)); } catch (e) {}
    const U = req('WAWebUserPrefsMeUser');
    for (const f of ['getMaybeMePnUser', 'getMaybeMeLidUser']) { try { mine.push(userOf(U[f]())); } catch (e) {} }
    return mine.includes(u);
  }
  function who(wid, msg) {
    if (!msg && isMe(wid)) return 'You';
    let c = null;
    try { c = msg && msg.senderObj; } catch (e) {}
    if (!c && wid) { try { c = req('WAWebCollections').Contact.get(wid); } catch (e) {} }
    return contactName(c, msg) || phone(wid);
  }
  // chat | group; '' for what isn't a chat: status updates, channels, broadcast lists
  function kindOf(c) {
    const s = serverOf(c && c.id);
    return s === 'g.us' ? 'group' : s === 'c.us' || s === 'lid' ? 'chat' : '';
  }
  function titleOf(c) {
    return first(() => c.formattedTitle, () => c.name, () => c.groupMetadata.subject, () => contactName(c.contact, null))
      || phone(c.id) || 'Chat';
  }

  const TEXT = { chat: 1, buttons_response: 1, list_response: 1, template_button_reply: 1, interactive_response: 1 };
  const SKIP = { revoked: 1, e2e_notification: 1, notification: 1, notification_template: 1, gp2: 1, protocol: 1,
                 broadcast_notification: 1, newsletter_notification: 1, call_log: 1, debug: 1, debug_placeholder: 1,
                 history_bundle: 1, 'group-history': 1, message_history_notice: 1, keep_in_chat: 1, pin_message: 1,
                 pinned_message: 1, reaction: 1, reaction_enc: 1, poll_update: 1, event_response: 1, loading_media: 1,
                 biz_content_placeholder: 1, biz_cover_photo: 1, 'biz-cover-photo': 1, automated_greeting_message: 1,
                 message_edit_encrypted: 1, event_edit_encrypted: 1, comment: 1, unknown: 1 };
  let systemTypes = null;
  function isSystem(type) {
    if (SKIP[type]) return true;
    if (systemTypes === null) {
      systemTypes = new Set();
      try { for (const t of req('WAWebMsgType').SYSTEM_MESSAGE_TYPES || []) systemTypes.add(t); } catch (e) {}
    }
    return systemTypes.has(type);
  }
  const clock = (s) => { s = Math.round(Number(s) || 0); return s > 0 ? ' ' + Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0') : ''; };
  const words = (type) => '[' + String(type || 'message').replace(/[_-]+/g, ' ') + ']';

  // What a message quoted, and its words: {from, text}.
  function quoteOf(m) {
    let q = null;
    try { q = m.quotedMsg; } catch (e) {}
    if (!q || typeof q !== 'object') return null;
    const t = str(q.type) || 'chat';
    const text = TEXT[t] ? str(q.body) : str(q.caption) || (t === 'image' ? '[picture]' : t === 'document' ? '[file' + (str(q.filename) ? ': ' + str(q.filename) : '') + ']'
      : t === 'ptt' ? '[voice message]' : words(t));
    let from = '';
    try { from = who(m.quotedParticipant, null); } catch (e) {}
    return text || from ? { from, text: text.slice(0, 300) } : null;
  }

  // A message as plain values, or null for what isn't one (someone joined, a call, a deleted message…).
  function plain(m) {
    if (!m || !m.id) return null;
    const type = str(m.type);
    if (!type || isSystem(type)) return null;
    const o = { id: sid(m.id), mine: !!m.id.fromMe, t: Number(m.t) || 0, type, from: '', text: '', quote: null,
                picture: null, file: null };
    if (!o.id) return null;
    if (!o.mine) { try { o.from = who(m.author || m.from, m); } catch (e) {} }
    const body = typeof m.body === 'string' ? m.body : '', cap = str(m.caption);
    let once = false;
    try { once = !!m.isViewOnce; } catch (e) {}
    if (TEXT[type]) o.text = body.trim();
    else if (type === 'image') {
      if (once) o.text = '[a photo to view once]';
      else { o.picture = { w: Number(m.width) || 0, h: Number(m.height) || 0, size: Number(m.size) || 0 }; o.text = cap; }
    } else if (type === 'video') o.text = [once ? '[a video to view once]' : m.isGif ? '[GIF]' : '[video' + clock(m.duration) + ']', cap].filter(Boolean).join(' ');
    else if (type === 'ptt') o.text = '[voice message' + clock(m.duration) + ']';
    else if (type === 'audio') o.text = '[audio' + clock(m.duration) + ']';
    else if (type === 'document') {
      const name = str(m.filename) || cap || 'document';
      o.file = { name, type: (/\.([A-Za-z0-9]{1,8})$/.exec(name) || [])[1] || '', size: Number(m.size) || 0 };
      o.text = cap && cap !== name ? cap : '';
    } else if (type === 'sticker') o.text = '[sticker]';
    else if (type === 'location') {
      const at = [str(m.loc), Number(m.lat) && Number(m.lng) ? Number(m.lat).toFixed(5) + ', ' + Number(m.lng).toFixed(5) : ''].filter(Boolean).join(' ');
      o.text = '[location' + (at ? ': ' + at : '') + ']';
    } else if (type === 'vcard') o.text = '[contact' + (str(m.vcardFormattedName) ? ': ' + str(m.vcardFormattedName) : '') + ']';
    else if (type === 'multi_vcard') o.text = '[contacts]';
    else if (type === 'poll_creation') {
      let options = [];
      try { options = (m.pollOptions || []).map((p) => str(p && p.name)).filter(Boolean); } catch (e) {}
      o.text = '[poll: ' + str(m.pollName) + (options.length ? ' (' + options.join(' / ') + ')' : '') + ']';
    } else if (type === 'ciphertext') o.text = '[a message that hasn’t reached this computer yet]';
    else o.text = [words(type), cap].filter(Boolean).join(' ');
    o.quote = quoteOf(m);
    return o;
  }

  // …in its chat: with one person, what they wrote goes by the chat's name, as WhatsApp shows it.
  function plainIn(c, m) {
    const p = plain(m);
    if (p && !p.mine && kindOf(c) === 'chat') p.from = titleOf(c);
    return p;
  }

  function chatOf(id) {
    const C = req('WAWebCollections');
    let c = null;
    try { c = C.Chat.get(id); } catch (e) {}
    return c || arr(C && C.Chat).find((x) => sid(x.id) === id) || null;
  }
  const unreadOf = (c) => { const n = Number(c.unreadCount) || 0; return n > 0 ? n : n < 0 || c.markedUnread ? 1 : 0; };

  // A chat's messages, oldest first: what's in memory, and earlier ones until enough(list) says so.
  async function recent(c, enough) {
    const L = req('WAWebChatLoadMessages');
    const seen = new Map();
    const take = (list) => { for (const m of arr(list)) { const k = sid(m && m.id); if (k && !seen.has(k)) seen.set(k, m); } };
    const now = () => [...seen.values()].map((m) => plainIn(c, m)).filter(Boolean).sort((a, b) => a.t - b.t);
    take(c.msgs);
    for (let i = 0; i < 10 && L && typeof L.loadEarlierMsgs === 'function' && !enough(now()); i++) {
      let more = null;
      try { more = await within(L.loadEarlierMsgs({ chat: c }), 9000); } catch (e) {
        try { more = await within(L.loadEarlierMsgs(c), 9000); } catch (e2) { break; }
      }
      const before = seen.size;
      take(more); take(c.msgs);
      if (seen.size === before) break;
    }
    // In the order WhatsApp keeps them, where it has them.
    const order = new Map(arr(c.msgs).map((m, i) => [sid(m && m.id), i]));
    return now().sort((a, b) => a.t - b.t || (order.get(a.id) || 0) - (order.get(b.id) || 0));
  }

  function row(c) {
    let last = null;
    const ms = arr(c.msgs);
    for (let i = ms.length - 1; i >= 0 && !last; i--) last = plainIn(c, ms[i]);
    const said = last ? [last.text, last.picture ? 'Picture' : '', last.file ? last.file.name : ''].filter(Boolean).join(' ') : '';
    return { id: sid(c.id), kind: kindOf(c), title: titleOf(c), t: Number(c.t) || (last ? last.t : 0), unread: unreadOf(c),
             phone: phone(c.id).slice(1), said: said.replace(/\s+/g, ' ').slice(0, 140), by: last && kindOf(c) === 'group' ? last.from : '',
             mine: last ? last.mine : false };
  }
  const listed = () => arr((req('WAWebCollections') || {}).Chat).filter((c) => kindOf(c) && Number(c.t) > 0);

  const api = window.__ideas = {
    refused,
    guard,
    state() {
      const out = { require: typeof window.require === 'function', qr: null, state: null, synced: false, offline: false,
                    chats: 0, name: '', number: '' };
      const q = document.querySelector('[data-ref]');
      if (q) out.qr = q.getAttribute('data-ref') || null;
      const S = got('WAWebSocketModel'), cmd = got('WAWebCmd'), C = got('WAWebCollections'), conn = got('WAWebConnModel');
      if (S && S.Socket) { out.state = S.Socket.state || null; out.synced = S.Socket.hasSynced === true; }
      if (cmd && cmd.Cmd) out.offline = cmd.Cmd.isOfflineDeliveryEnd === true;
      if (C && C.Chat) out.chats = arr(C.Chat).length;
      if (conn && conn.Conn) out.name = str(conn.Conn.pushname);
      if (out.state === 'CONNECTED') {
        const U = got('WAWebUserPrefsMeUser');
        try { out.number = phone(U.getMaybeMePnUser()); } catch (e) {}
        if (!out.number) { try { out.number = phone(conn.Conn.wid); } catch (e) {} }
      }
      return out;
    },
    chats(max) {
      return listed().filter((c) => !c.archive).sort((a, b) => (b.t || 0) - (a.t || 0)).slice(0, max).map(row);
    },
    // The chats with something unread, each with its unread messages.
    async unread(maxChats, perChat) {
      const out = [];
      const some = listed().filter((c) => !c.archive && unreadOf(c)).sort((a, b) => (b.t || 0) - (a.t || 0));
      for (const c of some.slice(0, maxChats)) {
        const n = unreadOf(c), want = Math.min(n, perChat);
        const theirs = (list) => list.filter((m) => !m.mine);
        const ms = theirs(await recent(c, (list) => theirs(list).length >= want)).slice(-want);
        if (ms.length) out.push({ ...row(c), unread: n, messages: ms });
      }
      return out;
    },
    async thread(id, size) {
      const c = chatOf(id);
      if (!c) return null;
      return { ...row(c), messages: (await recent(c, (list) => list.length >= size)).slice(-size) };
    },
    // A reply you wrote, to a chat you already have: given to the function WhatsApp Web's own message box
    // uses.  It has gone when the message is in the chat and WhatsApp's server has taken it (one tick).
    async send(id, text, wait) {
      const c = chatOf(id);
      if (!c || !kindOf(c)) return { error: 'gone' };
      const T = req('WAWebSendTextMsgChatAction');
      if (!T || typeof T.sendTextMsgToChat !== 'function') return { error: 'changed' };
      const had = new Set(arr(c.msgs).map((m) => sid(m && m.id)));
      const mineNow = () => arr(c.msgs).find((m) => m && m.id && m.id.fromMe && !had.has(sid(m.id)) && m.body === text) || null;
      let why = '';
      try { Promise.resolve(T.sendTextMsgToChat(c, text, {})).catch((e) => { why = String(e && e.message || e).slice(0, 120); }); }
      catch (e) { return { error: 'failed', why: String(e && e.message || e).slice(0, 120) }; }
      const until = Date.now() + wait;
      let m = null;
      while (Date.now() < until) {
        m = m || mineNow();
        if (m && Number(m.ack) >= 1) return { id: sid(m.id), t: Number(m.t) || 0 };
        if (m && Number(m.ack) < 0) return { error: 'failed', why: 'refused' };
        if (!m && why && Date.now() > until - wait + 4000) break;
        await new Promise((ok) => setTimeout(ok, 150));
      }
      return m ? { error: 'pending' } : { error: 'failed', why };
    },
    // A picture or a document, fetched and kept here for chunk() to hand over.
    files: {},
    async media(chat, id, limit) {
      const C = req('WAWebCollections');
      let m = null;
      try { m = C.Msg.get(id); } catch (e) {}
      if (!m) { const c = chatOf(chat); m = arr(c && c.msgs).find((x) => sid(x.id) === id) || null; }
      if (!m) return { error: 'gone' };
      let once = false;
      try { once = !!m.isViewOnce; } catch (e) {}
      if (once) return { error: 'once' };
      if (Number(m.size) > limit) return { error: 'big' };
      let buf = null, why = '';
      const asBuffer = async (x) => {
        if (!x) return null;
        if (x instanceof ArrayBuffer) return x;
        if (ArrayBuffer.isView(x)) return x.buffer.slice(x.byteOffset, x.byteOffset + x.byteLength);
        if (typeof x.arrayBuffer === 'function') return await x.arrayBuffer();
        if (x.data) return asBuffer(x.data);
        return null;
      };
      try {
        // WhatsApp's own download measures itself as it goes: it's handed something that takes any note.
        const note = new Proxy(function () {}, {
          get: (t, k) => (k === 'then' ? undefined : k === Symbol.toPrimitive ? () => 0 : note), apply: () => note });
        const dm = req('WAWebDownloadManager').downloadManager;
        buf = await asBuffer(await within(dm.downloadAndMaybeDecrypt({
          directPath: m.directPath, encFilehash: m.encFilehash, filehash: m.filehash, mediaKey: m.mediaKey,
          mediaKeyTimestamp: m.mediaKeyTimestamp, type: m.type, mimetype: m.mimetype,
          signal: new AbortController().signal, downloadQpl: note }), 90000));
      } catch (e) { why = String(e && e.message || e).slice(0, 120); }
      if (!buf) {
        try {
          await within(m.downloadMedia({ downloadEvenIfExpensive: true, isUserInitiated: true, rmrReason: 1 }), 90000);
          const b = m.mediaData && m.mediaData.mediaBlob;
          buf = await asBuffer(b && (typeof b.forceToBlob === 'function' ? b.forceToBlob() : b._blob || b));
        } catch (e) { why = why || String(e && e.message || e).slice(0, 120); }
      }
      if (!buf) return { error: 'failed', why };
      if (buf.byteLength > limit) return { error: 'big' };
      const key = Math.random().toString(36).slice(2);
      api.files[key] = new Uint8Array(buf);
      return { key, size: buf.byteLength, mime: str(m.mimetype) };
    },
    chunk(key, from, size) {
      const all = api.files[key];
      if (!all) return null;
      const part = all.subarray(from, from + size);
      let s = '';
      for (let i = 0; i < part.length; i += 0x8000) s += String.fromCharCode.apply(null, part.subarray(i, i + 0x8000));
      return btoa(s);
    },
    drop(key) { delete api.files[key]; },
    // This linked device, signed out: what Log Out does in WhatsApp Web.
    async logout() {
      if (LIVE) return false;                       // never your own window
      const S = req('WAWebSocketModel');
      if (!S || !S.Socket || typeof S.Socket.logout !== 'function') return false;
      await within(S.Socket.logout(), 15000);
      return true;
    },
    // What's in here, without anyone's names or words.
    async probe() {
      const out = { state: api.state(), guard: guard(true), refused: refused.length, chats: [] };
      out.state.qr = out.state.qr ? out.state.qr.length : null; out.state.name = out.state.name.length;
      const L = req('WAWebChatLoadMessages'), dm = req('WAWebDownloadManager');
      const T = req('WAWebSendTextMsgChatAction');
      out.modules = { load: !!(L && typeof L.loadEarlierMsgs === 'function'),
                      media: !!(dm && dm.downloadManager && typeof dm.downloadManager.downloadAndMaybeDecrypt === 'function'),
                      send: !!(T && typeof T.sendTextMsgToChat === 'function'),
                      sendArgs: T && typeof T.sendTextMsgToChat === 'function' ? T.sendTextMsgToChat.length : -1 };
      // the names of WhatsApp's own code for sending (its code, nobody's words)
      out.senders = Object.keys(map() || {}).filter((k) => /^WAWebSend(Text)?Msg/.test(k)).slice(0, 40);
      out.number = out.state.number ? out.state.number.length : 0; out.state.number = out.number;
      const all = listed();
      out.count = { all: arr((req('WAWebCollections') || {}).Chat).length, chats: all.length, unread: all.filter(unreadOf).length,
                    archived: all.filter((c) => c.archive).length, groups: all.filter((c) => kindOf(c) === 'group').length };
      for (const c of all.sort((a, b) => (b.t || 0) - (a.t || 0)).slice(0, 4)) {
        const before = arr(c.msgs).length;
        let after = -1, err = '';
        try { after = (await recent(c, (list) => list.length >= 30)).length; } catch (e) { err = String(e).slice(0, 80); }
        const types = {};
        for (const m of arr(c.msgs)) types[str(m.type)] = (types[str(m.type)] || 0) + 1;
        const r = row(c);
        out.chats.push({ kind: r.kind, title: r.title.length, unread: r.unread, t: r.t > 0, memory: before, read: after, err, types,
                         named: arr(c.msgs).map((m) => plainIn(c, m)).filter((p) => p && !p.mine && p.from).length });
      }
      return out;
    },
  };
})();"""


def init_js(host=None, live=False):
    return (INIT_JS.replace("__HOST__", host or HOST).replace("__REFUSE__", json.dumps(REFUSE))
            .replace("__LIVE__", "true" if live else "false"))


# --------------------------------------------------------------------------- reading the answers

def iso_time(t):
    """WhatsApp's seconds since 1970 as '2026-12-04T09:00:00Z' ('' for none)."""
    try:
        t = float(t)
    except (TypeError, ValueError):
        return ""
    if t <= 0:
        return ""
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def chat_link(row):
    """Where a chat opens in WhatsApp Web (a chat with one person; a group only has the front page)."""
    return f"https://web.whatsapp.com/send?phone={row['phone']}" if row.get("phone") else URL


def message_words(m):
    """A message as one piece of text: what was written, and a word for its picture or file."""
    file = m.get("file") or {}
    parts = [m.get("text") or "", "[picture]" if m.get("picture") else "",
             f"[file: {file.get('name')}]" if file else ""]
    return " ".join(p for p in parts if p).strip()


def join_id(account, chat):
    return f"{account}{SEP}{chat}"


def split_id(cid):
    """("account", "the chat's id in WhatsApp"); a chat from before there were accounts is the first's."""
    a, sep, chat = str(cid or "").partition(SEP)
    return (a, chat) if sep else ("", a)


def chat_entry(row):
    """An unread chat as the list keeps it."""
    url = chat_link(row)
    msgs = [{"id": m["id"], "from": m.get("from") or "", "time": iso_time(m.get("t")), "text": message_words(m),
             "quote": m.get("quote"), "url": url} for m in row.get("messages") or [] if message_words(m)]
    if not msgs:
        return None
    last = max(int(m.get("t") or 0) for m in row["messages"])
    return {"id": row["id"], "kind": row.get("kind") or "chat", "title": row.get("title") or "Chat", "url": url,
            "time": iso_time(last), "unread": max(int(row.get("unread") or 0), len(msgs)), "last": str(last),
            "messages": msgs}


def chat_row(row):
    """A chat in the list to choose from."""
    return {"id": row["id"], "kind": row.get("kind") or "chat", "title": row.get("title") or "Chat",
            "time": iso_time(row.get("t")), "said": row.get("said") or "", "by": row.get("by") or "",
            "mine": bool(row.get("mine")), "unread": bool(row.get("unread"))}


def thread_messages(messages):
    """A chat's messages as they're shown for choosing, oldest first, yours too:
    {"id", "from", "mine", "time", "text", "quote", "pictures": [{"w", "h"}], "files": [{"name", "type"}]}"""
    out = []
    for m in messages:
        picture, file = m.get("picture"), m.get("file")
        if not (m.get("text") or picture or file):
            continue
        out.append({"id": m["id"], "from": m.get("from") or "", "mine": bool(m.get("mine")),
                    "time": iso_time(m.get("t")), "text": m.get("text") or "", "quote": m.get("quote"),
                    "pictures": [{"w": int(picture.get("w") or 0), "h": int(picture.get("h") or 0)}] if picture else [],
                    "files": [{"name": file.get("name") or "document", "type": file.get("type") or ""}] if file else []})
    return out


def safe_name(name):
    name = re.sub(r"[^\w.\- ]", "_", name or "").strip(" .")
    return name[-90:] or "document"


WHY = {"big": "it's too big", "once": "it can only be viewed once, on your phone",
       "gone": "it isn't there any more", "failed": "WhatsApp didn't give it"}


# --------------------------------------------------------------------------- WhatsApp Web in Chrome

class Cdp:
    """WhatsApp Web's page in a browser window that's already open, asked over Chrome's debugging port.
    The only thing ever sent is Runtime.evaluate, with code that reads: nothing that changes how the page
    sees itself (a testing tool such as Playwright would tell it it's in focus, and a page in focus marks
    what arrives in an open chat as seen)."""

    def __init__(self, port, timeout=120):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/json", timeout=5) as r:
            pages = [t for t in json.load(r) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
                     and urllib.parse.urlsplit(t.get("url") or "").hostname == HOST]
        if not pages:
            raise Problem("WhatsApp isn't open in that window")
        u = urllib.parse.urlsplit(pages[0]["webSocketDebuggerUrl"])
        self.sock = socket.create_connection(("127.0.0.1", u.port or port), timeout=10)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: 127.0.0.1:{u.port or port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            more = self.sock.recv(1)
            if not more:
                raise Problem("That window didn't answer")
            head += more
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise Problem("That window didn't answer")
        self.n = 0

    def _exactly(self, n):
        out = bytearray()
        while len(out) < n:
            more = self.sock.recv(min(1 << 20, n - len(out)))
            if not more:
                raise Problem("That window was closed")
            out += more
        return bytes(out)

    def _send(self, op, data):
        mask, n = os.urandom(4), len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                     if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data)) if n < 4096 else \
            (int.from_bytes(data, "big") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "big")).to_bytes(n, "big")
        self.sock.sendall(head + mask + body)

    def _message(self):
        """The next whole text message."""
        text = bytearray()
        while True:
            a, b = self._exactly(2)
            n = b & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exactly(8))[0]
            data = self._exactly(n) if not b & 0x80 else None
            if data is None:                    # a server never masks
                raise Problem("That window was closed")
            op = a & 0x0F
            if op == 8:
                raise Problem("That window was closed")
            if op == 9:
                self._send(10, data)
                continue
            if op in (0, 1):
                text += data
                if a & 0x80:
                    return json.loads(text.decode("utf-8", "replace"))

    def evaluate(self, js, arg=None):
        """What page.evaluate gives: the value of the function `js` called with `arg`."""
        self.n += 1
        call = f"({js})({'' if arg is None else json.dumps(arg)})"
        self._send(1, json.dumps({"id": self.n, "method": "Runtime.evaluate", "params": {
            "expression": call, "awaitPromise": True, "returnByValue": True}}).encode())
        while True:
            m = self._message()
            if m.get("id") != self.n:
                continue
            res = m.get("result") or {}
            if m.get("error") or res.get("exceptionDetails"):
                raise RuntimeError(str((res.get("exceptionDetails") or {}).get("text") or m.get("error"))[:200])
            return (res.get("result") or {}).get("value")

    def close(self):
        with contextlib.suppress(OSError):
            self.sock.close()


class WhatsApp:
    """One account's WhatsApp Web, to ask.  ctx: a Chrome of Ideas' own (Playwright), which it opens the
    page in.  live: the window of a browser you're using (Cdp), which is asked in place."""

    def __init__(self, acct, ctx=None, live=None):
        self.acct = acct
        self.ctx = ctx
        self.live = live
        self.page = None
        self.guard = {}
        self.borrowed = False       # an app was closed for this, and is opened again when it ends

    async def start(self):
        if self.live:
            await asyncio.to_thread(self.live.evaluate, f"() => {{ {init_js(live=True)}; return true; }}")
            return
        await self.ctx.add_init_script(init_js())
        self.page = await self.ctx.new_page()
        try:
            await self.page.goto(URL, wait_until="domcontentloaded", timeout=orders.PAGE_WAIT)
        except Exception as e:      # noqa: BLE001
            raise Problem("WhatsApp couldn't be reached. Check the internet connection") from e

    async def ask(self, js, arg=None):
        if self.live:
            return await asyncio.to_thread(self.live.evaluate, js, arg)
        return await self.page.evaluate(js, arg)

    async def state(self):
        try:
            return await self.ask("() => (window.__ideas ? window.__ideas.state() : null)") or {}
        except Exception:           # noqa: BLE001 — the page is loading
            return {}

    async def ready(self, wait=READY_WAIT):
        """Wait until WhatsApp is connected and has what arrived while it was closed.  If it asks for its
        code to be scanned, the session is gone: NotLinked for a device of Ideas', else NotSignedIn."""
        began, deadline, since, st = time.time(), time.time() + wait, None, {}
        while time.time() < deadline:
            st = await self.state()
            if st.get("qr") or st.get("state") in UNPAIRED:
                raise NotLinked(self.acct.name) if self.acct.own else NotSignedIn(self.acct.name)
            if self.live and st.get("chats") and (st.get("state") == "CONNECTED" or time.time() - began > 5):
                return st                   # your own window: what it has is what there is
            if st.get("state") == "CONNECTED":
                since = since or time.time()
                on = time.time() - since
                if (st.get("synced") or on > SETTLE / 2) and (st.get("offline") or on > SETTLE) and on > 1.5:
                    self.guard = await self.ask("() => window.__ideas.guard(true)")
                    return st
            else:
                since = None
            await asyncio.sleep(0.4)
        raise Problem(f"{self.acct.name} didn't connect" + (f" ({st['state'].lower()})" if st.get("state") else "") +
                      ". Try again in a minute")

    async def file(self, chat, mid, limit):
        """(bytes, "") of a message's picture or document, or (None, why)."""
        try:
            info = await self.ask("([c, m, l]) => window.__ideas.media(c, m, l)", [chat, mid, limit])
        except Exception:           # noqa: BLE001
            info = {"error": "failed"}
        if not info.get("key"):
            return None, WHY.get(info.get("error"), WHY["failed"])
        data = bytearray()
        try:
            for at in range(0, int(info["size"]), CHUNK):
                part = await self.ask("([k, a, n]) => window.__ideas.chunk(k, a, n)", [info["key"], at, CHUNK])
                data += base64.b64decode(part or "")
        finally:
            with contextlib.suppress(Exception):
                await self.ask("(k) => window.__ideas.drop(k)", info["key"])
        if len(data) != int(info["size"]) or not data:
            return None, WHY["failed"]
        return bytes(data), ""

    async def send(self, chat, text):
        """Send a reply you wrote to one of your chats: {"sent": True, "time"}.  The chat isn't opened and
        isn't marked as read."""
        text = reply_text(text)
        try:
            res = await self.ask("([c, t, w]) => window.__ideas.send(c, t, w)", [chat, text, SEND_WAIT * 1000]) or {}
        except Exception as e:      # noqa: BLE001
            raise Problem(NOT_SENT["unknown"]) from e
        if not res.get("id"):
            raise Problem(NOT_SENT.get(res.get("error"), NOT_SENT["failed"]))
        return {"sent": True, "time": iso_time(res.get("t"))}


NOT_SENT = {
    "gone": "That chat isn't in WhatsApp any more.",
    "changed": "WhatsApp Web has changed, and Ideas can't send from it until it's updated. Reply in WhatsApp for now.",
    "pending": "WhatsApp hasn't confirmed it. It's waiting there and goes out when WhatsApp connects: look in "
               "WhatsApp before you send it again.",
    "failed": "WhatsApp didn't send it. Nothing went out: try again.",
    "unknown": "WhatsApp closed before it confirmed. Look in WhatsApp before you send it again.",
}


def reply_text(text):
    text = str(text or "").replace("\r\n", "\n").strip()
    if not text:
        raise Problem("Write something first")
    if len(text) > REPLY_MAX:
        raise Problem(f"That's too long for one message ({REPLY_MAX} characters at most)")
    return text


async def fetch_unread(w):
    """(chats, guard, your number) of one account."""
    await w.start()
    st = await w.ready()
    rows = await w.ask("([n, k]) => window.__ideas.unread(n, k)", [MAX_CHATS, PAGE_SIZE])
    chats = []
    for c in map(chat_entry, rows or []):
        if c:
            chats.append({**c, "id": join_id(w.acct.id, c["id"]), "account": w.acct.id})
    chats.sort(key=lambda c: c["time"], reverse=True)
    refused = await w.ask("() => window.__ideas.refused.slice()")
    return chats, {"placed": len(w.guard.get("placed") or ()), "missing": w.guard.get("missing") or [],
                   "refused": sorted(set(refused or ())), "live": bool(w.live)}, st.get("number") or ""


class Reader:
    """What --serve answers with for one account: your recent chats, a chat's messages, their pictures.
    Reads only, but for send()."""

    def __init__(self, wa):
        self.wa = wa
        self.rows = {}              # the chats that were listed: nothing else is ever asked for
        self.threads = {}           # chat id -> its messages as last read (as the page gave them)
        self.cache = os.path.join(orders.CACHE, "whatsapp-media")

    async def start(self):
        await self.wa.start()
        await self.wa.ready()
        os.makedirs(self.cache, mode=0o700, exist_ok=True)
        for name in os.listdir(self.cache):         # pictures looked at on the phone: a day is plenty
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(os.path.join(self.cache, name)) > 86400:
                    os.remove(os.path.join(self.cache, name))

    async def chats(self):
        rows = await self.wa.ask("(n) => window.__ideas.chats(n)", RECENT_CHATS) or []
        self.rows = {r["id"]: r for r in rows}
        return [chat_row(r) for r in rows]

    async def _known(self, chat):
        if chat not in self.rows:           # this reader was opened after the chats were listed
            await self.chats()
        if chat not in self.rows:
            raise Problem("That chat isn't in the list any more. Close this and open it again")

    async def messages(self, chat):
        await self._known(chat)
        res = await self.wa.ask("([c, n]) => window.__ideas.thread(c, n)", [chat, THREAD_SIZE])
        if not res:
            raise Problem("That chat isn't in the list any more. Close this and open it again")
        self.threads[chat] = res["messages"]
        return {"title": res.get("title") or "Chat", "kind": res.get("kind") or "chat",
                "messages": thread_messages(res["messages"])}

    async def send(self, chat, text):
        await self._known(chat)
        return await self.wa.send(chat, text)

    async def _find(self, chat, mid):
        if chat not in self.threads:
            await self.messages(chat)
        m = next((m for m in self.threads.get(chat) or () if m["id"] == str(mid)), None)
        if not m:
            raise Problem("That message isn't there any more. Close this and open the chat again")
        return m

    async def _picture(self, chat, m):
        """(bytes, extension, content type) of a message's picture, or None."""
        data, _ = await self.wa.file(chat, m["id"], MEDIA_LIMIT)
        kind = next(((ext, ctype) for magic, ext, ctype in MEDIA_KINDS if (data or b"").startswith(magic)), None)
        return (data, *kind) if kind else None

    async def picture(self, chat, mid, n):
        """One picture, kept in a file for the phone to be shown: {"path", "type"}."""
        m = await self._find(chat, mid)
        if n != 0 or not m.get("picture"):
            raise Problem("No such picture")
        stem = os.path.join(self.cache, hashlib.sha256(f"{self.wa.acct.id} {chat} {m['id']}".encode()).hexdigest()[:32])
        for _, ext, ctype in MEDIA_KINDS:
            if os.path.exists(f"{stem}.{ext}"):
                return {"path": f"{stem}.{ext}", "type": ctype}
        got = await self._picture(chat, m)
        if not got:
            raise Problem("That picture couldn't be read")
        data, ext, ctype = got
        _write_private(f"{stem}.{ext}", data)
        return {"path": f"{stem}.{ext}", "type": ctype}

    async def take(self, chat, ids, into):
        """The messages you chose, their pictures and documents saved in `into` for an agent to open
        ("saved": the pictures' file names; one that couldn't be read is counted in "missed".  A document
        that was fetched has "saved": its file's name; one that wasn't has "why")."""
        if not os.path.isdir(into):
            raise Problem("Nowhere to keep the pictures")
        wanted = list(dict.fromkeys(str(i) for i in ids))
        for i in wanted:
            await self._find(chat, i)
        chosen = [m for m in self.threads[chat] if m["id"] in set(wanted)]      # in the order of the chat
        shown = {m["id"]: m for m in thread_messages(chosen)}
        out, fetched = [], 0
        for m in chosen:
            if m["id"] not in shown:
                continue
            stamp = lambda: f"whatsapp-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}"     # noqa: E731
            saved, files = [], []
            if m.get("picture"):
                got = await self._picture(chat, m)
                if got:
                    saved.append(f"{stamp()}.{got[1]}")
                    _write_private(os.path.join(into, saved[-1]), got[0])
            if m.get("file"):
                doc = {"name": m["file"].get("name") or "document", "type": m["file"].get("type") or ""}
                if fetched < DOCS_AT_ONCE:
                    data, why = await self.wa.file(chat, m["id"], DOC_LIMIT)
                else:
                    data, why = None, f"only {DOCS_AT_ONCE} documents are fetched at a time"
                if data:
                    fetched += 1
                    doc["saved"] = f"{stamp()}-{safe_name(doc['name'])}"
                    _write_private(os.path.join(into, doc["saved"]), data)
                else:
                    doc["why"] = why
                files.append(doc)
            out.append({**{k: v for k, v in shown[m["id"]].items() if k != "pictures"}, "files": files,
                        "saved": saved, "missed": (1 if m.get("picture") else 0) - len(saved)})
        return {"messages": out}


class Readers:
    """What --serve answers with: every account's Reader, each opened when it's first needed and kept
    until the end.  Outside, a chat's id says which account it's in (join_id)."""

    def __init__(self, stack):
        self.stack = stack
        self.open = {}              # account id -> Reader
        self.failed = {}            # account id -> why it couldn't be opened

    @property
    def borrowed(self):
        return any(r.wa.borrowed for r in self.open.values())

    async def of(self, aid):
        if aid in self.open:
            return self.open[aid]
        if aid in self.failed:
            raise Problem(self.failed[aid])
        acct = account(aid)
        one = contextlib.AsyncExitStack()
        try:
            reader = Reader(await one.enter_async_context(whatsapp(acct, lock_wait=60)))
            await reader.start()
        except BaseException as e:
            await one.aclose()              # what was opened for it is closed again (an app comes back)
            if isinstance(e, Problem):
                self.failed[aid] = str(e)
            raise
        self.stack.push_async_exit(one)
        self.open[aid] = reader
        return reader

    async def _chats(self, acct):
        try:
            rows = await (await self.of(acct.id)).chats()
        except Problem as e:
            return [], {"account": acct.id, "name": acct.name, "error": str(e)}
        return [{**r, "id": join_id(acct.id, r["id"]), "account": acct.id} for r in rows], None

    async def chats(self):
        accts = accounts()
        if not accts:
            raise Problem(NO_ACCOUNT)
        got = await asyncio.gather(*(self._chats(a) for a in accts))
        rows = sorted((r for rs, _ in got for r in rs), key=lambda r: r["time"], reverse=True)
        problems = [p for _, p in got if p]
        if not rows and problems:
            raise Problem(problems[0]["error"])
        return {"chats": rows[:RECENT_CHATS], "accounts": [{"id": a.id, "name": a.name} for a in accts],
                "problems": problems}

    async def answer(self, q):
        do = q.get("do")
        if do == "chats":
            return await self.chats()
        cid = str(q.get("chat") or "")
        aid, chat = split_id(cid)
        reader = await self.of(aid or first_account().id)
        if do == "messages":
            return {"chat": cid, **(await reader.messages(chat))}
        if do == "picture":
            try:
                n = int(q.get("i") or 0)
            except (TypeError, ValueError):
                n = -1
            return await reader.picture(chat, q.get("id"), n)
        if do == "take":
            return {"chat": cid, **(await reader.take(chat, list(q.get("ids") or ())[:THREAD_SIZE],
                                                      str(q.get("into") or "")))}
        if do == "send":
            return await reader.send(chat, q.get("text"))
        raise Problem("Unknown question")


def _write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


# --------------------------------------------------------------------------- your accounts

def _data_file():
    return os.environ.get("IDEAS_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "ideas", "data.json")


def _settings():
    try:
        with open(_data_file(), encoding="utf-8") as f:
            return json.load(f).get("settings", {}) or {}
    except (OSError, ValueError):
        return {}


def signed_in(profile):
    """Does this Chrome user-data-dir hold a WhatsApp Web session?  (It keeps one in IndexedDB.)"""
    return os.path.isdir(os.path.join(profile, "Default", "IndexedDB",
                                      f"https_{HOST}_0.indexeddb.leveldb"))


def is_ours(profile):
    """Is this one of the profiles Ideas makes for its own linked devices?  (Only those are ever deleted.)"""
    profile, first = os.path.abspath(profile), os.path.abspath(SELF_PROFILE)
    return (os.path.dirname(profile) == os.path.dirname(first)
            and re.fullmatch(re.escape(os.path.basename(first)) + r"(-[0-9a-f]{6})?", os.path.basename(profile)) is not None)


class Account:
    """One WhatsApp that Ideas reads.  own: a linked device of Ideas' (its profile is Ideas' to delete);
    otherwise a browser you use yourself, which Ideas never signs out or deletes."""

    def __init__(self, d):
        self.id = str(d.get("id") or "")
        self.name = str(d.get("name") or "").strip() or "WhatsApp"
        self.profile = os.path.abspath(str(d.get("profile") or ""))
        self.own = bool(d.get("own")) and is_ours(self.profile)
        self.number = str(d.get("number") or "")

    def as_dict(self):
        return {"id": self.id, "name": self.name, "profile": self.profile, "own": self.own, "number": self.number}

    @property
    def usable(self):
        """Is there something to read: a browser that's signed in, or a device of Ideas' that was linked?"""
        if self.own:
            return os.path.isdir(os.path.join(self.profile, "Default", "Local Storage"))
        return signed_in(self.profile)

    @property
    def app(self):
        """Is it a WhatsApp app (a launcher of its own), which Ideas closes and reopens to read?"""
        return not self.own and launcher_of(self.profile) is not None


def accounts(settings=None):
    """Your WhatsApp accounts, in your order.  Before there could be several there was one, chosen with
    whatsapp_profile (a browser's) or Ideas' own: that one is still found."""
    s = _settings() if settings is None else settings
    listed = s.get("whatsapp_accounts")
    if isinstance(listed, list):
        out = []
        for d in listed:
            if (isinstance(d, dict) and re.fullmatch(r"[0-9a-z]{1,12}", str(d.get("id") or "")) and d.get("profile")
                    and d["id"] not in [a.id for a in out]):
                out.append(Account(d))
        return out
    chosen = s.get("whatsapp_profile")
    if chosen and os.path.abspath(chosen) != os.path.abspath(SELF_PROFILE):
        return [Account({"id": FIRST, "name": source_name(chosen), "profile": chosen})]
    if os.path.isdir(os.path.join(SELF_PROFILE, "Default", "Local Storage")):
        return [Account({"id": FIRST, "name": "WhatsApp", "profile": SELF_PROFILE, "own": True})]
    return []


def account(aid, settings=None):
    for a in accounts(settings):
        if a.id == aid:
            return a
    raise Problem("That WhatsApp account isn't in Ideas any more.")


def first_account():
    accts = accounts()
    if not accts:
        raise Problem(NO_ACCOUNT)
    return accts[0]


def new_account(name, profile=None, taken=()):
    """A new account, as it's kept in whatsapp_accounts.  No profile: a linked device of Ideas' own, in a
    profile that's made when it's linked."""
    aid = os.urandom(3).hex()
    while aid in taken:
        aid = os.urandom(3).hex()
    if profile:
        return {"id": aid, "name": name, "profile": os.path.abspath(profile), "own": False, "number": ""}
    first_free = not os.path.exists(SELF_PROFILE) and not any(os.path.abspath(t) == os.path.abspath(SELF_PROFILE) for t in taken)
    return {"id": aid, "name": name, "profile": SELF_PROFILE if first_free else f"{SELF_PROFILE}-{aid}", "own": True,
            "number": ""}


def launchers():
    """The WhatsApp apps on this computer: launchers that open WhatsApp Web in a Chrome profile of their
    own.  [{"name", "profile", "launcher"}]"""
    out = []
    try:
        names = sorted(os.listdir(LAUNCHER_DIR))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".desktop"):
            continue
        path = os.path.join(LAUNCHER_DIR, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read(20000).split("\n")
        except OSError:
            continue
        run = next((line[5:] for line in lines if line.startswith("Exec=")), "")
        where = re.search(r'--user-data-dir=(?:"([^"]+)"|(\S+))', run)
        if not where or HOST not in run or "chrom" not in os.path.basename(run.split(" ")[0]).lower():
            continue
        title = next((line[5:].strip() for line in lines if line.startswith("Name=")), "") or "WhatsApp"
        out.append({"name": title, "profile": os.path.abspath(os.path.expanduser(where.group(1) or where.group(2))),
                    "launcher": path})
    return out


def launcher_of(profile):
    return next((x["launcher"] for x in launchers() if x["profile"] == os.path.abspath(profile)), None)


def source_name(profile):
    """What to call the WhatsApp in this browser profile."""
    profile = os.path.abspath(profile)
    for x in launchers():
        if x["profile"] == profile:
            return x["name"]
    return next((name for name, p in BROWSERS if os.path.abspath(p) == profile), "WhatsApp")


def sources(settings=None):
    """WhatsApps you're already signed in to on this computer and haven't added yet: the WhatsApp apps,
    then your everyday browsers.  [{"name", "profile", "app"}]  app: Ideas can close and reopen it to
    read, so it can be read at any time; an everyday browser only while it's closed."""
    have = {a.profile for a in accounts(settings)}
    out = []
    for x in launchers():
        if x["profile"] not in have and signed_in(x["profile"]):
            have.add(x["profile"])
            out.append({"name": x["name"], "profile": x["profile"], "app": True})
    for name, profile in BROWSERS:
        if os.path.abspath(profile) not in have and signed_in(profile):
            out.append({"name": name, "profile": os.path.abspath(profile), "app": False})
    return out


# --------------------------------------------------------------------------- a browser that's open

def running(pid):
    """Is this process still going?  (One that has ended but hasn't been collected yet isn't.)"""
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as f:
            return f.read().rsplit(")", 1)[-1].split()[0] not in ("Z", "X")
    except (OSError, ValueError, IndexError):
        return False


def in_use(profile):
    """Is a Chrome already open on this profile?  Its SingletonLock points at "<host>-<pid>"."""
    try:
        target = os.readlink(os.path.join(profile, "SingletonLock"))
    except OSError:
        return False
    pid = target.rsplit("-", 1)[-1]
    return pid.isdigit() and running(pid)


def browser_on(profile):
    """(pid, command line) of the browser that's open on this profile, or (None, [])."""
    try:
        pid = int(os.readlink(os.path.join(profile, "SingletonLock")).rsplit("-", 1)[-1])
        if not running(pid):
            return None, []
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except (OSError, ValueError):
        return None, []
    return (pid, argv) if argv else (None, [])


def is_app(profile, argv):
    """Is that browser nothing but a WhatsApp window on a profile of its own?  Such a one Ideas may close
    and open again; anything else (your everyday browser, with its tabs) it never touches."""
    profile = os.path.abspath(profile)
    on_it = any(a.startswith("--user-data-dir=") and os.path.abspath(a.split("=", 1)[1]) == profile for a in argv)
    return on_it and any(a.startswith("--app=") and HOST in a for a in argv)


def live_allowed():
    """Have you said an app's open window may be read in place (and so be started with LIVE_FLAG)?"""
    return _settings().get("whatsapp_live") is True


def launcher_flag(profile, on):
    """Put LIVE_FLAG in the app's launcher, or take it out, so the app starts that way from the dock too.
    Called when you turn the setting on or off, never otherwise."""
    path = launcher_of(profile)
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except (OSError, TypeError):
        return False
    out = []
    for line in lines:
        if line.startswith("Exec="):
            parts = [a for a in line[5:].split(" ") if a and not a.startswith(LIVE_FLAG)]
            if on and parts:
                parts.insert(1, f"{LIVE_FLAG}=0")
            line = "Exec=" + " ".join(parts)
        out.append(line)
    if out != lines:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(out))
        os.replace(tmp, path)
    return True


def live_port(profile):
    """The debugging port of the browser open on this profile, if it was started with one (LIVE_FLAG):
    Chrome writes it down in the profile."""
    _, argv = browser_on(profile)
    if not live_allowed() or not is_app(profile, argv) or not any(a.startswith(LIVE_FLAG) for a in argv):
        return 0
    try:
        with open(os.path.join(profile, "DevToolsActivePort"), encoding="utf-8") as f:
            port = int(f.readline().strip())
    except (OSError, ValueError):
        return 0
    return port if 0 < port < 65536 else 0


def close_app(profile, wait=20):
    """Ask the WhatsApp app open on this profile to quit, as closing its window does.  Its command line,
    to open it again with (reopen_app), or None if it isn't one or is still there."""
    pid, argv = browser_on(profile)
    if not pid or not is_app(profile, argv):
        return None
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return None
    deadline = time.time() + wait
    while time.time() < deadline:
        if not running(pid) and not in_use(profile):
            return argv
        time.sleep(0.25)
    return None


def reopen_app(profile, argv, wait=15):
    """Open the app again as it was, and don't return until it's there (it holds its profile), so that
    whoever reads next finds an app to close and reopen, not a profile that looks free while the app is
    still starting.  With LIVE_FLAG only if you've turned that on (then its open window is read in place
    from now on, and doesn't have to be closed again).  True if it's open."""
    argv = [a for a in argv if not a.startswith(LIVE_FLAG)]
    if live_allowed():
        argv = [argv[0], f"{LIVE_FLAG}=0", *argv[1:]]
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    started = False
    if shutil.which("systemd-run"):         # in a unit of its own: it has to outlive this reader
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            started = subprocess.run(["systemd-run", "--user", "--quiet", "--collect", "--", *argv],
                                     timeout=10, **quiet).returncode == 0
    if not started:
        with contextlib.suppress(OSError):
            subprocess.Popen(argv, start_new_session=True, **quiet)
    deadline = time.time() + wait
    while time.time() < deadline:
        if is_app(profile, browser_on(profile)[1]):
            return True
        time.sleep(0.25)
    return False


# --------------------------------------------------------------------------- the Chrome it runs in

@contextlib.contextmanager
def profile_lock(profile, timeout=240):
    """One Ideas-Chrome at a time per profile.  The lock file sits beside Ideas' own data (never inside a
    browser you use), keyed by the profile path, so fetching and the phone's reader take turns."""
    os.makedirs(orders.CACHE, exist_ok=True)
    key = hashlib.sha256(os.path.abspath(profile).encode()).hexdigest()[:16]
    with open(os.path.join(orders.CACHE, f"whatsapp-{key}.lock"), "w") as f:
        deadline = time.time() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() > deadline:
                    raise Problem("WhatsApp is busy in another fetch. Try again in a minute")
                time.sleep(1)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


@contextlib.asynccontextmanager
async def chrome(acct, must_exist=True, told=None):
    """Chrome with no window on an account's profile, as a Playwright context.  It's closed the way Chrome
    closes, so what WhatsApp wrote down (its keys move on with every message) is kept.

    A browser you use yourself can't be open on its profile at the same time.  If it's a WhatsApp app
    (is_app), it's closed for the moment and opened again afterwards (told["borrowed"] says so).  Your
    everyday browser is never closed: Busy."""
    from playwright.async_api import async_playwright
    profile, reopen = acct.profile, None
    if not acct.own:
        if not signed_in(profile):
            raise NotSignedIn(acct.name)
        if in_use(profile):
            reopen = close_app(profile)
            if in_use(profile):
                raise Busy(acct.name)
    else:
        if must_exist and not acct.usable:
            raise NotLinked(acct.name)
        os.makedirs(profile, mode=0o700, exist_ok=True)
        os.chmod(profile, 0o700)
    if told is not None:
        told["borrowed"] = bool(reopen)
    proc = None
    try:
        proc, port = orders.start_chrome(orders.chrome_binary(""), show=False, profile=profile)
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            try:
                yield browser.contexts[0]
            finally:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(browser.close(), 10)
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
        if reopen:
            for _ in range(20):             # Chrome lets go of the profile a moment after it has gone
                if not in_use(profile):
                    break
                time.sleep(0.25)
            reopen_app(profile, reopen)


async def _open_live(acct):
    """The open window of an account's app, if it can be asked in place."""
    if acct.own or not (signed_in(acct.profile) and in_use(acct.profile)):
        return None
    port = live_port(acct.profile)
    if not port:
        return None
    try:
        return await asyncio.to_thread(Cdp, port)
    except (Problem, OSError, ValueError):
        return None


@contextlib.asynccontextmanager
async def whatsapp(acct, lock_wait=240):
    """An account's WhatsApp to ask (not yet started).  The open window of its app, asked in place, when
    there is one that allows it; otherwise a Chrome with no window on the profile, one at a time."""
    live = await _open_live(acct)
    if not live:
        with profile_lock(acct.profile, timeout=lock_wait):
            live = await _open_live(acct)       # whoever had the profile before may have reopened the app
            if not live:
                told = {}
                async with chrome(acct, told=told) as ctx:
                    w = WhatsApp(acct, ctx)
                    w.borrowed = bool(told.get("borrowed"))
                    yield w
                return
    try:
        yield WhatsApp(acct, live=live)
    finally:
        live.close()


def end_on_term():
    """If this is told to stop (Ideas is quitting, the service is stopping), leave the way a finished
    read does: Chrome is closed properly, and an app that was closed for it is opened again."""
    with contextlib.suppress(Exception):
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)


async def fetch_all():
    """Every account's unread chats.  One that can't be read doesn't stop the others; "read" says how
    each went."""
    end_on_term()
    accts = accounts()
    if not accts:
        return {"ok": False, "error": NO_ACCOUNT, "setup": True}
    chats, read = [], []
    for acct in accts:
        one = {"id": acct.id, "name": acct.name, "ok": False}
        try:
            async with whatsapp(acct) as w:
                got, guard, number = await fetch_unread(w)
            one.update(ok=True, count=len(got), guard=guard, number=number)
            chats += got
        except NotLinked as e:
            one.update(error=str(e), link=True)
        except NotSignedIn as e:
            one.update(error=str(e), signin=True)
        except Busy as e:
            one.update(error=str(e), busy=True)
        except Problem as e:
            one.update(error=str(e))
        except Exception as e:      # noqa: BLE001 — the next account is still read
            one.update(error=f"WhatsApp: {e}"[:300])
        read.append(one)
    chats.sort(key=lambda c: c["time"], reverse=True)
    out = {"ok": any(r["ok"] for r in read), "chats": chats, "read": read,
           "fetched": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    if not out["ok"]:
        out["error"] = read[0]["error"] if len(read) == 1 else " ".join(f"{r['name']}: {r['error']}" for r in read)
    return out


def say(out):
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def _stdin_lines():
    loop = asyncio.get_running_loop()
    lines = asyncio.StreamReader(limit=1 << 20)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    return lines


async def link(acct, wait=LINK_WAIT):
    """--link: offer WhatsApp Web's code until it's scanned, then let your chats come over."""
    if not acct.own:
        raise Problem(f"{acct.name} is a browser of yours: sign in to WhatsApp Web there.")
    lines = await _stdin_lines()
    closed = asyncio.ensure_future(lines.read())           # ends when whoever asked goes away
    with profile_lock(acct.profile, timeout=30):
        async with chrome(acct, must_exist=False) as ctx:
            w = WhatsApp(acct, ctx)
            await w.start()
            deadline, shown, loaded = time.time() + wait, None, time.time()
            while True:
                if closed.done():
                    return
                if time.time() > deadline:
                    say({"linked": False, "error": "The code wasn't scanned in time. Try again."})
                    return
                st = await w.state()
                if st.get("state") == "CONNECTED":
                    break
                if st.get("qr") and st["qr"] != shown:
                    shown = st["qr"]
                    say({"qr": shown})
                elif st.get("state") == "UNPAIRED_IDLE" or (not st.get("qr") and not st.get("state")
                                                           and time.time() - loaded > 45):
                    loaded = time.time()            # the code ran out (or the page never came up): a new one
                    with contextlib.suppress(Exception):
                        await w.page.reload(wait_until="domcontentloaded", timeout=orders.PAGE_WAIT)
                await asyncio.sleep(0.5)
            say({"linking": True})
            # Linked.  Your chats come over from the phone now; leaving before they have would lose them.
            until, count, steady = time.time() + FIRST_SYNC, -1, time.time()
            while time.time() < until and not closed.done():
                st = await w.state()
                if st.get("chats") != count:
                    count, steady = st.get("chats"), time.time()
                if count and (st.get("synced") or time.time() - steady > 12) and time.time() - steady > 4:
                    break
                await asyncio.sleep(0.5)
            with contextlib.suppress(Exception):
                await w.ask("() => window.__ideas.guard(true)")
            say({"linked": True, "name": st.get("name") or "", "number": st.get("number") or "", "chats": count})


async def serve():
    """--serve: answer questions until nothing has been asked for IDLE seconds, or stdin closes.
    The questions and answers are ideas_teams.serve's, with "send" as well."""
    end_on_term()
    lines = await _stdin_lines()
    if not accounts():
        say({"ready": False, "error": NO_ACCOUNT})
        return
    async with contextlib.AsyncExitStack() as stack:
        readers = Readers(stack)
        say({"ready": True})
        while True:
            try:        # an app that was closed for this comes back soon
                line = await asyncio.wait_for(lines.readline(), BORROWED_IDLE if readers.borrowed else IDLE)
            except asyncio.TimeoutError:
                break
            if not line:
                break
            try:
                q = json.loads(line)
                n = q.get("n")
            except (ValueError, AttributeError):
                continue
            try:
                say({"n": n, "ok": True, **(await readers.answer(q))})
            except Problem as e:
                say({"n": n, "ok": False, "error": str(e)})
            except Exception as e:      # noqa: BLE001 — one question going wrong doesn't end the rest
                say({"n": n, "ok": False, "error": f"WhatsApp: {e}"[:300]})


async def send_once():
    """--send: {"chat", "text"} on stdin; that reply, sent."""
    try:
        q = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        q = {}
    end_on_term()
    aid, chat = split_id(q.get("chat"))
    text = reply_text(q.get("text"))
    acct = account(aid) if aid else first_account()
    async with whatsapp(acct, lock_wait=120) as w:
        await w.start()
        await w.ready()
        return {"ok": True, **(await w.send(chat, text))}


async def unlink(aid):
    """--unlink: sign one of Ideas' own linked devices out (so it leaves Linked Devices on your phone)
    and forget its profile.  A browser you use yourself is left completely alone: it's your account, so
    Ideas never signs it out or deletes it — it just stops reading it."""
    acct = account(aid)
    out = False
    if acct.own and is_ours(acct.profile) and os.path.isdir(os.path.join(acct.profile, "Default", "Local Storage")):
        with profile_lock(acct.profile, timeout=30):
            with contextlib.suppress(Exception):
                async with chrome(acct) as ctx:
                    w = WhatsApp(acct, ctx)
                    await w.start()
                    await w.ready(wait=40)
                    out = bool(await w.ask("() => window.__ideas.logout()"))
                    await asyncio.sleep(3)
            forget_profile(acct.profile)
    return {"ok": True, "signed_out": out, "external": not acct.own}


def forget_profile(profile):
    """Delete the profile of a device of Ideas' own.  Never anything else."""
    if not is_ours(profile):
        return
    for _ in range(8):              # Chrome writes a last thing or two after it has gone
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            break
        time.sleep(0.5)


async def probe(aid=""):
    end_on_term()
    async with whatsapp(account(aid) if aid else first_account(), lock_wait=30) as w:
        await w.start()
        await w.ready()
        return {"ok": True, "live": bool(w.live), **(await w.ask("() => window.__ideas.probe()"))}


# --------------------------------------------------------------------------- called by the app

def _args(*more):
    return [orders.ensure_runtime(), "-I", os.path.abspath(__file__), *more]


def run(timeout=420):
    """Fetch in the runtime's Python (ideas_orders.ensure_runtime) and return the result (see the top).
    {"ok": false, "setup": true}: no WhatsApp has been added yet."""
    if not accounts():
        return {"ok": False, "error": NO_ACCOUNT, "setup": True}
    return orders.run_child(_args(), timeout, "Reading WhatsApp failed")


def start_link(acct):
    """Start --link for one of Ideas' own (as new_account() or Account.as_dict() give it: it needn't be
    in your accounts yet); its stdout gives the lines described at the top.  Close its stdin to end it."""
    p = subprocess.Popen(_args("--link", f"--new={json.dumps(acct)}"), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, start_new_session=True)
    orders.CHILDREN.add(p)
    return p


def run_unlink(aid, timeout=90):
    return orders.run_child(_args("--unlink", f"--account={aid}"), timeout, "Unlinking WhatsApp failed")


def run_send(chat, text, timeout=150):
    """Send a reply (see WhatsApp.send): {"ok": true, "sent": true, "time"} | {"ok": false, "error"}."""
    return orders.run_child(_args("--send"), timeout, "Sending to WhatsApp failed",
                            said=json.dumps({"chat": chat, "text": text}))


def main():
    mode = next((a for a in sys.argv[1:] if a in ("--link", "--serve", "--unlink", "--probe", "--send")), "")
    aid = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--account=")), "")
    try:
        if mode == "--link":
            new = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--new=")), "")
            asyncio.run(link(Account(json.loads(new)) if new else account(aid)))
            return
        if mode == "--serve":
            asyncio.run(serve())
            return
        out = asyncio.run(unlink(aid) if mode == "--unlink" else probe(aid) if mode == "--probe"
                          else send_once() if mode == "--send" else fetch_all())
    except asyncio.CancelledError:
        return                      # told to stop: everything was closed on the way out
    except NotLinked as e:
        out = {"ready": False, "linked": False, "ok": False, "error": str(e), "link": True}
    except NotSignedIn as e:
        out = {"ready": False, "linked": False, "ok": False, "error": str(e), "signin": True}
    except Problem as e:
        out = {"ready": False, "linked": False, "ok": False, "error": str(e)}
    except Exception as e:          # noqa: BLE001 — always one line of JSON for whoever asked
        out = {"ready": False, "linked": False, "ok": False, "error": f"WhatsApp: {e}"[:300]}
    say(out)


if __name__ == "__main__":
    main()
