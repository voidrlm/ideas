// Ideas on your phone: the lists.  Everything the app on your computer shows: to-dos, Shopping and its
// packages, the Wallet with its loans, and what's fetched from Canvas, Teams, WhatsApp and iCloud Reminders.
// (app.js has the shared pieces: api(), the screens, sheets, toasts.)
'use strict';

const PRIORITY = ['None', 'Low', 'Medium', 'High'];
const KIND_ICON = { shopping: 'cart', wallet: 'wallet', canvas: 'cap', teams: 'chat', whatsapp: 'chat', icloud: 'done' };

let homeData = null, homeTimer = null, homeSeen = '';
let listData = null, listTimer = null, listSeen = '';
let listId = null, showDone = false;
let walletTab = 'wallet';       // or 'loans'
let chatAccount = store('ideas-wa-account') || '';      // the WhatsApp account whose chats are shown ('': all)
let moneyKind = 'spent';        // or 'income'; what a new Wallet entry is
let loanSide = 'give';          // or 'get'
let fetchNote = '';
let pushNote = '';              // what the last commit and push in this list's folder said
let searchTimer = null;
let currency = '$';
let sheetDone = null;           // what Done does in the sheet that's open
let homeDrawn = false;          // the lists have arrived once (they only do that once)
let knownIds = null;            // the to-dos the open list showed last time, to see which are new
let counted = false;            // the Wallet's balance has counted up (once per visit)
const blobs = new Map();        // image name -> object URL

function stopListTimers() {
  clearTimeout(homeTimer); clearTimeout(listTimer);
  homeTimer = listTimer = null;
}

function money(n) {
  const v = Math.abs(Number(n) || 0);
  return (n < 0 ? '−' : '') + currency + v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function dayText(iso) {
  if (!iso) return '';
  const d = new Date(iso.length <= 10 ? iso + 'T12:00' : iso);
  if (isNaN(d)) return iso;
  const today = new Date(), days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) -
    new Date(today.getFullYear(), today.getMonth(), today.getDate())) / 86400000);
  const time = iso.length > 10 ? ', ' + d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : '';
  if (days === 0) return 'Today' + time;
  if (days === 1) return 'Tomorrow' + time;
  if (days === -1) return 'Yesterday' + time;
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) + time;
}

function overdue(iso) {
  return !!iso && new Date(iso.length <= 10 ? iso + 'T23:59' : iso) < new Date();
}

// ---------------------------------------------------------------- away from your computer

// When your computer can't be reached (it's off, or the phone has no signal), the lists show as they
// were last seen: a copy of each is kept on this phone.  What you add, tick, edit or delete waits here
// and is sent when your computer is back.  (Not the Wallet when it has a password: that stays locked up
// on your computer.)
const KEPT = 'ideas-kept:', WAITING = 'ideas-waiting';
const WAITS = new Set(['add', 'done', 'update', 'delete']);     // the changes that can wait
let away = false;               // showing what's kept, not what's there now
let sending = false, saving = false, awayTold = false;

function keep(key, data, sig) {
  try { localStorage.setItem(KEPT + key, JSON.stringify({ at: Date.now(), sig: sig || '', data })); } catch (e) { /* full */ }
}

function kept(key) {
  try { return JSON.parse(localStorage.getItem(KEPT + key) || 'null'); } catch (e) { return null; }
}

function waiting() {
  try { return JSON.parse(localStorage.getItem(WAITING) || '[]'); } catch (e) { return []; }
}

function setWaiting(q) {
  try { localStorage.setItem(WAITING, JSON.stringify(q)); } catch (e) { /* full */ }
}

function forgetKept() {
  try {
    for (const k of Object.keys(localStorage)) if (k.startsWith(KEPT) || k === WAITING) localStorage.removeItem(k);
  } catch (e) { /* nothing kept */ }
}

function awayNote(since) {
  const n = waiting().length, d = new Date(since);
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const when = d.toDateString() === new Date().toDateString() ? `at ${time}`
    : `on ${d.toLocaleDateString([], { weekday: 'long' })} at ${time}`;
  return `Your computer can’t be reached. This is how things stood ${when}. ` +
    (n ? `${n} change${n === 1 ? '' : 's'} will be sent when it’s back.` : 'What you change will be sent when it’s back.');
}

function banner(box, text, calm) {
  box.textContent = text;
  box.classList.toggle('away', !!calm);
  box.hidden = false;
}

function reached() {
  away = false;
  awayTold = false;
}

// A list with what's waiting laid over it: ticked, edited, gone, or (new ones) in a group of their own.
function withWaiting(d) {
  const q = waiting();
  if (!q.length || !d || !d.sections) return d;
  d = JSON.parse(JSON.stringify(d));
  d.unsent = [];
  for (const c of q) {
    const a = c.args;
    if (c.op === 'add') { if (a.list === d.id) d.unsent.push(c); continue; }
    for (const sec of d.sections) {
      const i = sec.items.findIndex((it) => it.id === a.id);
      if (i < 0) continue;
      const it = sec.items[i];
      if (c.op === 'delete' || (c.op === 'update' && a.list && a.list !== d.id)) { sec.items.splice(i, 1); continue; }
      if (c.op === 'done') it.done = !!a.done;
      else for (const k of ['title', 'notes', 'priority', 'income']) if (k in a) it[k] = a[k];
      if (c.op === 'update' && 'amount' in a && !isNaN(parseFloat(a.amount))) it.amount = parseFloat(a.amount);
      it.unsent = true;
    }
  }
  return d;
}

// It's back: send what waited, oldest first.  True when nothing is left waiting.
async function sendWaiting() {
  if (sending) return false;
  sending = true;
  let sent = 0, lost = 0;
  try {
    for (let c = waiting()[0]; c; c = waiting()[0]) {
      try {
        await api('api/op', { op: c.op, cid: c.cid, ...c.args });
        sent++;
      } catch (e) {
        if (e instanceof Offline || e instanceof Unlinked) return false;
        lost++;                 // changed or deleted on your computer meanwhile
      }
      setWaiting(waiting().filter((x) => x.cid !== c.cid));
    }
    return true;
  } finally {
    sending = false;
    if (sent || lost) {
      toast((sent ? `Sent ${sent} change${sent === 1 ? '' : 's'} to your computer.` : '') +
            (lost ? ` ${lost} couldn’t be made: ${lost === 1 ? 'that one' : 'those'} had changed there.` : ''));
    }
  }
}

function later(name, args) {
  const q = waiting();
  q.push({ op: name, args, cid: Date.now().toString(36) + Math.random().toString(36).slice(2, 10) });
  setWaiting(q);
  away = true;
  if (!awayTold) { awayTold = true; toast('Saved on this phone. It’ll be sent when your computer is back.'); }
  if (visible('listv')) refreshList(); else if (visible('home')) refreshHome();
  return { ok: true, later: true };
}

// Keep a copy of every list for when the computer can't be reached: one list each time the lists are
// looked at, and only those that changed since their copy was made.
async function saveForLater(d) {
  if (saving || slow > 1) return;
  for (const l of d.lists) {
    if (l.kind === 'wallet' && l.locked) continue;
    const sig = JSON.stringify(l), k = kept('list:' + l.id);
    if (k && k.sig === sig) continue;
    saving = true;
    try {
      const data = await api('api/list?id=' + encodeURIComponent(l.id));
      keep('list:' + l.id, data.locked || (data.kind === 'wallet' && data.has_password) ? null : data, sig);
    } catch (e) { saving = false; return; }     // next time
    saving = false;
    setTimeout(() => { if (homeData && !away) saveForLater(homeData); }, 700);      // then the next one
    return;
  }
}

// One change to the lists, then show how things stand now.
async function op(name, args = {}, quiet = false) {
  if (away && WAITS.has(name)) return later(name, args);
  try {
    const j = await busy(api('api/op', { op: name, ...args }));
    if (j.undo) toast(j.undo, () => op('undo'));
    else if (j.said && !quiet) toast(j.said);
    if (visible('listv')) await refreshList();
    else if (visible('home')) await ($('#search').value.trim() ? runSearch() : refreshHome());
    return j;
  } catch (e) {
    if (e instanceof Offline && WAITS.has(name)) return later(name, args);
    if (!(e instanceof Unlinked)) toast(e.message);
    return null;
  }
}

// ---------------------------------------------------------------- the lists

function openHome() {
  show('home');
  if ($('#search').value.trim()) runSearch(); else refreshHome();
}

