'use strict';
const $ = (id) => document.getElementById(id);
let audio = $('audio');
const POP_STEPS = [0, 1000, 2500, 5000, 10000, 25000, 50000, 100000, 250000, 500000, 1000000, 2500000, 5000000];
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem('cpr.' + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem('cpr.' + k, JSON.stringify(v)); } catch {} },
};

const S = {
  cfg: { refill_threshold: 3, scrobble_fraction: 0.5, scrobble_max_ms: 240000 },
  defaults: null, f: null, dist: 0.35, limit: 50, endless: true, recent: [],
  radio: null, source: '', queue: [], idx: -1, gen: 0, refilling: false, autoplay: false,
  shuffle: false, order: null, repeat: 'off', sleep: null,
  play: null, details: null, seeking: false, errors: 0, playlists: [], shared: [], ctx: '',
  lists: { hidden_tracks: [], hidden_artists: [], followed: [], saved: [] },
};

/* ---------- helpers ---------- */
async function api(path, body, opts = {}) {
  const init = body === undefined ? opts : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), ...opts };
  let r;
  try { r = await fetch('/api' + path, init); } catch (e) { if (e.name === 'AbortError') throw e; throw new Error('Can\'t reach the HouseDJ server.'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    const err = new Error(typeof d === 'string' ? d : Array.isArray(d) ? d.map((x) => x.msg).join(', ') : `Request failed (${r.status})`);
    err.data = data; err.status = r.status;
    if (r.status === 401 && S.user) { stopAll(); showLogin(err.message); }
    throw err;
  }
  return data;
}
function el(tag, cls, ...kids) {
  kids = kids.flat();
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  for (const k of kids) if (k != null && k !== false) n.append(k);
  return n;
}
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg'), u = document.createElementNS(ns, 'use');
  u.setAttribute('href', '#i-' + name); s.append(u); return s;
}
const setIcon = (btn, name) => btn.querySelector('use').setAttribute('href', '#i-' + name);
function art(key, has, size = 120, cls = '') {
  const d = el('div', 'art ' + cls, icon('note'));
  if (key && has) {
    const i = new Image(); i.loading = 'lazy'; i.alt = ''; i.decoding = 'async';
    i.onerror = () => i.remove(); i.src = `/api/art/${key}?size=${size}`; d.append(i);
  }
  return d;
}
const tart = (t, size) => (t ? art(t.album_key || t.rating_key, t.has_art, size) : art());
const fmt = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const compact = (n) => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);
const stars = (r) => `${+(r / 2).toFixed(1)}★`;
function fill(input) { input.style.setProperty('--p', ((input.value - input.min) / (input.max - input.min)) * 100 + '%'); }
let toastT;
function toast(msg, err, undo) {
  const t = $('toast'); t.replaceChildren(msg); t.className = 'toast show' + (err ? ' err' : '');
  if (undo) { const b = el('button', '', 'Undo'); b.onclick = () => { t.className = 'toast'; undo(); }; t.append(b); }
  clearTimeout(toastT); toastT = setTimeout(() => (t.className = 'toast'), err || undo ? 5000 : 3200);
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

function tint(t) {
  const root = document.documentElement.style;
  if (!t || !t.has_art) return root.setProperty('--tint', '#3d2a6b');
  const img = new Image();
  img.onload = () => {
    try {
      const c = document.createElement('canvas'); c.width = c.height = 12;
      const x = c.getContext('2d'); x.drawImage(img, 0, 0, 12, 12);
      const d = x.getImageData(0, 0, 12, 12).data; let r = 0, g = 0, b = 0, w = 0;
      for (let i = 0; i < d.length; i += 4) {
        const wt = 1 + (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2])) / 20;
        r += d[i] * wt; g += d[i + 1] * wt; b += d[i + 2] * wt; w += wt;
      }
      r /= w; g /= w; b /= w;
      const k = Math.min(1.4, 120 / Math.max(r, g, b, 1));
      root.setProperty('--tint', `rgb(${[r, g, b].map((v) => Math.round(v * k)).join(',')})`);
    } catch {}
  };
  img.src = `/api/art/${t.album_key || t.rating_key}?size=120`;
}

/* ---------- account ---------- */
function showLogin(msg = '') {
  $('app').hidden = true; $('login').hidden = false; $('loading').hidden = true;
  $('login-msg').textContent = msg; $('login-btn').disabled = false; $('login-btn').textContent = 'Sign in with Plex';
  paintAuth();
}
async function paintAuth() {
  let setup = { needed: false, plex: true, jellyfin: false };
  try { setup = await api('/setup'); } catch {}
  $('setup-form').hidden = !setup.needed;
  $('login-btn').hidden = setup.needed || !setup.plex;
  $('jelly-form').hidden = setup.needed || !setup.jellyfin;
  $('login-lead').textContent = setup.needed ? 'Connect the music server this HouseDJ should use.' : setup.plex && setup.jellyfin ? 'Sign in with Plex or Jellyfin.' : setup.jellyfin ? 'Your Jellyfin music library, with hit radio built in.' : 'Your Plex music library, with hit radio built in.';
}
$('setup-form').onchange = () => {
  const mode = $('setup-form').mode.value;
  $('setup-plex').hidden = mode === 'jellyfin';
  $('setup-jelly').hidden = mode === 'plex';
};
$('setup-form').onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData($('setup-form'));
  $('login-msg').textContent = 'Connecting to the music server…';
  try {
    await api('/setup', Object.fromEntries(f));
    location.reload();
  } catch (err) { $('login-msg').textContent = err.message; }
};
$('jelly-form').onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData($('jelly-form'));
  $('login-msg').textContent = 'Signing in…';
  try { await api('/auth/jellyfin', { username: f.get('username'), password: f.get('password') }); location.replace('/'); }
  catch (err) { showLogin(err.message); }
};
function stopAll() { dropLive(); endFade(); dropPre(); S.gen++; S.play = null; S.user = null; audio.pause(); audio.removeAttribute('src'); }
$('login-btn').onclick = async () => {
  $('login-btn').disabled = true; $('login-msg').textContent = '';
  try {
    const { url } = await api('/auth/start', {});
    if (!window.housedj) return location.assign(url);
    // The desktop app signs in through the normal browser, where Plex and Google logins already work.
    housedj.open(url); $('login-btn').disabled = false; $('login-btn').textContent = 'Open Plex again';
    $('login-msg').textContent = 'Finish signing in in your browser…';
    const run = (S.loginRun = (S.loginRun || 0) + 1);
    for (let i = 0; i < 300 && run === S.loginRun; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      if ((await api('/auth/finish', {})).signed_in) { housedj.focus(); return location.replace('/'); }
    }
  } catch (e) { showLogin(e.message); }
};
addEventListener('pageshow', (e) => { if (e.persisted && !S.user) showLogin(); });
async function finishLogin() {
  if (!new URLSearchParams(location.search).has('login')) return true;
  history.replaceState(null, '', '/');
  showLogin(); $('login-btn').disabled = true; $('login-btn').textContent = 'Signing in…';
  try {
    for (let i = 0; i < 10; i++) {
      if ((await api('/auth/finish', {})).signed_in) return true;
      await new Promise((r) => setTimeout(r, 1000));
    }
    showLogin('Plex didn\'t confirm the sign-in. Please try again.');
  } catch (e) { showLogin(e.message); }
  return false;
}
const menu = (open) => { $('acct-menu').hidden = !open; $('acct-btn').setAttribute('aria-expanded', open); };
$('acct-btn').onclick = (e) => { e.stopPropagation(); menu($('acct-menu').hidden); };
document.addEventListener('click', () => menu(false));
$('logout').onclick = async () => {
  await stopCurrent();
  try { await api('/auth/logout', {}); location.replace('/'); } catch (e) { toast(e.message, true); }
};
function savePrefs() {
  if (!S.user) return;
  api('/prefs', { filters: S.f, max_distance: S.dist, limit: S.limit, endless: S.endless, recent: S.recent.map((t) => t.rating_key) })
    .catch((e) => console.warn(e));
}
const saveSoon = debounce(savePrefs, 500);

