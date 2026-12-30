'use strict';
/* ---------- routing ---------- */
const V = $('view');
let nav = 0;
const go = (href) => { closeKaraoke(); if (innerWidth <= 760) panel(null); if (location.hash === href) route(); else location.hash = href; };
$('go-back').onclick = () => history.back();
$('go-fwd').onclick = () => history.forward();
$('main').addEventListener('scroll', () => $('main').classList.toggle('scrolled', $('main').scrollTop > 20), { passive: true });
addEventListener('hashchange', () => S.user && route());

const ROUTES = { home: vHome, browse: vBrowse, library: vLibrary, radio: vRadio, 'radio-search': vRadioSearch, search: vSearch, artist: vArtist, album: vAlbum,
  playlist: vPlaylist, cat: vCategory, artists: (a) => vIndex('artists'), albums: () => vIndex('albums'),
  tags: vTags, list: vCollection, mix: vMix, stats: vStats, settings: vSettings, shared: vShared, global: vGlobal, join: vJoin };
async function route() {
  const [name, ...args] = location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent);
  const r = ROUTES[name] ? name : 'home', id = ++nav;
  closeMenu();
  document.querySelectorAll('[data-nav]').forEach((a) => a.classList.toggle('on', a.dataset.nav === r.replace('-search', '')));
  document.querySelectorAll('#side-lists a').forEach((a) => a.classList.toggle('on', a.getAttribute('href') === location.hash));
  $('q').placeholder = r.startsWith('radio') ? 'Search for a song or artist to start radio' : innerWidth < 760 ? 'Search music' : 'Search songs, artists, albums, lyrics';
  if (r.endsWith('search')) { if (document.activeElement !== $('q')) $('q').value = args[0] || ''; }
  else if (document.activeElement !== $('q')) $('q').value = '';
  if (!r.endsWith('search') || !V.querySelector('.results')) V.replaceChildren(el('div', 'grid', Array.from({ length: 6 }, () => el('div', 'skel'))));
  if (!r.endsWith('search')) $('main').scrollTop = 0;
  try {
    const out = await ROUTES[r](...args);
    if (id !== nav) return;
    V.replaceChildren(...[out].flat(9).filter(Boolean)); markPlaying();
    V.querySelectorAll('[data-mount]').forEach((n) => n._mount());
  } catch (e) {
    if (id === nav) V.replaceChildren(el('div', 'center', el('h2', '', "Couldn't load this page"), el('p', '', e.message), btn('pill solid', null, 'Try again', route)));
  }
}

/* ---------- building blocks ---------- */
const today = () => new Date();
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const fmtDate = (s, o = { day: 'numeric', month: 'long', year: 'numeric' }) => new Date(s + 'T12:00').toLocaleDateString(undefined, o);
const albumTracks = async (k) => (await api('/album/' + k)).tracks;
const artistTracks = async (k) => (await api('/artist/' + k)).tracks;
const listTracks = async (k) => (await api('/playlist/' + k)).tracks;

function card(href, artEl, title, sub, getTracks, menu) {
  const c = el('a', 'gcard', artEl, el('b', '', title), el('small', '', sub));
  c.href = href;
  if (getTracks) c.append(ctxPlay('fab', href, async () => { try { const ts = await getTracks(); if (isGuest()) return playList(ts, 0, title); setQueue(ts, 0, title, null, href); } catch (e) { toast(e.message, true); } }, `Play ${title}`));
  if (menu) withMenu(c, (at) => groupMenu(at, title, getTracks, { ...menu, ctx: href }));
  return c;
}
const albumExtra = (a) => () => [toggleItem('saved', a, 'Save to Your Library', 'Remove from Your Library', 'plus')];
const artistExtra = (a) => () => [toggleItem('followed', a, 'Follow', 'Unfollow', 'user'), toggleItem('hidden_artists', a, "Don't play this artist", 'Allow this artist again', 'ban')];
const albumCard = (a, sub) => card(`#/album/${a.rating_key}`, art(a.rating_key, a.has_art, 300), a.title, sub ?? [a.year, a.artist].filter(Boolean).join(' · '),
  () => albumTracks(a.rating_key), { seed: a.rating_key, artist: a.artist_key, extra: albumExtra(a) });