async function refreshHome() {
  clearTimeout(homeTimer);
  const first = !homeData && !$('#drawer').children.length;
  if (first) expect($('#drawer'), 'lists', 6);
  try {
    let d = await (first ? busy(api('api/app')) : api('api/app'));
    if (waiting().length && await sendWaiting()) d = await api('api/app');
    reached();
    $('#home-offline').hidden = true;
    currency = d.currency || currency;
    homeData = d;
    keep('app', d);
    const seen = JSON.stringify(d);
    if (seen !== homeSeen) { homeSeen = seen; renderHome(d); }
    saveForLater(d);
  } catch (e) {
    if (e instanceof Unlinked) return;
    const k = e instanceof Offline ? kept('app') : null;
    if (k && k.data) {
      away = true;
      currency = k.data.currency || currency;
      homeData = k.data;
      const seen = JSON.stringify(k.data);
      if (seen !== homeSeen) { homeSeen = seen; renderHome(k.data); }
      banner($('#home-offline'), awayNote(k.at), true);
    } else {
      banner($('#home-offline'), e.message);
      if (!homeData) stillAsking($('#drawer'), 'lists', 'Your lists aren’t here yet', 'This page keeps asking your computer for them.');
    }
  }
  checkUsage();
  if (inSight('home')) homeTimer = setTimeout(refreshHome, away ? 20000 : (document.hidden ? 30000 : 5000) * slow);
}

function chevron() {
  return icon('next', 'chev');
}

// Is this colour light enough that what's written on it should be dark?
function pale(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
  if (!m) return false;
  const n = parseInt(m[1], 16);
  const lin = (v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  return 0.2126 * lin(n >> 16) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255) > 0.3;
}

// What a list's tile says under its name: the next thing in it, or what else is going on there.
function listWords(l) {
  if (l.kind === 'wallet') return l.locked ? 'Locked' : l.spent ? `Left, ${money(l.spent)} spent` : 'Left this month';
  if (l.peek) return l.peek + (l.peek_due ? (overdue(l.peek_due) ? ', overdue' : ', due ' + dayText(l.peek_due)) : '');
  if (l.packages) return `${l.packages} package${l.packages === 1 ? '' : 's'} on the way`;
  return l.kind === 'shopping' ? 'Nothing to buy' : 'Nothing to do';
}

// Your lists are tiles like the agents, each in its own colour (no eyes: those are for agents): its sign
// and how many are in it, its name, and the next thing.  The last tile is a new list.
function renderHome(d) {
  const box = $('#drawer');
  landed(box);
  const frag = document.createDocumentFragment();
  let total = 0;
  d.lists.forEach((l, i) => {
    const wallet = l.kind === 'wallet';
    const t = button('mate list' + (pale(l.color) ? ' pale' : ''), undefined, () => openList(l.id, l.name, l.color, t));
    t.dataset.id = l.id;
    t.style.setProperty('--c', l.color);
    t.style.setProperty('--i', i);
    const top = el('span', 'mate-top'), name = el('b', 'mate-name');
    top.append(icon(KIND_ICON[l.kind] || 'lists', 'sign'));
    if (wallet) {
      const v = el('span', 'num small');
      if (l.locked) v.append(icon('lock')); else v.textContent = money(l.balance || 0);
      top.append(v);
    } else if (l.count) {
      top.append(el('span', 'num', String(l.count)));
    }
    name.append(el('span', '', l.name));
    t.append(top, name, el('span', 'mate-where', listWords(l)));
    frag.append(t);
    total += l.count;
  });
  const blank = button('mate list ghost', undefined, newList);
  blank.style.setProperty('--i', d.lists.length);
  blank.append(icon('plus'), el('b', 'mate-title', 'New list'));
  frag.append(blank);
  box.replaceChildren(frag);
  const today = new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' });
  $('#home-host').textContent = total ? `${today}, ${total} to do` : `${today}, nothing to do`;
  markOpen();
  if (!homeDrawn) {              // the first time, they arrive one after another
    homeDrawn = true;
    box.classList.add('stagger');
    setTimeout(() => box.classList.remove('stagger'), 1200);
  }
}

async function runSearch() {
  const q = $('#search').value.trim();
  $('#drawer').hidden = !!q;
  $('#results').hidden = !q;
  if (!q) { refreshHome(); return; }
  clearTimeout(homeTimer);
  const box = $('#results');
  if (box.querySelector('.group')) landed(box); else expect(box, 'rows', 4, 220);      // what the last words found stays until these have an answer
  try {
    const d = await busy(api('api/list?q=' + encodeURIComponent(q)));
    if ($('#search').value.trim() !== q) return;
    landed(box);
    box.replaceChildren();
    const items = d.sections.length ? d.sections[0].items : [];
    if (!items.length) { const e = el('div', 'empty'); e.append(icon('search'), el('p', '', `Nothing matches “${q}”`)); box.append(e); return; }
    const g = el('div', 'group');
    for (const it of items) g.append(todoRow(it, it.amount !== undefined ? 'wallet' : '', it.list));
    box.append(g);
  } catch (e) {
    if ($('#search').value.trim() === q) landed(box);
    if (!(e instanceof Unlinked)) toast(e.message);
  }
}

async function newList() {
  const name = await askText('New List', '', 'Name');
  if (name && name.trim()) op('list_add', { name: name.trim() });
}

// ---------------------------------------------------------------- one list

// Where on the screen a tile (a list's, or an agent's) sits: where the screen
// it opens into grows from, and shrinks back to.
function placeFrom(folder, view) {
  const v = $('#' + view);
  if (!folder) return false;
  const tab = (folder.querySelector('.ftab') || folder).getBoundingClientRect(), all = folder.getBoundingClientRect();
  if (all.bottom < 40 || tab.top > innerHeight - 40) return false;
  v.style.setProperty('--ot', Math.max(0, tab.top) + 'px');
  v.style.setProperty('--ob', Math.max(0, innerHeight - all.bottom) + 'px');
  v.style.setProperty('--ol', Math.max(0, all.left) + 'px');
  v.style.setProperty('--or', Math.max(0, innerWidth - all.right) + 'px');
  return true;
}

function listColours(color) {
  const v = $('#listv');
  v.style.setProperty('--c', color || '');
  v.style.setProperty('--tint', color || '');
  v.classList.toggle('pale', pale(color));
}

function openList(id, name, color, folder) {
  listColours(color);
  push('listv', placeFrom(folder, 'listv') ? 'open' : 'push');     // the folder you pressed opens out to fill the screen
  listId = id;
  listData = null; listSeen = ''; showDone = false; walletTab = 'wallet'; fetchNote = ''; pushNote = '';
  knownIds = null; counted = false;
  $('#listv').classList.remove('scrolled');
  $('#list-title').textContent = name || '';
  $('#list-big').textContent = name || '';
  $('#list-sub').textContent = '';
  $('#list-top').replaceChildren();
  $('#list-body').replaceChildren();
  $('#list-fetch').hidden = true;
  $('#list-push').hidden = true;
  $('#add-kind').hidden = true;
  $('#add-text').value = '';
  $('#list-scroll').scrollTop = 0;
  const row = homeData && homeData.lists.find((l) => l.id === id);
  if (!(row && row.locked)) expect($('#list-body'), row && row.kind === 'wallet' ? 'money' : 'rows', 6, 120);
  refreshList();
}

async function refreshList() {
  clearTimeout(listTimer);
  if (!listId) return;
  const id = listId;
  let working = false;
  const first = !listData;
  const draw = (d) => {
    currency = d.currency || currency;
    listData = withWaiting(d);
    const seen = JSON.stringify(listData) + walletTab + away;
    if (seen !== listSeen) { listSeen = seen; renderList(listData); }
  };
  try {
    const path = () => `api/list?id=${encodeURIComponent(id)}${showDone ? '&done=1' : ''}`;
    let d = await (first ? busy(api(path())) : api(path()));
    if (waiting().length && await sendWaiting()) d = await api(path());
    if (listId !== id) return;
    reached();
    $('#list-offline').hidden = true;
    working = !!(d.fetch && d.fetch.busy);
    if (d.fetch && d.fetch.note && d.fetch.note !== fetchNote && !working) { if (fetchNote !== '') toast(d.fetch.note); }
    if (d.fetch) fetchNote = working ? '…' : d.fetch.note;
    const g = d.git;            // a commit and push that just finished says how it went, once
    if (g && g.note && !g.busy && g.note !== pushNote && pushNote !== '') toast(g.note);
    pushNote = g ? (g.busy ? '…' : g.note || ' ') : ' ';
    if (!showDone) {
      const row = homeData && homeData.lists.find((l) => l.id === id);
      keep('list:' + id, d.locked || (d.kind === 'wallet' && d.has_password) ? null : d, row ? JSON.stringify(row) : '');
    }
    draw(d);
  } catch (e) {
    if (e instanceof Unlinked) return;
    if (listId !== id) return;
    const k = e instanceof Offline ? kept('list:' + id) : null;
    if (k && k.data) {
      away = true;
      showDone = false;
      draw(k.data);
      banner($('#list-offline'), awayNote(k.at), true);
    } else if (e instanceof Offline) {
      away = true;
      banner($('#list-offline'), 'Your computer can’t be reached, and this list isn’t kept on this phone.', true);
      if (!listData) stillAsking($('#list-body'), 'lists', 'This list isn’t here yet', 'It appears as soon as your computer answers.');
    } else {
      banner($('#list-offline'), e.message);
      if (!listData) stillAsking($('#list-body'), 'lists', 'This list isn’t here yet', 'It appears as soon as your computer answers.');
    }
  }
  if (visible('listv')) listTimer = setTimeout(refreshList, away ? 20000 : (document.hidden ? 30000 : working ? 2000 : 4000) * slow);
}

