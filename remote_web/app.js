// Ideas Remote: the page your phone opens.  Lists the coding agents on your computer, shows one's
// screen as it changes, and types into it.  Talks only to the computer that served it.  The phone's own
// key (from linking, like WhatsApp Web) is kept in this page's storage and sent with every request.
'use strict';

const $ = (sel) => document.querySelector(sel);
const FIT_STORE = 'ideas-remote-fit';
const LINK_STORE = 'ideas-remote-link';     // a link in progress: {id, secret}, until it's allowed
const KEY_STORE = 'ideas-remote-key';       // this phone's key, once linked
const AGENT_NAMES = { claude: 'Claude Code', codex: 'Codex', openrouter: 'OpenRouter', opencode: 'OpenCode', shell: 'Shell' };
const AGENT_LETTER = { claude: 'C', codex: 'X', openrouter: 'R', opencode: 'O', shell: '$' };
const STATE_TEXT = { working: 'Working', asking: 'Needs you', idle: 'Your turn', ended: 'Ended', outside: 'In a window' };

function store(name, value, where = localStorage) {
  try {
    if (value === undefined) return where.getItem(name);
    if (value === null) where.removeItem(name); else where.setItem(name, value);
  } catch (e) { /* private mode: it lasts as long as the page */ }
  return null;
}

let linked = false;
let current = null;            // the session on screen: {id, ...}
let screenHash = '';
let lastStates = {};           // id -> state, to notice an agent finishing
let listTimer = null, screenTimer = null, fastUntil = 0, linkTimer = null;
let fit = store(FIT_STORE) || 'fit';
let cols = 80;

// ---------------------------------------------------------------- talking to the computer

class Unlinked extends Error {}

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
    throw new Error("Can't reach your computer. Is it on, with Remote Access turned on?");
  }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { unlinked(); throw new Unlinked(j.error); }
  if (!r.ok) throw new Error(j.error || `Your computer answered ${r.status}`);
  return j;
}

function unlinked(message) {
  linked = false;
  stopTimers();
  store(KEY_STORE, null);
  show('pair');
  $('#pair-title').textContent = 'Ideas Remote';
  $('#pair-text').textContent = message ||
    'This phone isn’t linked. On your computer, open Ideas → Remote Access and scan the code.';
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
    $('#pair-spin').hidden = true;
    $('#pair-text').textContent = e.message;
  }
}

async function waitForApproval(id, secret) {
  clearTimeout(linkTimer);
  show('pair');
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
  $('#pair-title').textContent = 'Not linked';
  $('#pair-text').textContent = 'It was refused on your computer.';
}

async function checkLinked(justLinked) {
  if (!store(KEY_STORE)) { unlinked(); return; }
  try {
    const me = await api('api/me');
    linked = true;
    if (justLinked) toast(`Linked to ${me.host}. Add this page to your Home Screen.`);
    openList();
  } catch (e) {
    if (e instanceof Unlinked) return;
    show('pair');
    $('#pair-text').textContent = e.message;
  }
}

// ---------------------------------------------------------------- views

function show(view) {
  for (const v of ['pair', 'list', 'term']) $('#' + v).hidden = v !== view;
}

function stopTimers() {
  clearTimeout(listTimer); clearTimeout(screenTimer);
  listTimer = screenTimer = null;
}

let toastTimer = null;
function toast(text) {
  const t = $('#toast');
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 3200);
}