const artistCard = (a) => card(`#/artist/${a.rating_key}`, art(a.rating_key, a.has_art, 300, 'round'), a.title, 'Artist', () => artistTracks(a.rating_key), { seed: a.rating_key, extra: artistExtra(a) });
const listCard = (p) => card(`#/playlist/${p.rating_key}`, art(p.rating_key, p.has_art, 300), p.title, plural(p.track_count, 'song'), () => listTracks(p.rating_key), {});

function section(title, body, more) {
  if (!body) return null;
  const slide = (d) => body.scrollBy({ left: d * body.clientWidth * 0.8, behavior: 'smooth' });
  const arrows = body.classList.contains('shelf') && [btn('icon arrow', 'back', '', () => slide(-1), 'Scroll left'), btn('icon arrow', 'fwd', '', () => slide(1), 'Scroll right')];
  return el('div', 'sec', el('div', 'sec-head', el('h2', '', title), el('div', 'sec-tools', arrows, more && link('Show all', more, 'all'))), body);
}
const shelf = (title, items, fn, more) => (items?.length ? section(title, el('div', 'shelf', items.map((x) => fn(x))), more) : null);
const grid = (items, fn) => el('div', 'grid', items.map((x) => fn(x)));
const empty = (t) => el('p', 'empty', t);

const hue = (s) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
const catHref = (kind, name) => `#/cat/${kind}/${encodeURIComponent(name)}`;
function tile(kind, t) {
  const a = link(t.name, catHref(kind, t.name), 'ctile'); a.style.setProperty('--h', hue(t.name)); return a;
}
const tagChips = (kind, names) => names.map((n) => link(n, catHref(kind, n), 'chip'));

function hero(kind, title, meta, artEl, round) {
  const h = el('div', 'hero' + (round ? ' is-round' : ''), el('div', 'hero-art one', artEl),
    el('div', 'hero-text', el('span', 'eyebrow', kind), el('h1', title.length > 28 ? 'long' : '', title), el('p', '', meta)));
  return h;
}
function actions(getTracks, source, o = {}) {
  const list = () => getTracks();
  return el('div', 'actions',
    ctxPlay('big-play', location.hash, () => playList(list(), 0, source), 'Play'),
    btn('pill', 'shuffle', 'Shuffle', () => playList(shuffled(list()), 0, source)),
    o.seed && btn('pill', 'live', 'Start radio', () => startRadio(o.seed)),
    ...(Array.isArray(o.buttons) ? o.buttons : [o.buttons]),
    moreBtn((at) => groupMenu(at, source, async () => list(), o)));
}
function about(title, text, chips) {
  if (!text && !chips.length) return null;
  const p = text && el('p', 'clamp', text);
  if (p) p.onclick = () => p.classList.toggle('clamp');
  return section(title, el('div', 'about', p, el('div', 'chips', chips)));
}