function heading(text, right) {
  const h = el('div', 'heading');
  h.append(el('span', '', text), el('span', 'spacer'));
  if (right) h.append(right);
  return h;
}

// Ticking a to-do: the circle fills, the check draws itself, the words are struck through, and (unless
// completed ones are showing) the row folds away.  Then the computer is told.
async function tick(row, it) {
  if (row.dataset.busy) return;
  row.dataset.busy = '1';
  const done = !it.done;
  row.classList.toggle('done', done);
  await sleep(done ? 520 : 180);
  if (done && !showDone && !away && visible('listv') && !calm.matches) {
    row.style.height = row.offsetHeight + 'px';
    void row.offsetHeight;
    row.classList.add('leaving');
    row.style.height = '0px';
    await sleep(300);
  }
  op('done', { id: it.id, done });
}

function todoRow(it, kind, listName, accountName) {
  const moneyRow = kind === 'wallet';
  const row = el('div', 'todo' + (it.done ? ' done' : '') + (moneyRow ? ' money' : ''));
  if (knownIds && !listName && !knownIds.has(it.id)) row.classList.add('born');
  if (!moneyRow) {
    const check = button('check p' + (it.priority || 0), undefined, () => tick(row, it));
    check.setAttribute('aria-label', it.done ? 'Mark as not done' : 'Mark as done');
    const ring = el('i');
    ring.append(icon('check'));
    check.append(ring);
    row.append(check);
  }
  const main = button('main', undefined, () => openItem(it, kind));
  main.append(el('span', 't', it.title));
  const first = (it.notes || '').trim();
  if (first && !it.messages) main.append(el('span', 'n', first));
  if (it.messages && it.messages.length) {
    const m = it.messages[it.messages.length - 1];
    main.append(el('span', 'n', (m.from ? m.from + ': ' : '') + m.text));
  }
  const meta = el('span', 'meta');
  if (listName) meta.append(el('span', 'chip', listName));
  if (moneyRow && it.day) meta.append(el('span', 'chip', dayText(it.day)));
  if (it.course) meta.append(el('span', 'chip', it.course));
  if (it.unread) meta.append(el('span', 'chip accent', `${it.unread} unread`));
  if (accountName) meta.append(el('span', 'chip', accountName));
  if (it.reply) meta.append(el('span', 'chip', 'Answered'));
  if (it.due && !it.done) meta.append(el('span', 'chip ' + (overdue(it.due) ? 'bad' : 'warn'), (overdue(it.due) ? 'Overdue, ' : 'Due ') + dayText(it.due)));
  if (it.unsent) meta.append(el('span', 'chip warn', 'Not sent yet'));
  if (it.working) meta.append(el('span', 'chip accent live', `${AGENT_NAMES[it.agent] || 'An agent'} is on it`));
  if (it.images && it.images.length) {
    const c = el('span', 'chip');
    c.append(icon('image'), String(it.images.length));
    meta.append(c);
  }
  main.append(meta);
  row.append(main);
  if (moneyRow) row.append(el('span', 'amount' + (it.income ? ' in' : ''), (it.income ? '+' : '−') + money(it.amount)));
  return row;
}

// A row of choices with a thumb that slides to the chosen one.
function choice(seg, options, value, onPick) {
  seg.replaceChildren();
  seg.style.setProperty('--n', options.length);
  seg.style.setProperty('--i', Math.max(0, options.findIndex(([key]) => key === value)));
  options.forEach(([key, label], i) => seg.append(button(value === key ? 'on' : '', label, () => {
    seg.style.setProperty('--i', i);
    for (const b of seg.children) b.classList.toggle('on', b === seg.children[i]);
    setTimeout(() => onPick(key), calm.matches ? 0 : 200);
  })));
  return seg;
}

// A number that counts up to where it stands (once, when the Wallet opens).
function countUp(node, value, format) {
  if (counted || calm.matches) { node.textContent = format(value); return; }
  counted = true;
  const t0 = performance.now(), long = 750;
  const step = (now) => {
    const k = Math.min(1, (now - t0) / long), eased = 1 - Math.pow(1 - k, 4);
    node.textContent = format(value * eased);
    if (k < 1 && node.isConnected) requestAnimationFrame(step); else node.textContent = format(value);
  };
  requestAnimationFrame(step);
}

function emptyState(glyph, title, more) {
  const e = el('div', 'empty');
  e.append(icon(glyph), el('p', ''));
  e.lastChild.append(el('b', '', title));
  if (more) e.append(el('p', '', more));
  return e;
}