const isLiked = (t) => t.user_rating >= 8;
function paintLike(b, t) {
  const on = isLiked(t);
  b.classList.toggle('on', on); b.setAttribute('aria-pressed', on);
  b.title = on ? 'Remove from favourites' : 'Add to favourites'; b.setAttribute('aria-label', b.title);
}
function likeBtn(t) {
  const b = el('button', 'icon like', icon('heart')); b.dataset.k = t.rating_key; b._t = t; paintLike(b, t);
  b.onclick = (e) => { e.stopPropagation(); toggleLike(t); };
  return b;
}
function applyLike(t, v) {
    for (const x of [t, ...S.queue, ...(S.details ? [S.details.track] : [])]) if (x.rating_key === t.rating_key) x.user_rating = v;
    document.querySelectorAll(`.like[data-k="${t.rating_key}"]`).forEach((b) => { b._t.user_rating = v; paintLike(b, b._t); });
    paintPlayerLike(); saveQueue();
    if (S.details && !$('now').hidden && cur()) renderFacts(S.details.track, S.details);
}
async function toggleLike(t) {
  const before = t.user_rating, rating = isLiked(t) ? 0 : 10, set = (v) => applyLike(t, v);
  set(rating);
  try { await api('/rate', { rating_key: t.rating_key, rating }); toast(rating ? 'Added to your favourites' : 'Removed from your favourites'); }
  catch (e) { set(before); toast(e.message, true); }
}
function paintPlayerLike() { $('like').hidden = !cur(); if (cur()) paintLike($('like'), cur()); }
$('like').onclick = () => cur() && toggleLike(cur());

async function boot() {
  $('p-art').replaceChildren(tart(null));
  $('view-error').hidden = true; $('view').hidden = true;
  $('login').hidden = true; $('app').hidden = false; $('loading').hidden = false;
  $('loading').lastElementChild.textContent = 'Loading your music library…';
  try {
    const hl = await api('/health');
    $('loading').hidden = true; $('view').hidden = false;
    S.cfg = hl.defaults; S.defaults = hl.defaults.filters; S.user = hl.user;
    $('login').hidden = true; $('app').hidden = false;
    if (innerWidth < 760) $('q').placeholder = 'Search music';
    $('acct-name').textContent = hl.user.name; $('acct-btn').textContent = hl.user.name[0].toUpperCase();
    S.f = { ...S.defaults, ...(hl.prefs.filters || {}) };
    S.dist = hl.prefs.max_distance ?? S.cfg.max_distance; S.limit = hl.prefs.limit ?? S.cfg.limit;
    S.endless = hl.prefs.endless ?? true;
    S.recent = hl.recent;
    $('status').className = 'status ok';
    $('status').lastChild.textContent = `${hl.library} · ${hl.track_count.toLocaleString()} tracks`;
  } catch (e) {
    if (e.status === 401) { $('loading').hidden = true; return showLogin(); }
    $('loading').hidden = true; $('login').hidden = true; $('app').hidden = false;
    $('status').className = 'status bad'; $('status').lastChild.textContent = 'Music server unavailable';
    $('error-text').textContent = e.message; $('view').hidden = true; $('view-error').hidden = false; return;
  }
  await loadLists(); restoreQueue(); if (!window.HouseDJNative) await continuePlayback(); badge(); loadPlaylists();
  try { S.share = (await api('/listening')).share; L.listening = (await api('/listening')).people; } catch {}
  route(); connectLive(); noteMixes();
}
$('retry').onclick = boot;
async function noteMixes() {
  const day = iso(new Date());
  if (!S.user || store.get('mixday.' + S.user.id) === day) return;
  try {
    const mixes = await api('/mixes?day=' + day);
    if (!mixes.length) return;
    store.set('mixday.' + S.user.id, day);
    toast("Today's mixes are ready");
    window.HouseDJNative?.note?.("Today's mixes are ready", mixes[0].title);
  } catch {}
}