/* Track table. o: { source, album, playlist, limit } */
function trackList(tracks, o = {}) {
  const wrap = el('div', 'tlist' + (o.album ? ' in-album' : '') + (o.plays ? ' has-plays' : ''));
  let shown = o.limit || 100, list = [...tracks];
  const row = (t) => {
    const open = (at) => trackMenu(t, at, { playlist: o.playlist, base: o.base, removed: (x) => { list = list.filter((y) => y !== x); o.changed?.(list); draw(); } });
    const plays = o.plays && el('span', 'c-pop', compact(t.rating_count || 0));
    if (plays) { plays.title = plural(t.rating_count || 0, 'play'); plays.setAttribute('aria-label', plays.title); }
    const r = el('div', 'row',
      el('span', 'n', el('span', 'num', String(o.album ? t.index || list.indexOf(t) + 1 : list.indexOf(t) + 1)), el('span', 'eq', el('i'), el('i'), el('i'))),
      el('div', 't', !o.album && tart(t, 96), el('div', '', el('div', 'tt', t.title),
        (!o.album || t.artist !== t.album_artist) && el('div', 'ta', link(t.artist, artistHref(t)), t.added_by && ` · added by ${t.added_by}`, o.note && ` · ${o.note(t)}`))),
      el('span', 'c-album', !o.album && link(t.album, albumHref(t))),
      plays, likeBtn(t), el('span', 'c-dur', fmt(t.duration / 1000)), moreBtn(open));
    r.dataset.k = t.rating_key; r.tabIndex = 0;
    const play = () => (cur()?.rating_key === t.rating_key ? togglePlay() : playList(list, list.indexOf(t), o.source));
    r.onclick = play; r.onkeydown = (e) => { if (e.key === 'Enter' && e.target === r) play(); };
    r._t = t;
    if (!o.move) makeDraggable(r, '.row', $('main'), (x, before) => {
      const nl = list.filter((y) => y !== x), at = before ? nl.indexOf(before) : (shown < list.length ? shown - 1 : nl.length);
      nl.splice(at, 0, x);
      if (nl.every((y, i) => y === list[i])) return;
      list = nl; o.changed?.(list); draw();
      const here = location.hash || '#/home';
      if (S.ctx === here && cur() && !isGuest()) {
        // Apply the same order to what's coming up in the queue.
        const rank = new Map(nl.map((y, i) => [y.rating_key, i])), now = rank.get(cur().rating_key) ?? -1;
        const up = S.queue.slice(S.idx + 1).filter((y) => rank.has(y.rating_key) && y.rating_key !== x.rating_key);
        const extra = S.queue.slice(S.idx + 1).filter((y) => !rank.has(y.rating_key));
        if (at > now && x.rating_key !== cur().rating_key) up.push(copy(x));
        up.sort((p, q) => rank.get(p.rating_key) - rank.get(q.rating_key));
        S.queue = [...S.queue.slice(0, S.idx + 1), ...up, ...extra]; renderQueue();
      }
      toast(o.fixed || 'Order changed for this session');
    });
    if (o.move) {
      r.classList.add('mv'); r.querySelector('.n').classList.add('grip');
      makeDraggable(r, '.row.mv', $('main'), async (x, before) => {
        const old = list, nl = list.filter((y) => y !== x), at = before ? nl.indexOf(before) : (shown < list.length ? shown - 1 : nl.length);
        nl.splice(at, 0, x);
        if (nl.every((y, i) => y === old[i])) return;
        list = nl; o.changed?.(list); draw();
        try { await o.move(x, nl[at - 1]); } catch (e) { list = old; o.changed?.(list); draw(); toast(e.message, true); }
      });
    }
    return withMenu(r, open);
  };
  wrap.add = (t) => { if (!list.length) { list = [t]; o.changed?.(list); return draw(); } list.push(t); o.changed?.(list); if (list.length <= shown) wrap.insertBefore(row(t), wrap.querySelector('.more-rows')); markPlaying(wrap); };
  const draw = () => {
    const rows = []; let disc = 0; const multi = o.album && list.some((t) => t.disc > 1);
    for (const t of list.slice(0, shown)) {
      if (multi && t.disc !== disc) { disc = t.disc; rows.push(el('h4', 'disc', `Disc ${disc}`)); }
      rows.push(row(t));
    }
    wrap.replaceChildren(...rows);
    if (!list.length) wrap.append(empty(o.empty || 'No songs here yet.'));
    if (list.length > shown) wrap.append(btn('link more-rows', null, o.limit && shown === o.limit ? 'See more' : 'Show more', () => { shown += o.limit ? 50 : 200; draw(); }));
    markPlaying(wrap);
  };
  draw();
  return wrap;
}
function markPlaying(root = document) {
  const k = cur()?.rating_key;
  root.querySelectorAll('.row.cur').forEach((r) => r.classList.remove('cur'));
  if (k) root.querySelectorAll(`.row[data-k="${k}"]`).forEach((r) => r.classList.add('cur'));
  syncButtons();
}

