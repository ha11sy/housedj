'use strict';
/* Inside the Android app, the native player owns playback so music keeps going in the background. */
if (window.HouseDJNative) (() => {
  const N = window.HouseDJNative;
  const H = { ack: 0, pos: 0, dur: 0, at: 0, playing: false, moving: false, sig: '', flags: '', ready: false, fresh: false, guest: false };
  const send = (cmd, o = {}) => N.send(JSON.stringify({ cmd, ack: ++H.ack, ...o }));
  window.housedj = { open: (u) => N.open(u), focus: () => {} };
  A.mobile ??= 128; A.download ??= 192;
  vol = 1; muted = false;

  const now = () => { const p = H.pos + (H.moving ? (performance.now() - H.at) / 1000 : 0); return H.dur ? Math.min(p, H.dur) : p; };
  const mark = (o) => { Object.assign(H, { pos: now(), at: performance.now() }, o); };
  audio = {
    get currentTime() { return now(); }, get duration() { return H.dur || NaN; }, get paused() { return !H.playing; }, ended: false,
    play() { mark({ playing: true }); send('play'); syncButtons(); return Promise.resolve(); },
    pause() { mark({ playing: false, moving: false }); send('pause'); syncButtons(); pushLive(); },
    removeAttribute() {}, load() {},
  };

  const radioMeta = () => (S.radio ? { ...S.radio, tracks: [] } : null);
  const sig = () => S.queue.map((t) => t.rating_key).join(',') + '|' + S.idx + '|' + S.shuffle;
  const flags = () => S.autoplay + '|' + S.repeat + '|' + isGuest();
  const settings = (reload) => send('settings', { reload: !!reload, a: { ...A, refill_threshold: S.cfg.refill_threshold, scrobble_fraction: S.cfg.scrobble_fraction, scrobble_max_ms: S.cfg.scrobble_max_ms } });
  const pushRadio = () => S.f && send('radio', { r: req() });
  const attach = () => { const t = cur(); S.play = t ? { track: t, offset: 0, transcode: false, started: false, chain: Promise.resolve() } : null; };
  const shown = () => { showCurrent(); S.details = null; if (!$('now').hidden || !$('karaoke').hidden) loadDetails(); };

  const webSave = savePrefs, webRender = renderQueue, webLike = applyLike, webSetQueue = setQueue, webAdopt = adopt, webButtons = syncButtons, webStopAll = stopAll;
  savePrefs = () => { webSave(); pushRadio(); };
  report = () => Promise.resolve();
  wireDecks = endFade = dropPre = prepareNext = () => {};
  refill = async () => {};
  setVol = () => { if (!H.ready) return; send('volume', { v: muted ? 0 : vol }); pushLive(); };
  start = () => audio.play();
  stopCurrent = () => { if (S.play) { S.play = null; mark({ playing: false, moving: false, pos: 0 }); send('stop'); } };
  stopAll = () => { H.ready = false; send('logout'); webStopAll(); };
  $('logout').onclick = async () => {
    try { await api('/auth/logout', {}); send('logout'); H.ready = false; location.replace('/'); } catch (e) { toast(e.message, true); }
  };
  applyLike = (t, v) => { webLike(t, v); send('rate', { key: t.rating_key, v }); };
  setQueue = (...a) => { S.play = null; H.fresh = true; webSetQueue(...a); };
  adopt = (st) => { S.play = null; H.fresh = true; webAdopt(st); };
  playAt = (i, o = {}) => {
    if (i < 0 || i >= S.queue.length) return;
    S.idx = i; attach();
    mark({ pos: o.at || 0, dur: cur().duration / 1000, playing: !o.paused, moving: false });
    if (H.fresh) {
      H.fresh = false; H.sig = sig(); H.flags = flags(); H.guest = isGuest();
      send('load', { local: true, queue: S.queue, idx: i, at: o.at || 0, paused: !!o.paused, source: S.source, ctx: S.ctx, radio: radioMeta(), autoplay: S.autoplay, repeat: S.repeat, guest: H.guest });
    } else { flush(); send('playAt', { idx: i, at: o.at || 0, paused: !!o.paused, skip: !!o.skip }); }
    shown(); renderQueue();
  };
  next = () => { if (guestStop()) return; flush(); send('next'); };
  prev = () => { if (guestStop()) return; flush(); send('prev'); };
  seekTo = (s, force) => { if (!S.play || (!force && guestStop())) return; mark({ pos: s }); send('seek', { at: s }); progress(); pushLive(); };
  setSleep = (v) => {
    S.sleep = v ? { end: v === 'end' } : null; send('sleep', { v }); $('sleep').classList.toggle('on', !!v);
    if (v) toast(v === 'end' ? 'Stopping after this song' : `Stopping in ${v} minutes`);
  };
  setAudio = (k, v) => { A[k] = v; store.set('audio', A); settings(['level', 'quality', 'mobile'].includes(k)); };

  function flush() {
    if (!H.ready || !cur()) return;
    const s = sig(), f = flags();
    if (s === H.sig && f === H.flags) return;
    const o = { autoplay: S.autoplay, repeat: S.repeat, guest: isGuest() };
    if (s !== H.sig) Object.assign(o, { queue: S.queue, idx: S.idx, shuffle: S.shuffle, radio: radioMeta(), order: S.shuffle && S.order ? S.order.map((t) => t.rating_key) : [] });
    H.sig = s; H.flags = f; H.guest = o.guest; send('update', o);
  }
  renderQueue = () => { flush(); webRender(); };
  syncButtons = () => { if (H.ready && cur() && flags() !== H.flags) flush(); webButtons(); };
  const webLive = onLive;
  onLive = (m) => { webLive(m); if (H.guest !== isGuest()) { H.guest = isGuest(); H.flags = flags(); send('guest', { on: H.guest }); } };
  devName = () => (N.casting?.() && N.castName?.()) || 'HouseDJ Android';
  cast = () => N.cast();
  let castOn = false;
  const markCast = () => { const on = !!N.casting?.(); $('cast').classList.toggle('on', on); $('cast-now').classList.toggle('on', on); if (on !== castOn) { castOn = on; pushLive(); } };
  setInterval(markCast, 2000);

  restoreQueue = () => { N.device?.(deviceId()); send('hello', { user: String(S.user.id) }); H.ack = 0; settings(); pushRadio(); };
  window.hdState = (st) => {
    if (!S.user || st.ack < H.ack) return;
    const before = cur(), was = H.playing;
    const first = !H.ready;
    H.ready = true;
    mark({ pos: st.pos, dur: st.dur, playing: st.playing, moving: st.moving });
    if (st.queue) S.queue = st.queue.map((t, i) => (i === st.idx && before && t.rating_key === before.rating_key ? before : t));
    if (st.shuffle && !S.shuffle) S.order = null;
    Object.assign(S, { idx: st.idx, source: st.source, ctx: st.ctx, autoplay: st.autoplay, repeat: st.repeat, shuffle: st.shuffle });
    if (S.shuffle && !S.order) S.order = [];
    S.radio = st.radio ? (S.radio && S.radio.title === st.radio.title && !st.queue ? S.radio : st.radio) : null;
    S.sleep = st.sleep ? S.sleep || {} : null; $('sleep').classList.toggle('on', st.sleep);
    H.sig = sig(); H.flags = flags();
    if (!cur()) { S.play = null; if (before) { $('p-art').replaceChildren(tart(null)); $('p-title').textContent = 'Nothing playing'; $('p-artist').textContent = 'Pick a song to start'; $('p-album').replaceChildren(); } }
    else if (st.active || st.playing) { if (S.play?.track !== cur()) attach(); } else S.play = null;
    if (cur() && cur() !== before) shown();
    if (st.queue || cur() !== before) { badge(); webRender(); }
    else if (was !== st.playing) { webButtons(); pushLive(); }
    progress();
    if (first) continuePlayback();
  };
  window.hdMessage = (m) => toast(m, true);
  window.hdResume = () => { if (S.user) send('sync'); };
  setInterval(() => { if (S.play && H.moving && !document.hidden) progress(); }, 500);

  window.hdBack = () => {
    const d = document.querySelector('dialog[open]');
    if (d) d.close(); else if (!$('ctx').hidden) closeMenu(); else if (!$('acct-menu').hidden) menu(false);
    else if (!$('wrapped').hidden) closeWrapped(); else if (!$('karaoke').hidden) closeKaraoke();
    else if (['drawer', 'now', 'qpanel'].some((id) => !$(id).hidden)) panel(null); else return false;
    return true;
  };

  /* ---------- downloads ---------- */
  document.querySelector('symbol').parentNode.insertAdjacentHTML('beforeend', '<symbol id="i-dl" viewBox="0 0 24 24"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M12 4v11M7 10l5 5 5-5M5 20h14"/></symbol>');
  const dl = () => { const d = JSON.parse(N.downloads()); d.groups ||= []; return d; };
  const saved = () => new Set(dl().groups.flatMap((g) => g.tracks.map((t) => t.rating_key)));
  const size = (b) => (b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB');
  const gid = (ctx, title) => (ctx || 'g-' + title).replace(/^#\//, '').replace(/\//g, '-');
  function download(id, title, ts) {
    if (!ts.length) return toast('No songs here.');
    N.download(id, title || 'Downloads', JSON.stringify(ts.slice(0, 1000).map(copy)));
    toast(`Downloading ${ts.length === 1 ? `"${ts[0].title}"` : plural(Math.min(1000, ts.length), 'song')}`);
  }
  const removeGroup = async (g) => {
    if (!(await confirmBox(`Remove "${g.title}"?`, 'These songs will be removed from this phone.', 'Remove'))) return false;
    N.removeDownload(g.id, ''); toast('Download removed'); return true;
  };
  const webOpen = openMenu;
  let inject = null;
  openMenu = (items, ...a) => { if (inject) { items = [...items]; items.splice(items.indexOf('-') + 1, 0, inject); inject = null; } webOpen(items, ...a); };
  const webTrackMenu = trackMenu, webGroupMenu = groupMenu;
  trackMenu = (t, ...a) => {
    inject = saved().has(t.rating_key)
      ? { label: 'Remove download', icon: 'trash', fn: () => { N.removeDownload('', t.rating_key); toast('Download removed'); if (location.hash.startsWith('#/downloads')) route(); } }
      : { label: 'Download', icon: 'dl', fn: () => download('songs', 'Downloaded songs', [t]) };
    webTrackMenu(t, ...a);
  };
  groupMenu = (at, title, get, o = {}) => {
    const id = gid(o.ctx || location.hash, title), g = dl().groups.find((x) => x.id === id);
    inject = g ? { label: 'Remove download', icon: 'trash', fn: () => removeGroup(g) }
      : { label: 'Download', icon: 'dl', fn: async () => { try { download(id, title, await get()); } catch (e) { toast(e.message, true); } } };
    webGroupMenu(at, title, get, o);
  };
  const webActions = actions;
  actions = (get, source, o) => {
    const id = gid(location.hash, source);
    const b = btn('pill toggle', 'dl', 'Download', async () => {
      const g = dl().groups.find((x) => x.id === id);
      if (g) await removeGroup(g); else download(id, source, await get());
      paint();
    });
    const paint = () => {
      const d = dl(), g = d.groups.find((x) => x.id === id);
      b.setAttribute('aria-pressed', !!g);
      b.lastChild.textContent = !g ? 'Download' : g.tracks.length < g.total ? `${g.tracks.length}/${g.total}` : 'Downloaded';
      clearTimeout(b._t); if (g && g.tracks.length < g.total) b._t = setTimeout(() => b.isConnected && paint(), 1500);
    };
    paint();
    return webActions(get, source, { ...o, buttons: [b, o?.buttons] });
  };

  async function vDownloads(id) {
    const d = dl();
    if (id) {
      const g = d.groups.find((x) => x.id === id);
      if (!g) return [el('h1', '', 'Downloads'), empty('This download is no longer on your phone.')];
      return [hero('Downloaded', g.title, `${g.tracks.length} of ${plural(g.total, 'song')}`, tart(g.tracks[0], 500)),
        el('div', 'actions', ctxPlay('big-play', location.hash, () => playList(g.tracks, 0, g.title), 'Play'),
          btn('pill', 'shuffle', 'Shuffle', () => playList(shuffled(g.tracks), 0, g.title)),
          btn('pill', 'trash', 'Remove', async () => { if (await removeGroup(g)) go('#/downloads'); })),
        trackList(g.tracks, { source: g.title, empty: 'Downloading…' })];
    }
    const status = el('p', 'dim');
    const text = (x) => (x.active ? `Downloading · ${plural(x.pending, 'song')} left · ${size(x.bytes)}` : `${size(x.bytes || 0)} used on this phone` + (x.error ? ' · ' + x.error : ''));
    status.textContent = text(d);
    const watch = lazy(() => { if (!d.active) return; const t = setInterval(() => {
      if (!status.isConnected) return clearInterval(t);
      const x = dl(); status.textContent = text(x); if (!x.active) { clearInterval(t); route(); }
    }, 1500); });
    return [el('h1', '', 'Downloads'), status, watch,
      d.pending > 0 && !d.active && btn('pill', 'refresh', 'Retry downloads', () => { N.retryDownloads(); setTimeout(route, 600); }),
      d.groups.length ? el('div', '', d.groups.map((g) => {
        const r = el('div', 'srow', tart(g.tracks[0], 96), el('div', 'info', el('b', '', g.title), el('small', '', g.tracks.length < g.total ? `${g.tracks.length} of ${g.total} downloaded` : plural(g.total, 'song'))),
          btn('icon', 'trash', '', async () => { if (await removeGroup(g)) route(); }, 'Remove download'));
        r.onclick = () => go('#/downloads/' + encodeURIComponent(g.id)); return r;
      })) : empty('Tap Download on an album or playlist, or use Download in any song\'s ⋯ menu, to listen offline.')];
  }
  ROUTES.downloads = vDownloads;
  const lib = ROUTES.library;
  ROUTES.library = async (...a) => { const out = await lib(...a); [out].flat(9).find((n) => n?.classList?.contains('quick'))?.prepend(quick('#/downloads', qtile('violet', 'dl'), 'Downloads')); return out; };
  const a = el('a', '', 'Downloads'); a.href = '#/downloads'; $('acct-menu').querySelector('a').before(a);
  for (const box of [document.querySelector('.login-card'), $('view-error')]) box.append(el('div', 'actions', btn('link', null, 'Downloads', () => N.offline()), btn('link', null, 'Server address', () => N.server())));

  const webSettings = ROUTES.settings;
  ROUTES.settings = async () => {
    const out = await webSettings(), box = out[1], first = box.querySelector('.setting');
    first.querySelector('b').textContent = 'Wi-Fi quality';
    const pick = (k, t, d) => {
      const s = first.querySelector('select').cloneNode(true); s.value = A[k]; s.onchange = () => setAudio(k, +s.value);
      return el('label', 'setting', el('span', '', el('b', '', t), el('small', '', d)), s);
    };
    first.after(pick('mobile', 'Mobile data quality', 'Used when streaming away from Wi-Fi.'), pick('download', 'Download quality', 'Applies to new downloads.'));
    const flag = (k, t, d, def) => { const c = el('input', 'sw'); c.type = 'checkbox'; c.checked = N.flag(k, def); c.onchange = () => N.setFlag(k, c.checked); return el('label', 'setting', el('span', '', el('b', '', t), el('small', '', d)), c); };
    box.append(flag('likedAuto', 'Keep Liked Songs downloaded', 'Refreshes your favourites for offline listening.', true),
      flag('wifiOnly', 'Download on Wi-Fi only', 'Downloads wait until the phone is on Wi-Fi.', true));
    const eq = JSON.parse(N.eq()), eqBox = el('div', 'settings');
    const saveEq = () => N.setEq(JSON.stringify({ on: eq.on, preset: eq.preset, bands: [...eqBox.querySelectorAll('input')].map((i) => +i.value) }));
    const on = el('input', 'sw'); on.type = 'checkbox'; on.checked = !!eq.on; on.onchange = () => { eq.on = on.checked; saveEq(); };
    eqBox.append(el('label', 'setting', el('span', '', el('b', '', 'Equalizer'), el('small', '', 'Adjust the sound for headphones or the car.')), on));
    const preset = el('select', 'field'); (eq.presets || []).forEach((n, i) => preset.append(new Option(n, i, false, eq.preset === i)));
    preset.onchange = () => { eq.preset = +preset.value; eq.on = on.checked = true; saveEq(); route(); };
    eqBox.append(el('label', 'setting', el('span', '', el('b', '', 'Preset')), preset));
    for (const b of eq.bands || []) {
      const s = el('input'); Object.assign(s, { type: 'range', min: eq.min || -1500, max: eq.max || 1500, step: 50, value: b.level });
      s.onchange = () => { eq.preset = -1; eq.on = on.checked = true; saveEq(); };
      eqBox.append(el('label', 'setting', el('span', '', el('b', '', b.hz >= 1000 ? b.hz / 1000 + ' kHz' : b.hz + ' Hz')), s));
    }
    box.append(eqBox, el('div', 'setting', el('span', '', el('b', '', 'Server address'), el('small', '', N.serverUrl())), btn('pill', null, 'Change', () => N.server())));
    return out;
  };
})();