/* ---------- small UI ---------- */
function btn(cls, ic, label, fn, title) {
  const b = el('button', cls, ic && icon(ic), label && el('span', '', label));
  b.type = 'button'; b.onclick = (e) => { e.stopPropagation(); fn(e, b); };
  if (title) { b.title = title; b.setAttribute('aria-label', title); }
  return b;
}
function link(text, href, cls = 'lnk') {
  if (!href) return el('span', '', text);
  const a = el('a', cls, text); a.href = href; a.onclick = (e) => { e.stopPropagation(); closeKaraoke(); if (innerWidth <= 760) panel(null); };
  return a;
}
const artistHref = (t) => t.artist_key && `#/artist/${t.artist_key}`;
const albumHref = (t) => t.album_key && `#/album/${t.album_key}`;
const shuffled = (a) => { a = [...a]; for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
const longDur = (ms) => { const m = Math.round(ms / 60000); return m >= 60 ? `${Math.floor(m / 60)} hr ${m % 60} min` : `${m} min`; };
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? '' : 's'}`;
function askName(title, value = '', ok = 'Create') {
  return new Promise((res) => {
    const d = $('dlg'); d.querySelector('[value=ok]').textContent = ok; $('dlg-title').textContent = title; $('dlg-input').value = value; d.returnValue = '';
    d.onclose = () => res(d.returnValue === 'ok' ? $('dlg-input').value.trim() : '');
    d.showModal(); $('dlg-input').select();
  });
}

const inSheet = () => !$('qpanel').hidden && $('qpanel').classList.contains('sheet');
function panel(which, sheet = false) {
  for (const id of ['drawer', 'now', 'qpanel']) $(id).hidden = which !== id;
  $('qpanel').classList.toggle('sheet', which === 'qpanel' && sheet); if (!sheet) $('qpanel').style.bottom = '';
  $('toggle-q').classList.toggle('on', which === 'qpanel' && !sheet);
  if (which === 'drawer') { syncForm(); preview(); }
  if (which === 'now') loadDetails();
  if (which === 'qpanel') renderQueue();
}
const togglePanel = (w) => panel($(w).hidden ? w : null);
$('q-filters').onclick = () => panel('drawer');
$('close-filters').onclick = () => panel(S.queue.length ? 'qpanel' : null);
$('close-now').onclick = () => panel(null);
document.querySelectorAll('[data-close]').forEach((b) => (b.onclick = () => panel(null)));
$('toggle-q').onclick = () => (inSheet() ? panel('qpanel') : togglePanel('qpanel'));
let downOn = null;
const bar = document.querySelector('.player');
bar.addEventListener('pointerdown', (e) => (downOn = e.target));
bar.addEventListener('click', (e) => {
  const busy = (t) => t?.closest?.('button,a,input,.seek,.controls');
  if (!S.user || busy(e.target) || busy(downOn)) return;
  if (inSheet()) return panel(null);
  closeKaraoke(); $('qpanel').style.bottom = innerHeight - bar.getBoundingClientRect().top + 'px'; panel('qpanel', true);
});
addEventListener('hashchange', () => inSheet() && panel(null));
$('brand').onclick = (e) => { e.preventDefault(); if (inSheet()) panel(null); go('#/home'); };
$('p-art').onclick = () => cur() && togglePanel('now');

/* ---------- context menu ---------- */
let ctxBack = null;
function closeMenu() { $('ctx').hidden = true; }
function openMenu(items, at, title) {
  const m = $('ctx');
  const draw = (list, head) => {
    m.replaceChildren(...[head && el('div', 'ctx-head', head), ...list.filter(Boolean).map((it) => {
      if (it === '-') return el('hr');
      const b = el('button', it.danger ? 'danger' : '', it.icon && icon(it.icon), el('span', '', it.label), it.sub && icon('fwd'));
      b.setAttribute('role', 'menuitem');
      b.onclick = (e) => {
        e.stopPropagation();
        if (it.sub) { draw([{ label: 'Back', icon: 'back', sub: () => list }, ...it.sub()], it.label); place(); }
        else { closeMenu(); it.fn(); }
      };
      return b;
    })].filter(Boolean));
  };
  const place = () => {
    if (innerWidth <= 760) { m.style.left = m.style.top = ''; return; }
    const r = at instanceof Element ? at.getBoundingClientRect() : { left: at.x, right: at.x, top: at.y, bottom: at.y };
    const w = m.offsetWidth, h = m.offsetHeight;
    m.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + 'px';
    m.style.top = (r.bottom + h + 8 > innerHeight ? Math.max(8, r.top - h) : r.bottom) + 'px';
  };
  draw(items, title); m.hidden = false; place();
  m.querySelector('button')?.focus({ preventScroll: true });
}
document.addEventListener('pointerdown', (e) => { if (!$('ctx').contains(e.target)) closeMenu(); });
$('main').addEventListener('scroll', closeMenu, { passive: true });
addEventListener('resize', closeMenu);
function withMenu(node, open) {
  node.addEventListener('contextmenu', (e) => { e.preventDefault(); open({ x: e.clientX, y: e.clientY }); });
  return node;
}
const moreBtn = (open) => btn('icon more', 'more', '', (e, b) => open(b), 'More options');

async function newPlaylist(keys, name = 'My playlist') {
  const title = await askName('New playlist', name); if (!title) return;
  try { await api('/playlists', { title, rating_keys: keys.slice(0, 1000) }); toast(`Created "${title}" in Plex`); loadPlaylists(); }
  catch (e) { toast(e.message, true); }
}
const addToItem = (getKeys) => ({
  label: 'Add to playlist', icon: 'save',
  sub: () => [{ label: 'New playlist…', icon: 'plus', fn: async () => newPlaylist(await getKeys()) }, '-',
    { label: 'New shared playlist…', icon: 'user', fn: async () => newShared(await getKeys()) },
    ...S.shared.map((p) => ({ label: p.title + ' (shared)', icon: 'user', fn: async () => {
      try { await api(`/shared/${p.id}/add`, { rating_keys: (await getKeys()).slice(0, 1000) }); toast(`Added to "${p.title}"`); loadPlaylists(); if (location.hash === '#/shared/' + p.id) route(); }
      catch (e) { toast(e.message, true); }
    } })),
    ...S.playlists.filter((p) => !p.smart && !p.readonly).map((p) => ({ label: p.title, fn: async () => {
      try { await api(`/playlist/${p.rating_key}/add`, { rating_keys: (await getKeys()).slice(0, 1000) }); toast(`Added to "${p.title}"`); loadPlaylists(); }
      catch (e) { toast(e.message, true); }
    } }))],
});

function trackMenu(t, at, o = {}) {
  const qi = o.queue ? S.queue.indexOf(t) : -1, upcoming = qi > S.idx;
  openMenu([
    o.queue ? (upcoming && qi > S.idx + 1 && { label: 'Play next', icon: 'next', fn: () => moveInQueue(qi, S.idx + 1) })
      : { label: 'Play next', icon: 'next', fn: () => enqueue([t], true) },
    !o.queue && { label: 'Add to queue', icon: 'queue', fn: () => enqueue([t], false) },
    upcoming && { label: 'Remove from queue', icon: 'close', fn: () => removeFromQueue(qi) },
    o.playlist && t.item_id && { label: 'Remove from this playlist', icon: 'trash', danger: true, fn: async () => {
      try { await api(`${o.base || '/playlist/' + o.playlist}/remove/${t.item_id}`, {}); toast('Removed from playlist'); o.removed?.(t); loadPlaylists(); }
      catch (e) { toast(e.message, true); }
    } },
    '-',
    addToItem(() => [t.rating_key]),
    { label: isLiked(t) ? 'Remove from favourites' : 'Add to favourites', icon: 'heart', fn: () => toggleLike(t) },
    { label: 'Start Hits Radio', icon: 'live', fn: () => startRadio(t.rating_key) },
    { label: "Don't play this", icon: 'ban', sub: () => [
      { label: inList('hidden_tracks', t.rating_key) ? 'Allow this song again' : 'Hide this song', fn: () => setList('hidden_tracks', t, !inList('hidden_tracks', t.rating_key)) },
      t.artist_key && { label: inList('hidden_artists', t.artist_key) ? 'Allow this artist again' : 'Hide this artist', fn: () => setList('hidden_artists', { rating_key: t.artist_key, title: t.album_artist || t.artist, has_art: true }, !inList('hidden_artists', t.artist_key)) }] },
    '-',
    t.artist_key && { label: 'Go to artist', icon: 'user', fn: () => go(artistHref(t)) },
    t.album_key && { label: 'Go to album', icon: 'disc', fn: () => go(albumHref(t)) },
  ], at, t.title);
}
function groupMenu(at, title, getTracks, o = {}) {
  const run = (fn) => async () => { try { const ts = await getTracks(); if (ts.length) fn(ts); else toast('No songs here.'); } catch (e) { toast(e.message, true); } };
  openMenu([
    { label: 'Play', icon: 'play', fn: run((ts) => playList(ts, 0, title, o.ctx)) },
    { label: 'Shuffle play', icon: 'shuffle', fn: run((ts) => playList(shuffled(ts), 0, title, o.ctx)) },
    { label: 'Play next', icon: 'next', fn: run((ts) => enqueue(ts, true)) },
    { label: 'Add to queue', icon: 'queue', fn: run((ts) => enqueue(ts, false)) },
    '-',
    addToItem(async () => (await getTracks()).map((t) => t.rating_key)),
    o.seed && { label: 'Start Hits Radio', icon: 'live', fn: () => startRadio(o.seed) },
    ...(o.extra ? o.extra() : []),
    o.artist && { label: 'Go to artist', icon: 'user', fn: () => go(`#/artist/${o.artist}`) },
  ], at, title);
}