function renderList(d) {
  if (drag) { drag.stale = true; return; }          // a to-do is in the air: nothing moves under it
  const body = $('#list-body');
  landed(body);
  const frag = document.createDocumentFragment();
  keepBeat();
  listColours(d.color);
  const top = document.createDocumentFragment();          // what sits on the folder's colour, above the paper
  $('#list-title').textContent = d.name;
  $('#list-big').textContent = d.name;
  $('#list-fetch').hidden = !d.fetch;
  $('#list-fetch').classList.toggle('spin', !!(d.fetch && d.fetch.busy));
  const work = !!d.git && (d.git.busy || d.git.repos.length > 0);
  $('#list-push').hidden = !work;
  $('#list-push').classList.toggle('going', !!(d.git && d.git.busy));
  $('#list-composer').hidden = !!d.locked;
  const kindBox = $('#add-kind'), input = $('#add-text');
  kindBox.hidden = d.kind !== 'wallet';
  input.placeholder = d.kind === 'shopping' ? 'New item, or a tracking number' : 'New to-do';
  const open = d.sections.reduce((n, sec) => n + sec.items.filter((it) => !it.done).length, 0);
  $('#list-sub').textContent = d.locked || d.kind === 'wallet' ? '' :
    [open ? `${open} to do` : '', d.folder].filter(Boolean).join(' in ');

  if (d.locked) {
    const lock = el('div', 'lock'), glyph = el('div', 'glyph');
    glyph.append(icon('lock'));
    lock.append(glyph, el('p', '', 'The Wallet is locked'));
    const form = el('form'), pw = el('input');
    pw.type = 'password'; pw.placeholder = 'Password'; pw.autocomplete = 'off';
    const go = el('button', 'btn accent', 'Unlock');
    go.type = 'submit';
    form.append(pw, go);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      go.disabled = true;
      const j = await op('wallet_unlock', { password: pw.value }, true);
      go.disabled = false;
      if (!j) { lock.classList.remove('wrong'); void lock.offsetWidth; lock.classList.add('wrong'); pw.select(); }
    });
    lock.append(form);
    $('#list-top').replaceChildren();
    body.replaceChildren(lock);
    return;
  }

  // Several WhatsApp accounts: their chats together, or one account's at a time.
  const accounts = d.kind === 'whatsapp' && !d.search ? d.accounts || [] : [];
  if (accounts.length > 1) {
    if (!accounts.some((a) => a.id === chatAccount)) chatAccount = '';
    const all = accounts.reduce((n, a) => n + a.count, 0);
    const seg = choice(el('div', 'seg accounts'), [['', all ? `All ${all}` : 'All']].concat(accounts.map((a) => [a.id, a.count ? `${a.name} ${a.count}` : a.name])),
                       chatAccount, (key) => { chatAccount = key; store('ideas-wa-account', key || null); knownIds = null; renderList(listData); });
    seg.setAttribute('aria-label', 'Which account’s chats to show');
    top.append(seg);
  } else chatAccount = d.kind === 'whatsapp' ? '' : chatAccount;
  const shownIn = (it) => !(accounts.length > 1 && chatAccount && it.via === 'whatsapp' && it.account !== chatAccount);
  const accountNames = accounts.length > 1 && !chatAccount ? Object.fromEntries(accounts.map((a) => [a.id, a.name])) : null;

  if (d.kind === 'wallet') {
    top.append(choice(el('div', 'seg'), [['wallet', 'Wallet'], ['loans', 'Loans']], walletTab, (key) => {
      walletTab = key; listSeen = ''; renderList(listData);
    }));
    const sum = el('div', 'summary'), big = el('div', 'big'), pair = el('div', 'pair'), a = el('span'), b = el('span');
    if (walletTab === 'wallet') {
      const s = d.summary;
      big.classList.toggle('bad-text', s.balance < 0);
      const arriving = !counted;                // only when the Wallet opens: later changes just change
      countUp(big, s.balance, money);
      const meter = el('div', 'meter'), fill = el('i');
      meter.append(fill);
      const part = s.income > 0 ? Math.min(100, Math.round(s.spent / s.income * 100)) : s.spent > 0 ? 100 : 0;
      if (arriving) requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = part + '%'; }));
      else { fill.style.transition = 'none'; fill.style.width = part + '%'; }
      a.append('Spent', el('b', '', money(s.spent)));
      b.append('Income', el('b', 'good-text', money(s.income)));
      sum.append(el('div', 'label', 'Balance'), big, meter, pair);
    } else {
      const t = d.loan_totals;
      big.classList.toggle('bad-text', t.net < 0);
      big.textContent = money(Math.abs(t.net));
      a.append('To get', el('b', 'good-text', money(t.get)));
      b.append('To give', el('b', '', money(t.give)));
      sum.append(el('div', 'label', t.net < 0 ? 'You owe, all told' : 'You’re owed, all told'), big, pair);
      pair.style.marginTop = '12px';
    }
    pair.append(a, b);
    top.append(sum);
    const kinds = walletTab === 'wallet' ? [['spent', 'Spent'], ['income', 'Income']] : [['give', 'To give'], ['get', 'To get']];
    choice(kindBox, kinds, walletTab === 'wallet' ? moneyKind : loanSide, (key) => {
      if (walletTab === 'wallet') moneyKind = key; else loanSide = key;
      input.placeholder = walletTab === 'loans' ? 'Kashif 250' : moneyKind === 'income' ? 'Salary 2000' : 'Lunch 12.50';
    });
    input.placeholder = walletTab === 'loans' ? 'Kashif 250' : moneyKind === 'income' ? 'Salary 2000' : 'Lunch 12.50';
  }

  // What was added while the computer couldn't be reached, waiting to be sent.
  if (d.unsent && d.unsent.length) {
    frag.append(heading('Waiting to be sent', el('span', 'num', String(d.unsent.length))));
    const g = el('div', 'group');
    for (const c of d.unsent) {
      const row = button('row-btn plain', undefined, () => menu([['Don’t Add It', () => {
        setWaiting(waiting().filter((x) => x.cid !== c.cid));
        refreshList();
      }, 'danger']]));
      row.append(el('span', 'row-name', c.args.text), el('span', 'chip warn', 'Not sent yet'));
      g.append(row);
    }
    frag.append(g);
  }

  if (d.kind === 'wallet' && walletTab === 'loans') {
    if (!d.loans.length) frag.append(emptyState('wallet', 'Nobody owes anybody', 'Type a name and an amount below.'));
    for (const [side, title] of [[true, 'To get'], [false, 'To give']]) {
      const mine = d.loans.filter((x) => x.get === side);
      if (!mine.length) continue;
      frag.append(heading(title));
      const g = el('div', 'group');
      for (const x of mine) {
        const row = button('row-btn plain', undefined, () => openLoan(x));
        row.append(el('span', 'row-name', x.name), el('span', 'row-count ' + (side ? 'good' : ''), money(x.amount)), chevron());
        g.append(row);
      }
      frag.append(g);
    }
    $('#list-top').replaceChildren(top);
    body.replaceChildren(frag);
    return;
  }

  const packages = d.packages || [], delivered = d.delivered || [];
  if (d.kind === 'shopping') {
    for (const [title, list] of [['On the way', packages], ['Delivered', delivered]]) {
      if (!list.length) continue;
      frag.append(heading(title, el('span', 'num', String(list.length))));
      const g = el('div', 'group');
      for (const p of list) {
        const row = button('row-btn pkg', undefined, () => openPackage(p));
        const glyph = el('span', 'pkg-icon'), b = el('div', 'pkg-body');
        glyph.append(icon(p.done ? 'done' : 'box'));
        b.append(el('div', 'row-name', p.name || p.number || 'Package'), el('div', 'pkg-status ' + p.tone, p.status));
        row.append(glyph, b, chevron());
        g.append(row);
      }
      frag.append(g);
    }
    if (packages.length || delivered.length) frag.append(heading('To buy'));
  }

  let any = false;
  const ids = new Set();
  const groups = d.groups || [], sortable = !d.kind && !away && !d.search;      // your own list: to-dos can be dragged
  for (const full of d.sections) {
    const sec = accounts.length > 1 ? { ...full, items: full.items.filter(shownIn) } : full;
    const place = 'group' in sec;            // somewhere a to-do can be dropped: one of your groups, or none of them
    if (!sec.items.length && !(place && groups.length)) continue;
    any = true;
    if (place && sec.group) {
      const more = button('grp-more', undefined, () => groupMenu(d, sec));
      more.setAttribute('aria-label', `Group ${sec.title}`);
      more.append(icon('more'));
      const h = heading(sec.title, el('span', 'num', sec.items.length ? String(sec.items.length) : ''));
      h.classList.add('grp');
      h.append(more);
      frag.append(h);
    } else if (sec.title) {
      const right = d.kind === 'wallet'
        ? el('span', 'num', [sec.income ? '+' + money(sec.income) : '', sec.spent ? '−' + money(sec.spent) : ''].filter(Boolean).join('   '))
        : null;
      frag.append(heading(sec.title, right));
    }
    const g = el('div', 'group');
    if (place) g.dataset.group = sec.group;
    for (const it of sec.items) {
      const row = todoRow(it, d.kind, undefined, accountNames && accountNames[it.account]);
      if (place && sortable) holdToDrag(row, it);
      g.append(row);
      ids.add(it.id);
    }
    if (place && sec.group && !sec.items.length) g.append(el('p', 'grp-empty', 'Hold a to-do and drag it here'));
    frag.append(g);
  }
  knownIds = ids;
  if (!any && !packages.length && !delivered.length && !(d.unsent && d.unsent.length)) {
    frag.append(d.kind === 'wallet' ? emptyState('wallet', 'Nothing in the Wallet yet', 'Type what you spent below, like “Lunch 12.50”.')
      : d.done_count ? emptyState('done', 'All done')
      : d.kind === 'whatsapp' && d.accounts && !d.accounts.length
        ? emptyState(KIND_ICON[d.kind] || 'lists', 'Add your WhatsApp first', 'Open the WhatsApp list in Ideas on your computer. If you’re signed in to WhatsApp there it’s one press; if not, you scan a code with this phone.')
      : accounts.length > 1 && chatAccount
        ? emptyState(KIND_ICON[d.kind] || 'lists', 'No unread chats here', 'Nothing unread in this account. All shows every account together.')
      : emptyState(KIND_ICON[d.kind] || 'lists', 'Nothing here yet', d.fetch ? 'Press the arrow at the top to read it now.' : 'Add the first one below.'));
  }
  if (d.done_count && !away) {
    frag.append(button('link-btn center', showDone ? 'Hide completed' : `Show ${d.done_count} completed`, () => {
      showDone = !showDone;
      knownIds = null;
      refreshList();
    }));
  }
  $('#list-top').replaceChildren(top);
  body.replaceChildren(frag);
}

async function addToList(ev) {
  ev.preventDefault();
  const input = $('#add-text'), text = input.value.trim();
  if (!text || !listId) return;
  const args = { list: listId, text };
  if (listData && listData.kind === 'wallet') {
    args.tab = walletTab === 'loans' ? 'loans' : moneyKind;
    args.side = loanSide;
  }
  input.value = '';
  const j = await op('add', args);
  if (!j) input.value = text;
  else $('#list-scroll').scrollTop = 0;
}

// What's uncommitted or unpushed in this list's folder, to look at before it's committed and pushed.
function openPush() {
  const d = listData, g = d && d.git;
  if (!g) return;
  if (g.busy) { toast('Committing and pushing…'); return; }
  if (!g.repos.length) return;
  const commits = g.repos.some((r) => r.count > 0);
  openSheet(commits ? 'Commit and Push' : 'Push', (body) => {
    const names = g.repos.map((r) => r.name).join(', ');
    body.append(el('p', 'facts', commits
      ? `Everything below is committed in ${names} with a message written from the changes, then pushed.`
      : `Pushes the commits waiting in ${names}.`));
    for (const r of g.repos) {
      const card = el('div', 'repo'), head = el('div', 'repo-head');
      head.append(el('b', '', r.name), el('span', '', [r.branch || 'no branch', r.ahead ? `${r.ahead} commit${r.ahead === 1 ? '' : 's'} to push` : ''].filter(Boolean).join(', ')));
      card.append(head);
      for (const [code, path] of r.files) {
        const row = el('div', 'repo-file');
        row.append(el('span', 'code ' + (code.includes('D') ? 'gone' : code.includes('?') || code.includes('A') ? 'new' : ''), code), el('span', 'path', path));
        card.append(row);
      }
      if (r.count > r.files.length) card.append(el('div', 'repo-file more', `and ${r.count - r.files.length} more`));
      body.append(card);
    }
    body.append(button('btn accent', commits ? 'Commit and Push' : 'Push', async () => {
      shut($('#sheet'));
      pushNote = '…';
      await op('push', { id: d.id });
    }));
  });
}

// ---------------------------------------------------------------- groups, and dragging to-dos into them

async function newGroup() {
  const name = await askText('New Group', '', 'Backend, Later, This week…');
  if (name && name.trim() && listData) op('group_add', { list: listData.id, name: name.trim() });
}

function groupMenu(d, sec) {
  menu([['Rename Group', async () => {
    const name = await askText('Rename Group', sec.title, 'Name');
    if (name && name.trim()) op('group_rename', { list: d.id, group: sec.group, name: name.trim() });
  }], ['Delete Group', () => {
    if (!sec.items.length || confirm(`Delete the group “${sec.title}”? Its to-dos stay in the list.`)) op('group_delete', { list: d.id, group: sec.group });
  }, 'danger']]);
}

