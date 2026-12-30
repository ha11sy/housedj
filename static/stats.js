'use strict';
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const hourName = (h) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric' });
const peak = (a) => a.indexOf(Math.max(...a));
const num = (n) => n.toLocaleString();

function bars(vals, labels) {
  const max = Math.max(1, ...vals);
  return el('div', 'bars', vals.map((v, i) => { const b = el('div', '', el('i'), el('small', '', labels[i])); b.firstChild.style.height = (v / max) * 100 + '%'; b.title = `${labels[i] || i}: ${v}`; return b; }));
}
const rankList = (items) => el('ol', 'rank', items.map((x) => el('li', '', el('span', '', x.name), el('small', '', plural(x.plays, 'play')))));

async function vStats(period = '30d', open) {
  const s = await api(`/stats?period=${period}&tz=${-new Date().getTimezoneOffset()}`);
  const label = s.periods.find((p) => p.id === period)?.label || period;
  const head = [el('h1', '', 'Listening stats'),
    el('div', 'toolbar', s.periods.map((p) => link(p.label, '#/stats/' + p.id, 'chip big' + (p.id === period ? ' on' : '')))),
    s.since && el('p', 'dim small', `Plex history for your account starts ${fmtDate(s.since)}.`)];
  if (!s.plays) return [...head, empty('No plays recorded in this period.')];
  const tileS = (v, l) => el('div', 'stat', el('b', '', num(v)), el('small', '', l));
  const tracks = s.top_tracks.map((x) => x.track), plays = new Map(s.top_tracks.map((x) => [x.track.rating_key, x.plays]));
  const banner = el('button', 'wbanner', el('span', '', el('small', '', label), el('b', '', 'Your Wrapped'), el('span', '', 'Tap to relive your listening')), icon('play'));
  banner.onclick = () => openWrapped(s, label);
  return [...head, banner, open === 'wrapped' && lazy(() => { history.replaceState(null, '', '#/stats/' + period); V.querySelectorAll('[data-ctx]').forEach((b) => (b.dataset.ctx = location.hash)); syncButtons(); openWrapped(s, label); }),
    el('div', 'stats', tileS(s.minutes, 'Minutes listened'), tileS(s.plays, 'Plays'), tileS(s.unique_tracks, 'Different songs'), tileS(s.unique_artists, 'Artists'), tileS(s.streak, 'Longest streak (days)')),
    section('Top songs', el('div', '', actions(() => tracks, `Top songs · ${label}`), trackList(tracks, { source: `Top songs · ${label}`, limit: 10, note: (t) => plural(plays.get(t.rating_key), 'play') }))),
    shelf('Top artists', s.top_artists, (a) => card(`#/artist/${a.key}`, art(a.key, a.has_art, 300, 'round'), a.name, plural(a.plays, 'play'))),
    shelf('Top albums', s.top_albums, (a) => albumCard(a.album, `${plural(a.plays, 'play')} · ${a.album.artist}`)),
    el('div', 'cols', s.genres.length && section('Top genres', rankList(s.genres)), s.moods.length && section('Top moods', rankList(s.moods)), s.decades.length && section('Top decades', rankList(s.decades))),
    section('When you listen', el('div', 'cols', bars(s.hours, s.hours.map((_, h) => (h % 6 === 0 ? hourName(h) : '')), bars(s.weekdays, DAYS.map((d) => d.slice(0, 3))))),
    s.months.length > 1 && section('Minutes per month', bars(s.months.map((m) => m.minutes), s.months.map((m) => fmtDate(m.month + '-15', { month: 'short' })))) )];
}