/* ---------- queue ---------- */
const cur = () => S.queue[S.idx];
const copy = (t) => ({ ...t, item_id: null });
const qkey = () => 'queue.' + S.user.id;
const saveQueue = debounce(() => {
  if (!S.user) return;
  const from = Math.max(0, S.idx - 20);
  store.set(qkey(), { queue: S.queue.slice(from, from + 300), idx: S.idx - from, source: S.source, ctx: S.ctx, autoplay: S.autoplay, radio: S.radio && { ...S.radio, tracks: [] } });
}, 400);
function restoreQueue() {
  const q = store.get(qkey(), null);
  if (!q?.queue?.[q.idx]) return;
  Object.assign(S, { queue: q.queue, idx: q.idx, source: q.source, ctx: q.ctx || '', autoplay: q.autoplay, radio: q.radio });
  showCurrent(); renderQueue();
}
function setQueue(tracks, i, source, radio = null, ctx = '') {
  stopCurrent(); S.gen++;
  Object.assign(S, { queue: tracks.map(copy), idx: -1, source, ctx, radio, autoplay: radio ? S.endless : false, refilling: false, waiting: false, errors: 0, shuffle: false, order: null });
  badge(); playAt(i);
}
function playList(tracks, i, source, ctx) {
  if (!tracks.length) return;
  if (isGuest()) return toast('The host controls playback. Add songs to the shared queue instead.');
  setQueue(tracks, i, source, null, ctx || location.hash || '#/home');
}
function enqueue(tracks, nextUp) {
  if (isGuest()) { tracks.slice(0, 20).forEach((t) => sendLive({ type: 'add', track: copy(t) })); return toast('Added to the shared queue'); }
  if (!cur()) return playList(tracks, 0, 'Queue');
  const add = tracks.map(copy);
  if (nextUp) S.queue.splice(S.idx + 1, 0, ...add); else S.queue.push(...add);
  renderQueue();
  toast(`${tracks.length === 1 ? `"${tracks[0].title}"` : plural(tracks.length, 'song')} ${nextUp ? 'will play next' : 'added to queue'}`);
}
function moveInQueue(from, to) {
  if (guestStop() || from <= S.idx || to <= S.idx || from === to) return;
  const [t] = S.queue.splice(from, 1); S.queue.splice(to, 0, t); renderQueue();
}
function removeFromQueue(i) {
  if (guestStop() || i <= S.idx) return;
  const [t] = S.queue.splice(i, 1); renderQueue();
  toast(`Removed "${t.title}"`, false, () => { S.queue.splice(Math.min(Math.max(i, S.idx + 1), S.queue.length), 0, t); renderQueue(); });
  refill();
}
$('clear-q').onclick = () => {
  if (guestStop()) return;
  const old = S.queue.slice(S.idx + 1); if (!old.length) return;
  S.queue = S.queue.slice(0, S.idx + 1); S.gen++; S.refilling = false; S.autoplay = false; renderQueue();
  toast('Queue cleared', false, () => { S.queue.push(...old); renderQueue(); });
};
$('q-save').onclick = (e) => {
  e.stopPropagation();
  const keys = S.queue.slice(Math.max(0, S.idx)).slice(0, 1000).map((t) => t.rating_key);
  if (!keys.length) return;
  openMenu([
    { label: 'Save as new playlist', icon: 'plus', fn: () => newPlaylist(keys, S.source) },
    { label: 'Sync to "Hits Radio" playlist', icon: 'save', fn: async () => {
      try { const r = await api('/radio/sync-playlist', { rating_keys: keys }); toast(`${r.created ? 'Created' : 'Updated'} "${r.name}" with ${r.count} tracks`); loadPlaylists(); }
      catch (err) { toast(err.message, true); }
    } },
  ], $('q-save'));
};
$('q-radio').onclick = () => {
  if (guestStop()) return;
  S.autoplay = !S.autoplay;
  if (S.radio) { S.endless = S.autoplay; savePrefs(); }
  renderQueue(); refill();
  toast(S.autoplay ? 'Similar songs will keep playing after the queue ends' : 'Playback will stop at the end of the queue');
};

const REASON = { seed: 'Seed track', popular: 'Globally popular', rated: 'Highly rated by you', played: 'Often played by you', relaxed: 'Added with relaxed filters', genre: 'Same genre', style: 'Similar style', similar: 'Similar artist', mood: 'Same mood', top: 'Best available' };
function qrow(t, i) {
  const movable = i > S.idx, open = (at) => trackMenu(t, at, { queue: true });
  const row = el('div', 'qrow' + (i === S.idx ? ' cur' : ''),
    movable && el('span', 'grip', icon('grip')), tart(t, 96),
    el('div', 'info', el('div', 'tt', t.title), el('div', 'ta', link(t.artist, artistHref(t)))),
    movable && btn('icon rm', 'close', '', () => removeFromQueue(S.queue.indexOf(t)), 'Remove from queue'),
    moreBtn(open));
  row._t = t; row.tabIndex = 0; row.dataset.i = i;
  if (movable) row.classList.add('mv');
  row.title = (t.reasons || []).map((x) => REASON[x] || x).join(' · ');
  row.onclick = () => { const j = S.queue.indexOf(t); j === S.idx ? togglePlay() : guestStop() || playAt(j, { skip: true }); };
  row.onkeydown = (e) => {
    if (e.target !== row) return;
    const j = S.queue.indexOf(t);
    if (e.key === 'Enter') row.click();
    else if (movable && (e.key === 'Delete' || e.key === 'Backspace')) removeFromQueue(j);
    else if (movable && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
      e.preventDefault(); const to = j + (e.key === 'ArrowUp' ? -1 : 1);
      if (to < S.queue.length) { moveInQueue(j, to); $('queue').querySelector(`[data-i="${to}"]`)?.focus(); }
    }
  };
  if (movable) dragRow(row);
  return withMenu(row, open);
}
function renderQueue() {
  paintPlayerLike(); saveQueue(); pushLive(); markPlaying(); syncButtons();
  if ($('qpanel').hidden) return;
  $('q-radio').classList.toggle('on', S.autoplay);
  $('q-radio').lastChild.textContent = S.radio ? 'Endless' : 'Autoplay';
  $('q-filters').hidden = $('regen').hidden = !S.radio;
  $('q-save').hidden = $('q-radio').hidden = $('clear-q').hidden = !cur();
  const st = S.radio?.stats, notes = [];
  if (st && S.radio.mode === 'radio' && !st.sonic_available) notes.push("Plex hasn't analysed this song yet.");
  if (st?.relaxed_fallback_used) notes.push((notes.length ? '' : 'Few tracks passed your filters. ') + st.fallback_steps.join(' → ') + '.');
  $('notice').hidden = !notes.length; $('notice').textContent = notes.join(' ');
  const box = $('queue'), top = box.scrollTop, t0 = cur();
  if (inSheet() && $('sheet-now')._t !== (t0 || null)) {
    $('sheet-now')._t = t0 || null;
    $('sheet-now').replaceChildren(...(t0 ? [tart(t0, 600), el('div', 'sn-t', link(t0.title, albumHref(t0))), el('div', 'sn-a', link(t0.artist, artistHref(t0))), t0.album && el('div', 'sn-b', link(t0.album, albumHref(t0)))] : []));
  }
  if (!cur()) return box.replaceChildren(el('p', 'empty', 'Your queue is empty. Play something or add songs from the ⋯ menu.'));
  const up = S.queue.slice(S.idx + 1);
  box.replaceChildren(el('h4', '', 'Now playing'), qrow(cur(), S.idx),
    el('h4', '', up.length ? `Next up · ${S.source}` : 'Nothing up next'), ...up.map((t, k) => qrow(t, S.idx + 1 + k)));
  box.scrollTop = top;
}