// Hold a to-do for a moment and it comes loose: drag it up or down, into a group or out of them, and let go.
const HOLD_MS = 380, HOLD_SLOP = 7;
let drag = null;                // the to-do in the air: {id, row, ghost, slot, …}
let hold = null;                // a finger resting on a to-do, not yet long enough: {timer, x, y}
let dragEnded = 0;              // when the last drag ended (the tap that ends one opens nothing)

function holdToDrag(row, it) {
  row.dataset.id = it.id;
  const down = (x, y) => {
    clearHold();
    if (x < 28) return;           // the left edge is for swiping back
    hold = { x, y, timer: setTimeout(() => { hold = null; startDrag(row, it, x, y); }, HOLD_MS) };
  };
  row.addEventListener('touchstart', (ev) => { if (ev.touches.length === 1) down(ev.touches[0].clientX, ev.touches[0].clientY); }, { passive: true });
  row.addEventListener('mousedown', (ev) => { if (ev.button === 0) down(ev.clientX, ev.clientY); });
}

function clearHold() {
  if (hold) clearTimeout(hold.timer);
  hold = null;
}

function startDrag(row, it, x, y) {
  if (drag || !row.isConnected) return;
  const r = row.getBoundingClientRect(), ghost = row.cloneNode(true), slot = el('div', 'drop-slot');
  ghost.className = 'todo drag-ghost';
  for (const [k, v] of [['left', r.left], ['top', r.top], ['width', r.width], ['height', r.height]]) ghost.style[k] = v + 'px';
  slot.style.height = r.height + 'px';
  document.body.append(ghost);
  // The row itself stays where it was, faded, so nothing above the finger closes up and slides the list
  // under it.  A slot its size opens wherever it would land, the other to-dos making room.
  slot.classList.add('home');
  row.before(slot);
  row.classList.add('lifted');
  $('#list-body').classList.add('dragging');
  drag = { id: it.id, row, ghost, slot, home: row.parentNode, next: nextRow(slot), x0: x, y0: y, x, y, raf: 0, stale: false };
  requestAnimationFrame(() => ghost.classList.add('up'));
  const edge = () => {            // near the top or the bottom, the list scrolls under the finger
    if (!drag) return;
    const sc = $('#list-scroll'), box = sc.getBoundingClientRect();
    const by = drag.y < box.top + 90 ? -Math.ceil((box.top + 90 - drag.y) / 7) : drag.y > box.bottom - 110 ? Math.ceil((drag.y - box.bottom + 110) / 7) : 0;
    if (by) { sc.scrollTop += by; aim(drag.x, drag.y); }
    drag.raf = requestAnimationFrame(edge);
  };
  drag.raf = requestAnimationFrame(edge);
  aim(x, y);
}

// The to-do after this one in its group, the one in the air not counted.
function nextRow(node) {
  for (let n = node.nextElementSibling; n; n = n.nextElementSibling) if (n.classList.contains('todo') && !n.classList.contains('lifted')) return n;
  return null;
}

// A group with nothing left in it while a to-do is in the air is still somewhere to drop one.
function markHollow() {
  for (const g of document.querySelectorAll('#list-body .group[data-group]')) {
    g.classList.toggle('hollow', !g.querySelector('.todo, .drop-slot:not(.home), .grp-empty'));
  }
}

// Where it would land if let go here: the slot goes there.
function aim(x, y) {
  const d = drag;
  d.x = x; d.y = y;
  d.ghost.style.transform = `translate(${x - d.x0}px, ${y - d.y0}px) scale(1.03)`;
  const under = document.elementFromPoint(x, y);
  let g = under && under.closest('#list-body .group[data-group]');
  const head = !g && under && under.closest('#list-body .heading.grp');
  if (head) g = head.nextElementSibling;
  if (g) {                        // (between things, it stays where it last was)
    const rows = [...g.querySelectorAll('.todo:not(.lifted)')];
    const next = rows.find((row) => { const r = row.getBoundingClientRect(); return y < r.top + r.height / 2; }) || null;
    if (d.slot.parentNode !== g || nextRow(d.slot) !== next) {
      if (next) g.insertBefore(d.slot, next); else g.append(d.slot);
      d.slot.classList.toggle('home', g === d.home && next === d.next);         // back where it came from: no slot
    }
    for (const lit of document.querySelectorAll('#list-body .group.aimed')) if (lit !== g) lit.classList.remove('aimed');
    g.classList.add('aimed');
  }
  markHollow();
}

async function endDrag(drop) {
  const d = drag;
  if (!d) return;
  drag = null;
  dragEnded = Date.now();
  cancelAnimationFrame(d.raf);
  const group = d.slot.parentNode, next = nextRow(d.slot);
  const moved = drop && !(group === d.home && next === d.next);
  if (moved) d.slot.replaceWith(d.row);           // it's there at once; your computer is told, and the list is read again
  else d.slot.remove();
  d.row.classList.remove('lifted');
  d.ghost.remove();
  $('#list-body').classList.remove('dragging');
  for (const lit of document.querySelectorAll('#list-body .group.aimed, #list-body .group.hollow')) lit.classList.remove('aimed', 'hollow');
  if (moved) {
    const j = await op('place', { id: d.id, group: group.dataset.group, before: next ? next.dataset.id : '' }, true);
    if (!j && listData && !drag) renderList(listData);          // it couldn't be saved: back where it was
  } else if (d.stale) refreshList();
}

function wireDrag() {
  const move = (ev, x, y) => {
    if (drag) { ev.preventDefault(); aim(x, y); }
    else if (hold && Math.hypot(x - hold.x, y - hold.y) > HOLD_SLOP) clearHold();       // it's a scroll, or a swipe
  };
  document.addEventListener('touchmove', (ev) => move(ev, ev.touches[0].clientX, ev.touches[0].clientY), { passive: false });
  document.addEventListener('mousemove', (ev) => move(ev, ev.clientX, ev.clientY));
  for (const name of ['touchend', 'mouseup']) document.addEventListener(name, () => { clearHold(); endDrag(true); });
  document.addEventListener('touchcancel', () => { clearHold(); endDrag(false); });
  document.addEventListener('contextmenu', (ev) => { if (drag || hold) ev.preventDefault(); });
  // Letting go is not a tap: the to-do under the finger doesn't open.
  $('#list-body').addEventListener('click', (ev) => {
    if (Date.now() - dragEnded < 450) { ev.stopPropagation(); ev.preventDefault(); }
  }, true);
}

function listMenu() {
  const d = listData;
  if (!d || d.locked) return;
  const items = [];
  if (!d.kind && !away) items.push(['New Group…', newGroup]);
  if (d.fetch) items.push([d.fetch.label + ' Now', () => op('fetch', { kind: d.fetch.kind })]);
  if (d.git && d.git.repos.length && !d.git.busy) items.push(['Commit and Push…', openPush]);
  if (d.kind === 'shopping') items.push(['Check the Packages', () => op('fetch', { kind: 'packages' })]);
  if (d.done_count) {
    items.push([showDone ? 'Hide Completed' : 'Show Completed', () => { showDone = !showDone; refreshList(); }],
               ['Clear Completed', () => op('clear_done', { list: d.id })]);
  }
  if (d.kind === 'wallet' && d.has_password) items.push(['Lock the Wallet', () => op('wallet_lock')]);
  if (!d.builtin) {
    items.push(['Rename', async () => {
      const name = await askText('Rename List', d.name, 'Name');
      if (name && name.trim()) op('list_rename', { id: d.id, name: name.trim() });
    }], ['Delete List', async () => {
      if (!confirm(`Delete “${d.name}” and everything in it?`)) return;
      const j = await api('api/op', { op: 'list_delete', id: d.id }).catch((e) => { toast(e.message); return null; });
      if (!j) return;
      history.back();
      if (j.undo) toast(j.undo, () => op('undo'));
    }, 'danger']);
  }
  if (!items.length) { toast('Nothing to do here'); return; }
  menu(items);
}

// ---------------------------------------------------------------- sheets: one to-do, loan or package

function openSheet(title, build, done) {
  const body = $('#sheet-body');
  body.replaceChildren();
  body.className = 'sheet-body';
  $('#sheet-title').textContent = title;
  sheetDone = done || null;
  $('#sheet-done').hidden = !done;
  $('#sheet-cancel').textContent = done ? 'Cancel' : 'Close';
  build(body);
  $('#sheet').showModal();
  body.scrollTop = 0;
}

function field(label, input) {
  const l = el('label', 'field', label);
  l.append(input);
  return l;
}

function segment(options, value, onPick) {
  return choice(el('div', 'seg'), options, value, onPick);
}

function grow(t) {
  const fit = () => { t.style.height = 'auto'; t.style.height = (t.scrollHeight + 2) + 'px'; };
  t.addEventListener('input', fit);
  setTimeout(fit, 30);
}