function ago(sec) {
  if (!sec) return '';
  const m = Math.round((Date.now() / 1000 - sec) / 60);
  if (m < 1) return 'started just now';
  if (m < 60) return `started ${m} min ago`;
  const h = Math.round(m / 60);
  return h < 24 ? `started ${h} h ago` : `started ${Math.round(h / 24)} d ago`;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---------------------------------------------------------------- the list of agents

let listData = null;

function openList() {
  current = null;
  stopTimers();
  show('list');
  history.replaceState({ view: 'list' }, '', location.pathname);
  refreshList();
}

async function refreshList() {
  clearTimeout(listTimer);
  try {
    listData = await api('api/sessions');
    $('#offline').hidden = true;
    renderList(listData);
    noticeChanges(listData.sessions);
  } catch (e) {
    if (e instanceof Unlinked) return;
    $('#offline').textContent = e.message;
    $('#offline').hidden = false;
  }
  if (!$('#list').hidden) listTimer = setTimeout(refreshList, document.hidden ? 15000 : 3000);
}

function renderList(data) {
  $('#host').textContent = `on ${data.host}`;
  const box = $('#sessions');
  box.replaceChildren();
  $('#empty').hidden = data.sessions.length > 0;
  for (const s of data.sessions) {
    const card = el('button', 'card' + (s.control ? '' : ' off'));
    card.type = 'button';
    const badge = el('div', 'badge ' + s.agent, AGENT_LETTER[s.agent] || '•');
    const body = el('div', 'card-body');
    const top = el('div', 'card-top');
    top.append(el('span', 'card-name', s.name || s.folder), el('span', 'pill ' + s.state, STATE_TEXT[s.state] || s.state));
    body.append(top);
    const meta = [AGENT_NAMES[s.agent] || s.agent];
    if (s.created) meta.push(ago(s.created));
    if (!s.control) meta.push(s.resumable ? 'in a terminal window · tap to continue it here'
                                          : 'started in a plain terminal, so it can only be listed');
    body.append(el('div', 'card-meta', meta.join(' · ')));
    if (s.last) body.append(el('div', 'card-last', s.last));
    card.append(badge, body);
    if (s.control) card.addEventListener('click', () => openSession(s));
    else if (s.resumable) card.addEventListener('click', () => takeOver(s));
    else card.addEventListener('click', () => toast('This Claude Code is too old to move. Close it in its terminal and start it again: from then on you can reach it here.'));
    box.append(card);
  }
}

// A Claude Code session in a plain terminal window: close it there and continue the same conversation where
// this phone can reach it (and in a new window on the computer too).
async function takeOver(s) {
  if (!confirm(`Continue “${s.name}” here?\n\nIt closes in its terminal window on your computer and opens again, ` +
               'same conversation, in a new window there that this phone can reach. Anything it was doing right now stops.')) return;
  toast('Moving it…');
  const width = Math.max(40, Math.min(120, Math.floor((window.innerWidth - 20) / 6.3)));
  try {
    const j = await api('api/takeover', { id: s.id, cols: width });
    if (j.id) openSession({ id: j.id, agent: 'claude', name: s.name, folder: s.folder, state: 'working', ours: true, control: true });
    else refreshList();
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

function noticeChanges(sessions) {
  for (const s of sessions) {
    const before = lastStates[s.id];
    if (before === 'working' && (s.state === 'idle' || s.state === 'asking') && document.hidden) {
      notify(`${AGENT_NAMES[s.agent] || 'Agent'} in ${s.name} ${s.state === 'asking' ? 'needs you' : 'is done'}`, s.last || '');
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

// ---------------------------------------------------------------- one agent's screen

function openSession(s) {
  current = s;
  screenHash = '';
  stopTimers();
  $('#term-title').textContent = `${s.name} · ${AGENT_NAMES[s.agent] || s.agent}`;
  $('#term-folder').textContent = s.folder || '';
  setState(s.state);
  $('#screen').replaceChildren();
  show('term');
  history.pushState({ view: 'term' }, '', location.pathname);
  applyFit();
  refreshScreen(true);
}

function setState(state) {
  const p = $('#term-state');
  p.className = 'pill ' + (state || '');
  p.textContent = STATE_TEXT[state] || '';
}

function nearBottom() {
  const w = $('#screen-wrap');
  return w.scrollHeight - w.scrollTop - w.clientHeight < 60;
}

async function refreshScreen(first) {
  clearTimeout(screenTimer);
  if (!current) return;
  const id = current.id;
  try {
    const j = await api(`api/screen?id=${encodeURIComponent(id)}&since=${screenHash}`);
    if (!current || current.id !== id) return;
    $('#term-offline').hidden = true;
    setState(j.state);
    noticeChanges([{ ...current, state: j.state }]);
    if (!j.same) {
      const stick = first || nearBottom();
      screenHash = j.hash;
      cols = j.cols || cols;
      renderAnsi($('#screen'), j.text);
      applyFit();
      if (stick) scrollToEnd();
    }
  } catch (e) {
    if (e instanceof Unlinked) return;
    $('#term-offline').textContent = e.message;
    $('#term-offline').hidden = false;
  }
  if (!$('#term').hidden && current) {
    const quick = Date.now() < fastUntil;
    screenTimer = setTimeout(refreshScreen, document.hidden ? 10000 : quick ? 400 : 1200);
  }
}

function scrollToEnd() {
  const w = $('#screen-wrap');
  w.scrollTop = w.scrollHeight;
  $('#jump').hidden = true;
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

async function sendText(text, enter = true) {
  if (!current) return;
  fastUntil = Date.now() + 6000;
  try {
    await api('api/send', { id: current.id, text, enter });
    scrollToEnd();
    setTimeout(refreshScreen, 250);
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
    throw e;
  }
}

async function sendKey(k) {
  if (!current) return;
  fastUntil = Date.now() + 4000;
  try {
    await api('api/key', { id: current.id, key: k });
    setTimeout(refreshScreen, 150);
  } catch (e) {
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

function growPrompt() {
  const t = $('#prompt');
  t.style.height = 'auto';
  t.style.height = Math.min(t.scrollHeight + 2, window.innerHeight * 0.4) + 'px';
}

// ---------------------------------------------------------------- starting an agent

function openNew() {
  const d = listData;
  if (!d) return;
  const proj = $('#new-project'), agent = $('#new-agent');
  proj.replaceChildren(...d.projects.map((p) => new Option(p.name, p.id)));
  agent.replaceChildren(...d.agents.map((a) => new Option(a.name, a.id)));
  const lastProj = store('ideas-remote-project'), lastAgent = store('ideas-remote-agent');
  if (lastProj && d.projects.some((p) => p.id === lastProj)) proj.value = lastProj;
  if (lastAgent && d.agents.some((a) => a.id === lastAgent)) agent.value = lastAgent;
  let hint = '';
  if (!d.tmux) hint = 'tmux isn’t installed on your computer, so agents can’t be started from here.';
  else if (!d.projects.length) hint = 'No projects yet: in Ideas, link a list to a folder (Edit List…).';
  else if (!d.agents.length) hint = 'Neither Claude Code nor Codex is installed on your computer.';
  $('#new-hint').textContent = hint;
  $('#new-start').disabled = !!hint;
  $('#new-prompt').value = '';
  $('#new-dialog').showModal();
}

async function startNew(ev) {
  ev.preventDefault();
  const project = $('#new-project').value, agent = $('#new-agent').value;
  if (!project || !agent) return;
  store('ideas-remote-project', project);
  store('ideas-remote-agent', agent);
  $('#new-start').disabled = true;
  // Wide enough to read on this phone with the text fitted to the screen.
  const width = Math.max(40, Math.min(120, Math.floor((window.innerWidth - 20) / 6.3)));
  try {
    const j = await api('api/start', { project, agent, prompt: $('#new-prompt').value, cols: width });
    $('#new-dialog').close();
    const p = listData.projects.find((x) => x.id === project);
    if (j.id) openSession({ id: j.id, agent, name: p ? p.name : '', folder: '', state: 'working', ours: true, control: true });
    else openList();
  } catch (e) {
    if (!(e instanceof Unlinked)) $('#new-hint').textContent = e.message;
  } finally {
    $('#new-start').disabled = false;
  }
}

// ---------------------------------------------------------------- menus

function menu(items) {
  const box = $('#menu-items');
  box.replaceChildren();
  for (const [label, action, cls] of items) {
    const b = el('button', 'btn' + (cls ? ' ' + cls : ''), label);
    b.type = 'button';
    b.addEventListener('click', () => { $('#menu').close(); action(); });
    box.append(b);
  }
  $('#menu').showModal();
}

function notifyItem() {
  if (!('Notification' in window) || Notification.permission === 'granted') return [];
  if (Notification.permission === 'denied') return [];
  return [['Notify Me When an Agent Is Done', () => Notification.requestPermission().then((p) => {
    toast(p === 'granted' ? 'You’ll be told while this page is open in the background.' : 'Notifications are off.');
  })]];
}

function listMenu() {
  menu([
    ...notifyItem(),
    ['Refresh', refreshList],
    ['Unlink This Phone', async () => {
      if (!confirm('Unlink this phone? You’ll need to scan the code in Ideas again to use it.')) return;
      try { await api('api/unlink', {}); } catch (e) { /* unlinked either way */ }
      unlinked('This phone was unlinked.');
    }, 'danger'],
  ]);
}

function termMenu() {
  const s = current;
  if (!s) return;
  const items = [
    ['Send Enter', () => sendKey('enter')],
    ['Interrupt (Esc)', () => sendKey('esc')],
    ['Page Up', () => sendKey('pageup')],
    ['Page Down', () => sendKey('pagedown')],
    ...notifyItem(),
  ];
  if (s.ours) {
    items.push(['End This Session', async () => {
      if (!confirm(`End ${AGENT_NAMES[s.agent] || 'the agent'} in ${s.name}? Anything it's doing stops.`)) return;
      try {
        await api('api/end', { id: s.id });
        toast('Ended');
        openList();
      } catch (e) {
        if (!(e instanceof Unlinked)) toast(e.message);
      }
    }, 'danger']);
  }
  menu(items);
}

// ---------------------------------------------------------------- wiring

function wire() {
  $('#new-btn').addEventListener('click', openNew);
  $('#menu-btn').addEventListener('click', listMenu);
  $('#term-menu-btn').addEventListener('click', termMenu);
  $('#menu-close').addEventListener('click', () => $('#menu').close());
  $('#new-cancel').addEventListener('click', () => $('#new-dialog').close());
  $('#new-form').addEventListener('submit', startNew);
  $('#back-btn').addEventListener('click', () => history.back());
  $('#fit-btn').addEventListener('click', () => {
    fit = fit === 'fit' ? 'wrap' : 'fit';
    store(FIT_STORE, fit);
    applyFit();
    toast(fit === 'fit' ? 'Fitted to the screen' : 'Lines wrapped');
  });
  $('#jump').addEventListener('click', scrollToEnd);
  $('#screen-wrap').addEventListener('scroll', () => { $('#jump').hidden = nearBottom(); }, { passive: true });
  for (const b of document.querySelectorAll('#keys button')) {
    b.addEventListener('click', (ev) => { ev.preventDefault(); sendKey(b.dataset.key); });
    b.addEventListener('mousedown', (ev) => ev.preventDefault());     // keep the keyboard up
  }
  const prompt = $('#prompt');
  prompt.addEventListener('input', growPrompt);
  prompt.addEventListener('keydown', (ev) => {
    // A hardware keyboard: Enter sends, Shift+Enter is a new line.  (A phone keyboard's return adds a line.)
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing && matchMedia('(pointer: fine)').matches) {
      ev.preventDefault();
      $('#send-form').requestSubmit();
    }
  });
  $('#send-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const text = prompt.value;
    $('#send-btn').disabled = true;
    try {
      await sendText(text, true);
      prompt.value = '';
      growPrompt();
    } catch (e) { /* the toast said why; the text stays */ }
    $('#send-btn').disabled = false;
  });
  window.addEventListener('popstate', () => { if (!$('#term').hidden) openList(); });
  window.addEventListener('resize', applyFit);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || !linked) return;
    if (!$('#term').hidden) refreshScreen(); else if (!$('#list').hidden) refreshList();
  });
}

function start() {
  wire();
  const hash = new URLSearchParams(location.hash.slice(1));
  const code = hash.get('p');
  const pending = JSON.parse(store(LINK_STORE, undefined, sessionStorage) || 'null');
  if (hash.get('k')) {                                         // just linked, moved here from the QR's address
    store(KEY_STORE, hash.get('k'));
    history.replaceState(null, '', location.pathname);
    show('pair');
    checkLinked(true);
  } else if (code) {
    history.replaceState(null, '', location.pathname);       // the code works once; don't keep it around
    askToLink(code);
  } else if (pending && pending.id) {
    waitForApproval(pending.id, pending.secret);              // the page was reloaded while linking
  } else {
    show('pair');
    checkLinked();
  }
}

start();