/* Pointer-based dragging works with mouse and touch. */
function makeDraggable(row, sel, box, onDrop) {
  row.addEventListener('dragstart', (e) => e.preventDefault());
  row.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('button')) return;
    if (e.pointerType !== 'mouse' && !e.target.closest('.grip')) return;
    if (e.pointerType === 'mouse') { e.preventDefault(); if (document.activeElement !== document.body) document.activeElement?.blur?.(); }
    const x0 = e.clientX, y0 = e.clientY;
    let ghost = null, x = x0, y = y0, target = null, raf, intoQ = false;
    const rows = () => [...box.querySelectorAll(sel)];
    const clear = () => box.querySelectorAll('.drop-a,.drop-b').forEach((r) => r.classList.remove('drop-a', 'drop-b'));
    const mark = () => {
      clear(); $('queue').querySelectorAll('.drop-a,.drop-b').forEach((r) => r.classList.remove('drop-a', 'drop-b'));
      const qb = !$('qpanel').hidden && box !== $('queue') && $('qpanel').getBoundingClientRect();
      intoQ = !!qb && x >= qb.left && x <= qb.right && y >= qb.top && y <= qb.bottom;
      const list = intoQ ? [...$('queue').querySelectorAll('.qrow.mv')] : rows();
      target = list.find((r) => { const b = r.getBoundingClientRect(); return y < b.top + b.height / 2; }) || null;
      (target || list[list.length - 1])?.classList.add(target ? 'drop-b' : 'drop-a');
    };
    const tick = () => {
      const b = box.getBoundingClientRect();
      if (y < b.top + 60) { box.scrollTop -= 10; mark(); } else if (y > b.bottom - 60) { box.scrollTop += 10; mark(); }
      raf = requestAnimationFrame(tick);
    };
    const move = (ev) => {
      y = ev.clientY; x = ev.clientX;
      if (!ghost) {
        if (Math.hypot(ev.clientX - x0, y - y0) < 6) return;
        getSelection().removeAllRanges();
        const b = row.getBoundingClientRect();
        ghost = row.cloneNode(true); ghost.classList.add('ghost'); ghost.style.width = b.width + 'px'; ghost.style.left = b.left + 'px';
        ghost.style.gridTemplateColumns = getComputedStyle(row).gridTemplateColumns;
        document.body.append(ghost); row.classList.add('dragging'); document.body.classList.add('noselect'); tick();
      }
      ghost.style.top = y - 28 + 'px'; mark();
    };
    const end = (ev) => {
      removeEventListener('pointermove', move); removeEventListener('pointerup', end); removeEventListener('pointercancel', end);
      if (!ghost) return;
      cancelAnimationFrame(raf); ghost.remove(); $('queue').querySelectorAll('.drop-a,.drop-b').forEach((r) => r.classList.remove('drop-a', 'drop-b')); document.body.classList.remove('noselect'); row.classList.remove('dragging'); clear();
      const swallow = (c) => { c.stopPropagation(); c.preventDefault(); };
      addEventListener('click', swallow, true); setTimeout(() => removeEventListener('click', swallow, true), 50);
      if (ev.type === 'pointercancel') return;
      if (intoQ) {
        if (!cur() || isGuest()) return enqueue([row._t], false);
        const at = target ? S.queue.indexOf(target._t) : S.queue.length;
        S.queue.splice(at, 0, copy(row._t)); renderQueue(); return toast(`"${row._t.title}" added to queue`);
      }
      if (target !== row) onDrop(row._t, target?._t || null);
    };
    addEventListener('pointermove', move); addEventListener('pointerup', end); addEventListener('pointercancel', end);
  });
}
function dragRow(row) {
  makeDraggable(row, '.qrow.mv', $('queue'), (t, before) => {
    const from = S.queue.indexOf(t);
    let to = before ? S.queue.indexOf(before) : S.queue.length;
    if (to > from) to--;
    moveInQueue(from, to);
  });
}

/* ---------- radio ---------- */
function req(extra = {}) {
  return { seed_rating_key: S.radio?.seed?.rating_key ?? null, max_distance: S.dist, limit: S.limit, filters: S.f, ...extra };
}
function remember(t) {
  S.recent = [t, ...S.recent.filter((x) => x.rating_key !== t.rating_key)].slice(0, 8); savePrefs();
}
async function startRadio(key) {
  if (!S.f) return;
  if (isGuest()) return toast('Leave the listening session to start your own radio.');
  const gen = ++S.gen; S.refilling = false;
  $('loading').hidden = false;
  try {
    const r = await api('/radio/generate', req({ seed_rating_key: key }));
    if (gen !== S.gen) return;
    $('loading').hidden = true;
    if (!r.tracks.length) return toast('No tracks matched. Try loosening your filters.', true);
    if (r.seed) remember(r.seed);
    setQueue(r.tracks, 0, r.mode === 'radio' ? r.title : 'Everyone Knows This', r);
    panel('qpanel');
  } catch (e) { toast(e.message, true); } finally { if (gen === S.gen) $('loading').hidden = true; }
}
async function regenerate() {
  if (!S.radio) return toast('Settings saved for your next station.');
  const gen = ++S.gen, keep = S.queue.slice(0, S.idx + 1);
  $('apply').disabled = $('regen').disabled = true;
  try {
    const seed = S.radio.mode === 'radio' ? (S.idx > 0 ? cur() : S.radio.seed).rating_key : null;
    const r = await api('/radio/generate', req({ seed_rating_key: seed, include_seed: false, exclude_keys: keep.map((t) => t.rating_key).slice(-2000), recent_artists: keep.slice(-10).map((t) => t.artist) }));
    if (gen !== S.gen) return;
    S.queue = [...S.queue.slice(0, S.idx + 1), ...r.tracks];
    S.radio.stats = r.stats; S.refilling = false; S.shuffle = false;
    renderQueue(); badge(); toast(`Queue updated with ${r.tracks.length} tracks`);
  } catch (e) { toast(e.message, true); } finally { $('apply').disabled = $('regen').disabled = false; }
}
$('regen').onclick = regenerate;
async function refill() {
  if (!S.autoplay || S.refilling || !cur() || S.repeat !== 'off' || S.queue.length - 1 - S.idx > S.cfg.refill_threshold) return;
  S.refilling = true; const gen = S.gen;
  // Seed from the last track, or the nearest earlier one Plex has analysed.
  const last = S.queue.slice(-10).reverse().find((t) => t.analyzed !== false) || S.queue[S.queue.length - 1];
  try {
    const r = await api('/radio/generate', req({
      seed_rating_key: S.radio?.mode === 'shuffle' ? null : last.rating_key, include_seed: false, limit: Math.min(S.limit, 25),
      exclude_keys: S.queue.map((t) => t.rating_key).slice(-2000), recent_artists: S.queue.slice(-10).map((t) => t.artist),
    }));
    if (gen !== S.gen) return;
    if (r.tracks.length) {
      S.queue.push(...r.tracks); renderQueue();
      if (S.waiting) { S.waiting = false; playAt(S.idx + 1); }
    }
  } catch (e) { toast("Couldn't extend the queue: " + e.message, true); }
  finally { if (gen === S.gen) { S.refilling = false; if (S.waiting) { S.waiting = false; if (audio.ended) { stopCurrent(); syncButtons(); } } } }
}
async function useLive() {
  try {
    const l = await api('/now-playing');
    if (!l.length) return toast("You're not playing anything on Plex right now.");
    startRadio(l[0].track.rating_key);
  } catch (e) { toast(e.message, true); }
}