async function imageUrl(name, small) {
  const key = name + (small ? ':s' : '');
  if (!blobs.has(key)) blobs.set(key, URL.createObjectURL(await apiBlob(`api/image?name=${encodeURIComponent(name)}${small ? '&small=1' : ''}`)));
  return blobs.get(key);
}

async function viewImage(name, onRemove) {
  try {
    $('#viewer-img').src = await imageUrl(name, false);
  } catch (e) { toast('That image can’t be shown'); return; }
  $('#viewer-remove').hidden = !onRemove;
  $('#viewer-remove').onclick = () => { $('#viewer').hidden = true; onRemove(); };
  $('#viewer').hidden = false;
}

function findItem(id) {
  for (const sec of (listData && listData.sections) || []) {
    const it = sec.items.find((x) => x.id === id);
    if (it) return it;
  }
  return null;
}

// ---------------------------------------------------------------- Teams and WhatsApp messages, for an agent

const CHAT_APPS = { teams: 'Teams', whatsapp: 'WhatsApp' };     // where chats are read from: what it's called

const TEAMS_FACES = ['#5b5fc7', '#c4314b', '#038387', '#8764b8', '#ca5010', '#498205', '#0f6cbd', '#986f0b'];
let teamsRun = 0;               // which opening of the picker this is: answers for an earlier one are dropped

// Ask your computer about Teams or WhatsApp.  It answers {wait: true} while that is still opening there.
async function teamsAsk(path, body, alive) {
  for (let i = 0; i < 14; i++) {
    const j = await api(path, body);
    if (!j.wait) return j;
    if (!alive()) break;
    await sleep(500);
  }
  throw new Error(`${CHAT_APPS[path.split('/')[1]] || 'It'} is taking too long on your computer. Try again.`);
}

function teamsFace(name, kind) {
  const words = (name || '').replace(/\(.*?\)/g, ' ').split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const f = el('span', 'tface' + (kind === 'meeting' ? ' meet' : ''),
               ((words[0] || '?')[0] + (words.length > 1 ? words[words.length - 1][0] : '')).toUpperCase());
  let h = 0;
  for (const ch of name || '') h = (h * 31 + ch.codePointAt(0)) >>> 0;
  f.style.setProperty('--face', TEAMS_FACES[h % TEAMS_FACES.length]);
  f.setAttribute('aria-hidden', 'true');
  return f;
}

function sameDay(a, b) {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

// When a chat last had something: "10:02" today, "Mon" this week, "1 Dec" before that.
function teamsWhen(iso) {
  const d = new Date(iso), now = new Date();
  if (isNaN(d)) return '';
  if (sameDay(d, now)) return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  if (now - d < 6 * 86400000) return d.toLocaleDateString([], { weekday: 'short' });
  return d.toLocaleDateString([], { day: 'numeric', month: 'short' });
}

function teamsDay(d) {
  const now = new Date(), y = new Date(now - 86400000);
  if (sameDay(d, now)) return 'Today';
  if (sameDay(d, y)) return 'Yesterday';
  return d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' });
}

// A picture in a message: asked for when it scrolls into view.
async function teamsPicture(img, chat, id, i, alive, via) {
  const path = `api/${via}/picture?chat=${encodeURIComponent(chat)}&id=${encodeURIComponent(id)}&i=${i}`;
  try {
    for (let n = 0; n < 6 && alive(); n++) {
      const r = await fetch(path, { headers: { Authorization: 'Bearer ' + (store(KEY_STORE) || '') } });
      if (!r.ok) break;
      if ((r.headers.get('Content-Type') || '').startsWith('image/')) {
        const url = URL.createObjectURL(await r.blob());
        img.addEventListener('load', () => { img.classList.add('in'); URL.revokeObjectURL(url); }, { once: true });
        img.src = url;
        return;
      }
      await sleep(600);       // {wait: true}: it hasn't been handed over yet
    }
  } catch (e) { /* shown as a picture that isn't there */ }
  img.replaceWith(el('span', 'tgone', 'Picture'));
}

// Choose messages from Teams or WhatsApp: your recent chats (read on your computer as this opens), then one
// chat's messages with a tick on each you tap.
// opts: via: 'teams' (if left out) or 'whatsapp';  chat {id, title, kind}: open this chat straight away;
//       unread: tick its last so-many messages;
//       actions: [[label, class, what to do with what was chosen ({note, label, sub, text, images})]]
function teamsPicker(opts) {
  const run = ++teamsRun;
  const alive = () => run === teamsRun && $('#sheet').open;
  const via = CHAT_APPS[opts.via] ? opts.via : 'teams', app = CHAT_APPS[via];
  let chats = null;

  openSheet(app, (body) => {
    body.classList.add('teams');

    const waitFor = (text) => {
      const w = el('div', 'empty');
      w.append(el('div', 'spinner'), el('p', '', text));
      body.replaceChildren(w);
    };
    const failed = (e, again) => {
      if (e instanceof Unlinked || !alive()) return;
      const w = emptyState('chat', `${app} couldn’t be read`, e.message);
      w.append(button('btn', 'Try Again', again));
      body.replaceChildren(w);
    };

    const showChats = async () => {
      $('#sheet-title').textContent = app;
      if (!chats) {
        waitFor(`Opening ${app} on your computer…`);
        try {
          chats = (await teamsAsk(`api/${via}/chats`, undefined, alive)).chats;
        } catch (e) { failed(e, showChats); return; }
        if (!alive()) return;
      }
      const find = el('div', 'tfind'), box = el('label', 'search'), input = el('input'), rows = el('div', 'tchats');
      input.type = 'search'; input.placeholder = 'Search chats'; input.autocomplete = 'off';
      input.setAttribute('aria-label', 'Search chats');
      box.append(icon('search'), input);
      find.append(box);
      const draw = () => {
        const q = input.value.trim().toLowerCase();
        const found = chats.filter((c) => !q || `${c.title} ${c.by} ${c.said}`.toLowerCase().includes(q));
        rows.replaceChildren(...found.map((c) => {
          const row = button('tchat' + (c.unread ? ' unread' : ''), undefined, () => showChat(c));
          const words = el('span', 'twords'), top = el('span', 'ttop');
          top.append(el('b', '', c.title), el('time', '', teamsWhen(c.time)));
          const who = c.mine ? 'You: ' : c.by && c.by !== c.title ? c.by.split(/\s+/)[0] + ': ' : '';
          words.append(top, el('span', 'tsaid', c.said ? who + c.said : c.kind === 'meeting' ? 'Meeting chat' : ''));
          row.append(teamsFace(c.title, c.kind), words);
          return row;
        }));
        if (!found.length) rows.append(el('p', 'tnone', q ? `No chat matches “${input.value.trim()}”.` : `No chats in ${app} yet.`));
      };
      input.addEventListener('input', draw);
      draw();
      body.replaceChildren(find, rows);
      body.scrollTop = 0;
    };

    const showChat = async (c) => {
      $('#sheet-title').textContent = c.title;
      waitFor(chats ? 'Reading the chat…' : `Opening ${app} on your computer…`);
      let d;
      try {
        d = await teamsAsk(`api/${via}/messages?chat=` + encodeURIComponent(c.id), undefined, alive);
      } catch (e) { failed(e, () => showChat(c)); return; }
      if (!alive()) return;
      const ms = d.messages, on = new Set();
      $('#sheet-title').textContent = c.title = c.title || d.title;

      const head = el('div', 'thead'), thread = el('div', 'tthread'), bar = el('div', 'tbar'), count = el('span', 'tcount');
      const all = button('link-btn', 'Select All', () => {
        if (on.size === ms.length) on.clear(); else ms.forEach((_, i) => on.add(i));
        draw();
      });
      head.append(button('link-btn tback', undefined, showChats), all);
      head.firstChild.append(icon('back'), 'Chats');

      const rows = [];
      const tap = (i) => {
        if (on.has(i)) on.delete(i);
        else {                          // everything between this one and the nearest one ticked comes too
          let near = -1;
          for (const j of on) if (near < 0 || Math.abs(j - i) < Math.abs(near - i)) near = j;
          for (let j = Math.min(i, near < 0 ? i : near); j <= Math.max(i, near); j++) on.add(j);
        }
        draw();
      };
      const seen = new IntersectionObserver((entries) => {
        for (const en of entries) {
          if (!en.isIntersecting) continue;
          seen.unobserve(en.target);
          teamsPicture(en.target, c.id, en.target.dataset.id, Number(en.target.dataset.i), alive, via);
        }
      }, { root: body, rootMargin: '300px 0px' });

      let day = '', last = null;
      ms.forEach((m, i) => {
        const at = new Date(m.time), label = isNaN(at) ? '' : teamsDay(at);
        if (label !== day) { thread.append(el('div', 'tday', label)); day = label; last = null; }
        const first = !last || last.from !== m.from || last.mine !== m.mine || at - new Date(last.time) > 5 * 60000;
        const row = el('div', 'tmsg' + (m.mine ? ' mine' : '') + (first ? ' first' : ''));
        row.setAttribute('role', 'checkbox'); row.tabIndex = 0;
        const bubble = el('div', 'tbubble'), col = el('div', 'tcol'), tick = el('span', 'ttick');
        tick.append(icon('check'));
        if (first) {
          const who = el('div', 'twho');
          if (!m.mine) who.append(el('b', '', m.from || 'Someone'));
          who.append(el('time', '', isNaN(at) ? '' : at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })));
          col.append(who);
        }
        if (m.quote && (m.quote.text || m.quote.from)) {
          const q = el('div', 'tquote');
          if (m.quote.from) q.append(el('b', '', m.quote.from));
          q.append(el('span', '', m.quote.text || ''));
          bubble.append(q);
        }
        if (m.text) bubble.append(el('div', 'ttext', m.text));
        if (m.pictures.length) {
          const pics = el('div', 'tpics');
          m.pictures.forEach((p, k) => {
            const img = el('img');
            img.alt = 'Picture'; img.dataset.id = m.id; img.dataset.i = k;
            if (p.w > 0 && p.h > 0) { img.width = p.w; img.height = p.h; }
            pics.append(img);
            seen.observe(img);
          });
          bubble.append(pics);
        }
        for (const f of m.files) {
          const chip = el('div', 'tfile');
          chip.append(el('span', 'text', (f.type || 'file').slice(0, 4)), el('b', '', f.name));
          bubble.append(chip);
        }
        col.append(bubble);
        row.append(tick);
        if (!m.mine) row.append(first ? teamsFace(m.from, 'chat') : el('span', 'tface none'));
        row.append(col);
        row.addEventListener('click', () => tap(i));
        row.addEventListener('keydown', (ev) => { if (ev.key === ' ' || ev.key === 'Enter') { ev.preventDefault(); tap(i); } });
        thread.append(row);
        rows.push(row);
        last = m;
      });

      const acts = opts.actions.map(([label, cls, act]) => button('btn ' + cls, label, async () => {
        const ids = [...on].sort((x, y) => x - y).map((i) => ms[i].id);
        acts.forEach((b) => { b.disabled = true; });
        count.textContent = 'Getting them ready…';
        try {
          const t = await teamsAsk(`api/${via}/take`, { chat: c.id, ids, title: c.title }, alive);
          if (alive()) act({ note: true, label: t.label, sub: t.sub, text: t.text, images: t.images || [] });
        } catch (e) {
          if (!(e instanceof Unlinked)) toast(e.message);
          draw();
        }
      }));
      bar.append(count, ...acts);

      function draw() {
        rows.forEach((row, i) => {
          row.classList.toggle('on', on.has(i));
          row.setAttribute('aria-checked', on.has(i) ? 'true' : 'false');
        });
        let pictures = 0, files = 0;
        for (const i of on) { pictures += ms[i].pictures.length; files += ms[i].files.length; }
        const say = (n, word) => (n ? `${n} ${word}${n === 1 ? '' : 's'}` : '');
        count.textContent = on.size ? [say(on.size, 'message'), say(pictures, 'picture'), say(files, 'file')].filter(Boolean).join(', ')
          : ms.length ? 'Tap the first message you want, then the last' : 'Nothing written here lately';
        count.classList.toggle('some', on.size > 0);
        acts.forEach((b) => { b.disabled = !on.size; });
        all.textContent = on.size === ms.length && ms.length ? 'Clear' : 'Select All';
        all.hidden = !ms.length;
      }

      if (opts.unread) {                // from the list of unread chats: the unread ones are what you came for
        let left = opts.unread;
        for (let i = ms.length - 1; i >= 0 && left > 0; i--) if (!ms[i].mine) { on.add(i); left--; }
        if (on.size) for (let i = Math.min(...on); i < ms.length; i++) on.add(i);
      }
      draw();
      body.replaceChildren(head, thread, bar);
      body.scrollTop = body.scrollHeight;          // the newest are at the bottom, as in the app itself
    };

    if (opts.chat) showChat({ ...opts.chat }); else showChats();
  });
}

