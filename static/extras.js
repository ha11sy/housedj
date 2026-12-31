'use strict';
function ctxPlay(cls, ctx, fn, label) {
  const b = btn(cls, 'play', '', (e) => e.preventDefault() || (S.ctx === ctx && cur() ? togglePlay() : fn()), label);
  b.dataset.ctx = ctx; b.dataset.label = label; return b;
}
function lazy(fn) { const n = el('div'); n.dataset.mount = 1; n._mount = () => Promise.resolve(fn(n)).catch(() => n.remove()); return n; }

/* ---------- saved, followed, hidden ---------- */
async function loadLists() { try { S.lists = await api('/me/lists'); } catch {} }
const inList = (l, k) => S.lists[l].some((x) => x.rating_key === k);
const MSG = { saved: ['Saved to Your Library', 'Removed from Your Library'], followed: ['Following', 'Unfollowed'],
  hidden_tracks: ["Won't play this song in radio or mixes", 'Song allowed again'], hidden_artists: ["Won't play this artist in radio or mixes", 'Artist allowed again'] };
async function setList(l, item, on) {
  try { await api('/me/lists', { list: l, key: item.rating_key, on }); } catch (e) { return toast(e.message, true); }
  S.lists[l] = [on && item, ...S.lists[l].filter((x) => x.rating_key !== item.rating_key)].filter(Boolean);
  document.querySelectorAll(`[data-list="${l}"]`).forEach((b) => b._paint());
  toast(MSG[l][on ? 0 : 1]);
  if (on && l.startsWith('hidden') && cur() && !isGuest()) {
    const hit = (t) => (l === 'hidden_tracks' ? t.rating_key : t.artist_key) === item.rating_key;
    if (S.radio || S.autoplay || S.ctx.startsWith('#/mix/')) S.queue = S.queue.filter((t, i) => i <= S.idx || !hit(t));
    renderQueue(); if (hit(cur()) && !isGuest()) next();
  }
  if (/^#\/(library|settings)/.test(location.hash)) route();
}
const toggleItem = (l, item, off, on, ic) => ({ label: inList(l, item.rating_key) ? on : off, icon: ic, fn: () => setList(l, item, !inList(l, item.rating_key)) });
function toggleBtn(l, item, off, on) {
  const b = btn('pill toggle', null, off, () => setList(l, item, !inList(l, item.rating_key)));
  b.dataset.list = l;
  b._paint = () => { const v = inList(l, item.rating_key); b.lastChild.textContent = v ? on : off; b.setAttribute('aria-pressed', v); };
  b._paint(); return b;
}

/* ---------- mixes ---------- */
function mosaic(m, size = 200) {
  const d = el('div', 'art mosaic' + (m.id === 'weekly' ? ' weekly' : ''), m.covers.map((k) => art(k, true, size)), el('span', '', m.title));
  return d;
}
const mixTracks = async (id) => (await api(`/mix/${id}?day=${iso(today())}`)).tracks;
const mixCard = (m) => card(`#/mix/${m.id}`, mosaic(m), m.title, m.subtitle, () => mixTracks(m.id), {});
async function vMix(id) {
  const m = await api(`/mix/${id}?day=${iso(today())}`);
  return [hero(id === 'weekly' ? 'Updated weekly' : 'Updated daily', m.title, m.subtitle, mosaic(m, 300)),
    actions(() => m.tracks, m.title, { buttons: btn('pill', 'save', 'Save as playlist', () => newPlaylist(m.tracks.map((t) => t.rating_key), m.title)) }),
    trackList(m.tracks, { source: m.title, changed: (l) => (m.tracks = l) })];
}

/* ---------- library & playlists ---------- */
async function vLibrary(tab = '') {
  const tabs = (on) => el('div', 'toolbar', [['', 'Overview'], ['artists', 'Artists'], ['albums', 'Albums'], ['songs', 'Songs']].map(([k, l]) => link(l, '#/library' + (k && '/' + k), 'chip big' + (k === on ? ' on' : ''))));
  if (['artists', 'albums', 'songs'].includes(tab)) return vIndex(tab, tabs(tab));
  await loadPlaylists();
  const personal = S.lists.followed.length || S.lists.saved.length || S.shared.length || S.playlists.some((p) => p.track_count);
  if (!personal) {
    const page = await vIndex('artists', tabs('artists'));
    page.splice(2, 0, el('p', 'dim', 'Nothing is saved to your library yet, so this shows the artists in your music library. Overview will fill in after you like songs, save albums, or make a playlist.'));
    return page;
  }
  return [el('h1', '', 'Your Library'), tabs(''),
    el('div', 'quick', Object.keys(LISTS).map((k) => quick(`#/list/${k}`, qtile(LISTS[k][2], LISTS[k][1]), LISTS[k][0])),
      quick('#/stats', qtile('green', 'chart'), 'Listening stats')),
    shelf('Followed artists', S.lists.followed, artistCard),
    shelf('Saved albums', S.lists.saved, albumCard),
    section('Shared playlists', el('div', '', S.shared.length ? grid(S.shared, (p) => card(`#/shared/${p.id}`, el('div', 'art green', icon('user')), p.title, p.members.map((m) => m.name).join(', '))) : empty('Build a playlist together with other listeners.'),
      btn('pill', 'plus', 'New shared playlist', () => newShared([])))),
    section('My Playlists', S.playlists.some((p) => !p.is_global) ? grid(S.playlists.filter((p) => !p.is_global), listCard) : empty('No playlists yet. Use the ⋯ menu on any song to create one.')),
    shelf('Global Playlists', S.playlists.filter((p) => p.is_global), listCard, '#/global')];
}
async function vGlobal() {
  await loadPlaylists();
  const g = S.playlists.filter((p) => p.is_global);
  return [el('h1', '', 'Global Playlists'), el('p', 'dim', 'Playlists everyone on HouseDJ can play.'), g.length ? grid(g, listCard) : empty('No global playlists yet.')];
}
function modal(title, body, ok, danger) {
  return new Promise((res) => {
    const d = el('dialog'), f = el('form', '', el('h3', '', title), body,
      el('div', '', el('button', 'pill solid' + (danger ? ' red' : ''), ok), el('button', 'link', 'Cancel')));
    f.method = 'dialog'; f.querySelector('.solid').value = 'ok'; f.querySelector('.link').value = 'no';
    d.append(f); document.body.append(d); d.onclose = () => { d.remove(); res(d.returnValue === 'ok'); }; d.showModal();
  });
}
const confirmBox = (title, text, ok) => modal(title, el('p', 'dim', text), ok, true);

async function vPlaylist(k) {
  let { playlist: p, tracks } = await api('/playlist/' + k);
  const edit = !p.smart && !p.readonly;
  const tl = trackList(tracks, { source: p.title, playlist: edit ? k : null, changed: (l) => (tracks = l), fixed: 'Plex fixes the order of smart playlists, so this order applies to your queue only.',
    move: edit && ((t, after) => api(`/playlist/${k}/move`, { item_id: t.item_id, after: after?.item_id || null })) });
  const pub = p.can_publish && { label: p.is_global ? 'Move to My Playlists' : 'Make global for everyone', icon: 'lib', fn: async () => {
    try { await api(`/playlist/${k}/global`, { on: !p.is_global }); toast(p.is_global ? 'Moved to My Playlists' : 'Everyone can now play this playlist'); loadPlaylists(); route(); } catch (err) { toast(err.message, true); } } };
  const extra = () => [pub, ...(edit ? ['-',
    { label: 'Rename', icon: 'edit', fn: async () => { const title = await askName('Rename playlist', p.title, 'Save'); if (!title) return; try { await api(`/playlist/${k}/rename`, { title }); loadPlaylists(); route(); } catch (e) { toast(e.message, true); } } },
    { label: 'Delete playlist', icon: 'trash', danger: true, fn: async () => { if (!(await confirmBox(`Delete "${p.title}"?`, 'This permanently deletes the playlist from Plex.', 'Delete'))) return; try { await api(`/playlist/${k}/delete`, {}); loadPlaylists(); go('#/library'); } catch (e) { toast(e.message, true); } } }] : [])];
  const recs = el('div');
  const loadRecs = async (salt = '') => {
    recs.replaceChildren(empty('Finding songs…'));
    try {
      const ts = await api(`/playlist/${k}/suggest?salt=${salt}`);
      recs.replaceChildren(...ts.map((t) => {
        const add = btn('pill', 'plus', 'Add', async () => {
          add.disabled = true;
          try { await api(`/playlist/${k}/add`, { rating_keys: [t.rating_key] }); const fresh = await listTracks(k); const n = fresh.find((x) => x.rating_key === t.rating_key); if (n) tl.add(n); row.remove(); loadPlaylists(); }
          catch (e) { add.disabled = false; toast(e.message, true); }
        });
        const row = el('div', 'srow', tart(t, 96), el('div', 'info', el('b', '', t.title), el('small', '', t.artist)), add);
        row.onclick = () => playList(ts, ts.indexOf(t), 'Recommended', 'recs'); return row;
      }), btn('pill', 'refresh', 'Refresh', () => loadRecs(String(Date.now()))));
    } catch (e) { recs.replaceChildren(empty(e.message)); }
  };
  return [hero(p.is_global ? 'Global playlist' : p.smart ? 'Smart playlist' : 'Playlist', p.title, [plural(p.track_count, 'song'), p.duration && longDur(p.duration)].filter(Boolean).join(' · '), art(k, p.has_art, 500)),
    actions(() => tracks, p.title, { extra }),
    tracks.length >= 1000 && p.track_count > tracks.length && el('p', 'dim small', `Showing the first ${tracks.length.toLocaleString()} songs.`),
    edit && tracks.length > 1 && el('p', 'dim small', innerWidth > 760 ? 'Drag songs to reorder.' : 'Drag a song by its number to reorder.'),
    tl, edit && tracks.length > 0 && section('Recommended for this playlist', el('div', '', recs, lazy(() => loadRecs())))];
}

async function pickPeople(title, exclude = [], withName) {
  const people = (await api('/people')).filter((p) => !exclude.includes(p.id));
  const name = el('input'); name.placeholder = 'Playlist name'; name.value = 'Our playlist'; name.maxLength = 120; name.setAttribute('aria-label', 'Playlist name');
  const boxes = people.map((p) => { const c = el('input'); c.type = 'checkbox'; c.value = p.id; return el('label', 'check', c, p.name); });
  const ok = await modal(title, [withName && name, el('p', 'dim', 'Who can add and remove songs?'),
    boxes.length ? el('div', 'checks', boxes) : empty('Nobody else has signed in to this app yet. You can invite them after they do.')], withName ? 'Create' : 'Invite');
  return ok && { title: name.value.trim() || 'Our playlist', members: boxes.map((b) => b.firstChild).filter((c) => c.checked).map((c) => c.value) };
}
async function newShared(keys) {
  try {
    const r = await pickPeople('New shared playlist', [], true); if (!r) return;
    const { id } = await api('/shared', { ...r, rating_keys: keys.slice(0, 1000) });
    loadPlaylists(); go('#/shared/' + id);
  } catch (e) { toast(e.message, true); }
}
async function vJoin(token) {
  try {
    const { id } = await api('/shared/join/' + encodeURIComponent(token), {});
    await loadPlaylists();
    toast('You joined the shared playlist');
    go('#/shared/' + id);
    return [];
  } catch (e) { return [el('h1', '', 'Invite'), el('p', 'dim', e.message)]; }
}
async function vShared(id) {
  let { playlist: p, tracks } = await api('/shared/' + id);
  const leave = async () => {
    if (!(await confirmBox(p.mine ? `Delete "${p.title}"?` : `Leave "${p.title}"?`, p.mine ? 'Everyone will lose this playlist.' : "You'll need a new invite to rejoin.", p.mine ? 'Delete' : 'Leave'))) return;
    await api(`/shared/${id}/leave`, {}); loadPlaylists(); go('#/library');
  };
  const copyLink = async () => {
    try { const { token } = await api(`/shared/${id}/link`, {}); await navigator.clipboard.writeText(`${location.origin}/#/join/${token}`); toast('Invite link copied. It works for 7 days.'); }
    catch (e) { toast(e.message, true); }
  };
  const invite = async () => { const r = await pickPeople('Invite people', p.members.map((m) => m.id)); if (r?.members.length) { await api(`/shared/${id}/invite`, { members: r.members }); route(); } };
  return [hero('Shared playlist', p.title, p.members.map((m) => m.name).join(', '), el('div', 'art green', icon('user'))),
    actions(() => tracks, p.title, { buttons: p.mine && [btn('pill', 'plus', 'Invite', invite), btn('pill', null, 'Copy invite link', copyLink)], extra: () => ['-', { label: p.mine ? 'Delete playlist' : 'Leave playlist', icon: 'trash', danger: true, fn: leave }] }),
    trackList(tracks, { source: p.title, playlist: id, base: '/shared/' + id, changed: (l) => (tracks = l), empty: 'Add songs from the ⋯ menu with Add to playlist.' })];
}

/* ---------- settings ---------- */
function setAudio(k, v) {
  A[k] = v; store.set('audio', A); dropPre();
  if (k === 'level' || k === 'quality') { if (S.play) playAt(S.idx, { at: pos(), paused: audio.paused }); }
}
async function vSettings() {
  await loadLists();
  const row = (t, d, c) => el('label', 'setting', el('span', '', el('b', '', t), el('small', '', d)), c);
  const sw = (k) => { const c = el('input', 'sw'); c.type = 'checkbox'; c.checked = A[k]; c.onchange = () => setAudio(k, c.checked); return c; };
  const q = el('select', 'field');
  for (const [v, l] of [[0, 'Original'], [320, 'High · 320 kbps'], [192, 'Normal · 192 kbps'], [128, 'Data saver · 128 kbps'], [96, 'Low · 96 kbps']]) q.append(new Option(l, v, false, +A.quality === v));
  q.onchange = () => setAudio('quality', +q.value);
  const cf = el('input'), out = el('output', '', A.crossfade ? A.crossfade + 's' : 'Off');
  Object.assign(cf, { type: 'range', min: 0, max: 12, step: 1, value: A.crossfade }); fill(cf);
  cf.oninput = () => { fill(cf); out.textContent = +cf.value ? cf.value + 's' : 'Off'; }; cf.onchange = () => setAudio('crossfade', +cf.value);
  const hid = (l, x, a, name) => el('div', 'srow', a, el('div', 'info', el('b', '', name)), btn('pill', null, 'Allow', () => setList(l, x, false)));
  const hidden = [...S.lists.hidden_artists.map((a) => hid('hidden_artists', a, art(a.rating_key, a.has_art, 96, 'round'), a.title)),
    ...S.lists.hidden_tracks.map((t) => hid('hidden_tracks', t, tart(t, 96), `${t.title} · ${t.artist}`))];
  return [el('h1', '', 'Settings'), el('div', 'settings',
    row('Streaming quality', 'Lower quality uses less data on this device.', q),
    row('Crossfade', 'Fade each song softly into the next.', el('span', 'cf', cf, out)),
    row('Gapless playback', 'Preload the next song to avoid pauses.', sw('gapless')),
    row('Volume levelling', 'Even out loud and quiet songs.', sw('level')),
    row('Show what I\'m playing', 'Other listeners on this server can see your current song on Home.', (() => { const c = el('input', 'sw'); c.type = 'checkbox'; c.checked = S.share !== false; c.onchange = async () => { try { await api('/listening', { share: c.checked }); S.share = c.checked; } catch (e) { c.checked = !c.checked; toast(e.message, true); } }; return c; })()),
    appsSection(),
    section('Hidden music', hidden.length ? el('div', '', hidden) : empty("Nothing hidden. Use Don't play this in any song's ⋯ menu.")))];
}

function appsSection() {
  const box = el('div');
  const NAMES = { '.apk': ['HouseDJ for Android', 'Offline downloads, lock screen controls and Android Auto.'], '.exe': ['HouseDJ for Windows', 'Desktop app with tray controls and media keys.'], '.streamDeckPlugin': ['Stream Deck plugin', 'Open the file to install, then link it with a code.'] };
  const draw = async () => {
    const [files, links] = await Promise.all([api('/downloads'), api('/remote/links')]);
    const row = (t, d, c) => el('div', 'setting', el('span', '', el('b', '', t), el('small', '', d)), c);
    const out = el('b', 'code');
    const get = btn('pill', null, 'Get code', async () => {
      try { out.textContent = (await api('/remote/code', {})).code; get.hidden = true; const n = links.length;
        const poll = setInterval(async () => { if (!box.isConnected) return clearInterval(poll); if ((await api('/remote/links')).length !== n) { clearInterval(poll); toast('Stream Deck linked'); draw(); } }, 3000);
      } catch (err) { toast(err.message, true); }
    });
    box.replaceChildren(...files.filter(() => !window.HouseDJNative).map((f) => {
      const [t, d] = Object.entries(NAMES).find(([x]) => f.endsWith(x))?.[1] || [f, ''];
      const a = link('Download', '/api/downloads/' + encodeURIComponent(f), 'pill'); a.download = f; return row(t, d, a);
    }), row('Link a Stream Deck', 'Enter this code in any HouseDJ key. Codes last 10 minutes.', el('span', '', out, get)),
    ...links.map((l) => row(l.name, 'Linked ' + new Date(l.created * 1000).toLocaleDateString(), btn('pill', null, 'Unlink', async () => { await api(`/remote/links/${l.id}/delete`, {}); draw(); }))));
  };
  box.dataset.mount = 1; box._mount = () => draw().catch(() => {});
  return section('Apps & Stream Deck', box);
}

/* ---------- search ---------- */
const searchBase = () => (location.hash.startsWith('#/radio') ? '#/radio-search/' : '#/search/');
const rkey = () => 'searches.' + S.user.id;
function rememberSearch(q) { if (q) store.set(rkey(), [q, ...store.get(rkey(), []).filter((x) => x.toLowerCase() !== q.toLowerCase())].slice(0, 8)); }
function recentSearches() {
  const r = store.get(rkey(), []), box = $('recent-q');
  if (!r.length || $('q').value) return (box.hidden = true);
  box.replaceChildren(el('div', 'ctx-head', 'Recent searches'), ...r.map((q) => {
    const b = el('button', 'rq', icon('clock'), el('span', '', q)); b.onmousedown = (e) => e.preventDefault();
    b.onclick = () => { $('q').value = q; box.hidden = true; go(searchBase() + encodeURIComponent(q)); }; return b;
  }), btn('link rq', null, 'Clear recent searches', () => { store.set(rkey(), []); box.hidden = true; }));
  box.hidden = false;
}
async function vSearch(q) {
  const r = await api('/search?limit=30&q=' + encodeURIComponent(q || ''));
  if (!r.tracks.length && !r.artists.length && !r.albums.length && !r.lyrics.length) return el('div', 'results', empty(`No results for "${q}".`));
  const top = r.artists[0], exact = top && top.title.toLowerCase().startsWith((r.corrected || q || '').toLowerCase());
  const lines = new Map(r.lyrics.map((l) => [l.track.rating_key, l.line]));
  const out = el('div', 'results',
    r.corrected && el('p', 'dim', 'Showing results for ', el('b', '', r.corrected)),
    exact && shelf('Artists', r.artists, artistCard),
    r.tracks.length > 0 && section('Songs', trackList(r.tracks, { source: `Search: ${q}`, limit: 8 })),
    r.lyrics.length > 0 && section('Found in lyrics', trackList(r.lyrics.map((l) => l.track), { source: `Search: ${q}`, note: (t) => `“${lines.get(t.rating_key)}”` })),
    !exact && shelf('Artists', r.artists, artistCard),
    shelf('Albums', r.albums, albumCard));
  out.addEventListener('click', () => rememberSearch(q), true);
  return out;
}
$('q').addEventListener('focus', recentSearches);
$('q').addEventListener('blur', () => setTimeout(() => ($('recent-q').hidden = true), 200));
$('q').addEventListener('keydown', (e) => { if (e.key === 'Enter') rememberSearch($('q').value.trim()); });
$('q').addEventListener('input', recentSearches);
$('q').addEventListener('input', debounce(() => {
  const q = $('q').value.trim(), inSearch = location.hash.startsWith(searchBase());
  if (!q) return inSearch && history.back();
  const h = searchBase() + encodeURIComponent(q);
  if (inSearch) { history.replaceState(null, '', h); route(); } else location.hash = h;
}, 250));
