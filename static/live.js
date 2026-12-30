'use strict';
const L = { ws: null, id: null, devices: [], rooms: [], room: null, at: 0, retry: 0, synced: false };
function deviceId() {
  let id = store.get('device');
  if (!id) { id = Math.random().toString(36).slice(2) + Date.now().toString(36); store.set('device', id); }
  return id;
}
const isGuest = () => !!L.room && !L.room.host;
function devName() {
  if (window.housedj) return 'HouseDJ desktop';
  const u = navigator.userAgent;
  const os = /Android/.test(u) ? 'Android' : /iPhone|iPad/.test(u) ? 'iPhone' : /Windows/.test(u) ? 'Windows' : /Mac/.test(u) ? 'Mac' : 'Linux';
  const br = /Edg\//.test(u) ? 'Edge' : /Firefox/.test(u) ? 'Firefox' : /Chrome/.test(u) ? 'Chrome' : /Safari/.test(u) ? 'Safari' : 'Browser';
  return `${br} on ${os}`;
}
const sendLive = (m) => L.ws?.readyState === 1 && L.ws.send(JSON.stringify(m));
function liveState() {
  const from = Math.max(0, S.idx - 10);
  return { queue: cur() ? S.queue.slice(from, from + 200) : [], idx: Math.max(0, S.idx - from), pos: pos(), playing: isPlaying(), source: S.source, volume: muted ? 0 : vol, shuffle: S.shuffle,
    repeat: S.repeat, autoplay: S.autoplay, ctx: S.ctx, radio: S.radio && { ...S.radio, tracks: [] }, id: deviceId(), device: devName() };
}
const pushLive = debounce(() => { sendLive({ type: 'state', state: liveState() }); savePlayback(); }, 250);
const savePlayback = debounce(() => {
  if (!L.synced || !S.user || !cur() || isGuest()) return;
  store.set('playback.at', Date.now() / 1000);
  api('/playback', liveState()).then((r) => r.at && store.set('playback.at', r.at)).catch(() => {});
}, 1500);
async function continuePlayback() {
  if (!S.user || isGuest()) { L.synced = true; return; }
  try {
    const remote = await api('/playback');
    const mine = deviceId();
    if (remote?.queue?.[remote.idx] && remote.id !== mine && (remote.at || 0) > store.get('playback.at', 0) && !isPlaying()) {
      adopt({ ...remote, playing: false });
      if (remote.device) toast(`Continuing from ${remote.device}`);
    }
  } catch {}
  L.synced = true;
  savePlayback();
}
setInterval(() => isPlaying() && pushLive(), 10000);