// Which agent gets what was chosen?  One that's running (it's attached to your next message there, so you
// can say what to do with it), or a new one.
async function sendNoteTo(note) {
  if (!agentsData) {
    try { agentsData = await api('api/sessions'); } catch (e) { if (!(e instanceof Unlinked)) toast(e.message); return; }
  }
  const items = agentsData.sessions.filter((s) => s.control || s.direct).map((s) => {
    const name = s.title || (s.chat ? 'New chat' : s.name || s.folder);
    return [`To “${name.length > 34 ? name.slice(0, 33) + '…' : name}”`, () => {
      shut($('#sheet'));
      openSession(s);
      attachments.push(note);
      renderAttachments();
    }];
  });
  items.push(['Start a New Agent with It', () => { shut($('#sheet')); openNew(note.text, note.images); }]);
  menu(items);
}

// From an agent's chat: Teams or WhatsApp messages to go with the next message, or to send as they are.
function attachTeams(via) {
  const add = (note) => {
    attachments.push(note);
    renderAttachments();
    shut($('#sheet'));
  };
  teamsPicker({ via, actions: [['Attach', 'quiet', add], ['Send', 'accent', (note) => { add(note); sendMessage(); }]] });
}

// What you answered a chat with, as a message of your own under theirs.
function replyBubble(reply) {
  const b = el('div', 'm mine');
  b.append(el('span', 'who', ['You', reply.time ? dayText(reply.time) : ''].filter(Boolean).join(', ')), reply.text);
  return b;
}

// A box to answer a Teams or WhatsApp chat in.  It's sent by the chat's reader on your computer, to that chat
// only, and the chat stays unread.  One reply has one id: asked again while the reader is starting, it's
// still sent once.
function replyBox(it, thread) {
  const app = CHAT_APPS[it.via] || 'Teams';
  const form = el('form', 'reply'), text = el('textarea'), go = el('button', 'btn accent', 'Send'), note = el('p', 'reply-note');
  text.rows = 1; text.placeholder = `Reply in ${app}`; text.maxLength = 4000; text.enterKeyHint = 'send';
  text.setAttribute('aria-label', `Reply in ${app}`);
  grow(text);
  go.type = 'submit'; go.disabled = true;
  note.hidden = true; note.setAttribute('role', 'status');
  let said = it.reply ? replyBubble(it.reply) : null, busy = false;
  if (said) thread.append(said);
  text.addEventListener('input', () => { go.disabled = busy || !text.value.trim(); });
  const row = el('div', 'reply-row');
  row.append(text, go);
  form.append(row, note);
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const words = text.value.trim();
    if (!words || busy) return;
    busy = true; go.disabled = true; text.readOnly = true;
    form.classList.add('sending');
    note.className = 'reply-note'; note.hidden = false;
    note.textContent = `Sending in ${app}…`;
    const nonce = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, '0')).join('');
    try {
      let j = null;
      for (let i = 0; i < 90 && form.isConnected; i++) {          // the reader may have to start first
        j = await api(`api/${it.via}/send`, { item: it.id, text: words, nonce });
        if (!j.wait) break;
        if (i === 6) note.textContent = `Opening ${app} on your computer…`;
        await sleep(800);
      }
      if (!j || j.wait) throw new Error(`${app} is taking too long on your computer. Look in ${app} before you send it again.`);
      const reply = { text: words, time: new Date().toISOString() };
      it.reply = reply;
      if (said) said.remove();
      said = replyBubble(reply);
      said.classList.add('born');
      thread.append(said);
      text.value = ''; text.dispatchEvent(new Event('input'));
      note.hidden = true;
      toast(`Sent in ${app}`);
      listSeen = '';
    } catch (e) {
      note.className = 'reply-note bad';
      note.textContent = e.message || 'It wasn’t sent.';
    }
    busy = false; text.readOnly = false; go.disabled = !text.value.trim();
    form.classList.remove('sending');
  });
  return form;
}

