'use strict';
const WebSocket = require('./ws');
const ICONS = require('./icons.json');

const arg = (n) => process.argv[process.argv.indexOf(n) + 1];
const uuid = arg('-pluginUUID');
const ws = new WebSocket(`ws://127.0.0.1:${arg('-port')}`);
const send = (event, context, payload) => ws.readyState === 1 && ws.send(JSON.stringify({ event, context, payload }));

const DEFAULT = '';
let g = {}, st = { connected: false }, art = { key: null, data: '' }, busy = false, pending = 0, volT;
const keys = new Map();
const base = () => (g.server || DEFAULT).replace(/\/+$/, '');

async function call(path, body) {
  const r = await fetch(base() + '/api/remote' + path, {
    method: body ? 'POST' : 'GET', signal: AbortSignal.timeout(5000),
    headers: { Authorization: 'Bearer ' + (g.token || ''), ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body && JSON.stringify(body),
  });
  if (r.status === 401 && g.token) { g = { server: g.server }; send('setGlobalSettings', uuid, g); }
  if (!r.ok) { let m = `Error ${r.status}`; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
  return r;
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' })[c]);
const cut = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
const svg = (body) => 'data:image/svg+xml;charset=utf8,' + (`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="144" height="144" viewBox="0 0 144 144">${body}</svg>`);
// Stream Deck reads this data URL as-is, so a bare % or # in the text breaks the image.
const safe = (s) => esc(s).replace(/[%#]/g, (c) => `&#${c.charCodeAt(0)};`);
const text = (y, s, size = 20, fill = '#fff') => `<text x="72" y="${y}" font-family="Arial,sans-serif" font-weight="bold" font-size="${size}" fill="${fill}" text-anchor="middle">${safe(s)}</text>`;
const glyph = (name, color, y = 36, size = 72) => `<g transform="translate(${72 - size / 2} ${y}) scale(${size / 24})" fill="${color}" color="${color}">${ICONS[name].replace(/currentColor/g, color)}</g>`;

function image(k) {
  const bg = '<rect width="144" height="144" fill="#16121f"/>';
  if (!g.token) return svg(bg + text(66, 'Link', 24, '#c9a2ff') + text(94, 'HouseDJ', 20));
  const on = st.connected, c = on ? '#fff' : '#555', hot = '#d58cff';
  switch (k.a) {
    case 'toggle': return svg(bg + glyph(st.playing ? 'pause' : 'play', c));
    case 'next': case 'prev': return svg(bg + glyph(k.a, c));
    case 'like': return svg(bg + glyph(st.liked ? 'liked' : 'heart', st.liked ? hot : c));
    case 'shuffle': return svg(bg + glyph('shuffle', st.shuffle ? hot : c));
    case 'volup': case 'voldown': case 'mute': case 'volume': {
      const h = on ? Math.round((st.volume / 100) * 144) : 0;
      const ic = k.a === 'volup' || k.a === 'voldown' ? k.a : on && !st.volume ? 'mute' : 'vol';
      return svg(bg + (h ? `<rect y="${144 - h}" width="144" height="${h}" fill="#7b3fe4"/><rect y="${144 - h}" width="144" height="4" fill="#e07bff"/>` : '') +
        glyph(ic, c, 22, 64) + text(122, on ? st.volume + '%' : '–', 26));
    }
    case 'now':
      if (!on) return svg(bg + text(66, 'Nothing', 20, '#888') + text(92, 'playing', 20, '#888'));
      return svg(bg + (art.data ? `<image width="144" height="144" xlink:href="${art.data}" preserveAspectRatio="xMidYMid slice"/>` : '') +
        (st.playing ? '' : '<rect width="144" height="144" fill="#000" opacity=".5"/>' + glyph('play', '#fff', 24, 48)) +
        '<rect y="88" width="144" height="56" fill="#000" opacity=".72"/>' + text(112, cut(st.track.title, 13), 17) + text(133, cut(st.track.artist, 16), 14, '#ccc'));
  }
  return svg(bg);
}
function draw() {
  for (const [ctx, k] of keys) {
    if (k.dial) {
      const f = { title: st.connected ? cut(st.track.title, 22) : g.token ? 'HouseDJ' : 'Link HouseDJ', value: st.connected ? st.volume + '%' : '–', indicator: { value: st.connected ? st.volume : 0 } };
      const s = JSON.stringify(f); if (s !== k.last) { k.last = s; send('setFeedback', ctx, f); }
    } else {
      const i = image(k); if (i !== k.last) { k.last = i; send('setImage', ctx, { image: i, target: 0 }); }
    }
  }
}
async function poll(force) {
  if (!g.token || !keys.size || (busy && !force)) return draw();
  busy = true;
  try {
    const s = await (await call('/state')).json();
    if (pending || volT) s.volume = st.volume;
    st = s;
    const key = s.connected ? s.track.art : null;
    if (key !== art.key) {
      art = { key, data: '' };
      if (key) try { const r = await call('/art'); art.data = `data:${r.headers.get('content-type')};base64,` + Buffer.from(await r.arrayBuffer()).toString('base64'); } catch {}
    }
  } catch (e) { if (st.connected) console.error('poll failed', e.message); st = { connected: false }; }
  busy = false; draw();
}
async function cmd(ctx, c, value = 0) {
  try { await call('/cmd', { cmd: c, value }); setTimeout(() => poll(true), 450); }
  catch { send('showAlert', ctx); }
}
function nudge(ctx, d) {
  if (!st.connected) return send('showAlert', ctx);
  pending += d; st.volume = Math.max(0, Math.min(100, st.volume + d)); draw();
  clearTimeout(volT);
  volT = setTimeout(() => { const v = pending; pending = 0; volT = null; cmd(ctx, 'volume', v); }, 120);
}
const status = (ctx, msg = '') => send('sendToPropertyInspector', ctx, { linked: !!g.token, user: g.user || '', server: base(), msg });

ws.on('open', () => { ws.send(JSON.stringify({ event: arg('-registerEvent'), uuid })); send('getGlobalSettings', uuid); setInterval(poll, 1500); });
ws.on('close', () => process.exit(0));
ws.on('error', (e) => { console.error(e); process.exit(1); });
ws.on('message', async (raw) => {
  const m = JSON.parse(raw), ctx = m.context, p = m.payload || {};
  const a = (m.action || '').split('.').pop(), k = keys.get(ctx);
  switch (m.event) {
    case 'didReceiveGlobalSettings': g = p.settings || {}; poll(true); break;
    case 'willAppear': keys.set(ctx, { a, dial: p.controller === 'Encoder', s: p.settings || {} }); draw(); poll(); break;
    case 'willDisappear': keys.delete(ctx); break;
    case 'didReceiveSettings': if (k) k.s = p.settings || {}; break;
    case 'keyDown': {
      const step = +(k?.s.step) || 5;
      if (a === 'volup') nudge(ctx, step); else if (a === 'voldown') nudge(ctx, -step);
      else cmd(ctx, a === 'now' ? 'toggle' : a);
      break;
    }
    case 'dialRotate': nudge(ctx, p.ticks * (+(k?.s.step) || 2)); break;
    case 'dialDown': case 'touchTap': cmd(ctx, 'toggle'); break;
    case 'sendToPlugin':
      if (p.do === 'pair') {
        let server = String(p.server || DEFAULT).trim();
        if (!server) return status(ctx, 'Enter your HouseDJ server address.');
        if (!/^https?:\/\//.test(server)) server = 'http://' + server;
        g = { server };
        try { const r = await (await call('/pair', { code: String(p.code || ''), name: 'Stream Deck' })).json(); g = { server, token: r.token, user: r.user }; send('setGlobalSettings', uuid, g); status(ctx); poll(true); }
        catch (e) { status(ctx, e.name === 'Error' ? e.message : `Can't reach ${server}`); }
      } else if (p.do === 'unlink') { g = { server: g.server }; st = { connected: false }; send('setGlobalSettings', uuid, g); status(ctx); draw(); }
      else status(ctx);
  }
});
