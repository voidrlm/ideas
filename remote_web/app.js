// Ideas on your phone: the page Remote Access serves.  Your lists (lists.js), and the coding agents on
// your computer as a chat you can read and type into.  Talks only to the computer that served it.  The
// phone's own key (from linking, like WhatsApp Web) is kept in this page's storage and sent with every request.
'use strict';

const $ = (sel) => document.querySelector(sel);
const FIT_STORE = 'ideas-remote-fit';
const TAB_STORE = 'ideas-remote-tab';
const LINK_STORE = 'ideas-remote-link';     // a link in progress: {id, secret}, until it's allowed
const KEY_STORE = 'ideas-remote-key';       // this phone's key, once linked
const AGENT_NAMES = { claude: 'Claude Code', codex: 'Codex', openrouter: 'OpenRouter', opencode: 'OpenCode', shell: 'Shell' };
const AGENT_LETTER = { claude: 'C', codex: 'X', openrouter: 'R', opencode: 'O', shell: '$' };
const STATE_TEXT = { working: 'Working', asking: 'Needs you', idle: 'Your turn', ended: 'Ended', outside: 'In a window' };
const VIEWS = ['pair', 'home', 'agents', 'listv', 'chat'];
const IMAGE_BYTES = 170 * 1024;             // an image is shrunk to this before it's sent

function store(name, value, where = localStorage) {
  try {
    if (value === undefined) return where.getItem(name);
    if (value === null) where.removeItem(name); else where.setItem(name, value);
  } catch (e) { /* private mode: it lasts as long as the page */ }
  return null;
}

let linked = false;
let stack = [];                // the screens under the one showing, for Back
let current = null;            // the agent session on screen: {id, ...}
let chatMode = 'chat';         // 'chat' (the conversation) or 'screen' (the terminal as it is)
let wantScreen = false;        // you asked for the terminal, so don't switch back to the chat by itself
let msgs = [], lastN = 0, pending = [], openSteps = new Set(), chatState = '';
let attachments = [];          // to go with the next message: images {b64, url}, text {note, label, sub, text}
let screenHash = '', probe = 0;
let lastStates = {};           // id -> state, to notice an agent finishing
let agentsTimer = null, chatTimer = null, fastUntil = 0, linkTimer = null;
let fit = store(FIT_STORE) || 'fit';
let currentView = null;        // the screen showing
let modelNow = '', effortNow = '', choices = { models: [], efforts: [] };
let shownN = 0;                // the newest message already drawn, so only newer ones animate in
let edgeSwipe = 0;             // when a touch last began at the screen's left edge (the phone's own Back swipe)
const SVGNS = 'http://www.w3.org/2000/svg';
const calm = matchMedia('(prefers-reduced-motion: reduce)');
let cols = 80;

// ---------------------------------------------------------------- talking to the computer

class Unlinked extends Error {}
class Offline extends Error {}        // your computer can't be reached: it's off, or this phone has no signal

async function api(path, body) {
  const opts = { cache: 'no-store', headers: { Authorization: 'Bearer ' + (store(KEY_STORE) || '') } };
  if (body !== undefined) {
    opts.method = 'POST';
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(path, opts);
  } catch (e) {
    throw new Offline("Can't reach your computer. Is it on, with Remote Access turned on?");
  }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { unlinked(); throw new Unlinked(j.error); }
  // The relay answers for your computer when it's off (503, 504); 429 is Cloudflare's daily limit.
  if ([429, 502, 503, 504].includes(r.status)) throw new Offline(j.error || "Can't reach your computer right now.");
  if (!r.ok) throw new Error(j.error || `Your computer answered ${r.status}`);
  return j;
}

function unlinked(message) {
  linked = false;
  stopTimers();
  store(KEY_STORE, null);
  forgetKept();                 // what was saved here for offline goes with the link
  show('pair');
  notLinked(message);
}

function notLinked(message) {
  $('#pair-title').textContent = 'Ideas';
  $('#pair-spin').hidden = true;
  $('#pair-text').textContent = message ||
    'This phone isn’t linked. On your computer, open Ideas → Remote Access, then scan the code it shows.';
  offerScan(true);
}

// ---------------------------------------------------------------- scanning the code, from this page

let scan = null;        // the camera, while it's looking for the code

function offerScan(on) {
  $('#scan-btn').hidden = !(on && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
}

function stopScan() {
  if (!scan) return;
  clearTimeout(scan.timer);
  if (scan.stream) for (const t of scan.stream.getTracks()) t.stop();
  scan = null;
  const video = $('#scan-video');
  video.pause();
  video.srcObject = null;
  $('#scanner').hidden = true;
  $('#scan-stop').hidden = true;
  $('#pair').classList.remove('scanning');
}

// The reader (jsqr.js) is only fetched when it's needed: once, on the phone that's linking.
function loadReader() {
  if (window.jsQR) return Promise.resolve();
  return new Promise((ok, bad) => {
    const s = document.createElement('script');
    s.src = 'jsqr.js';
    s.onload = ok;
    s.onerror = () => { s.remove(); bad(new Error('The code reader couldn’t be loaded. Try again.')); };
    document.head.append(s);
  });
}

async function startScan() {
  stopScan();
  const mine = scan = { stream: null, timer: null }, video = $('#scan-video');
  offerScan(false);
  $('#pair-title').textContent = 'Scan the code';
  $('#pair-text').textContent = 'Starting the camera…';
  $('#pair-spin').hidden = false;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } } });
    if (scan !== mine) { for (const t of stream.getTracks()) t.stop(); return; }       // cancelled meanwhile
    mine.stream = stream;
    await loadReader();
    if (scan !== mine) return;
    video.srcObject = stream;
    await video.play();
  } catch (e) {
    if (scan !== mine) return;
    stopScan();
    notLinked(e && e.name === 'NotAllowedError'
      ? 'This page isn’t allowed to use the camera. Allow it in your browser’s settings for this page, or scan the code with your phone’s Camera app.'
      : e && ['NotFoundError', 'OverconstrainedError', 'NotReadableError'].includes(e.name)
        ? 'The camera couldn’t be used. Scan the code with your phone’s Camera app instead.'
        : (e && e.message) || 'The camera couldn’t be started.');
    return;
  }
  $('#pair-spin').hidden = true;
  $('#scanner').hidden = false;
  $('#scan-stop').hidden = false;
  $('#pair').classList.add('scanning');
  $('#pair-text').textContent = 'On your computer, open Ideas → Remote Access, and point the camera at the code it shows.';
  const canvas = document.createElement('canvas'), pen = canvas.getContext('2d', { willReadFrequently: true });
  const look = () => {
    if (scan !== mine) return;
    if (video.readyState >= 2 && video.videoWidth) {
      const k = Math.min(1, 800 / Math.max(video.videoWidth, video.videoHeight));
      const w = canvas.width = Math.round(video.videoWidth * k), h = canvas.height = Math.round(video.videoHeight * k);
      pen.drawImage(video, 0, 0, w, h);
      const hit = window.jsQR(pen.getImageData(0, 0, w, h).data, w, h, { inversionAttempts: 'dontInvert' });
      if (hit && hit.data && scanned(hit.data)) return;
    }
    mine.timer = setTimeout(look, 150);
  };
  look();
}

// What the camera read.  True when it was Ideas' code (and scanning is over).
function scanned(text) {
  let u = null;
  try { u = new URL(text); } catch (e) { /* not a link */ }
  const code = u && new URLSearchParams(u.hash.slice(1)).get('p');
  if (!code) {
    $('#pair-text').textContent = 'That isn’t the code from Ideas. On your computer, open Ideas → Remote Access and scan the code it shows.';
    return false;
  }
  stopScan();
  if (u.origin === location.origin) askToLink(code);
  else if (u.protocol === 'https:' && confirm(`That code is for ${u.host}, not for this page (${location.host}). Open it there?`)) location.href = u.href;
  else notLinked('That code is for a different address than this page.');
  return true;
}

function deviceName() {
  const ua = navigator.userAgent;
  let dev = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad'
    : /Android/.test(ua) ? ((ua.match(/Android [\d.]+; ([^;)]+?)(?: Build|\))/) || [])[1] || 'Android phone')
    : /Macintosh/.test(ua) ? (navigator.maxTouchPoints > 1 ? 'iPad' : 'Mac') : /Windows/.test(ua) ? 'Windows PC'
    : /Linux/.test(ua) ? 'Linux computer' : 'Browser';
  if (dev === 'K') dev = 'Android phone';     // Chrome hides the model as "K"
  const browser = /EdgA?\//.test(ua) ? 'Edge' : /Firefox|FxiOS/.test(ua) ? 'Firefox' : /SamsungBrowser/.test(ua) ? 'Samsung Internet'
    : /CriOS|Chrome/.test(ua) ? 'Chrome' : /Safari/.test(ua) ? 'Safari' : '';
  return browser ? `${dev} · ${browser}` : dev;
}

// Linking: ask (with the code from the QR), wait for you to allow it in Ideas, and that's it.
async function askToLink(code) {
  show('pair');
  offerScan(false);
  $('#pair-title').textContent = 'Linking this phone';
  $('#pair-text').textContent = 'Asking your computer…';
  $('#pair-spin').hidden = false;
  try {
    const r = await fetch('api/link', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, name: deviceName() }),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.id) throw new Error(j.error || 'Linking failed. Scan the code again.');
    store(LINK_STORE, JSON.stringify({ id: j.id, secret: j.secret }), sessionStorage);
    waitForApproval(j.id, j.secret);
  } catch (e) {
    notLinked(e.message);
    $('#pair-title').textContent = 'Not linked';
  }
}

async function waitForApproval(id, secret) {
  clearTimeout(linkTimer);
  show('pair');
  offerScan(false);
  $('#pair-title').textContent = 'Allow it on your computer';
  $('#pair-text').textContent = `Ideas is asking whether “${deviceName()}” may link. Press Allow there.`;
  $('#pair-spin').hidden = false;
  let j;
  try {
    const r = await fetch(`api/link?id=${encodeURIComponent(id)}&s=${encodeURIComponent(secret)}`, { cache: 'no-store' });
    j = await r.json();
  } catch (e) {
    linkTimer = setTimeout(() => waitForApproval(id, secret), 3000);
    return;
  }
  if (j.status === 'pending') {
    linkTimer = setTimeout(() => waitForApproval(id, secret), 1500);
    return;
  }
  $('#pair-spin').hidden = true;
  if (j.status === 'approved') {
    // The key this phone got when it asked is its key from now on.  The address in the QR code may only
    // work at home: move to the one that works from anywhere, if there is one, taking the key along after
    // the "#" (never sent anywhere; that page keeps it and wipes it from the address).
    store(LINK_STORE, null, sessionStorage);
    if (j.open && j.open !== location.origin) {
      location.replace(`${j.open}/#k=${encodeURIComponent(secret)}`);
      return;
    }
    store(KEY_STORE, secret);
    checkLinked(true);
    return;
  }
  store(LINK_STORE, null, sessionStorage);
  if (j.status !== 'denied') {       // finished or expired: is this phone linked already?
    if (store(KEY_STORE)) checkLinked();
    else unlinked('That request is over. Scan the code in Ideas again.');
    return;
  }
  notLinked('It was refused on your computer.');
  $('#pair-title').textContent = 'Not linked';
}