/* ---------- playlists in sidebar ---------- */
const LISTS = { liked: ['Liked Songs', 'heart', 'violet'], recent: ['Recently Played', 'clock', 'amber'], top: ['Most Played', 'fire', 'green'] };
const listArt = (k) => el('div', 'art ' + LISTS[k][2], icon(LISTS[k][1]));
async function loadPlaylists() {
  try { [S.playlists, S.shared] = await Promise.all([api('/playlists'), api('/shared')]); } catch { return; }
  const item = (href, a, t, s) => { const n = el('a', 'recent' + (location.hash === href ? ' on' : ''), a, el('span', '', el('b', '', t), el('small', '', s))); n.href = href; return n; };
  $('side-lists').replaceChildren(item('#/list/liked', listArt('liked'), 'Liked Songs', 'Your favourites'),
    ...S.shared.map((p) => item(`#/shared/${p.id}`, el('div', 'art green', icon('user')), p.title, `Shared · ${plural(p.track_count, 'song')}`)),
    ...S.playlists.filter((p) => !p.is_global).map((p) => item(`#/playlist/${p.rating_key}`, art(p.rating_key, p.has_art, 96), p.title, `${p.smart ? 'Smart · ' : ''}${plural(p.track_count, 'song')}`)),
    ...(S.playlists.some((p) => p.is_global) ? [item('#/global', el('div', 'art amber', icon('lib')), 'Global Playlists', plural(S.playlists.filter((p) => p.is_global).length, 'playlist'))] : []));
}

/* ---------- pages ---------- */
const quick = (href, a, title, sub, fn) => {
  const n = el(fn ? 'button' : 'a', 'quick-card', a, el('span', '', el('b', '', title), sub && el('small', '', sub)));
  if (fn) n.onclick = fn; else n.href = href; return n;
};
const qtile = (c, i) => el('span', 'tile ' + c, icon(i));

function listeningBlock() {
  const people = (L.listening || []).filter((p) => p.id !== S.user?.id);
  if (!people.length) return null;
  const node = section('Listening now', el('div', 'shelf', people.map((p) => {
    const c = el('div', 'gcard', art(p.track.album_key, p.track.has_art, 300), el('b', '', p.name), el('small', '', `${p.track.title} · ${p.track.artist}`));
    return c;
  })));
  node.dataset.listening = '';
  return node;
}
function paintListening() {
  if (!S.user || (location.hash && location.hash !== '#/home' && location.hash !== '#')) return;
  const old = V.querySelector('[data-listening]'), next = listeningBlock();
  if (old && next) old.replaceWith(next);
  else if (old) old.remove();
  else if (next) {
    const jump = [...V.querySelectorAll('.sec h2')].find((h) => h.textContent === 'Jump back in')?.closest('.sec');
    (V.querySelector('.wbanner') || jump || V.firstElementChild)?.before(next);
  }
}

