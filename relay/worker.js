// Ideas Remote Access relay.  Your computer keeps one WebSocket open to this Worker (to /__ideas/connect,
// with the secret only it and this Worker know); every other request (your phone's page and its API
// calls) is passed down that socket to Ideas, and Ideas' answer comes back the same way.  Ideas decides
// who may do what (each linked phone sends its own key), so this Worker holds no data of its own.
//
// Messages, JSON text frames:
//   to the computer:    {t: "req", id, method, path, headers: {...}, body: base64 | "", ip}
//   from the computer:  {t: "res", id, status, headers: {...}, body: base64}
//   keep-alive:         {t: "ping"} -> {t: "pong"} (answered without waking the object)

const CONNECT = '/__ideas/connect';
const TIMEOUT_MS = 30000;
const MAX_BODY = 256 * 1024;
const FORWARD = ['authorization', 'content-type', 'origin', 'accept', 'user-agent', 'if-none-match'];

export default {
  async fetch(request, env) {
    return env.RELAY.get(env.RELAY.idFromName('computer')).fetch(request);
  },
};

function same(a, b) {                       // constant-time string compare
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

function b64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function unb64(text) {
  const s = atob(text || '');
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

const OFFLINE = `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ideas Remote</title><body style="font:16px system-ui;margin:3em 1.5em;text-align:center;color:#444">
<h2>Your computer is offline</h2><p>Ideas Remote Access isn't connected right now. Make sure your computer is
on and Remote Access is turned on in Ideas, then reload this page.</p></body>`;

export class Relay {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.pending = new Map();
    this.next = 1;
    state.setWebSocketAutoResponse(new WebSocketRequestResponsePair('{"t":"ping"}', '{"t":"pong"}'));
  }

  computer() {
    const all = this.state.getWebSockets('computer');
    return all.length ? all[all.length - 1] : null;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === CONNECT) return this.connect(request);
    const ws = this.computer();
    if (!ws) {
      const api = url.pathname.startsWith('/api/');
      return new Response(api ? JSON.stringify({ error: 'Your computer is offline.' }) : OFFLINE, {
        status: 503, headers: { 'Content-Type': api ? 'application/json' : 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
      });
    }
    let body = '';
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      const bytes = new Uint8Array(await request.arrayBuffer());
      if (bytes.length > MAX_BODY) return new Response('Too long', { status: 413 });
      body = b64(bytes);
    }
    const headers = {};
    for (const h of FORWARD) {
      const v = request.headers.get(h);
      if (v !== null) headers[h] = v;
    }
    headers.host = url.host;
    const id = this.next++;
    const answer = new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        resolve(new Response(JSON.stringify({ error: 'Your computer didn’t answer in time.' }), {
          status: 504, headers: { 'Content-Type': 'application/json' } }));
      }, TIMEOUT_MS);
      this.pending.set(id, { resolve, timer });
    });
    try {
      ws.send(JSON.stringify({ t: 'req', id, method: request.method, path: url.pathname + url.search, headers, body,
                               ip: request.headers.get('cf-connecting-ip') || '' }));
    } catch (e) {
      clearTimeout(this.pending.get(id)?.timer);
      this.pending.delete(id);
      return new Response(OFFLINE, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
    }
    return answer;
  }

  connect(request) {
    const auth = request.headers.get('authorization') || '';
    const secret = this.env.IDEAS_SECRET || '';
    if (!secret || !same(auth, 'Bearer ' + secret)) return new Response('Not allowed', { status: 403 });
    if (request.headers.get('upgrade') !== 'websocket') return new Response('Expected a WebSocket', { status: 426 });
    for (const old of this.state.getWebSockets('computer')) {    // one computer at a time: the newest wins
      try { old.close(4000, 'replaced'); } catch (e) { /* gone already */ }
    }
    const [client, server] = Object.values(new WebSocketPair());
    this.state.acceptWebSocket(server, ['computer']);
    return new Response(null, { status: 101, webSocket: client });
  }

  webSocketMessage(ws, message) {
    let m;
    try { m = JSON.parse(typeof message === 'string' ? message : new TextDecoder().decode(message)); } catch (e) { return; }
    if (m.t !== 'res') return;
    const p = this.pending.get(m.id);
    if (!p) return;
    clearTimeout(p.timer);
    this.pending.delete(m.id);
    const headers = new Headers(m.headers || {});
    const status = Number(m.status) || 502;
    const nobody = status === 204 || status === 304;
    p.resolve(new Response(nobody ? null : unb64(m.body), { status, headers }));
  }

  webSocketClose(ws, code, reason) {
    try { ws.close(code, reason); } catch (e) { /* closed */ }
    if (this.computer()) return;                 // another connection took over
    for (const [id, p] of this.pending) {        // nobody left to answer these
      clearTimeout(p.timer);
      p.resolve(new Response(JSON.stringify({ error: 'Your computer went offline.' }), {
        status: 503, headers: { 'Content-Type': 'application/json' } }));
      this.pending.delete(id);
    }
  }

  webSocketError() {}
}