function connectLive() {
  if (L.ws || !S.user) return;
  const ws = (L.ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/live?name=${encodeURIComponent(devName())}`));
  ws.onmessage = (e) => onLive(JSON.parse(e.data));
  ws.onclose = () => { if (L.ws !== ws) return; L.ws = null; L.room = null; L.devices = []; paintLive(); if (S.user) L.retry = setTimeout(connectLive, 4000); };
}
function dropLive() { clearTimeout(L.retry); const ws = L.ws; L.ws = null; L.room = null; ws?.close(); }

function adopt(st) {
  if (!st.queue?.length) return;
  stopCurrent(); S.gen++;
  Object.assign(S, { queue: st.queue.map(copy), idx: -1, source: st.source || 'Queue', ctx: st.ctx || '', radio: st.radio || null, autoplay: !!st.autoplay, shuffle: !!st.shuffle, refilling: false, repeat: st.repeat || 'off' });
  if (S.shuffle) S.order = [];
  badge(); playAt(st.idx, { at: st.pos, paused: !st.playing });
}
function follow(st) {
  const t = st.queue?.[st.idx]; if (!t) return;
  if (!S.play || cur()?.rating_key !== t.rating_key) return adopt(L.held ? { ...st, playing: false } : st);
  const keep = cur();
  S.queue = st.queue.map((x, i) => (i === st.idx ? keep : copy(x))); S.idx = st.idx; renderQueue();
  if (Math.abs(pos() - st.pos) > 2.5) seekTo(st.pos, true);
  if (st.playing && audio.paused && !L.held) start(audio);
  if (!st.playing && !audio.paused) audio.pause();
}
function resyncRoom() {
  L.held = false; const st = { ...L.room.state };
  if (st.playing) st.pos += (Date.now() - L.at) / 1000;
  follow(st);
}
function onLive(m) {
  if (m.type === 'hello') { L.id = m.id; pushLive(); }
  else if (m.type === 'devices') L.devices = m.devices;
  else if (m.type === 'rooms') L.rooms = m.rooms;
  else if (m.type === 'cmd') ({ toggle: togglePlay, next: () => next(), prev, pause: () => { if (isPlaying()) toast('Paused because playback started on another device'); audio.pause(); },
    yield: () => { audio.pause(); window.HouseDJNative?.yieldCast?.(); },
    volume: () => { vol = Math.max(0, Math.min(1, Math.round(((muted ? 0 : vol) * 100 + (+m.value || 0))) / 100)); muted = false; store.set('vol', vol); setVol(); },
    mute: () => $('mute').click(), shuffle: () => $('shuf').click() })[m.cmd]?.();
  else if (m.type === 'rated') { const t = S.queue.find((x) => x.rating_key === m.key); if (t) applyLike(t, m.rating); }
  else if (m.type === 'load') { adopt(m.state); toast('Playback moved to this device'); }
  else if (m.type === 'add') { enqueue([m.track], false); toast(`${m.by} added "${m.track.title}"`); }
  else if (m.type === 'room') { if (!L.room) L.held = false; L.room = m; L.at = Date.now(); if (!m.host) follow(m.state); }
  else if (m.type === 'room_closed') { if (isGuest()) { audio.pause(); toast('Listening session ended'); } L.room = null; }
  else if (m.type === 'listening') { L.listening = m.people; if (location.hash === '#/home' || !location.hash) route(); }
  paintLive();
}
function paintLive() {
  $('devices').classList.toggle('on', !!L.room || L.devices.some((d) => d.id !== L.id && d.playing));
  const other = L.devices.find((d) => d.id !== L.id && d.playing && d.track);
  const away = $('elsewhere');
  away.hidden = !other || isPlaying() || isGuest();
  if (!away.hidden) away.replaceChildren(icon('devices'), el('span', '', `Playing on ${other.name}`, el('small', '', [other.track.title, other.track.artist].filter(Boolean).join(' · '))),
    btn('pill solid', null, 'Play here', () => sendLive({ type: 'transfer', from: other.id, to: L.id })));
  const b = $('room-bar'); b.hidden = !L.room;
  if (L.room) b.replaceChildren(icon('user'), el('span', '', `${L.room.host ? "You're hosting" : `Listening with ${L.room.host_name}`} · ${L.room.members.join(', ')}`),
    btn('link', null, L.room.host ? 'End' : 'Leave', () => sendLive({ type: 'leave' })));
}
$('devices').onclick = () => {
  const others = L.devices.filter((d) => d.id !== L.id);
  openMenu([
    ...others.map((d) => ({ label: d.name + (d.track ? ` · ${d.track.title}` : ''), icon: 'devices', sub: () => [
      cur() && { label: 'Play on that device', icon: 'play', fn: () => { sendLive({ type: 'state', state: liveState() }); sendLive({ type: 'transfer', to: d.id }); } },
      d.track && { label: 'Move playback here', icon: 'back', fn: () => sendLive({ type: 'transfer', from: d.id, to: L.id }) },
      d.track && { label: d.playing ? 'Pause' : 'Resume', icon: d.playing ? 'pause' : 'play', fn: () => sendLive({ type: 'cmd', to: d.id, cmd: 'toggle' }) },
      d.track && { label: 'Next song', icon: 'next', fn: () => sendLive({ type: 'cmd', to: d.id, cmd: 'next' }) },
      d.track && { label: 'Previous song', icon: 'prev', fn: () => sendLive({ type: 'cmd', to: d.id, cmd: 'prev' }) }] })),
    !others.length && { label: 'No other devices open', icon: 'devices', fn: () => toast('Open this app on another device and sign in to see it here.') },
    { label: 'Cast…', icon: 'cast', fn: cast },
    '-',
    L.room ? { label: L.room.host ? 'End listening session' : 'Leave listening session', icon: 'close', fn: () => sendLive({ type: 'leave' }) }
      : { label: 'Start listening together', icon: 'user', fn: () => { if (!cur()) return toast('Play something first.'); sendLive({ type: 'state', state: liveState() }); sendLive({ type: 'host' }); } },
    ...L.rooms.filter((r) => r.id !== L.room?.id).map((r) => ({ label: `Join ${r.host} (${r.count} listening)`, icon: 'user', fn: () => sendLive({ type: 'join', room: r.id }) })),
  ], $('devices'), 'Devices & listening together');
};
async function cast() {
  try { if (!audio.remote) throw 0; await audio.remote.prompt(); }
  catch (e) { if (e?.name !== 'AbortError') modal('Casting', el('p', 'dim', "Your browser didn't offer a cast device here. In Chrome, use the ⋮ menu → Cast, save and share → Cast to send this tab to a Chromecast or speaker."), 'OK'); }
}
$('m-devices').onclick = (e) => { e.stopPropagation(); menu(false); $('devices').onclick(); };
$('cast').onclick = $('cast-now').onclick = () => cast();