async function vHome() {
  const d = today(), h = d.getHours();
  const [data, sugg] = await Promise.all([api('/home?day=' + iso(d)), api('/suggestions')]);
  const greet = h < 5 ? 'Up late?' : `${h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'}, ${S.user.name}`;
  return [el('h1', '', greet),
    data.moods.length > 0 && el('div', 'chips moods', data.moods.map((m) => link(m.name, catHref('mood', m.name), 'chip big'))),
    el('div', 'quick',
      quick('#/list/liked', qtile('violet', 'heart'), 'Liked Songs', 'Your favourites'),
      quick(null, qtile('green', 'shuffle'), 'Library Hits Shuffle', 'Everyone-knows-this mix', () => startRadio(null)),
      data.recent.slice(0, 6).map((a) => quick(`#/album/${a.rating_key}`, art(a.rating_key, a.has_art, 160), a.title, a.artist))),
    d.getMonth() === 11 && data.recent.length > 0 && !store.get('wrapped.' + S.user.id + '.' + d.getFullYear(), false) && (() => { const b = link('', `#/stats/${d.getFullYear()}/wrapped`, 'wbanner'); b.append(el('span', '', el('small', '', String(d.getFullYear())), el('b', '', 'Your Wrapped is here'), el('span', '', 'See your year in music')), icon('play')); return b; })(),
    listeningBlock(),
    shelf('Jump back in', data.recent, albumCard, '#/list/recent'),
    lazy((n) => api('/mixes?day=' + iso(d)).then((m) => n.replaceWith(shelf('Made for you', m, mixCard) || ''))),
    shelf(`Today in music history · ${d.toLocaleDateString(undefined, { day: 'numeric', month: 'long' })}`, data.on_this_day, (a) => {
      const y = +a.released.slice(0, 4);
      return albumCard(a, `${plural(d.getFullYear() - y, 'year')} ago · ${a.artist}`);
    }),
    shelf('Your albums', S.lists.saved, albumCard, '#/library'),
    data.most_played.length > 0 && section('Your most played', trackList(data.most_played, { source: 'Most Played', limit: 5 }), '#/list/top'),
    shelf('Your top artists', data.top_artists, artistCard),
    shelf('Recently added', data.added, albumCard, '#/albums/added'),
    shelf('Start a station', sugg, stationCard, '#/radio'),
    shelf('From the shelves', data.rediscover, albumCard),
    shelf('Popular artists', data.popular_artists, artistCard, '#/artists')];
}
function stationCard(t) {
  return radioCard(tart(t, 300), t.title, t.artist, t.rating_key);
}
function radioCard(a, title, sub, key) {
  const c = el('button', 'gcard', a, el('b', '', title), el('small', '', sub), el('span', 'fab', icon('live')));
  c.title = `Start Hits Radio from ${title}`; c.onclick = () => startRadio(key); return c;
}
async function vRadioSearch(q) {
  const r = await api('/search?limit=20&q=' + encodeURIComponent(q || ''));
  const lead = r.artists[0] && r.artists[0].title.toLowerCase().startsWith((r.corrected || q || '').toLowerCase()) ? (await artistTracks(r.artists[0].rating_key).catch(() => [])).slice(0, 8) : [];
  const seen = new Set(), tracks = [...lead, ...r.tracks, ...r.lyrics.map((l) => l.track)].filter((t) => !seen.has(t.rating_key) && seen.add(t.rating_key));
  if (!tracks.length && !r.artists.length && !r.albums.length) return el('div', 'results', empty(`No results for "${q}".`));
  const top = r.artists[0], exact = top && top.title.toLowerCase().startsWith((r.corrected || q || '').toLowerCase());
  const artists = shelf('Artist radio', r.artists, (a) => radioCard(art(a.rating_key, a.has_art, 300, 'round'), a.title, 'Artist radio', a.rating_key));
  const out = el('div', 'results', el('h1', 'rs-h', 'Start radio from…'),
    r.corrected && el('p', 'dim', 'Showing results for ', el('b', '', r.corrected)),
    exact && artists,
    tracks.length > 0 && section('Song radio', el('div', '', tracks.slice(0, 12).map((t) => {
      const go_ = () => startRadio(t.rating_key);
      const row = el('div', 'srow', tart(t, 96), el('div', 'info', el('b', '', t.title), el('small', '', `${t.artist} · ${t.album}`)), btn('pill', 'live', 'Start radio', go_));
      row.onclick = go_; row.tabIndex = 0; row.onkeydown = (e) => e.key === 'Enter' && e.target === row && go_();
      return withMenu(row, (at) => trackMenu(t, at));
    }))),
    !exact && artists,
    shelf('Album radio', r.albums, (a) => radioCard(art(a.rating_key, a.has_art, 300), a.title, a.artist, a.rating_key)));
  out.addEventListener('click', () => rememberSearch(q), true);
  return out;
}