/* ---------- Wrapped ---------- */
const W = { slides: [], i: 0, timer: 0 };
function openWrapped(s, label) {
  if (S.user) store.set('wrapped.' + S.user.id + '.' + new Date().getFullYear(), true);
  const a = s.top_artists[0], t = s.top_tracks[0], tracks = s.top_tracks.map((x) => x.track);
  const top5 = (items) => el('ol', 'w-list', items.slice(0, 5).map(([img, n, sub], i) => el('li', '', el('b', '', String(i + 1)), img, el('span', '', el('strong', '', n), el('small', '', sub)))));
  const big = (v, l) => [el('div', 'w-big', v), el('p', 'w-lead', l)];
  W.slides = [
    [el('p', 'w-kick', label), el('h1', '', `${S.user.name}, here's your Wrapped`), el('p', '', 'Tap to continue')],
    [...big(num(s.minutes), 'minutes of music'), el('p', '', `That's ${plural(s.plays, 'play')} across ${plural(s.active_days, 'day')}.`), el('p', '', `Biggest day: ${fmtDate(s.busiest_day.date, { day: 'numeric', month: 'long' })} with ${plural(s.busiest_day.plays, 'play')}.`)],
    [el('p', 'w-kick', 'Your top artist'), art(a.key, a.has_art, 500, 'round w-art'), el('h1', '', a.name), el('p', '', `${num(a.minutes)} minutes · ${plural(a.plays, 'play')}`)],
    [el('h2', '', 'Your top artists'), top5(s.top_artists.map((x) => [art(x.key, x.has_art, 120, 'round'), x.name, plural(x.plays, 'play')]))],
    [el('p', 'w-kick', 'Your song on repeat'), art(t.track.album_key || t.track.rating_key, t.track.has_art, 500, 'w-art'), el('h1', '', t.track.title), el('p', '', `${t.track.artist} · ${plural(t.plays, 'play')}`)],
    [el('h2', '', 'Your top songs'), top5(s.top_tracks.map((x) => [tart(x.track, 120), x.track.title, x.track.artist]))],
    s.genres[0] && [el('p', 'w-kick', 'Your sound'), el('h1', '', s.genres[0].name), s.moods[0] && el('p', 'w-lead', `Mood: ${s.moods[0].name}`), s.decades[0] && el('p', '', `Favourite era: the ${s.decades[0].name}`)],
    [el('p', 'w-kick', 'You are'), el('h1', '', s.persona.title), el('p', 'w-lead', s.persona.blurb), el('p', '', `Peak listening: ${DAYS[peak(s.weekdays)]}s around ${hourName(peak(s.hours))}`), el('p', '', `Longest streak: ${plural(s.streak, 'day')}`)],
    [el('h2', '', `${S.user.name}'s Wrapped`), el('div', 'w-sum',
      el('div', '', el('small', '', 'Top artists'), s.top_artists.slice(0, 5).map((x, i) => el('div', '', `${i + 1}. ${x.name}`))),
      el('div', '', el('small', '', 'Top songs'), tracks.slice(0, 5).map((x, i) => el('div', '', `${i + 1}. ${x.title}`))),
      el('div', '', el('small', '', 'Minutes listened'), el('b', '', num(s.minutes))),
      el('div', '', el('small', '', 'Top genre'), el('b', '', s.genres[0]?.name || '–'))),
    el('div', 'actions', btn('pill solid', 'play', 'Play my top songs', () => { closeWrapped(); playList(tracks, 0, `Wrapped · ${label}`); }),
      btn('pill', 'save', 'Save playlist', () => newPlaylist(tracks.map((x) => x.rating_key), `My Wrapped ${label}`)))],
  ].filter(Boolean);
  $('wrapped').hidden = false; showSlide(0);
}
function showSlide(i) {
  clearTimeout(W.timer);
  W.i = Math.max(0, Math.min(i, W.slides.length - 1));
  const last = W.i === W.slides.length - 1, box = $('wrapped');
  box.style.setProperty('--h', (W.i * 47 + 280) % 360);
  const stage = el('div', 'w-stage', W.slides[W.i]);
  stage.onclick = (e) => { if (e.target.closest('button')) return; showSlide(W.i + (e.clientX < innerWidth / 3 ? -1 : 1)); };
  box.replaceChildren(el('div', 'w-prog', W.slides.map((_, j) => el('i', j < W.i || (last && j === W.i) ? 'done' : j === W.i ? 'on' : ''))),
    btn('icon w-close', 'close', '', closeWrapped, 'Close'), stage);
  if (!last) W.timer = setTimeout(() => showSlide(W.i + 1), 7000);
}
function closeWrapped() { clearTimeout(W.timer); $('wrapped').hidden = true; }
document.addEventListener('keydown', (e) => {
  if ($('wrapped').hidden || document.querySelector('dialog[open]')) return;
  if (e.key === 'ArrowRight') showSlide(W.i + 1); else if (e.key === 'ArrowLeft') showSlide(W.i - 1);
});
addEventListener('hashchange', () => !$('wrapped').hidden && closeWrapped());