function openItem(it, kind) {
  const d = listData && visible('listv') ? listData : null;
  const wallet = kind === 'wallet';
  const edit = { priority: it.priority || 0, income: !!it.income };
  let title, notes, amount, moveTo, groupOf;
  openSheet(wallet ? 'Entry' : it.messages ? 'Chat' : 'To-do', (body) => {
    title = el('textarea', 'title-input');
    title.rows = 1; title.value = it.title; title.placeholder = 'Title';
    grow(title);
    body.append(title);
    if (wallet) {
      amount = el('input');
      amount.type = 'text'; amount.inputMode = 'decimal'; amount.value = String(it.amount);
      body.append(field('Amount', amount), segment([[false, 'Spent'], [true, 'Income']], edit.income, (v) => { edit.income = v; }));
      if (it.day) body.append(el('div', 'facts', dayText(it.day)));
    }
    const facts = [it.course, it.what, it.due ? (overdue(it.due) ? 'Overdue, ' : 'Due ') + dayText(it.due) : '',
                   it.unread ? `${it.unread} unread` : ''].filter(Boolean);
    if (facts.length) body.append(el('div', 'facts', facts.join(', ')));
    if (it.messages && it.messages.length) {
      const thread = el('div', 'thread');
      for (const m of it.messages) {
        const b = el('div', 'm');
        b.append(el('span', 'who', [m.from, m.time ? dayText(m.time) : ''].filter(Boolean).join(', ')));
        if (m.quote) b.append(el('span', 'quote', m.quote));
        b.append(m.text);
        thread.append(b);
      }
      body.append(thread);
      if (it.chat && it.can_reply !== false) body.append(replyBox(it, thread));
      // The chat as it is in Teams or WhatsApp now, yours and the pictures too, to choose what an agent should see.
      if (it.chat) body.append(button('btn accent tsend', 'Send Messages to an Agent', () => teamsPicker({
        via: it.via, chat: { id: it.chat, title: it.title, kind: it.what }, unread: it.unread || it.messages.length,
        actions: [['Send to an Agent', 'accent', sendNoteTo]] })));
    } else {
      notes = el('textarea', 'notes-input');
      notes.value = it.notes || ''; notes.placeholder = 'Notes';
      grow(notes);
      body.append(notes);
    }
    if (!wallet) {
      body.append(el('div', 'field', 'Priority'),
                  segment(PRIORITY.map((p, i) => [i, p]), edit.priority, (v) => { edit.priority = v; }));
    }
    const images = el('div', 'images');
    const drawImages = (names) => {
      images.replaceChildren();
      for (const name of names) {
        const img = el('img');
        img.alt = '';
        img.className = 'coming';
        img.addEventListener('load', () => img.classList.remove('coming'));
        imageUrl(name, true).then((u) => { img.src = u; }).catch(() => img.classList.remove('coming'));
        img.addEventListener('click', () => viewImage(name, async () => {
          await op('image_remove', { id: it.id, name });
          const now = findItem(it.id);
          drawImages(now ? now.images : names.filter((n) => n !== name));
        }));
        images.append(img);
      }
      const add = button('add', undefined, () => {
        const pick = $('#item-file');
        pick.onchange = async () => {
          for (const f of imageFiles(pick.files)) {
            try {
              const small = await shrinkImage(f);
              URL.revokeObjectURL(small.url);
              await op('image_add', { id: it.id, data: small.b64 });
            } catch (e) { toast(e.message); }
          }
          pick.value = '';
          const now = findItem(it.id);
          if (now) drawImages(now.images);
        };
        pick.click();
      });
      add.append(icon('plus'));
      add.setAttribute('aria-label', 'Add an image');
      images.append(add);
    };
    drawImages(it.images || []);
    body.append(el('div', 'field', 'Images'), images);
    if (!wallet && !it.fetched && homeData) {
      moveTo = el('select');
      for (const l of homeData.lists) if (l.kind !== 'wallet') moveTo.append(new Option(l.name, l.id));
      if (d) moveTo.value = d.id;
      if (d && moveTo.value === d.id) body.append(field('List', moveTo)); else moveTo = null;
      if (d && d.groups && d.groups.length) {
        groupOf = el('select');
        groupOf.append(new Option('None', ''), ...d.groups.map((g) => new Option(g.name, g.id)));
        groupOf.value = d.groups.some((g) => g.id === it.group) ? it.group : '';
        body.append(field('Group', groupOf));
      }
    }
    const stack = el('div', 'stack');
    if (it.url) {
      const a = el('a', 'btn', it.messages ? `Open in ${CHAT_APPS[it.via] || 'Teams'}` : it.course ? 'Open in Canvas' : 'Open Its Page');
      a.href = it.url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      stack.append(a);
    }
    if (d && !wallet && !it.done) {
      for (const agent of d.agents || []) {
        stack.append(button('btn accent', `Send to ${AGENT_NAMES[agent] || agent}`, async () => {
          await saveItem();
          shut($('#sheet'));
          toast('Starting it…');
          const j = await op('send', { id: it.id, agent, cols: phoneCols() }, true);
          if (j && j.session) {
            openSession({ id: j.session, agent, name: d.name, folder: '', title: it.title, state: 'working', ours: true, control: true, chat: false });
          }
        }));
      }
    }
    if (!wallet) stack.append(button('btn', it.done ? 'Mark as Not Done' : 'Mark as Done', () => { shut($('#sheet')); op('done', { id: it.id, done: !it.done }); }));
    stack.append(button('btn danger', 'Delete', () => { shut($('#sheet')); op('delete', { id: it.id }); }));
    body.append(stack);
  }, async () => { await saveItem(); });

  async function saveItem() {
    const ch = { id: it.id };
    if (title.value.trim() && title.value.trim() !== it.title) ch.title = title.value.trim();
    if (notes && notes.value !== (it.notes || '')) ch.notes = notes.value;
    if (!wallet && edit.priority !== (it.priority || 0)) ch.priority = edit.priority;
    if (wallet) {
      if (amount.value.trim() !== String(it.amount)) ch.amount = amount.value.trim();
      if (edit.income !== !!it.income) ch.income = edit.income;
    }
    if (moveTo && d && moveTo.value !== d.id) ch.list = moveTo.value;
    else if (groupOf && groupOf.value !== (d.groups.some((g) => g.id === it.group) ? it.group : '')) ch.group = groupOf.value;
    if (Object.keys(ch).length > 1) await op('update', ch);
  }
}

function openLoan(x) {
  let name, amount, get = x.get;
  openSheet('Loan', (body) => {
    name = el('input'); name.type = 'text'; name.value = x.name;
    amount = el('input'); amount.type = 'text'; amount.inputMode = 'decimal'; amount.value = String(x.amount);
    body.append(field('Who', name), field('Amount', amount),
                segment([[false, 'To give'], [true, 'To get']], get, (v) => { get = v; }));
    const stack = el('div', 'stack');
    stack.append(button('btn accent', 'Paid Back', () => { shut($('#sheet')); op('loan_delete', { id: x.id, paid: true }); }),
                 button('btn danger', 'Delete', () => { shut($('#sheet')); op('loan_delete', { id: x.id }); }));
    body.append(stack);
  }, async () => {
    const ch = { id: x.id };
    if (name.value.trim() && name.value.trim() !== x.name) ch.name = name.value.trim();
    if (amount.value.trim() !== String(x.amount)) ch.amount = amount.value.trim();
    if (get !== x.get) ch.get = get;
    if (Object.keys(ch).length > 1) await op('loan_update', ch);
  });
}

function openPackage(p) {
  let name;
  openSheet('Package', (body) => {
    name = el('input'); name.type = 'text'; name.value = p.name; name.placeholder = 'What’s in it';
    body.append(field('Name', name));
    body.append(el('div', 'pkg-status ' + p.tone, p.status));
    const facts = [p.store, p.carrier !== 'Other' ? p.carrier : '', p.number].filter(Boolean).join(', ');
    if (facts) body.append(el('div', 'facts', facts));
    if (p.detail) body.append(el('div', 'facts', p.detail));
    if (p.events.length) {
      const ev = el('div', 'events');
      for (const e of p.events) {
        const row = el('div', '', e.text);
        row.append(el('small', '', [e.time, e.where].filter(Boolean).join(', ')));
        ev.append(row);
      }
      body.append(ev);
    }
    const stack = el('div', 'stack');
    if (p.url) {
      const a = el('a', 'btn', 'See Where It Is');
      a.href = p.url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      stack.append(a);
    }
    if (p.live && !p.done) stack.append(button('btn', 'Check Now', () => { shut($('#sheet')); op('fetch', { kind: 'packages' }); }));
    stack.append(button('btn', p.received ? 'Not Received Yet' : 'I Got It', () => { shut($('#sheet')); op('package_update', { id: p.id, received: !p.received }); }),
                 button('btn danger', 'Stop Tracking', () => { shut($('#sheet')); op('package_delete', { id: p.id }); }));
    body.append(stack);
  }, async () => {
    if (name.value.trim() !== p.name) await op('package_update', { id: p.id, name: name.value.trim() });
  });
}

// ---------------------------------------------------------------- wiring

function wireLists() {
  // Keep the page itself on the phone too, so it opens with no computer to ask (sw.js).
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
  addEventListener('online', () => { if (visible('listv')) refreshList(); else if (visible('home')) refreshHome(); });
  $('#home-add').addEventListener('click', newList);
  $('#home-menu').addEventListener('click', () => menu([['New List', newList], ['Refresh', refreshHome], ...notifyItem(), usageItem(), unlinkItem()]));
  $('#search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 250); });
  $('#add-form').addEventListener('submit', addToList);
  $('#list-menu').addEventListener('click', listMenu);
  $('#list-push').addEventListener('click', openPush);
  wireDrag();
  $('#list-fetch').addEventListener('click', () => {
    if (listData && listData.fetch && !listData.fetch.busy) op('fetch', { kind: listData.fetch.kind });
  });
  $('#sheet-cancel').addEventListener('click', () => shut($('#sheet')));
  $('#sheet-done').addEventListener('click', async () => {
    const done = sheetDone;
    shut($('#sheet'));
    if (done) await done();
  });
  $('#viewer-close').addEventListener('click', () => { $('#viewer').hidden = true; });
}