const KINDS = { genre: 'Genres', mood: 'Moods', style: 'Styles', decade: 'Decades' };
async function vBrowse() {
  const c = await api('/categories');
  return [el('h1', '', 'Browse'),
    el('div', 'quick',
      quick('#/library/artists', qtile('green', 'user'), 'All artists', 'Everyone in your library'),
      quick('#/library/albums', qtile('violet', 'disc'), 'All albums', 'Sort by date or popularity'),
      quick('#/library/songs', qtile('amber', 'note'), 'All songs', 'Every song in the library')),
    c.indexing && empty('Still indexing moods and styles. Check back in a minute.'),
    ['genre', 'mood', 'decade', 'style'].map((k) => c[k].length > 0 && section(KINDS[k], el('div', 'ctiles', c[k].slice(0, 12).map((t) => tile(k, t))), c[k].length > 12 && `#/tags/${k}`))];
}
function filterBox(ph, fn) {
  const i = el('input', 'field'); i.type = 'search'; i.placeholder = ph; i.setAttribute('aria-label', ph);
  i.oninput = debounce(() => fn(i.value.trim()), 200); return i;
}
async function vTags(kind) {
  const c = await api('/categories'), all = c[kind] || [];
  const box = el('div', 'ctiles', all.map((t) => tile(kind, t)));
  return [el('h1', '', KINDS[kind]), el('div', 'toolbar', filterBox(`Filter ${KINDS[kind].toLowerCase()}`, (q) =>
    box.replaceChildren(...all.filter((t) => t.name.toLowerCase().includes(q.toLowerCase())).map((t) => tile(kind, t))))), box];
}
async function vCategory(kind, name) {
  const c = await api(`/category/${kind}?name=${encodeURIComponent(name)}`);
  const a = el('div', 'art ctile-art', icon('note')); a.style.setProperty('--h', hue(name));
  return [hero(KINDS[kind].slice(0, -1), name, plural(c.track_count, 'song'), a),
    actions(() => c.tracks, name),
    section('Top songs', trackList(c.tracks, { source: name, limit: 10, changed: (l) => (c.tracks = l) })),
    shelf('Artists', c.artists, artistCard),
    c.albums.length > 0 && section('Albums', grid(c.albums, albumCard))];
}
async function vIndex(kind, tabs) {
  const isA = kind === 'albums', isS = kind === 'songs', fn = isA ? albumCard : artistCard;
  let sort = (!tabs && location.hash.split('/')[2]) || 'popular', q = '', offset = 0, seq = 0, list = [];
  const box = el('div', isS ? '' : 'grid'), more = btn('pill', null, 'Load more', () => load(false));
  more.classList.add('loadmore');
  const fetchPage = () => api(`/${kind}?sort=${sort}&q=${encodeURIComponent(q)}&offset=${offset}&limit=60`);
  const count = el('small', 'dim');
  const add = (r) => {
    if (isS) { if (list.add) r.items.forEach((t) => list.add(t)); else { list = trackList(r.items, { source: 'All songs', limit: 1e6, plays: sort === 'popular' }); box.replaceChildren(list); } }
    else box.append(...r.items.map((x) => fn(x)));
    offset += r.items.length; more.hidden = offset >= r.total; count.textContent = plural(r.total, kind.slice(0, -1));
  };
  async function load(reset) {
    const id = ++seq; if (reset) offset = 0;
    try { const r = await fetchPage(); if (id !== seq) return; if (reset) { box.replaceChildren(); list = []; } add(r); } catch (e) { toast(e.message, true); }
  }
  const sel = el('select', 'field'); sel.setAttribute('aria-label', 'Sort');
  for (const [v, l] of [['popular', 'Most popular'], ['name', 'A–Z'], ...(isS ? [['artist', 'Artist A–Z'], ['played', 'My most played']] : []), ...(isA || isS ? [['added', 'Recently added'], ['newest', 'Newest releases'], ['oldest', 'Oldest releases']] : [])]) sel.append(new Option(l, v, false, v === sort));
  sel.onchange = () => { sort = sel.value; load(true); };
  add(await fetchPage());
  const io = new IntersectionObserver((es) => { if (!more.isConnected) return io.disconnect(); if (es[0].isIntersecting && !more.hidden && !more.disabled) { more.disabled = true; load(false).finally(() => (more.disabled = false)); } }, { root: $('main'), rootMargin: '600px' });
  more.dataset.mount = 1; more._mount = () => io.observe(more);
  return [el('h1', '', tabs ? 'Your Library' : isA ? 'Albums' : 'Artists'), tabs, el('div', 'toolbar', filterBox(`Filter ${kind}`, (v) => { q = v; load(true); }), sel, count), box, more];
}