/* ---------- player ---------- */
const A = { crossfade: 6, gapless: true, level: true, quality: 0, ...store.get('audio', {}) };
if (!A.v) { A.v = 1; A.crossfade ||= 6; } // fades became the default after some devices saved 0
const decks = [audio, new Audio()];
decks[1].preload = 'auto';
let vol = store.get('vol', 0.8), muted = false, fade = null, pre = null;
const pos = () => (S.play ? S.play.offset + audio.currentTime : 0);
const dur = () => { const t = S.play?.track; if (!t) return 0; return (!S.play.transcode && isFinite(audio.duration) && audio.duration) || t.duration / 1000; };
const isPlaying = () => !!S.play && !audio.paused;

function report(state, scrobble = false, p = S.play) {
  if (!p) return Promise.resolve();
  const body = { rating_key: p.track.rating_key, play_id: p.id, state, time_ms: Math.round((p === S.play ? pos() : p.last) * 1000), duration_ms: p.track.duration || Math.round(dur() * 1000), scrobble };
  // Serialise so the opening report always lands before the scrobble.
  p.chain = p.chain.then(() => api('/player/scrobble', body, { keepalive: true })).catch((e) => { if (scrobble) { p.scrobbled = false; console.warn(e); } });
  return p.chain;
}
function applyVol(d = audio) { d.muted = muted; d.volume = Math.max(0, Math.min(1, vol * (d._gain ?? 1) * (d._mix ?? 1))); }
/* Fades run on Web Audio gain nodes so they stay smooth while the tab is in the background. */
let actx = null;
function wireDecks() {
  if (actx || !window.AudioContext || (navigator.userActivation && !navigator.userActivation.hasBeenActive)) return;
  actx = new AudioContext();
  const wake = () => actx.state !== 'running' && actx.resume().catch(() => {});
  actx.onstatechange = () => isPlaying() && wake();
  addEventListener('pointerdown', wake, true); addEventListener('keydown', wake, true);
  for (const d of decks) { d._node = actx.createGain(); actx.createMediaElementSource(d).connect(d._node).connect(actx.destination); setMix(d, d._mix ?? 1); }
}
function setMix(d, v) {
  d._mix = d._node ? 1 : v;
  if (d._node) { const g = d._node.gain; g.cancelScheduledValues(0); g.value = v; g.setValueAtTime(v, actx.currentTime); }
  applyVol(d);
}
// Equal-power curves keep the overall loudness steady through the blend.
const curveIn = (x) => Math.sin((x * Math.PI) / 2), curveOut = (x) => Math.cos((x * Math.PI) / 2);
const CURVES = [curveIn, curveOut].map((f) => Float32Array.from({ length: 64 }, (_, i) => f(i / 63)));
function ramp(d, secs, dir) {
  const g = d._node.gain, t = actx.currentTime;
  g.cancelScheduledValues(0); g.setValueCurveAtTime(CURVES[dir], t, secs);
}
function release(d) { d.pause(); d.removeAttribute('src'); d.load(); d._gain = 1; setMix(d, 1); }
function endFade() { if (fade) { clearInterval(fade.timer); clearTimeout(fade.timer); release(fade.old); fade = null; setMix(audio, 1); } }
function startFade(old, secs) {
  wireDecks(); const nu = audio; setMix(nu, 0);
  const f = (fade = { old, timer: 0 });
  const begin = () => {
    if (fade !== f) return;
    if (nu._node) { ramp(nu, secs, 0); ramp(old, secs, 1); f.timer = setTimeout(() => fade === f && endFade(), secs * 1000 + 50); return; }
    const t0 = performance.now();
    f.timer = setInterval(() => {
      const x = Math.min(1, (performance.now() - t0) / (secs * 1000));
      setMix(nu, curveIn(x)); setMix(old, curveOut(x));
      if (x >= 1) endFade();
    }, 50);
  };
  // Wait for the incoming song so a slow start doesn't eat the fade.
  if (nu.readyState >= 3 && !nu.paused) begin(); else nu.addEventListener('playing', begin, { once: true });
}
function dropPre() { if (pre) { release(pre.deck); pre = null; } }
function stopCurrent() {
  endFade(); dropPre();
  const p = S.play; if (!p) return;
  p.last = pos(); S.play = null; audio.pause();
  if (p.started) return report('stopped', false, p);
}
function src(p) { return `/api/stream/${p.track.rating_key}` + (p.transcode ? `?transcode=true&offset=${Math.floor(p.offset)}&bitrate=${p.bitrate || 320}` : ''); }
function newPlay(t, at = 0) {
  const br = +A.quality || 0;
  return { track: t, id: Date.now().toString(36) + Math.random().toString(36).slice(2, 10), chain: Promise.resolve(), heard: 0, lastTick: at, lastReport: 0, scrobbled: false, started: false, transcode: !!br, bitrate: br, offset: br ? Math.floor(at) : 0, startAt: br ? 0 : at, last: 0 };
}
function load(d, p) {
  d._p = p; d._gain = A.level ? 0.8 : 1; setMix(d, 1);
  d.src = src(p);
  if (A.level) api('/audio/' + p.track.rating_key).then((i) => {
    if (d._p !== p) return;
    // Plex gain targets -18 LUFS; aim a little louder and never amplify past full scale.
    d._gain = i.gain == null ? 0.8 : Math.min(1, 10 ** ((i.gain + 4) / 20)); applyVol(d);
  }).catch(() => {});
}
function start(d) { if (!fade) wireDecks(); if (actx && actx.state !== 'running') actx.resume().catch(() => {}); d.play().catch((e) => { if (e.name === 'NotAllowedError') { syncButtons(); if (isGuest()) toast('Press play to join in'); } }); }
function showCurrent() {
  const t = cur();
  $('p-art').replaceChildren(tart(t, 120));
  $('p-title').replaceChildren(link(t.title, albumHref(t))); $('p-artist').replaceChildren(link(t.artist, artistHref(t)));
  $('p-album').replaceChildren(t.album ? link(t.album, albumHref(t)) : '');
  document.title = `${t.title} · ${t.artist}`;
  tint(t); progress();
}
function nextIndex() { return S.idx + 1 < S.queue.length ? S.idx + 1 : S.repeat === 'all' && S.queue.length ? 0 : -1; }
function playAt(i, o = {}) {
  if (i < 0 || i >= S.queue.length) return;
  const t = S.queue[i];
  const quick = o.skip && A.crossfade && isPlaying() && !isGuest();
  if (quick && !(pre && pre.p.track === t)) {
    endFade(); dropPre();
    const deck = decks.find((d) => d !== audio), p = newPlay(t);
    pre = { deck, p }; load(deck, p);
  }
  if (quick) o = { auto: true, fade: Math.min(1.5, A.crossfade) };
  if (o.auto && pre && pre.p.track === t) {
    endFade();
    const old = audio, p = S.play, n = pre; pre = null;
    if (p) { p.last = pos(); if (p.started) report('stopped', false, p); }
    S.idx = i; S.play = n.p; audio = n.deck;
    if (o.fade) startFade(old, o.fade); else release(old);
  } else {
    stopCurrent();
    S.idx = i; S.play = newPlay(t, o.at || 0); load(audio, S.play);
  }
  if (!o.paused) start(audio);
  showCurrent(); renderQueue();
  S.details = null; if (!$('now').hidden || !$('karaoke').hidden) loadDetails();
  if ('mediaSession' in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: t.title, artist: t.artist, album: t.album, artwork: t.has_art ? [{ src: `/api/art/${t.album_key || t.rating_key}?size=500`, sizes: '500x500' }] : [] });
  refill();
}
function prepareNext(left) {
  const i = nextIndex(), t = S.queue[i];
  if (!t || S.repeat === 'one' || isGuest() || S.sleep?.end || !(A.gapless || A.crossfade)) return dropPre();
  if (pre && pre.p.track !== t) dropPre();
  if (!pre && left < A.crossfade + 15 && !fade) {
    const deck = decks.find((d) => d !== audio), p = newPlay(t);
    pre = { deck, p }; load(deck, p);
  }
  if (!pre) return;
  if (A.crossfade && left <= A.crossfade && dur() > A.crossfade * 3) playAt(i, { auto: true, fade: Math.max(0.5, Math.min(A.crossfade, left)) });
  else if (left < 0.12 && pre.deck.readyState >= 3) playAt(i, { auto: true });
}
setInterval(() => { if (pre && isPlaying()) prepareNext(dur() - pos()); }, 40);