async function checkLinked(justLinked) {
  if (!store(KEY_STORE)) { unlinked(); return; }
  try {
    const me = await api('api/me');
    linked = true;
    if (justLinked) toast(`Linked to ${me.host}. Add this page to your Home Screen.`);
    openTab(store(TAB_STORE) || 'home');
  } catch (e) {
    if (e instanceof Unlinked) return;
    if (e instanceof Offline && kept('app')) {      // linked before, and the lists are saved here: open them
      linked = true;
      openTab('home');
      return;
    }
    show('pair');
    $('#pair-text').textContent = e.message;
  }
}

async function apiBlob(path) {
  const r = await fetch(path, { headers: { Authorization: 'Bearer ' + (store(KEY_STORE) || '') } });
  if (!r.ok) throw new Error('No image');
  return r.blob();
}

// ---------------------------------------------------------------- screens

// Show a screen.  how: 'push' (it slides in over the last one), 'pop' (the last one slides away),
// 'tab' (a soft swap), or nothing.
//
// A tablet has room for two: what you open (a list, an agent) takes the desk, and the tab it came from
// stays beside it as a shelf: its tiles in a row across the top when the tablet is upright, in a column
// down the side when it's on its side (app.css, "tablets").  shelfRoot is that tab while something is open.
const tabletQ = matchMedia('(min-width: 700px) and (min-height: 521px)');
let shelfRoot = null;
let shelfPress = 0;             // when a tile was last pressed (what it opens takes the place of what's open)
let settle = null;

function isRoot(view) {
  return view === 'home' || view === 'agents';
}

function show(view, how) {
  if (settle) settle();
  const from = currentView, wasSplit = !!shelfRoot;
  currentView = view;
  if (view === 'agents') setTimeout(greet, 520);
  const to = $('#' + view);
  if (tabletQ.matches && !isRoot(view) && view !== 'pair') {
    shelfRoot = shelfRoot || (isRoot(from) ? from : stack.find(isRoot) || store(TAB_STORE) || 'home');
  } else shelfRoot = null;
  const keep = shelfRoot;
  document.body.classList.toggle('split', !!keep);
  for (const v of VIEWS) if (v !== view && v !== from && v !== keep) $('#' + v).hidden = true;
  to.hidden = false;
  const bar = $('#tabbar');
  bar.hidden = view === 'pair';
  bar.classList.toggle('off', !isRoot(view));
  if (isRoot(view) || keep) bar.dataset.on = keep || view;
  if (keep) {                     // the shelf goes on showing what's there now
    $('#' + keep).hidden = false;
    setTimeout(() => { if (shelfRoot === 'agents') refreshAgents(); else if (shelfRoot) refreshHome(); }, 0);
  }
  setTimeout(markOpen, 0);
  if (wasSplit !== !!keep) setTimeout(bringOpenIntoSight, 480);
  if (!from || from === view) return;
  const out = $('#' + from);
  if (tabletQ.matches && how && how !== 'tab' && from !== 'pair') how = 'desk';     // it rises onto the desk, the tiles step aside
  if (!how || calm.matches || from === 'pair') { if (from !== keep) out.hidden = true; return; }
  if (!(wasSplit && isRoot(view))) to.classList.add('in-' + how);        // (the shelf opening out again is already in sight)
  if (how === 'tab') out.hidden = true; else if (from !== keep) out.classList.add('out-' + how);
  const timer = setTimeout(() => settle && settle(), 460);
  settle = () => {
    clearTimeout(timer);
    settle = null;
    to.classList.remove('in-' + how);
    out.classList.remove('out-' + how);
    if (currentView !== from && from !== shelfRoot) out.hidden = true;
  };
}

function visible(view) {
  return currentView === view;
}

// Showing, or in sight on the shelf beside what's showing.
function inSight(view) {
  return currentView === view || shelfRoot === view;
}

// The tile of what's open on the desk is marked on the shelf.
function markOpen() {
  const id = !shelfRoot ? '' : currentView === 'chat' ? (current && current.id) || ''
    : currentView === 'listv' && typeof listId !== 'undefined' ? listId || '' : '';
  for (const m of document.querySelectorAll('#drawer .mate, #sessions .mate')) m.classList.toggle('on', !!id && m.dataset.id === id);
}

function bringOpenIntoSight() {
  const on = shelfRoot && document.querySelector(`#${shelfRoot} .mate.on`);
  if (on) on.scrollIntoView({ block: 'nearest', inline: 'center', behavior: calm.matches ? 'auto' : 'smooth' });
}

// Turned, or resized: what's open keeps its place, and the shelf comes or goes with the room there is.
function resplit() {
  if (!currentView || currentView === 'pair' || isRoot(currentView)) return;
  if (tabletQ.matches === !!shelfRoot) return;
  if (shelfRoot) $('#' + shelfRoot).hidden = true;
  shelfRoot = tabletQ.matches ? stack.find(isRoot) || store(TAB_STORE) || 'home' : null;
  document.body.classList.toggle('split', !!shelfRoot);
  if (!shelfRoot) return;
  $('#' + shelfRoot).hidden = false;
  $('#tabbar').dataset.on = shelfRoot;
  if (shelfRoot === 'agents') refreshAgents(); else refreshHome();
  markOpen();
}

function sleep(ms) {
  return new Promise((ok) => setTimeout(ok, ms));
}

function icon(name, cls) {
  const svg = document.createElementNS(SVGNS, 'svg'), use = document.createElementNS(SVGNS, 'use');
  svg.setAttribute('class', 'ic' + (cls ? ' ' + cls : ''));
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}

// Close a sheet the way it opened: it slides back down first.
function shut(d) {
  if (!d.open || d.classList.contains('closing')) return;
  if (calm.matches) { d.close(); return; }
  d.classList.add('closing');
  setTimeout(() => { d.classList.remove('closing'); d.close(); }, 220);
}

// Things that pulse keep their beat when the screen is redrawn.
function keepBeat() {
  document.documentElement.style.setProperty('--beat', `-${Date.now() % 2400}ms`);
  document.documentElement.style.setProperty('--blink', `-${Date.now() % 4800}ms`);
}

function stopTimers() {
  clearTimeout(agentsTimer); clearTimeout(chatTimer);
  agentsTimer = chatTimer = null;
  if (typeof stopListTimers === 'function') stopListTimers();
}

// The two tabs are where everything starts; a list or a conversation opens over one of them.
function openTab(tab) {
  tab = tab === 'agents' ? 'agents' : 'home';
  store(TAB_STORE, tab);
  if (shelfRoot && shelfRoot !== tab) {       // a tablet, with something open: it stays open, the shelf changes
    const to = $('#' + tab);
    $('#' + shelfRoot).hidden = true;
    shelfRoot = tab;
    stack = stack.map((v) => (isRoot(v) ? tab : v));
    to.hidden = false;
    $('#tabbar').dataset.on = tab;
    if (!calm.matches) { to.classList.add('in-tab'); setTimeout(() => to.classList.remove('in-tab'), 300); }
    if (tab === 'agents') refreshAgents(); else refreshHome();
    markOpen();
    return;
  }
  stack = [];
  current = null;
  stopTimers();
  show(tab, 'tab');
  if (tab === 'agents') refreshAgents(); else openHome();
}

function push(view, how) {
  const from = currentView;
  // On a tablet's shelf, a tile pressed while something is open takes its place: Back still goes to the tiles.
  const hop = !!shelfRoot && Date.now() - shelfPress < 1500;
  if (hop) stack = [shelfRoot];
  else if (from && from !== view && from !== 'pair') stack.push(from);
  stopTimers();
  show(view, how || 'push');
  if (!hop) history.pushState({ depth: stack.length }, '', location.pathname);
}

function back() {
  const to = stack.pop() || store(TAB_STORE) || 'home', was = current;
  current = null;
  stopTimers();
  // A list closes back into the folder it came out of, if that's still in sight.
  let how = 'pop';
  if (currentView === 'listv' && to === 'home') {
    $('#home').hidden = false;
    const folder = [...document.querySelectorAll('#drawer .mate')].find((f) => f.dataset.id === listId);
    if (placeFrom(folder, 'listv')) how = 'close';
  } else if (currentView === 'chat' && to === 'agents' && was) {
    $('#agents').hidden = false;
    const slip = [...document.querySelectorAll('#sessions .mate')].find((f) => f.dataset.id === was.id);
    if (placeFrom(slip, 'chat')) how = 'close';
  }
  // The phone's own Back swipe already slides the page: don't slide it a second time.
  show(to, Date.now() - edgeSwipe < 1500 ? null : how);
  if (to === 'agents') refreshAgents();
  else if (to === 'listv') refreshList();
  else openHome();
}