async function vArtist(k) {
  const d = await api('/artist/' + k), a = d.artist;
  const groups = {};
  const label = { Album: 'Albums', Single: 'Singles & EPs', EP: 'Singles & EPs', Compilation: 'Compilations', Live: 'Live albums', Soundtrack: 'Soundtracks' };
  for (const al of d.albums) (groups[label[al.kind] || 'Other releases'] ||= []).push(al);
  return [hero('Artist', a.title, [plural(a.album_count, 'release'), plural(a.track_count, 'song')].join(' · '), art(k, a.has_art, 500), true),
    actions(() => d.tracks, a.title, { seed: k, extra: artistExtra(a), buttons: toggleBtn('followed', a, 'Follow', 'Following') }),
    section('Popular', trackList(d.tracks, { source: a.title, limit: 5, changed: (l) => (d.tracks = l) })),
    ['Albums', 'Singles & EPs', 'Live albums', 'Compilations', 'Soundtracks', 'Other releases'].map((g) => shelf(g, groups[g], (x) => albumCard(x, [x.year, x.kind].filter(Boolean).join(' · ')))),
    shelf('Appears on', d.appears_on, albumCard),
    shelf('Fans also like', d.similar, artistCard),
    about('About', d.summary, [...tagChips('genre', d.genres), ...tagChips('style', d.styles)])];
}
async function vAlbum(k) {
  const d = await api('/album/' + k), a = d.album, ms = d.tracks.reduce((s, t) => s + t.duration, 0);
  return [hero(a.kind, a.title, [link(a.artist, a.artist_key && `#/artist/${a.artist_key}`), ' · ' + [a.year, plural(d.tracks.length, 'song'), longDur(ms)].filter(Boolean).join(' · ')], art(k, a.has_art, 500)),
    actions(() => d.tracks, a.title, { seed: k, artist: a.artist_key, extra: albumExtra(a), buttons: toggleBtn('saved', a, 'Save', 'Saved') }),
    trackList(d.tracks, { source: a.title, album: true, changed: (l) => (d.tracks = l) }),
    el('p', 'dim small', [a.released && (a.released.endsWith('01-01') ? a.year : fmtDate(a.released)), d.label].filter(Boolean).join(' · ')),
    about('About this album', d.summary, [...tagChips('genre', a.genres), ...tagChips('style', d.styles), ...tagChips('mood', d.moods)]),
    shelf(`More by ${a.artist}`, d.more, (x) => albumCard(x, String(x.year || '')))];
}

async function vCollection(k) {
  let ts = await api('/collection/' + k), name = LISTS[k][0];
  return [hero('Collection', name, plural(ts.length, 'song'), listArt(k)), ts.length > 0 && actions(() => ts, name),
    trackList(ts, { source: name, changed: (l) => (ts = l), empty: k === 'liked' ? 'Tap the heart on a song to save it here.' : 'Songs you play will show up here.' })];
}
async function vRadio() {
  const [sugg, live] = await Promise.all([api('/suggestions'), api('/now-playing').catch(() => [])]);
  return [el('h1', '', 'Hits Radio'), el('p', 'dim rs-p', 'Pick a song below, or search above to start a station from any song or artist.'),
    el('div', 'quick',
      quick(null, qtile('green', 'shuffle'), 'Library Hits Shuffle', 'Everyone-knows-this mix', () => startRadio(null)),
      quick(null, qtile('amber', 'live'), 'Use Currently Playing', live[0] ? `${live[0].track.title} · ${live[0].track.artist}` : "You're not playing anything", useLive),
      quick(null, qtile('violet', 'sliders'), 'Tune your filters', 'Choose what counts as a hit', () => panel('drawer'))),
    shelf('Recent stations', S.recent, stationCard),
    section('Start a station', grid(sugg, stationCard))];
}