function togglePlay() {
  if (isGuest() && isPlaying()) { L.held = true; return audio.pause(); }
  if (isGuest()) return resyncRoom();
  if (!S.play) { if (S.queue.length) playAt(Math.max(0, S.idx)); return; }
  audio.paused ? start(audio) : audio.pause();
}
const guestStop = () => isGuest() && (toast('The host controls playback.'), true);
function next(auto) {
  if (auto !== true && guestStop()) return;
  if (S.idx + 1 < S.queue.length) return playAt(S.idx + 1, { auto: auto === true, skip: auto !== true });
  if (S.repeat !== 'off' && S.queue.length) return playAt(0, { skip: auto !== true });
  if (S.autoplay && cur()) { S.waiting = true; refill(); } else if (audio.ended) { stopCurrent(); syncButtons(); }
}
function prev() { if (guestStop()) return; if (pos() > 3 || S.idx <= 0) seekTo(0); else playAt(S.idx - 1, { skip: true }); }
function seekTo(s, force) {
  const p = S.play; if (!p || (!force && guestStop())) return;
  endFade(); p.lastTick = s;
  if (p.transcode) { const go_ = !audio.paused; p.offset = Math.floor(s); audio.src = src(p); if (go_) start(audio); } else audio.currentTime = s;
  pushLive();
}
function syncButtons() {
  const on = isPlaying();
  setIcon($('play'), on ? 'pause' : 'play'); $('play').setAttribute('aria-label', on ? 'Pause' : 'Play');
  document.body.classList.toggle('paused', !on);
  document.querySelectorAll('[data-ctx]').forEach((b) => {
    const live = on && b.dataset.ctx === S.ctx;
    setIcon(b, live ? 'pause' : 'play'); b.setAttribute('aria-label', live ? 'Pause' : b.dataset.label);
    b.classList.toggle('live', live);
  });
  $('shuf').classList.toggle('on', S.shuffle);
  if (typeof paintLive === 'function') paintLive();
  $('rep').classList.toggle('on', S.repeat !== 'off'); $('rep').classList.toggle('one', S.repeat === 'one');
  $('rep').title = `Repeat: ${S.repeat}`;
}
$('shuf').onclick = () => {
  if (!cur() || guestStop()) return;
  const head = S.queue.slice(0, S.idx + 1), up = S.queue.slice(S.idx + 1);
  S.shuffle = !S.shuffle;
  if (S.shuffle) { S.order = up; S.queue = [...head, ...shuffled(up)]; }
  else { const left = new Set(up); S.queue = [...head, ...up.filter((t) => !S.order.includes(t)), ...S.order.filter((t) => left.has(t))]; }
  renderQueue();
};
$('rep').onclick = () => { S.repeat = { off: 'all', all: 'one', one: 'off' }[S.repeat]; syncButtons(); };
function setSleep(v) {
  clearTimeout(S.sleep?.timer); S.sleep = null;
  if (v === 'end') S.sleep = { end: true };
  else if (v) S.sleep = { timer: setTimeout(() => { audio.pause(); setSleep(0); }, v * 60000) };
  $('sleep').classList.toggle('on', !!S.sleep);
  if (v) toast(v === 'end' ? 'Stopping after this song' : `Stopping in ${v} minutes`);
}
$('sleep').onclick = (e) => { e.stopPropagation(); openMenu([
  ...[15, 30, 45, 60, 90].map((m) => ({ label: `${m} minutes`, fn: () => setSleep(m) })),
  { label: 'End of song', fn: () => setSleep('end') }, S.sleep && { label: 'Turn off timer', fn: () => setSleep(0) }], $('sleep'), 'Sleep timer'); };

function progress() {
  const c = pos(), d = dur();
  $('t-dur').textContent = fmt(d);
  if (!S.seeking) { $('seek').value = d ? (c / d) * 1000 : 0; $('t-cur').textContent = fmt(c); fill($('seek')); }
}
$('play').onclick = togglePlay;
$('next').onclick = () => next(); $('prev').onclick = prev;
$('seek').oninput = () => { S.seeking = true; fill($('seek')); $('t-cur').textContent = fmt(($('seek').value / 1000) * dur()); };
$('seek').onchange = () => { S.seeking = false; seekTo(($('seek').value / 1000) * dur()); };