let toastTimer = null;
function toast(text, undo) {
  $('#toast-text').textContent = text;
  const u = $('#toast-undo');
  u.hidden = !undo;
  u.onclick = undo ? () => { $('#toast').hidden = true; undo(); } : null;
  $('#toast').hidden = true;
  void $('#toast').offsetWidth;          // so it springs up again if one was already showing
  $('#toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('#toast').hidden = true; }, undo ? 6000 : 3200);
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function button(cls, text, onClick) {
  const b = el('button', cls, text);
  b.type = 'button';
  if (onClick) b.addEventListener('click', onClick);
  return b;
}

// ---------------------------------------------------------------- waiting

// A line across the top while something you asked for is on its way.  Only for what takes long enough to
// wonder about: an answer that comes at once comes without it.  Give it the work, get the work back.
let busyCount = 0, busyTimer = 0;
function busy(work) {
  busyCount++;
  if (!busyTimer) busyTimer = setTimeout(() => { busyTimer = 0; if (busyCount) $('#busy').classList.add('on'); }, 350);
  return Promise.resolve(work).finally(() => {
    if (--busyCount > 0) return;
    clearTimeout(busyTimer);
    busyTimer = 0;
    $('#busy').classList.remove('on');
  });
}

// The shape of what's coming, drawn where it will be: tiles for your lists and agents, rows for a list,
// bubbles for a chat.  No two are the same width, so it reads as things, not as a grid of bars.
const BONES = [72, 54, 86, 61, 78, 47, 67, 82];
function bone(cls, width) {
  const b = el('div', 'bone' + (cls ? ' ' + cls : ''));
  if (width) b.style.setProperty('--w', width + '%');
  return b;
}

function skeleton(kind, n) {
  const out = [];
  for (let i = 0; i < n; i++) {
    const w = BONES[i % BONES.length];
    let s;
    if (kind === 'lists' || kind === 'agents') {
      s = el('div', 'mate sk' + (kind === 'lists' ? ' list' : ''));
      if (kind === 'agents') s.append(bone('eyes'));          // two eyes over the edge, as theirs are
      s.append(bone(kind === 'lists' ? 'sq' : 'gap'), bone('big', w), bone('', Math.max(34, w - 24)));
    } else if (kind === 'bubbles') {
      const mine = i % 3 === 1;
      s = el('div', 'msg sk' + (mine ? ' user' : ''));
      s.style.setProperty('--w', (mine ? w - 22 : w) + '%');
      s.append(bone('', 100));
      if (!mine) s.append(bone('', 100), bone('', w - 20));
    } else {
      s = el('div', 'todo sk');
      const words = el('div', 'main');
      words.append(bone('big', w), bone('', Math.max(30, w - 26)));
      s.append(bone('round'), words);
      if (kind === 'money') s.append(bone('sum'));
    }
    s.style.setProperty('--i', i);
    s.setAttribute('aria-hidden', 'true');
    out.push(s);
  }
  return out;
}

// Draw that shape in a box unless what belongs there arrives first, and take it away again when it has
// arrived or isn't coming.  Whatever draws a box calls landed, so the shape never lands on the real thing.
const expecting = new WeakMap();
function expect(box, kind, n, after = 160) {
  landed(box);
  expecting.set(box, setTimeout(() => {
    box.replaceChildren(...skeleton(kind, n));
    box.setAttribute('aria-busy', 'true');
  }, after));
}

function landed(box) {
  clearTimeout(expecting.get(box));
  expecting.delete(box);
  if (!box.hasAttribute('aria-busy')) return;
  box.removeAttribute('aria-busy');
  for (const s of box.querySelectorAll(':scope > .sk')) s.remove();
}

// Nothing could be fetched and nothing is kept: say that it's still being asked for, where it would be.
function stillAsking(box, glyph, title, more) {
  landed(box);
  if (box.children.length) return;
  const e = el('div', 'empty');
  e.append(icon(glyph), el('p', ''));
  e.lastChild.append(el('b', '', title));
  e.append(el('p', '', more));
  box.append(e);
}

// Keep every screen exactly as tall as what's visible, so the keyboard pushes the box you type in up
// instead of covering it, and the page itself never scrolls away.
function fitViewport() {
  const vv = window.visualViewport;
  if (!vv) return;
  document.documentElement.style.setProperty('--vvh', vv.height + 'px');
  document.documentElement.style.setProperty('--vvt', vv.offsetTop + 'px');
  // How much of the screen's bottom the keyboard covers.  A sheet sits at the bottom of the whole screen,
  // which on an iPhone goes on behind the keyboard: it's lifted by this much so it stands on the keyboard.
  const under = vv.scale > 1.01 ? 0 : Math.max(0, document.documentElement.clientHeight - vv.height - vv.offsetTop);
  document.documentElement.style.setProperty('--kb', (under > 60 ? under : 0) + 'px');
}

// With the keyboard up, what's being typed in a sheet stays in sight.
function keepTypingInSight() {
  const at = document.activeElement;
  if (at && at.closest && at.closest('dialog[open]') && /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName)) {
    setTimeout(() => at.scrollIntoView({ block: 'nearest' }), 60);
  }
}

function menu(items) {
  const box = $('#menu-items');
  box.replaceChildren();
  for (const [label, action, cls] of items) {
    box.append(button('btn' + (cls ? ' ' + cls : ''), label, () => { shut($('#menu')); action(); }));
  }
  $('#menu').showModal();
}

// A question answered by typing (a new list's name…).  Resolves to the text, or null if cancelled.
function askText(title, value = '', placeholder = '', type = 'text') {
  return new Promise((resolve) => {
    const d = $('#ask-dialog'), input = $('#ask-input');
    $('#ask-title').textContent = title;
    input.type = type;
    input.value = value;
    input.placeholder = placeholder;
    let answer = null;
    $('#ask-form').onsubmit = (ev) => { ev.preventDefault(); answer = input.value; shut(d); };
    $('#ask-cancel').onclick = () => shut(d);
    d.onclose = () => resolve(answer);
    d.showModal();
    setTimeout(() => input.focus(), 50);
  });
}

function notifyItem() {
  if (!('Notification' in window) || Notification.permission !== 'default') return [];
  return [['Notify Me When an Agent Is Done', () => Notification.requestPermission().then((p) => {
    toast(p === 'granted' ? 'You’ll be told while this page is open in the background.' : 'Notifications are off.');
  })]];
}

// ---------------------------------------------------------------- how much of the Cloudflare plan is used

let usageData = null, usageAt = 0, usageWarned = 0;
let slow = 1;       // how many times less often this page checks for news (when the free plan is nearly used up)

function resetText(u) {
  const d = new Date(u.resets * 1000);
  return u.period === 'day' ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleDateString([], { day: 'numeric', month: 'long', timeZone: 'UTC' });      // Cloudflare's month is UTC
}

// Asked every few minutes (it costs a request itself).  Near the free plan's daily limit, say so once and
// check for news less often, so what's left lasts.
async function checkUsage(force) {
  if (!force && Date.now() - usageAt < 5 * 60000) return usageData;
  usageAt = Date.now();
  try {
    const u = await api(force ? 'api/usage?fresh=1' : 'api/usage');
    if (!u.rows || !u.rows.length) return usageData;
    usageData = u;
    const level = u.period !== 'day' ? 0 : u.worst >= 0.95 ? 2 : u.worst >= 0.8 ? 1 : 0;
    slow = [1, 2, 4][level];
    if (level > usageWarned) {
      toast(`${Math.min(100, Math.round(u.worst * 100))}% of today’s Cloudflare requests are used. ` +
            `This page checks for news less often until ${resetText(u)}.`);
    }
    usageWarned = level;
  } catch (e) { /* next time */ }
  return usageData;
}

function ago(seconds) {
  const m = Math.round((Date.now() / 1000 - seconds) / 60);
  return m < 1 ? 'just now' : m === 1 ? 'a minute ago' : m < 60 ? `${m} minutes ago` : 'over an hour ago';
}

function usageItem() {
  return ['Cloudflare Usage', openUsage];
}

function openUsage() {
  openSheet('Cloudflare usage', (body) => {
    const wait = el('div', 'empty');
    wait.append(el('div', 'spinner'));
    body.append(wait);
    drawUsage(body);
  });
}

async function drawUsage(body) {
  const u = await checkUsage(true);
  if (!$('#sheet').open || $('#sheet-title').textContent !== 'Cloudflare usage') return;
  body.replaceChildren();
  if (!u) {
    body.append(el('p', 'facts', 'Your computer didn’t say. Close this and try again in a moment.'));
    return;
  }
  const day = u.period === 'day', n = (x) => x.toLocaleString();
  body.append(el('p', 'facts', day
    ? `${u.plan_name} plan. The count starts again at ${resetText(u)}; past the limit this page can’t reach your computer until then.`
    : `${u.plan_name} plan. The count starts again on ${resetText(u)} (your billing day may differ); past what’s included, Cloudflare charges.`));
  for (const r of u.rows) {
    const part = r.used / r.limit;
    const card = el('div', 'usage' + (part >= 0.95 ? ' full' : part >= 0.8 ? ' high' : ''));
    const meter = el('div', 'meter'), fill = el('i'), pair = el('div', 'pair');
    meter.append(fill);
    meter.setAttribute('role', 'meter');
    meter.setAttribute('aria-label', r.name);
    meter.setAttribute('aria-valuemin', '0');
    meter.setAttribute('aria-valuemax', String(r.limit));
    meter.setAttribute('aria-valuenow', String(Math.min(r.used, r.limit)));
    requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = Math.min(100, Math.max(part * 100, r.used ? 1.5 : 0)) + '%'; }));
    pair.append(el('span', '', `${n(r.used)} of ${n(r.limit)} ${day ? 'today' : 'this month'}`),
                el('b', '', part < 0.001 && r.used ? 'under 0.1%' : (part * 100).toFixed(part < 0.1 ? 1 : 0) + '%'));
    card.append(el('div', 'label', r.name),
                el('div', 'big', r.left ? `${n(r.left)} left` : day ? 'None left' : `${n(r.used - r.limit)} over`),
                meter, pair, el('p', 'about', r.about + '.'));
    body.append(card);
  }
  const from = u.source === 'cloudflare'
    ? `Cloudflare’s own figures, checked ${ago(u.checked)}` +
      (u.others ? `, with ${n(u.others)} requests from your other Workers.` : '.')
    : 'Counted by Ideas on your computer: what your other Workers use, if you have any, isn’t in it.';
  body.append(el('p', 'facts', from + ' To say which plan you’re on, open Remote Access in Ideas on your computer.'));
}

function unlinkItem() {
  return ['Unlink This Phone', async () => {
    if (!confirm('Unlink this phone? You’ll need to scan the code in Ideas again to use it.')) return;
    try { await api('api/unlink', {}); } catch (e) { /* unlinked either way */ }
    unlinked('This phone was unlinked.');
  }, 'danger'];
}

// An image from the phone, made small enough to send: a JPEG of at most `limit` bytes.
async function shrinkImage(file, limit = IMAGE_BYTES) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    await new Promise((ok, bad) => { img.onload = ok; img.onerror = () => bad(new Error('That image can’t be read')); img.src = url; });
    let side = 1568, quality = 0.82, blob = null;
    for (let i = 0; i < 9; i++) {
      const scale = Math.min(1, side / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(img.naturalWidth * scale));
      c.height = Math.max(1, Math.round(img.naturalHeight * scale));
      const g = c.getContext('2d');
      g.fillStyle = '#fff';
      g.fillRect(0, 0, c.width, c.height);
      g.drawImage(img, 0, 0, c.width, c.height);
      blob = await new Promise((ok) => c.toBlob(ok, 'image/jpeg', quality));
      if (blob && blob.size <= limit) break;
      if (quality > 0.6) quality -= 0.12; else side = Math.round(side * 0.75);
    }
    if (!blob || blob.size > limit) throw new Error('That image is too big to send');
    const b64 = await new Promise((ok, bad) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result).split(',')[1]);
      r.onerror = () => bad(new Error('That image can’t be read'));
      r.readAsDataURL(blob);
    });
    return { b64, url: URL.createObjectURL(blob) };
  } finally {
    URL.revokeObjectURL(url);
  }
}