const on = (ev, fn) => decks.forEach((d) => d.addEventListener(ev, () => d === audio && fn()));
on('playing', () => { const p = S.play; if (!p) return; p.started = true; p.lastReport = Date.now(); S.errors = 0; syncButtons(); report('playing'); pushLive(); });
on('pause', () => { if (!audio.ended) endFade(); syncButtons(); if (S.play?.started && !audio.ended) { report('paused'); pushLive(); } });
on('ended', () => {
  if (isGuest()) return syncButtons();
  if (S.sleep?.end) { setSleep(0); stopCurrent(); syncButtons(); }
  else if (S.repeat === 'one') playAt(S.idx);
  else next(true);
});
on('loadedmetadata', () => { const p = S.play; if (p?.startAt) { audio.currentTime = p.startAt; p.startAt = 0; } progress(); });
on('timeupdate', () => {
  const p = S.play; if (!p) return;
  const c = pos(), delta = c - p.lastTick; p.lastTick = c;
  if (delta > 0 && delta < 2) p.heard += delta; // only count time actually listened
  progress();
  const limit = Math.min(dur() * S.cfg.scrobble_fraction, S.cfg.scrobble_max_ms / 1000);
  if (!p.scrobbled && limit > 0 && p.heard >= limit) {
    p.scrobbled = true; p.lastReport = Date.now(); p.track.view_count++;
    report('playing', true);
  } else if (p.started && !audio.paused && Date.now() - p.lastReport > 15000) { p.lastReport = Date.now(); report('playing'); }
  if (!audio.paused && dur()) prepareNext(dur() - c);
});
on('error', () => {
  const p = S.play; if (!p || !audio.getAttribute('src')) return;
  if (!p.transcode) { p.transcode = true; p.offset = Math.floor(p.lastTick); audio.src = src(p); start(audio); return; }
  toast(`Couldn't play "${p.track.title}"`, true);
  if (++S.errors < 3 && !isGuest()) next(true); else syncButtons();
});
addEventListener('pagehide', () => {
  const p = S.play; if (!p?.started) return;
  navigator.sendBeacon('/api/player/scrobble', new Blob([JSON.stringify({ rating_key: p.track.rating_key, play_id: p.id, state: 'stopped', time_ms: Math.round(pos() * 1000), duration_ms: p.track.duration, scrobble: false })], { type: 'application/json' }));
  if (S.user && cur() && !isGuest()) navigator.sendBeacon('/api/playback', new Blob([JSON.stringify(liveState())], { type: 'application/json' }));
});
if ('mediaSession' in navigator) {
  const h = { play: togglePlay, pause: togglePlay, previoustrack: prev, nexttrack: () => next(), seekto: (d) => seekTo(d.seekTime) };
  for (const k in h) try { navigator.mediaSession.setActionHandler(k, h[k]); } catch {}
}
function setVol() { if (S.user) pushLive(); decks.forEach((d) => applyVol(d)); $('vol').value = muted ? 0 : vol; fill($('vol')); setIcon($('mute'), muted || !vol ? 'mute' : 'vol'); }
setVol(); syncButtons();
$('vol').oninput = () => { muted = false; vol = +$('vol').value; store.set('vol', vol); setVol(); };
$('mute').onclick = () => { muted = !muted; setVol(); };
document.addEventListener('keydown', (e) => {
  if (!S.user || document.querySelector('dialog[open]') || e.target.matches('input,select,textarea') || e.metaKey || e.ctrlKey) return;
  if (e.code === 'Space' && !e.target.closest('button')) { e.preventDefault(); togglePlay(); }
  else if (e.key === '/') { e.preventDefault(); $('q').focus(); }
  else if (e.key === 'Escape') { if (!$('ctx').hidden) closeMenu(); else if (!$('wrapped').hidden) closeWrapped(); else if (!$('karaoke').hidden) closeKaraoke(); else panel(null); }
});

/* ---------- filters ---------- */
function badge() {
  const st = S.radio?.stats;
  $('filter-badge').textContent = st ? `${compact(st.passed_count)} / ${compact(st.total_sonic_candidates)}` : 'Filters';
}
$('pop-presets').replaceChildren(...[10000, 50000, 100000, 250000].map((v) => {
  const b = el('button', 'chip', compact(v) + '+'); b.type = 'button'; b.dataset.v = v;
  b.onclick = () => { S.f.min_rating_count = v; changed(); }; return b;
}));
function syncForm() {
  const f = S.f;
  document.querySelectorAll('[data-k]').forEach((i) => { if (i.type === 'checkbox') i.checked = f[i.dataset.k]; else i.value = f[i.dataset.k]; });
  let pi = POP_STEPS.findIndex((v) => v >= f.min_rating_count); $('f-pop').value = pi < 0 ? POP_STEPS.length - 1 : pi;
  $('f-dist').value = S.dist; $('f-recent').value = f.exclude_recent_hours || '';
  $('f-skips-on').checked = f.max_skips != null; $('f-skips').value = f.max_skips ?? S.skips ?? 5;
  labels();
}
function labels() {
  const f = S.f;
  $('o-pop').textContent = compact(f.min_rating_count) + '+';
  $('o-stars').textContent = f.min_stars + '★+';
  $('o-plays').textContent = f.min_plays + '+ plays';
  $('o-dist').textContent = (+S.dist).toFixed(2);
  $('o-space').textContent = f.artist_spacing ? `${f.artist_spacing} track${f.artist_spacing > 1 ? 's' : ''}` : 'Off';
  $('o-skips').textContent = `${$('f-skips').value}+ skips`;
  document.querySelectorAll('#filters .sw').forEach((s) => s.closest('.rule').classList.toggle('off', !s.checked));
  document.querySelectorAll('#filters input[type=range]').forEach(fill);
  const mark = (id, v) => [...$(id).children].forEach((b) => b.classList.toggle('on', b.dataset.v == v));
  mark('f-match', f.match); mark('f-limit', S.limit); mark('pop-presets', f.min_rating_count);
  $('apply').textContent = S.radio ? 'Apply to queue' : 'Done';
}
function changed() {
  saveSoon();
  syncForm(); previewSoon();
}
$('filters').addEventListener('input', (e) => {
  const i = e.target;
  if (i.dataset.k) S.f[i.dataset.k] = i.type === 'checkbox' ? i.checked : +i.value;
  else if (i.id === 'f-pop') S.f.min_rating_count = POP_STEPS[i.value];
  else if (i.id === 'f-dist') S.dist = +i.value;
  else if (i.id === 'f-recent') S.f.exclude_recent_hours = i.value ? +i.value : null;
  else if (i.id === 'f-skips' || i.id === 'f-skips-on') { S.skips = +$('f-skips').value; S.f.max_skips = $('f-skips-on').checked ? S.skips : null; }
  changed();
});
$('f-match').onclick = (e) => { if (e.target.dataset.v) { S.f.match = e.target.dataset.v; changed(); } };
$('f-limit').onclick = (e) => { if (e.target.dataset.v) { S.limit = +e.target.dataset.v; changed(); } };
$('reset').onclick = () => { S.f = { ...S.defaults }; S.dist = S.cfg.max_distance; S.limit = S.cfg.limit; changed(); };
$('apply').onclick = () => { if (S.radio) { regenerate(); panel('qpanel'); } else panel(null); };

let previewCtl;
async function preview() {
  if (!S.f) return;
  previewCtl?.abort(); previewCtl = new AbortController();
  try {
    const r = await api('/radio/generate', req({ preview: true }), { signal: previewCtl.signal });
    const { passed_count: n, total_sonic_candidates: total } = r.stats, sonic = r.mode === 'radio';
    $('meter-text').replaceChildren(el('b', '', n.toLocaleString()), ` / ${total.toLocaleString()} ${sonic ? 'sonic matches' : 'library tracks'} passed filter`);
    $('meter-bar').style.width = (total ? (n / total) * 100 : 0) + '%';
    const low = n < 10;
    $('meter-text').parentElement.classList.toggle('warn', low);
    $('meter-hint').textContent = sonic && !total ? 'No sonic matches here. The radio will fall back to similar artists, moods or genres.'
      : low ? 'Very strict. The radio will loosen these filters automatically.'
      : n < S.limit ? `Strict. You'll get about ${n} tracks before the queue refills.`
      : sonic ? 'Plenty of hits to choose from.' : 'Showing your whole library. Start a station to see its sonic matches.';
  } catch (e) { if (e.name !== 'AbortError') $('meter-hint').textContent = e.message; }
}
const previewSoon = debounce(preview, 200);