function imageFiles(list) {
  return [...(list || [])].filter((f) => f && /^image\//.test(f.type));
}

// ---------------------------------------------------------------- the agents

let agentsData = null;

async function refreshAgents() {
  clearTimeout(agentsTimer);
  const first = !agentsData && !$('#sessions').children.length;
  if (first) expect($('#sessions'), 'agents', 4);
  try {
    agentsData = await (first ? busy(api('api/sessions')) : api('api/sessions'));
    $('#offline').hidden = true;
    renderAgents(agentsData);
    noticeChanges(agentsData.sessions);
  } catch (e) {
    if (e instanceof Unlinked) return;
    $('#offline').textContent = e.message;
    $('#offline').hidden = false;
    if (!agentsData) stillAsking($('#sessions'), 'terminal', 'Your agents aren’t here yet', 'This page keeps asking your computer for them.');
  }
  checkUsage();
  if (inSight('agents')) agentsTimer = setTimeout(refreshAgents, (document.hidden ? 20000 : 3000) * slow);
}

// ---------------------------------------------------------------- groups of agents
//
// Your computer keeps them (so every linked phone shows the same); an agent says which one it's in.

async function groupDo(change) {
  try {
    await api('api/group', change);
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
  await refreshAgents();
}

async function newAgentGroup() {
  const name = await askText('New Group', '', 'Work, Side projects…');
  if (name && name.trim()) groupDo({ do: 'add', name: name.trim() });
}

function agentGroupMenu(g, count) {
  menu([['Rename Group', async () => {
    const name = await askText('Rename Group', g.name, 'Name');
    if (name && name.trim()) groupDo({ do: 'rename', group: g.id, name: name.trim() });
  }], ['Delete Group', () => {
    if (!count || confirm(`Delete the group “${g.name}”? Its agents keep running, in no group.`)) groupDo({ do: 'delete', group: g.id });
  }, 'danger']]);
}

// Put an agent in a group (or, with '', in none): it's there at once, and your computer is told.
function moveAgent(id, group) {
  const s = agentsData && agentsData.sessions.find((x) => x.id === id);
  if (!s || (s.group || '') === group) return;
  s.group = group;
  agentsSeen = '';
  renderAgents(agentsData);
  groupDo({ do: 'move', agent: id, group });
}

// Your own name for an agent, in place of the one its conversation gave it (nothing typed: that one again).
async function renameAgent(s) {
  const name = await askText('Rename Agent', s.title || '', s.named ? 'Leave empty for its own name' : 'Name');
  if (name === null || name.trim() === (s.title || '') || (!name.trim() && !s.named)) return;
  try {
    await api('api/group', { do: 'name', agent: s.id, name: name.trim() });
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
    return;
  }
  s.named = !!name.trim();
  s.title = name.trim();
  if (current && current.id === s.id) { setHeader(s.title, chatState); refreshChat(); }
  refreshAgents();
}

// The same without dragging, from an agent's own menu.
function pickAgentGroup(s) {
  const groups = (agentsData && agentsData.groups) || [];
  menu([...groups.map((g) => [(s.group === g.id ? '✓ ' : '') + g.name, () => moveAgent(s.id, g.id)]),
        ...(s.group ? [['No Group', () => moveAgent(s.id, '')]] : [])]);
}

// Hold an agent for a moment and it comes loose: drag it over a group (or back up among the others) and let go.
let crewDrag = null;            // the agent in the air: {id, from, to, mate, ghost, …}
let crewHold = null;            // a finger resting on one, not yet long enough
let crewDragEnded = 0;          // when the last drag ended (letting go opens nothing)

function clearCrewHold() {
  if (crewHold) clearTimeout(crewHold.timer);
  crewHold = null;
}

function holdAgent(mate, s) {
  const down = (x, y) => {
    clearCrewHold();
    if (x < 28) return;           // the left edge is for swiping back
    crewHold = { x, y, timer: setTimeout(() => { crewHold = null; liftAgent(mate, s, x, y); }, 380) };
  };
  mate.addEventListener('touchstart', (ev) => { if (ev.touches.length === 1) down(ev.touches[0].clientX, ev.touches[0].clientY); }, { passive: true });
  mate.addEventListener('mousedown', (ev) => { if (ev.button === 0) down(ev.clientX, ev.clientY); });
}

function liftAgent(mate, s, x, y) {
  if (crewDrag || !mate.isConnected) return;
  const r = mate.getBoundingClientRect(), ghost = mate.cloneNode(true);
  ghost.classList.add('crew-ghost');
  for (const k of ['--c', '--i', '--eye', '--ew', '--eh', '--eg']) ghost.style.setProperty(k, mate.style.getPropertyValue(k));
  for (const [k, v] of [['left', r.left], ['top', r.top], ['width', r.width], ['height', r.height]]) ghost.style[k] = v + 'px';
  document.body.append(ghost);
  mate.classList.add('lifted');
  $('#sessions').classList.add('sorting');
  crewDrag = { id: s.id, from: mate.dataset.sec, to: mate.dataset.sec, mate, ghost, x0: x, y0: y, x, y, raf: 0, stale: false };
  requestAnimationFrame(() => ghost.classList.add('up'));
  const edge = () => {            // near the top or the bottom, the page scrolls under the finger
    if (!crewDrag) return;
    const sc = $('#agents .scroll'), box = sc.getBoundingClientRect();
    const by = crewDrag.y < box.top + 90 ? -Math.ceil((box.top + 90 - crewDrag.y) / 7) : crewDrag.y > box.bottom - 110 ? Math.ceil((crewDrag.y - box.bottom + 110) / 7) : 0;
    // (and along, when the tiles are a row across the top of a tablet)
    const row = $('#sessions'), rb = row.getBoundingClientRect();
    const along = row.scrollWidth <= row.clientWidth + 1 ? 0
      : crewDrag.x < rb.left + 110 ? -Math.ceil((rb.left + 110 - crewDrag.x) / 9) : crewDrag.x > rb.right - 90 ? Math.ceil((crewDrag.x - rb.right + 90) / 9) : 0;
    if (along) row.scrollLeft += along;
    if (by) sc.scrollTop += by;
    if (by || along) aimAgent(crewDrag.x, crewDrag.y);
    crewDrag.raf = requestAnimationFrame(edge);
  };
  crewDrag.raf = requestAnimationFrame(edge);
  aimAgent(x, y);
}

// Which group it would join if let go here: that one stays bright, the rest dim.  Nothing changes place
// while it's in the air, so nothing slides under the finger.
function aimAgent(x, y) {
  const d = crewDrag;
  d.x = x; d.y = y;
  d.ghost.style.transform = `translate(${x - d.x0}px, ${y - d.y0}px) scale(1.05) rotate(-2deg)`;
  const under = document.elementFromPoint(x, y), at = under && under.closest('#sessions > [data-sec]');
  if (at) d.to = at.dataset.sec;          // (between things, it stays with the last one)
  for (const e of $('#sessions').children) e.classList.toggle('aimed', e.dataset.sec === d.to);
}

function endAgentDrag(drop) {
  const d = crewDrag;
  if (!d) return;
  crewDrag = null;
  crewDragEnded = Date.now();
  cancelAnimationFrame(d.raf);
  d.ghost.remove();
  d.mate.classList.remove('lifted');
  $('#sessions').classList.remove('sorting');
  for (const e of $('#sessions').children) e.classList.remove('aimed');
  if (drop && d.to !== d.from) moveAgent(d.id, d.to);
  else if (d.stale) refreshAgents();
}

function wireAgentDrag() {
  const move = (ev, x, y) => {
    if (crewDrag) { ev.preventDefault(); aimAgent(x, y); }
    else if (crewHold && Math.hypot(x - crewHold.x, y - crewHold.y) > 7) clearCrewHold();      // it's a scroll
  };
  document.addEventListener('touchmove', (ev) => move(ev, ev.touches[0].clientX, ev.touches[0].clientY), { passive: false });
  document.addEventListener('mousemove', (ev) => move(ev, ev.clientX, ev.clientY));
  for (const name of ['touchend', 'mouseup']) document.addEventListener(name, () => { clearCrewHold(); endAgentDrag(true); });
  document.addEventListener('touchcancel', () => { clearCrewHold(); endAgentDrag(false); });
  document.addEventListener('contextmenu', (ev) => { if (crewDrag || crewHold) ev.preventDefault(); });
  $('#sessions').addEventListener('click', (ev) => {         // letting go is not a tap: the agent under the finger doesn't open
    if (Date.now() - crewDragEnded < 450) { ev.stopPropagation(); ev.preventDefault(); }
  }, true);
}

function folderName(s) {
  if (s.home) return 'Home folder';
  return (s.folder || '').replace(/\/+$/, '').split('/').pop() || s.name || '';
}

let agentsDrawn = false, agentsSeen = "";
// What was last said, without the marks it was written with (**, `, #, code fences).
function plain(text) {
  return (text || '').replace(/```\w*/g, ' ').replace(/\*\*|`/g, '').replace(/^\s*(#+|>|[-*])\s+/gm, '').replace(/\s+/g, ' ').trim();
}

// Your agents are a crew: each one a tile in a colour of its own, and the tile is the agent: its eyes
// sit on its top edge and show what it's doing.  They're open and reading along only while it works
// (and look up at you when it needs you); the rest of the time they're shut.  The last tile is empty:
// start another.
function eyes(look) {
  const face = el('span', 'face' + (look ? ' ' + look : ''));
  for (let n = 0; n < 2; n++) {
    const eye = el('span', 'eye');
    eye.append(el('b'));
    face.append(eye);
  }
  return face;
}

// The eyes for everything an agent can be up to (the word comes from the computer: ideas_chat.py, doing).
// Each look is put together from a few parts, drawn in app.css under "eyes":
//   m-…  how the pupils move      p-…  what the pupils are      lid-…  the eyelids
//   shut, happy, flat  no eye at all, only a line      x-…  something beside the eyes
const LOOKS = {
  // working
  busy: 'm-read',                                   // working, and that's all that's known
  think: 'm-think c-galaxy lid-brow x-dots',                 // up and away, one lid low
  say: 'm-bob c-pink p-spark',                             // writing to you
  read: 'm-read',                                   // along the lines
  look: 'p-big c-rainbow e-wide',                     // a picture
  edit: 'm-type c-green lid-low',                           // down at the keys
  write: 'm-type c-green p-spark e-wide',                   // a new file
  search: 'm-dart c-ice lid-squint',                      // through the code
  list: 'm-scan',                                   // round the folder
  websearch: 'm-orbit c-blue e-wide',                      // round the world
  webread: 'm-read c-blue lid-brow',                       // a page, one brow up
  delegate: 'm-apart c-odd',                              // handing work out, both ways
  plan: 'm-tick c-gold',                                   // down the checklist
  skill: 'p-star',
  plug: 'p-bolt',                             // off to another program
  watch: 'm-follow c-green lid-low',                        // output going by
  wait: 'p-hour',                          // bored
  dizzy: 'p-spiral',                                // the conversation is being summarised
  oops: 'p-tiny c-red m-shake e-wide',                    // that failed
  test: 'p-tiny c-test m-dart lid-worried x-sweat',        // please pass
  build: 'p-gear lid-set',                         // grinding
  install: 'p-down m-fall',                                // coming down
  gitlook: 'm-side lid-brow',                       // what changed?
  commit: 'm-cross c-green lid-set',                        // careful now
  push: 'p-up m-rise e-wide',                            // going up
  pull: 'p-down m-fall lid-low',
  git: 'm-follow',
  delete: 'p-tiny c-ghost e-wide lid-worried',              // gulp
  kill: 'p-tiny c-red lid-angry',
  net: 'c-radar',                                    // anyone there?
  run: 'm-follow p-spark',
  serve: 'c-green lid-half',                                // steady
  lint: 'm-skim c-ice lid-squint',                        // nitpicking
  format: 'm-cross c-ice lid-squint',
  types: 'm-read c-ice lid-set',
  ship: 'm-rise c-fire lid-set',
  inspect: 'm-scan lid-brow',
  tidy: 'm-tick lid-low',
  db: 'm-skim c-ice p-big',
  // needs you (nothing beside the eyes here: that's where "Needs you" is written)
  ask: 'm-up p-puppy m-perk',
  'ask-risky': 'p-bang m-shake',        // may I really?
  'ask-question': 'p-q tilt',             // head on one side
  'ask-plan': 'p-heart m-perk',               // look what I made
  'ask-long': 'p-hour',                    // still waiting for you
  // not working: shut
  done: 'happy',                                    // just finished
  rest: 'shut',
  asleep: 'shut x-zzz',
  new: 'shut x-spark',                              // nothing said yet
  off: 'flat',                                      // can only be listed
  window: 'shut',                                   // in a window Ideas can't type into
  ended: 'p-x',
};
// The same, in words, under a working agent's name.
const DOING = {
  think: 'Thinking', say: 'Writing to you', read: 'Reading', look: 'Looking at', edit: 'Editing', write: 'Writing',
  search: 'Searching the code', list: 'Looking through files', websearch: 'Searching the web', webread: 'Reading a web page',
  delegate: 'Handing work to another agent', plan: 'Planning', skill: 'Using a skill', plug: 'Using another program',
  watch: 'Watching the output', wait: 'Waiting', dizzy: 'Summarising the conversation', oops: 'That didn’t work, trying again',
  test: 'Running the tests', build: 'Building', install: 'Installing', gitlook: 'Checking what changed', commit: 'Committing',
  push: 'Pushing', pull: 'Fetching', git: 'Working in git', delete: 'Deleting files', kill: 'Stopping a program',
  net: 'Calling over the network', run: 'Running a command', serve: 'Running a server', lint: 'Checking the code',
  format: 'Tidying the code', types: 'Checking types', ship: 'Deploying', inspect: 'Checking the system',
  tidy: 'Moving files', db: 'In the database',
};

function lookFor(s, state) {
  if (state === 'off') return LOOKS[s.ended ? 'ended' : s.resumable ? 'window' : 'off'];
  if (state === 'asking') return LOOKS[s.long ? 'ask-long' : s.act in LOOKS ? s.act : 'ask'];
  if (state === 'working') return LOOKS[s.act in LOOKS ? s.act : 'busy'] + (s.long ? ' x-sweat' + (s.long > 1 ? ' lid-tired' : '') : '');
  return LOOKS[['done', 'asleep', 'new'].includes(s.act) ? s.act : 'rest'];
}

// One for when you come in, and they look up at you: both eyes, or (a resting one) just one.
const HELLO = 'hello', PEEK = 'peek';

const CREW = ['#3584e4', '#2ec27e', '#ff7800', '#9141ac', '#e01b24', '#e5a50a', '#0f9aa8', '#d6417e'];

// The colour of each one's eyes: light, and one that stands out on its tile.
const CREW_EYES = ['#ffd45e', '#d9c2ff', '#a5e4ff', '#d3f26b', '#8ff0de', '#c3c7ff', '#ffc2ad', '#a4efb4'];

function crewNumber(id) {
  let h = 7;
  for (const ch of String(id)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h % CREW.length;
}

function crewColour(id) {
  return CREW[crewNumber(id)];
}

// No two pairs of eyes quite alike: how wide, how tall and how far apart each agent's are (in the 24px
// an eye is drawn at), from its id like its colour, but not in step with it.
const EYE_KINDS = [[24, 24], [22, 26], [26, 23], [23, 25]], EYE_GAPS = [4, 6, 3, 5, 7];
function eyeKind(id) {
  let h = 11;
  for (const ch of String(id)) h = (h * 33 + ch.charCodeAt(0)) >>> 0;
  const [w, t] = EYE_KINDS[(h >>> 3) % EYE_KINDS.length];
  return { '--ew': w + 'px', '--eh': t + 'px', '--eg': EYE_GAPS[(h >>> 7) % EYE_GAPS.length] + 'px' };
}

// ---- company: the eyes know you're there.
// They look where your finger (or the pointer) is; when you come in they look up at you for a moment,
// a resting one with one eye; and while one of them needs you, the ones at work keep glancing its way,
// which is where your own eyes go next.  Each is a class on the face for a moment (gaze, hello, peek:
// app.css), over the look it has.
const GAZE = 5;                 // px a pupil goes, of the 24 an eye is drawn at
let gazeFrame = 0, gazeOff = 0, gazing = false, greeted = 0;

function lookAt(face, x, y, reach) {
  const r = face.getBoundingClientRect();
  const dx = x - (r.left + r.width / 2), dy = y - (r.top + r.height / 2), far = Math.hypot(dx, dy) || 1;
  const pull = reach ? Math.min(1, far / reach) : 1;              // close by: only a little
  face.style.setProperty('--gx', (dx / far * pull * GAZE).toFixed(1) + 'px');
  face.style.setProperty('--gy', (dy / far * pull * GAZE).toFixed(1) + 'px');
  face.classList.add('gaze');
}

function wireCompany() {
  const box = $('#sessions');
  const follow = (ev) => {
    if (calm.matches || crewDrag || (ev.pointerType !== 'mouse' && ev.type === 'pointermove' && !gazing)) return;
    gazing = true;
    clearTimeout(gazeOff);
    const x = ev.clientX, y = ev.clientY;
    cancelAnimationFrame(gazeFrame);
    gazeFrame = requestAnimationFrame(() => { for (const f of box.querySelectorAll('.face')) lookAt(f, x, y, 70); });
  };
  const away = () => {
    clearTimeout(gazeOff);
    gazeOff = setTimeout(() => {
      gazing = false;
      for (const f of box.querySelectorAll('.face.gaze')) f.classList.remove('gaze');
    }, 650);
  };
  box.addEventListener('pointerdown', follow);
  box.addEventListener('pointermove', follow);
  for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) box.addEventListener(ev, away);
  // the one that needs you: the others, at work, glance at it now and then
  setInterval(() => {
    if (calm.matches || document.hidden || gazing || crewDrag || !inSight('agents')) return;
    const askers = [...box.querySelectorAll('.mate.asking')].map((m) => m.getBoundingClientRect());
    if (!askers.length) return;
    for (const face of box.querySelectorAll('.mate.working .face:not(.gaze)')) {
      if (Math.random() < 0.6) continue;
      const me = face.getBoundingClientRect(), at = (r) => Math.hypot(r.left + r.width / 2 - me.left, r.top - me.top);
      const to = askers.reduce((a, b) => (at(b) < at(a) ? b : a));
      setTimeout(() => {
        if (!face.isConnected || gazing) return;
        lookAt(face, to.left + Math.min(40, to.width / 2), to.top);
        setTimeout(() => { if (!gazing) face.classList.remove('gaze'); }, 800 + Math.random() * 500);
      }, Math.random() * 900);
    }
  }, 3600);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) setTimeout(greet, 500); });
}

// You've come in: they look up at you, one after another, and go back to what they were at.
function greet() {
  if (calm.matches || document.hidden || !inSight('agents') || Date.now() - greeted < 12000) return;
  const faces = [...document.querySelectorAll('#sessions .mate.working .face, #sessions .mate.idle .face')];
  if (!faces.length) return;
  greeted = Date.now();
  faces.forEach((face, n) => setTimeout(() => {
    const mate = face.closest('.mate'), now = mate && lastLooks[mate.dataset.id];
    if (!face.isConnected || !now || /swap-|gaze/.test(face.className)) return;
    const resting = mate.classList.contains('idle');
    face.className = `face ${resting ? PEEK : HELLO} swap-in`;
    setTimeout(() => {
      if (!face.isConnected) return;
      face.className = `face ${now.look} swap-in${resting ? ' doze' : ''}`;
      setTimeout(() => face.classList.remove('swap-in', 'doze'), 800);
    }, resting ? 1250 : 950);
  }, 150 + n * 85));
}

// An agent's eyes go from one look to another: they squeeze shut on the old one and spring open on the
// new, and when it's a change of state (it woke, it needs you, it finished) the tile joins in.
let lastLooks = {};             // id -> {look, state}, as last drawn
function changeLook(face, mate, was, look, state) {
  face.classList.add('swap-out');
  setTimeout(() => {
    const turned = was.state !== state;
    const how = !turned ? '' : state === 'working' && was.state !== 'asking' ? ' wake' : state === 'idle' || state === 'off' ? ' doze' : '';
    const party = turned && (state === 'asking' || (state === 'idle' && was.state === 'working'));
    face.className = `face ${look} swap-in${how}${party ? ' burst' : ''}`;
    const jolt = !turned ? '' : state === 'asking' ? 'jolt-ask' : state === 'working' ? 'jolt-go' : state === 'idle' ? 'jolt-done' : '';
    if (jolt) mate.classList.add(jolt);
    setTimeout(() => {
      face.classList.remove('swap-in', 'wake', 'doze', 'burst');
      if (jolt) mate.classList.remove(jolt);
    }, 1100);
  }, 170);
}

function renderAgents(data) {
  if (crewDrag) { crewDrag.stale = true; return; }         // an agent is in the air: nothing moves under it
  const box = $('#sessions');
  landed(box);
  const seen = JSON.stringify(data);
  if (seen === agentsSeen && box.children.length) return;      // nothing changed: leave them be
  agentsSeen = seen;
  keepBeat();
  const frag = document.createDocumentFragment();
  $('#empty').hidden = true;
  let asking = 0, working = 0, i = 0;
  const looks = {};
  const groups = data.groups || [], tiles = { '': [] };       // the agents of each group; '' is those in none
  for (const g of groups) tiles[g.id] = [];
  for (const s of data.sessions) {
    const reach = s.control || s.direct;
    const state = !reach ? 'off' : ['working', 'asking', 'idle'].includes(s.state) ? s.state : 'off';
    if (s.state === 'asking') asking++;
    if (s.state === 'working') working++;
    const colour = crewColour(s.id);
    const mate = button('mate ' + state + (state !== 'off' && pale(colour) ? ' pale' : ''));
    mate.dataset.id = s.id;
    mate.style.setProperty('--c', colour);
    mate.style.setProperty('--i', i++);
    mate.style.setProperty('--eye', CREW_EYES[crewNumber(s.id)]);
    for (const [k, v] of Object.entries(eyeKind(s.id))) mate.style.setProperty(k, v);
    const top = el('span', 'mate-top');
    const look = lookFor(s, state), was = lastLooks[s.id];
    const changed = was && was.look !== look && !calm.matches && inSight('agents');
    const face = eyes(changed ? was.look : look);       // the eyes say what it's doing; only the rest needs words
    if (changed) changeLook(face, mate, was, look, state);
    looks[s.id] = { look, state };
    top.append(face);
    if (state === 'asking') top.append(el('span', 'mood', 'Needs you'));
    else if (state === 'off') top.append(el('span', 'mood', s.resumable ? 'In a window' : 'Listed only'));
    const title = s.title || (s.chat ? 'New chat' : s.name || s.folder);
    mate.append(top, el('b', 'mate-title', title));
    if (state === 'asking' && s.last) mate.append(el('span', 'mate-say', plain(s.last)));
    else if (state === 'working' && DOING[s.act]) mate.append(el('span', 'mate-where', DOING[s.act] + (s.what ? ' ' + s.what : '')));
    else mate.append(el('span', 'mate-where', `${AGENT_NAMES[s.agent] || s.agent} in ${s.home ? 'your home folder' : folderName(s)}`));
    mate.setAttribute('aria-label', `${title}, ${STATE_TEXT[s.state] || s.state}`);
    mate.addEventListener('click', () => {
      if (reach) openSession(s, mate);
      else if (s.resumable) takeOver(s);
      else toast('This one was started in a plain terminal, so it can only be listed.');
    });
    const sec = tiles[s.group] ? s.group : '';
    mate.dataset.sec = sec;
    if (groups.length) holdAgent(mate, s);
    tiles[sec].push(mate);
  }
  frag.append(...tiles['']);
  const blank = button('mate ghost' + (data.sessions.length ? '' : ' alone'), undefined, openNew);
  blank.style.setProperty('--i', i);
  blank.append(icon('plus'), el('b', 'mate-title', data.sessions.length ? 'Start another' : 'No agents running'));
  if (!data.sessions.length) blank.append(el('span', 'mate-where', 'Start Claude Code, Codex or OpenRouter in your home folder or one of your projects.'));
  blank.dataset.sec = '';
  frag.append(blank);
  for (const g of groups) {
    const head = el('div', 'crew-head'), more = button('grp-more', undefined, () => agentGroupMenu(g, tiles[g.id].length));
    more.setAttribute('aria-label', `Group ${g.name}`);
    more.append(icon('more'));
    head.dataset.sec = g.id;
    head.append(el('b', '', g.name), el('span', 'num', tiles[g.id].length ? String(tiles[g.id].length) : ''), more);
    frag.append(head, ...tiles[g.id]);
    if (!tiles[g.id].length) {
      const empty = el('p', 'crew-empty', data.sessions.length ? 'Hold an agent and drag it here' : 'Nothing in this group yet');
      empty.dataset.sec = g.id;
      frag.append(empty);
    }
  }
  box.replaceChildren(frag);
  lastLooks = looks;
  markOpen();
  const doing = [working ? `${working} working` : '', asking ? `${asking} need${asking === 1 ? 's' : ''} you` : ''].filter(Boolean);
  $('#host').textContent = (doing.length ? doing.join(', ') + ', ' : '') + `on ${data.host}`;
  if (!agentsDrawn) {            // the first time, they arrive one after another, and then look up at you
    agentsDrawn = true;
    box.classList.add('stagger');
    setTimeout(() => box.classList.remove('stagger'), 1200);
    setTimeout(greet, 1300);
  }
  for (const b of document.querySelectorAll('.tab-badge')) {
    b.textContent = asking || '';
    b.hidden = !asking;
  }
}

function phoneCols() {
  return Math.max(40, Math.min(120, Math.floor((window.innerWidth - 20) / 6.3)));
}

// Only where the computer won't let Ideas type into another program's terminal: close the session there
// and continue the same conversation in a new window this phone can reach.
async function takeOver(s) {
  if (!confirm(`Continue “${s.title || s.name}” here?\n\nThis computer doesn’t let Ideas type into its terminal window, ` +
               'so it closes there and opens again, same conversation, in a new window. Anything it was doing right now stops.')) return;
  toast('Moving it…');
  try {
    const j = await busy(api('api/takeover', { id: s.id, cols: phoneCols() }));
    if (j.id) openSession({ ...s, id: j.id, state: 'working', ours: true, control: true, chat: true });
    else refreshAgents();
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

function noticeChanges(sessions) {
  for (const s of sessions) {
    const before = lastStates[s.id];
    if (before === 'working' && (s.state === 'idle' || s.state === 'asking') && document.hidden) {
      notify(`${s.title || folderName(s) || 'An agent'} ${s.state === 'asking' ? 'needs you' : 'is done'}`, s.last || '');
    }
    lastStates[s.id] = s.state;
  }
}

function notify(title, body) {
  try {
    if ('vibrate' in navigator) navigator.vibrate([80, 60, 80]);
    if ('Notification' in window && Notification.permission === 'granted') new Notification(title, { body, icon: 'icon.svg' });
  } catch (e) { /* not on this phone */ }
}

// ---------------------------------------------------------------- one agent

function openSession(s, slip) {
  push('chat', placeFrom(slip, 'chat') ? 'open' : 'push');     // the tile you pressed opens out to fill the screen
  current = s;
  msgs = []; lastN = 0; shownN = 0; pending = []; openSteps = new Set(); screenHash = ''; probe = 0;
  modelNow = effortNow = '';
  showPicks();
  wantScreen = false;
  clearAttachments();
  $('#prompt').value = '';
  growPrompt();
  $('#bubbles').replaceChildren();
  $('#screen').replaceChildren();
  $('#earlier').hidden = true;
  $('#chat-offline').hidden = true;
  setHeader(s.title, s.state);
  setMode(s.chat === false && s.control ? 'screen' : 'chat');
  if (chatMode === 'chat' && !s.starting) expect($('#bubbles'), 'bubbles', 5, 220);
  refreshChat(true);
}

function setHeader(title, state) {
  const s = current;
  if (!s) return;
  if (title) s.title = title;
  const agent = AGENT_NAMES[s.agent] || s.agent, folder = folderName(s);
  const fresh = !s.title && (s.chat || s.starting);       // a conversation with nothing said yet
  $('#chat-title').textContent = s.title || (fresh ? 'New chat' : s.name || agent || '');
  $('#chat-folder').textContent = (s.title || fresh) && (folder || s.name) ? `${agent} in ${folder || s.name}` : agent;
  const was = chatState;
  chatState = state || '';
  const p = $('#chat-state');
  p.className = 'state ' + chatState;
  p.textContent = STATE_TEXT[chatState] || '';
  $('#typing').hidden = chatState !== 'working' || chatMode !== 'chat';
  $('#stop-btn').hidden = chatState !== 'working';
  if (was !== chatState && chatMode === 'chat' && msgs.length) renderMessages();    // the last step stops pulsing
}

// The quick choices above the box you type in: which model answers, and how hard it thinks.
function showPicks() {
  const claude = !!current && current.agent === 'claude';
  $('#quick').hidden = !claude;
  $('#model-now').textContent = modelNow;
  $('#effort-now').textContent = effortNow ? EFFORT_NAMES[effortNow] || effortNow : '';
}

const MODEL_NAMES = { fable: 'Fable', opus: 'Opus', sonnet: 'Sonnet', haiku: 'Haiku' };
const EFFORT_NAMES = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max', auto: 'Auto' };

async function command(text, said) {
  if (!current) return;
  fastUntil = Date.now() + 6000;
  try {
    await api('api/send', { id: current.id, text, enter: true });
    toast(said);
    setTimeout(refreshChat, 400);
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

function pickModel() {
  const names = choices.models.length ? choices.models : Object.keys(MODEL_NAMES);
  menu(names.map((m) => [MODEL_NAMES[m] || m, () => {
    modelNow = MODEL_NAMES[m] || m;
    showPicks();
    command('/model ' + m, `Switching to ${MODEL_NAMES[m] || m}`);
  }, modelNow.toLowerCase().startsWith(m) ? 'on' : '']));
}

function pickEffort() {
  const levels = choices.efforts.length ? choices.efforts : Object.keys(EFFORT_NAMES).slice(0, 5);
  menu(levels.map((e) => [EFFORT_NAMES[e] || e, () => {
    effortNow = e;
    showPicks();
    command('/effort ' + e, `Effort: ${EFFORT_NAMES[e] || e}`);
  }, effortNow === e ? 'on' : '']));
}

function setMode(mode) {
  chatMode = mode;
  const screen = mode === 'screen';
  $('#chat-scroll').hidden = screen;
  $('#screen-wrap').hidden = !screen;
  $('#keys').hidden = !screen && !$('#keys-btn').classList.contains('on');
  $('#mode-btn').hidden = !(current && current.control && (current.chat || !screen));
  $('#mode-icon').setAttribute('href', screen ? '#i-chat' : '#i-terminal');
  $('#jump').hidden = true;
  $('#typing').hidden = screen || chatState !== 'working';
  if (screen) { $('#ask').hidden = true; applyFit(); }
}

function scroller() {
  return chatMode === 'screen' ? $('#screen-wrap') : $('#chat-scroll');
}

function nearBottom() {
  const w = scroller();
  return w.scrollHeight - w.scrollTop - w.clientHeight < 80;
}

function scrollToEnd() {
  const w = scroller();
  w.scrollTop = w.scrollHeight;
  $('#jump').hidden = true;
}

async function refreshChat(first) {
  clearTimeout(chatTimer);
  if (!current) return;
  const id = current.id;
  try {
    if (chatMode === 'chat') {
      const j = await api(`api/chat?id=${encodeURIComponent(id)}&since=${lastN}`);
      if (!current || current.id !== id) return;
      if (j.nochat && current.starting && Date.now() - current.starting < 9000) {
        // Just started: Claude Code says which conversation it is within a moment.  Wait for that here
        // instead of showing its terminal.
        setHeader(null, '');
        renderMessages();
        chatTimer = setTimeout(() => refreshChat(true), 500);
        return;
      }
      if (j.nochat) {
        current.chat = false;
        current.starting = 0;
        if (current.control) { setMode('screen'); refreshChat(true); return; }
        throw new Error('This session has no conversation to show.');
      }
      current.chat = true;
      current.starting = 0;
      Object.assign(current, { control: j.session.control, direct: j.session.direct, ours: j.session.ours,
                               home: j.session.home, folder: j.session.folder || current.folder });
      takeMessages(j, first);
    } else {
      const j = await api(`api/screen?id=${encodeURIComponent(id)}&since=${screenHash}`);
      if (!current || current.id !== id) return;
      setHeader(null, j.state);
      noticeChanges([{ ...current, state: j.state }]);
      if (!j.same) {
        const stick = first || nearBottom();
        screenHash = j.hash;
        cols = j.cols || cols;
        renderAnsi($('#screen'), j.text);
        applyFit();
        if (stick) scrollToEnd();
      }
      // Claude Code says which conversation it is a moment after it starts: then show it as a chat.
      if (current.agent === 'claude' && !current.chat && ++probe % 2 === 1) {
        const c = await api(`api/chat?id=${encodeURIComponent(id)}&since=0`).catch(() => null);
        if (c && !c.nochat && current && current.id === id) {
          current.chat = true;
          if (!wantScreen) { setMode('chat'); takeMessages(c, true); }
          else setMode('screen');
        }
      }
    }
    $('#chat-offline').hidden = true;
  } catch (e) {
    if (e instanceof Unlinked) return;
    $('#chat-offline').textContent = e.message;
    $('#chat-offline').hidden = false;
    $('#typing').hidden = true;
  }
  if (first) landed($('#bubbles'));
  if (visible('chat') && current) {
    const quick = Date.now() < fastUntil;
    const pace = chatMode === 'screen' ? 1200 : chatState === 'working' ? 1300 : 2500;
    chatTimer = setTimeout(refreshChat, document.hidden ? 15000 * slow : quick ? 500 : pace * slow);
  }
}

function takeMessages(j, first) {
  if (j.reset) { msgs = []; lastN = 0; shownN = 0; }
  const stick = first || nearBottom();
  if (j.models) choices = { models: j.models, efforts: j.efforts || [] };
  if ((j.model || '') !== modelNow || (j.effort || '') !== effortNow) {
    modelNow = j.model || modelNow;
    effortNow = j.effort || effortNow;
    showPicks();
  }
  if (first) shownN = j.last || 0;       // what's already there doesn't animate in; what comes after does
  let changed = false;
  for (const m of j.messages) {
    if (m.n > lastN) { msgs.push(m); changed = true; }
    if (m.role === 'user' && pending.length) { pending.shift(); changed = true; }
  }
  lastN = Math.max(lastN, j.last || 0);
  if (first) $('#earlier').hidden = !j.more;
  setHeader(j.title, j.state);
  noticeChanges([{ ...current, state: j.state }]);
  renderAsk(j);
  if (changed || first) renderMessages();
  if (stick) scrollToEnd(); else if (changed) $('#jump').hidden = false;
}

async function loadEarlier() {
  if (!current || !msgs.length) return;
  const id = current.id;
  try {
    const j = await api(`api/chat?id=${encodeURIComponent(id)}&before=${msgs[0].n}`);
    if (!current || current.id !== id || j.nochat) return;
    const w = $('#chat-scroll'), from = w.scrollHeight - w.scrollTop;
    msgs = j.messages.concat(msgs);
    $('#earlier').hidden = !j.more;
    renderMessages();
    w.scrollTop = w.scrollHeight - from;
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

// What the agent wrote, as it's meant to look: paragraphs, lists, `code`, **bold** and code blocks.
// Built as DOM nodes, never HTML.
function inline(parent, text) {
  const re = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parent.append(text.slice(last, m.index));
    if (m[1]) parent.append(el('code', '', m[1].slice(1, -1)));
    else if (m[2]) parent.append(el('b', '', m[2].slice(2, -2)));
    else {
      const a = el('a', '', m[3]);
      a.href = m[4]; a.target = '_blank'; a.rel = 'noopener noreferrer';
      parent.append(a);
    }
    last = re.lastIndex;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function markdown(text) {
  const frag = document.createDocumentFragment();
  const parts = text.split(/^```[^\n]*$/m);
  parts.forEach((part, i) => {
    if (i % 2) { frag.append(el('pre', '', part.replace(/^\n|\n$/g, ''))); return; }
    let para = [], list = null;
    const flush = () => {
      if (para.length) { const p = el('p'); inline(p, para.join('\n')); p.style.whiteSpace = 'pre-wrap'; frag.append(p); para = []; }
    };
    for (const line of part.split('\n')) {
      const h = line.match(/^#{1,6}\s+(.*)$/), li = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
      const table = /^\s*\|.*\|\s*$/.test(line);
      if (!line.trim()) { flush(); list = null; continue; }
      if (h) { flush(); list = null; const e = el('h4'); inline(e, h[1]); frag.append(e); continue; }
      if (li) { flush(); if (!list) { list = el('ul'); frag.append(list); } const e = el('li'); inline(e, li[1]); list.append(e); continue; }
      if (table) {
        flush(); list = null;
        const lastEl = frag.lastChild;
        if (lastEl && lastEl.dataset && lastEl.dataset.table) lastEl.textContent += '\n' + line.trim();
        else { const pre = el('pre', '', line.trim()); pre.dataset.table = '1'; frag.append(pre); }
        continue;
      }
      list = null;
      para.push(line);
    }
    flush();
  });
  return frag;
}

function renderMessages() {
  const box = $('#bubbles');
  landed(box);
  const frag = document.createDocumentFragment();
  let group = null;
  keepBeat();
  const closeGroup = (last) => {
    if (!group) return;
    const key = group.steps[0].n, open = openSteps.has(key), newest = group.steps[group.steps.length - 1];
    const b = button('steps' + (open ? ' open' : '') + (newest.n > shownN ? ' new' : '') +
                     (last && chatState === 'working' ? ' live' : ''));
    const shown = open ? group.steps : group.steps.slice(-1);
    if (!open && group.steps.length > 1) b.append(el('div', 'more', `${group.steps.length - 1} earlier steps`));
    for (const m of shown) {
      const row = el('div', 'step' + (m.failed ? ' failed' : ''));
      row.append(el('b', '', m.verb || 'Did'), el('span', '', m.text));
      b.append(row);
    }
    b.addEventListener('click', () => {
      if (open) openSteps.delete(key); else openSteps.add(key);
      renderMessages();
    });
    frag.append(b);
    group = null;
  };
  for (const m of msgs) {
    if (m.role === 'tool') { (group = group || { steps: [] }).steps.push(m); continue; }
    closeGroup(false);
    if (m.role === 'note') { frag.append(el('div', 'note', m.text)); continue; }
    const b = el('div', 'msg ' + m.role + (m.n > shownN ? ' new' : ''));
    if (m.images) {
      const chip = el('span', 'imgs');
      chip.append(icon('image'), m.images === 1 ? 'Image' : `${m.images} images`);
      b.append(chip);
    }
    if (m.role === 'assistant') b.append(markdown(m.text)); else if (m.text) b.append(m.text);
    frag.append(b);
  }
  closeGroup(true);
  for (const p of pending) {
    const b = el('div', 'msg user pending' + (p.fresh ? ' new' : ''));
    p.fresh = false;
    if (p.urls.length) {
      const shots = el('div', 'shots');
      for (const u of p.urls) { const i = el('img'); i.src = u; i.alt = ''; shots.append(i); }
      b.append(shots);
    }
    if (p.text) b.append(p.text);
    frag.append(b);
  }
  if (!msgs.length && !pending.length && current) {
    // Nothing said yet: say so, and where it'll work, instead of an empty screen.
    const e = el('div', 'empty'), where = folderName(current) || current.name;
    if (current.starting) {
      e.append(el('div', 'spinner'), el('p', '', `Starting ${AGENT_NAMES[current.agent] || 'the agent'}`));
    } else {
      e.append(icon('chat'), el('p', ''));
      e.lastChild.append(el('b', '', 'New chat'));
      e.append(el('p', '', where ? `Say what you’d like done in ${current.home ? 'your home folder' : where}.` : 'Say what you’d like done.'));
    }
    frag.append(e);
  }
  box.replaceChildren(frag);
  // Once they've had time to arrive, they're just messages (a redraw mustn't play them again).
  const upTo = lastN;
  setTimeout(() => { if (upTo > shownN) shownN = upTo; }, 450);
}

// The agent stopped to ask something: say what, with the answers as buttons.
function renderAsk(j) {
  const box = $('#ask');
  if (j.state !== 'asking' || chatMode !== 'chat') { box.hidden = true; return; }
  const w = j.waiting;
  const q = el('div', 'q');
  q.append(el('b', '', w && w.options.length ? 'A question for you' : 'Waiting for your OK'));
  q.append(w ? (w.options.length ? w.text : `${w.verb}: ${w.text}`) : 'Look at the terminal view to see what it’s asking.');
  const answers = el('div', 'answers');
  if (w && w.options.length) {
    w.options.forEach((label, i) => answers.append(button('', label, () => sendKey(String(i + 1)))));
  } else {
    answers.append(button('yes', 'Yes', () => sendKey('1')),
                   button('', 'Yes, don’t ask again', () => sendKey('2')),
                   button('no', 'No', () => sendKey('esc')));
  }
  if (current && current.control) answers.append(button('', 'See it', () => { wantScreen = true; setMode('screen'); refreshChat(true); }));
  box.replaceChildren(q, answers);
  box.hidden = false;
}

function applyFit() {
  const pre = $('#screen');
  pre.classList.toggle('wrap', fit === 'wrap');
  if (fit === 'fit') {
    // Fit the agent's screen width to the phone: a monospace glyph is about 0.6em wide.
    const width = $('#screen-wrap').clientWidth - 20;
    const size = Math.max(6, Math.min(14, width / (Math.max(cols, 20) * 0.602)));
    pre.style.fontSize = size.toFixed(2) + 'px';
  } else {
    pre.style.fontSize = '12.5px';
  }
}

// Colours and styles from the terminal (SGR escape codes) → spans.  Built as DOM nodes, never HTML.
const SGR = /\x1b\[([0-9;:]*)m/g;
const OTHER_ESC = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;:?]*[A-Za-ln-z]|\x1b[()][0-9A-Za-z]|\x1b[=>]/g;

function color256(n) {
  if (n < 16) return null;
  if (n >= 232) { const v = 8 + (n - 232) * 10; return `rgb(${v},${v},${v})`; }
  n -= 16;
  const c = (x) => (x ? 55 + x * 40 : 0);
  return `rgb(${c(Math.floor(n / 36))},${c(Math.floor(n / 6) % 6)},${c(n % 6)})`;
}

function renderAnsi(pre, text) {
  const frag = document.createDocumentFragment();
  let st = {};
  const emit = (chunk) => {
    if (!chunk) return;
    const plain = !st.fg && !st.bg && !st.b && !st.d && !st.i && !st.u && !st.s && !st.inv;
    if (plain) { frag.append(chunk); return; }
    const span = document.createElement('span');
    span.textContent = chunk;
    let fg = st.fg, bg = st.bg;
    if (st.inv) { fg = st.bg || { css: 'var(--term-bg)' }; bg = st.fg || { css: 'var(--term-fg)' }; }
    const cls = [];
    if (st.b) cls.push('b');
    if (st.d) cls.push('d');
    if (st.i) cls.push('i');
    if (st.u) cls.push('u');
    if (st.s) cls.push('s');
    if (fg) { if (fg.idx !== undefined) cls.push('f' + fg.idx); else span.style.color = fg.css; }
    if (bg) { if (bg.idx !== undefined) cls.push('g' + bg.idx); else span.style.backgroundColor = bg.css; }
    if (cls.length) span.className = cls.join(' ');
    frag.append(span);
  };
  const ext = (parts, i) => {          // 38;5;n  or  38;2;r;g;b  → [colour, codes used]
    if (parts[i + 1] === 5) {
      const n = parts[i + 2] || 0;
      return [n < 16 ? { idx: n } : { css: color256(n) }, 2];
    }
    if (parts[i + 1] === 2) {
      return [{ css: `rgb(${parts[i + 2] || 0},${parts[i + 3] || 0},${parts[i + 4] || 0})` }, 4];
    }
    return [null, 0];
  };
  text = text.replace(OTHER_ESC, '');
  let last = 0, m;
  SGR.lastIndex = 0;
  while ((m = SGR.exec(text))) {
    emit(text.slice(last, m.index));
    last = SGR.lastIndex;
    // "38:2::r:g:b" (colons) is written as "38;2;r;g;b" here; an empty colour space is dropped
    const raw = m[1].replace(/:(?=:)/g, '').replace(/:/g, ';');
    const parts = raw === '' ? [0] : raw.split(';').map((x) => parseInt(x || '0', 10));
    for (let i = 0; i < parts.length; i++) {
      const p = parts[i];
      if (p === 0) st = {};
      else if (p === 1) st.b = true;
      else if (p === 2) st.d = true;
      else if (p === 3) st.i = true;
      else if (p === 4 || p === 21) st.u = true;
      else if (p === 7) st.inv = true;
      else if (p === 9) st.s = true;
      else if (p === 22) st.b = st.d = false;
      else if (p === 23) st.i = false;
      else if (p === 24) st.u = false;
      else if (p === 27) st.inv = false;
      else if (p === 29) st.s = false;
      else if (p >= 30 && p <= 37) st.fg = { idx: p - 30 };
      else if (p >= 90 && p <= 97) st.fg = { idx: p - 90 + 8 };
      else if (p >= 40 && p <= 47) st.bg = { idx: p - 40 };
      else if (p >= 100 && p <= 107) st.bg = { idx: p - 100 + 8 };
      else if (p === 39) st.fg = null;
      else if (p === 49) st.bg = null;
      else if (p === 38 || p === 48 || p === 58) {
        const [c, used] = ext(parts, i);
        if (p === 38) st.fg = c; else if (p === 48) st.bg = c;
        i += used;
      }
    }
  }
  emit(text.slice(last));
  pre.replaceChildren(frag);
}

// ---------------------------------------------------------------- typing

function renderAttachments() {
  const box = $('#attached');
  box.replaceChildren();
  attachments.forEach((a, i) => {
    const t = el('div', 'thumb' + (a.note ? ' words' : ''));
    if (a.note) {
      t.append(icon('chat'), el('b', '', a.label), el('span', '', a.sub));
    } else {
      const img = el('img');
      img.src = a.url; img.alt = '';
      t.append(img);
    }
    t.append(button('x', '✕', () => { if (a.url) URL.revokeObjectURL(a.url); attachments.splice(i, 1); renderAttachments(); }));
    box.append(t);
  });
  box.hidden = !attachments.length;
  $('#prompt').placeholder = attachments.some((a) => a.note) ? 'What should it do with this?' : 'Message';
}

function clearAttachments() {
  attachments = [];
  renderAttachments();
}

async function attach(files) {
  for (const f of files) {
    if (attachments.filter((a) => !a.note).length >= 6) { toast('Six images at a time'); break; }
    try {
      attachments.push(await shrinkImage(f));
      renderAttachments();
    } catch (e) { toast(e.message); }
  }
}

async function sendMessage() {
  if (!current) return;
  const prompt = $('#prompt');
  const typed = prompt.value, all = attachments, images = all.filter((a) => !a.note), notes = all.filter((a) => a.note);
  const text = [typed.trim() ? typed : '', ...notes.map((n) => n.text)].filter(Boolean).join('\n\n');     // what's attached as text goes under what you typed
  if (!text.trim() && !images.length) { if (chatMode === 'screen') sendKey('enter'); return; }
  const mine = { text: [typed.trim(), ...notes.map((n) => `${n.label}: ${n.sub}`)].filter(Boolean).join('\n'),
                 urls: images.map((a) => a.url), fresh: true };
  $('#send-btn').disabled = true;
  if (chatMode === 'chat') { pending.push(mine); renderMessages(); }
  prompt.value = '';
  growPrompt();
  attachments = [];
  renderAttachments();
  scrollToEnd();
  $('#send-btn').classList.remove('sent');
  void $('#send-btn').offsetWidth;
  $('#send-btn').classList.add('sent');
  fastUntil = Date.now() + 8000;
  try {
    const names = notes.flatMap((n) => n.images || []);       // the pictures that came with Teams or WhatsApp messages, first
    for (const a of images) names.push((await api('api/attach', { id: current.id, data: a.b64 })).name);
    await api('api/send', { id: current.id, text, enter: true, images: names });
    setTimeout(refreshChat, 300);
  } catch (e) {
    pending = pending.filter((p) => p !== mine);
    renderMessages();
    if (!prompt.value) { prompt.value = typed; growPrompt(); }
    attachments = all.concat(attachments);
    renderAttachments();
    if (!(e instanceof Unlinked)) toast(e.message);
  }
  $('#send-btn').disabled = false;
}

async function sendKey(k) {
  if (!current) return;
  fastUntil = Date.now() + 5000;
  try {
    await api('api/key', { id: current.id, key: k });
    setTimeout(refreshChat, 200);
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

function growPrompt() {
  const t = $('#prompt');
  t.style.height = 'auto';
  t.style.height = Math.min(t.scrollHeight + 2, window.innerHeight * 0.36) + 'px';
}

// ---------------------------------------------------------------- starting an agent

// What a place to start in is called: a list linked to a folder goes by the folder's name too ("bcloud,
// the Teams list"), so it can be found by either.
function projectName(p) {
  const folder = (p.where || '').split('/').pop();
  if (!p.where) return p.name;
  return folder.toLowerCase() === p.name.toLowerCase() ? p.name : `${folder}, the ${p.name} list`;
}

let newImages = [];             // pictures to give the agent that's being started (they came with Teams messages)

function openNew(prompt, images) {
  const d = agentsData;
  if (!d) return;
  newImages = Array.isArray(images) ? images : [];
  const proj = $('#new-project'), agent = $('#new-agent');
  proj.replaceChildren(...d.projects.map((p) => new Option(projectName(p), p.id)));
  agent.replaceChildren(...d.agents.map((a) => new Option(a.name, a.id)));
  const lastProj = store('ideas-remote-project'), lastAgent = store('ideas-remote-agent');
  if (lastProj && d.projects.some((p) => p.id === lastProj)) proj.value = lastProj;
  if (lastAgent && d.agents.some((a) => a.id === lastAgent)) agent.value = lastAgent;
  let hint = '';
  if (!d.tmux) hint = 'tmux isn’t installed on your computer, so agents can’t be started from here.';
  else if (!d.agents.length) hint = 'Neither Claude Code nor Codex is installed on your computer.';
  $('#new-hint').textContent = hint;
  $('#new-start').disabled = !!hint;
  $('#new-prompt').value = typeof prompt === 'string' ? prompt : '';
  $('#new-dialog').showModal();
}

async function startNew(ev) {
  ev.preventDefault();
  const project = $('#new-project').value, agent = $('#new-agent').value;
  if (!project || !agent) return;
  store('ideas-remote-project', project);
  store('ideas-remote-agent', agent);
  $('#new-start').disabled = true;
  try {
    const j = await busy(api('api/start', { project, agent, prompt: $('#new-prompt').value, cols: phoneCols(), images: newImages }));
    shut($('#new-dialog'));
    const p = agentsData.projects.find((x) => x.id === project);
    if (j.id) openSession({ id: j.id, agent, name: p ? p.name : '', folder: '', state: 'working', ours: true, control: true,
                            chat: agent === 'claude' ? undefined : false, starting: agent === 'claude' ? Date.now() : 0 });
    else refreshAgents();
  } catch (e) {
    if (!(e instanceof Unlinked)) $('#new-hint').textContent = e.message;
  } finally {
    $('#new-start').disabled = false;
  }
}

// ---------------------------------------------------------------- menus

function chatMenu() {
  const s = current;
  if (!s) return;
  const items = [['Interrupt (Esc)', () => sendKey('esc')]];
  if (chatMode === 'screen') {
    items.push([fit === 'fit' ? 'Wrap Long Lines' : 'Fit to the Screen', () => {
      fit = fit === 'fit' ? 'wrap' : 'fit';
      store(FIT_STORE, fit);
      applyFit();
    }], ['Page Up', () => sendKey('pageup')], ['Page Down', () => sendKey('pagedown')]);
  }
  items.push(...notifyItem());
  items.push(['Rename…', () => renameAgent(s)]);
  if (agentsData && agentsData.groups && agentsData.groups.length) items.push(['Move to Group…', () => pickAgentGroup(s)]);
  if (s.ours) {
    items.push(['End This Session', async () => {
      if (!confirm(`End ${s.title || AGENT_NAMES[s.agent] || 'the agent'}? Anything it's doing stops.`)) return;
      try {
        await api('api/end', { id: s.id });
        toast('Ended');
        history.back();
      } catch (e) {
        if (!(e instanceof Unlinked)) toast(e.message);
      }
    }, 'danger']);
  }
  menu(items);
}

// ---------------------------------------------------------------- wiring

function wire() {
  fitViewport();
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', () => { fitViewport(); keepTypingInSight(); if (visible('chat') && nearBottom()) scrollToEnd(); });
    window.visualViewport.addEventListener('scroll', fitViewport);
  }
  for (const t of document.querySelectorAll('.tab')) t.addEventListener('click', () => openTab(t.dataset.tab));
  for (const b of document.querySelectorAll('.back')) b.addEventListener('click', () => history.back());
  window.addEventListener('popstate', back);
  $('#new-btn').addEventListener('click', openNew);
  $('#menu-btn').addEventListener('click', () => menu([['New Group…', newAgentGroup], ...notifyItem(), ['Refresh', refreshAgents], usageItem(), unlinkItem()]));
  wireAgentDrag();
  for (const id of ['#drawer', '#sessions']) {
    const box = $(id);
    box.addEventListener('click', () => { shelfPress = Date.now(); }, true);
    box.addEventListener('wheel', (ev) => {         // a mouse's wheel moves the shelf along when it's a row
      if (!shelfRoot || box.scrollWidth <= box.clientWidth || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) return;
      box.scrollLeft += ev.deltaY;
      ev.preventDefault();
    }, { passive: false });
  }
  tabletQ.addEventListener('change', resplit);
  $('#chat-menu').addEventListener('click', chatMenu);
  $('#menu-close').addEventListener('click', () => shut($('#menu')));
  $('#new-cancel').addEventListener('click', () => shut($('#new-dialog')));
  $('#new-form').addEventListener('submit', startNew);
  $('#mode-btn').addEventListener('click', () => {
    wantScreen = chatMode === 'chat';
    setMode(wantScreen ? 'screen' : 'chat');
    if (!wantScreen) { msgs = []; lastN = 0; }
    refreshChat(true);
  });
  $('#earlier').addEventListener('click', loadEarlier);
  $('#model-btn').addEventListener('click', pickModel);
  $('#effort-btn').addEventListener('click', pickEffort);
  $('#stop-btn').addEventListener('click', () => sendKey('esc'));
  // The big title scrolls away and a small one takes its place in the bar.
  for (const v of ['home', 'agents', 'listv']) {
    const view = $('#' + v), sc = view.querySelector('.scroll');
    sc.addEventListener('scroll', () => view.classList.toggle('scrolled', sc.scrollTop > 46), { passive: true });
  }
  let edge = null;                       // a touch that began at the left edge: {x, swiped}
  document.addEventListener('touchstart', (ev) => { const x = ev.touches[0].clientX; edge = x < 28 ? { x, swiped: false } : null; }, { passive: true });
  document.addEventListener('touchmove', (ev) => { if (edge && ev.touches[0].clientX - edge.x > 36) edge.swiped = true; }, { passive: true });
  document.addEventListener('touchend', () => { if (edge && edge.swiped) edgeSwipe = Date.now(); edge = null; }, { passive: true });
  for (const d of document.querySelectorAll('dialog')) {      // a tap above a sheet closes it
    d.addEventListener('click', (ev) => { if (ev.target === d && ev.clientY < d.getBoundingClientRect().top) shut(d); });
  }
  $('#jump').addEventListener('click', scrollToEnd);
  for (const w of [$('#chat-scroll'), $('#screen-wrap')]) {
    w.addEventListener('scroll', () => { if (nearBottom()) $('#jump').hidden = true; }, { passive: true });
  }
  for (const b of document.querySelectorAll('#keys button')) {
    b.addEventListener('click', (ev) => { ev.preventDefault(); sendKey(b.dataset.key); });
    b.addEventListener('mousedown', (ev) => ev.preventDefault());     // keep the keyboard up
  }
  $('#keys-btn').addEventListener('click', () => {
    const on = $('#keys-btn').classList.toggle('on');
    $('#keys').hidden = !on && chatMode !== 'screen';
  });
  $('#attach-btn').addEventListener('click', () => {
    const pick = () => $('#attach-file').click();
    // Messages from the chat apps that are turned on in Ideas; with none, images only.
    const has = (kind) => !homeData || homeData.lists.some((l) => l.kind === kind);
    const from = [has('teams') && ['Teams Messages', () => attachTeams('teams')],
                  homeData && has('whatsapp') && ['WhatsApp Messages', () => attachTeams('whatsapp')]].filter(Boolean);
    if (from.length) menu([['Photo or Image', pick], ...from]); else pick();
  });
  $('#attach-file').addEventListener('change', (ev) => { attach(imageFiles(ev.target.files)); ev.target.value = ''; });
  const prompt = $('#prompt');
  prompt.addEventListener('input', growPrompt);
  prompt.addEventListener('paste', (ev) => {        // an image copied on the phone: it goes along with the message
    const files = imageFiles(ev.clipboardData && ev.clipboardData.files);
    if (!files.length) return;
    ev.preventDefault();
    attach(files);
  });
  prompt.addEventListener('keydown', (ev) => {
    // A hardware keyboard: Enter sends, Shift+Enter is a new line.  (A phone keyboard's return adds a line.)
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing && matchMedia('(pointer: fine)').matches) {
      ev.preventDefault();
      sendMessage();
    }
  });
  $('#send-form').addEventListener('submit', (ev) => { ev.preventDefault(); sendMessage(); });
  window.addEventListener('resize', () => { fitViewport(); if (chatMode === 'screen') applyFit(); });
  $('#scan-btn').addEventListener('click', startScan);
  $('#scan-stop').addEventListener('click', () => { stopScan(); notLinked(); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && scan) { stopScan(); notLinked(); }      // don't keep the camera on behind another app
    if (document.hidden || !linked) return;
    if (visible('chat')) refreshChat();
    else if (visible('agents')) refreshAgents();
    else if (visible('listv')) refreshList();
    else if (visible('home')) refreshHome();
  });
  wireLists();
  wireCompany();
}

function start() {
  wire();
  const hash = new URLSearchParams(location.hash.slice(1));
  const code = hash.get('p');
  const pendingLink = JSON.parse(store(LINK_STORE, undefined, sessionStorage) || 'null');
  if (hash.get('k')) {                                         // just linked, moved here from the QR's address
    store(KEY_STORE, hash.get('k'));
    history.replaceState(null, '', location.pathname);
    show('pair');
    checkLinked(true);
  } else if (code) {
    history.replaceState(null, '', location.pathname);       // the code works once; don't keep it around
    askToLink(code);
  } else if (pendingLink && pendingLink.id) {
    waitForApproval(pendingLink.id, pendingLink.secret);      // the page was reloaded while linking
  } else {
    show('pair');
    checkLinked();
  }
}

document.addEventListener('DOMContentLoaded', start);
