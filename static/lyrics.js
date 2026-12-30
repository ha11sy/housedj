'use strict';
const K = { lines: [], i: -2, raf: 0, offset: 0, free: false, freeT: 0, key: null };

async function loadDetails() {
  const t = cur(); if (!t) return;
  $('now-art').replaceChildren(tart(t, 600));
  $('now-title').replaceChildren(link(t.title, albumHref(t))); $('now-artist').replaceChildren(link(t.artist, artistHref(t)));
  $('now-album').replaceChildren(t.album ? link(t.album, albumHref(t)) : '');
  $('k-art').replaceChildren(tart(t, 120)); $('k-title').textContent = t.title; $('k-artist').textContent = t.artist;
  $('k-album').replaceChildren(t.album ? link(t.album, albumHref(t)) : '');
  $('k-bg').style.backgroundImage = t.has_art ? `url(/api/art/${t.album_key || t.rating_key}?size=120)` : '';
  if (S.details?.track.rating_key === t.rating_key) return renderDetails(S.details);
  $('lyrics').className = ''; $('lyrics').replaceChildren(el('p', 'none', 'Loading…'));
  K.lines = []; K.key = null; $('k-lines').className = 'k-lines'; $('k-lines').replaceChildren(el('p', 'none', 'Finding lyrics…'));
  renderFacts(t, {});
  try {
    const d = await api('/track/' + t.rating_key);
    if (cur()?.rating_key !== t.rating_key) return;
    S.details = d; renderDetails(d);
  } catch { for (const id of ['lyrics', 'k-lines']) $(id).replaceChildren(el('p', 'none', "Couldn't load lyrics.")); }
}
function renderFacts(t, d) {
  const q = cur();
  const rows = [['Album', t.album], ['Year', t.year], ['Popularity', t.rating_count ? t.rating_count.toLocaleString() : 'Unknown'],
    ['Your rating', t.user_rating ? stars(t.user_rating) : 'Not rated'], ['Plays', t.view_count], ['Skips', t.skip_count],
    ['Last played', t.last_viewed_at ? new Date(t.last_viewed_at * 1000).toLocaleDateString() : 'Never'],
    ['Sonic distance', q.distance != null ? q.distance.toFixed(2) : null],
    ['Why it\'s here', (q.reasons || []).map((x) => REASON[x] || x).join(', ')],
    ['Quality', d.codec ? d.codec.toUpperCase() + (d.bitrate ? ` · ${d.bitrate} kbps` : '') : null]];
  $('facts').replaceChildren(...rows.filter((r) => r[1] !== null && r[1] !== '').flatMap(([k, v]) => [el('dt', '', k), el('dd', '', String(v))]));
  $('tags').replaceChildren(...tagChips('genre', d.genres || []), ...tagChips('mood', (d.moods || []).slice(0, 6)));
}
$('seed-from-now').onclick = () => cur() && startRadio(cur().rating_key);

function renderDetails(d) {
  renderFacts(d.track, d);
  if (K.key === d.track.rating_key && K.src === d) return kLoop();
  K.key = d.track.rating_key; K.src = d; K.i = -2; K.offset = 0; showOffset(); setFree(false);
  const box = $('lyrics'), kb = $('k-lines');
  box.className = d.lyrics_synced ? 'synced' : ''; kb.className = 'k-lines' + (d.lyrics_synced ? ' synced' : '');
  K.lines = [];
  if (!d.lyrics.length) {
    box.replaceChildren(el('p', 'none', 'No lyrics available for this track.'));
    kb.replaceChildren(el('p', 'none', 'No lyrics available for this song.')); return;
  }
  const credit = [d.lyrics_source && `Lyrics from ${d.lyrics_source}`, d.lyrics_credit].filter(Boolean).join(' · ');
  if (!d.lyrics_synced) {
    box.replaceChildren(...d.lyrics.map((l) => el('p', '', l.text)));
    kb.replaceChildren(el('p', 'k-note', "These lyrics aren't time-synced."), ...d.lyrics.map((l) => el('p', '', l.text)), el('p', 'k-note', credit));
    kb.scrollTop = 0; return;
  }
  const src = d.lyrics.filter((l) => l.time_ms != null);
  const gap = (a, b) => {
    const dots = [0, 1, 2].map(() => el('i'));
    K.lines.push({ start: a, end: b, gap: true, dots, node: el('div', 'k-gap', dots), mini: null });
  };
  if (src[0].time_ms > 5000) gap(0, src[0].time_ms);
  src.forEach((l, n) => {
    const nextT = src[n + 1]?.time_ms ?? Math.max(l.time_ms + 6000, d.track.duration);
    // Without an end time, don't stretch a line across an instrumental break.
    const guess = Math.min(nextT, l.time_ms + Math.max(2500, l.text.length * 110));
    let end = l.end_ms && l.end_ms > l.time_ms ? Math.min(l.end_ms, nextT) : guess;
    if (!l.words.length && end - l.time_ms > guess - l.time_ms + 4000) end = guess;
    let words = l.words.map((w) => ({ t: w.time_ms, s: w.text }));
    if (!words.length) {
      const parts = l.text.match(/\S+\s*/g) || [l.text], total = l.text.length || 1; let at = 0;
      words = parts.map((s) => { const w = { t: l.time_ms + ((end - l.time_ms) * 0.92 * at) / total, s }; at += s.length; return w; });
    }
    words.forEach((w, j) => {
      w.e = Math.max(w.t + 60, words[j + 1]?.t ?? Math.min(end, w.t + 2500));
      w.node = el('span', 'w', w.s.trim());
    });
    const node = el('p', '', words.map((w) => [w.node, /\s$/.test(w.s) ? ' ' : '']).flat());
    const mini = el('p', '', l.text);
    node.onclick = mini.onclick = () => { setFree(false); if (!S.play) playAt(S.idx); seekTo(Math.max(0, (l.time_ms - K.offset) / 1000)); };
    K.lines.push({ start: l.time_ms, end, words, node, mini });
    if (src[n + 1] && nextT - end > 6000) gap(end, nextT);
  });
  box.replaceChildren(...K.lines.filter((l) => l.mini).map((l) => l.mini));
  kb.replaceChildren(...K.lines.map((l) => l.node), el('p', 'k-note', credit));
  kb.scrollTop = 0; kLoop();
}

function kCenter(smooth = true) {
  const l = K.lines[Math.max(0, K.i)], kb = $('k-lines');
  if (l && !K.free && !$('karaoke').hidden) kb.scrollTo({ top: l.node.offsetTop - kb.clientHeight * 0.38, behavior: smooth ? 'smooth' : 'auto' });
}
function kFrame() {
  const ms = pos() * 1000 + K.offset;
  let i = -1; while (i + 1 < K.lines.length && K.lines[i + 1].start <= ms) i++;
  if (i !== K.i) {
    K.i = i;
    K.lines.forEach((l, j) => {
      const c = j < i ? 'done' : j === i ? 'on' : '';
      l.node.className = (l.gap ? 'k-gap ' : '') + c; if (l.mini) l.mini.className = c;
      l.words?.forEach((w) => w.node.style.removeProperty('--k'));
    });
    kCenter();
    const m = K.lines.slice(0, i + 1).reverse().find((l) => l.mini)?.mini;
    if (m && !$('now').hidden) $('lyrics').scrollTo({ top: m.offsetTop - 80, behavior: 'smooth' });
  }
  const l = K.lines[i];
  if (l && !$('karaoke').hidden) {
    if (l.gap) l.dots.forEach((d, j) => d.style.setProperty('--k', Math.max(0, Math.min(1, ((ms - l.start) / (l.end - l.start)) * 3 - j))));
    else for (const w of l.words) w.node.style.setProperty('--k', (Math.max(0, Math.min(1, (ms - w.t) / (w.e - w.t))) * 100).toFixed(1) + '%');
  }
}
function kLoop() {
  cancelAnimationFrame(K.raf);
  const step = () => { if (!K.lines.length || ($('karaoke').hidden && $('now').hidden)) return; kFrame(); K.raf = requestAnimationFrame(step); };
  step();
}
function setFree(on) {
  K.free = on; $('k-sync').hidden = !on; clearTimeout(K.freeT);
  if (on) K.freeT = setTimeout(() => { setFree(false); kCenter(); }, 6000);
}
for (const ev of ['wheel', 'touchmove']) $('k-lines').addEventListener(ev, () => K.lines.length && setFree(true), { passive: true });
$('k-sync').onclick = () => { setFree(false); kCenter(); };
function showOffset() { $('k-off').textContent = (K.offset > 0 ? '+' : '') + (K.offset / 1000).toFixed(2) + 's'; }
$('k-minus').onclick = () => { K.offset -= 250; showOffset(); };
$('k-plus').onclick = () => { K.offset += 250; showOffset(); };

function openKaraoke() {
  if (!cur()) return;
  if (inSheet()) panel(null);
  $('karaoke').hidden = false; $('toggle-lyr').classList.add('on'); document.body.classList.add('k-open');
  K.i = -2; loadDetails(); kCenter(false);
}
function closeKaraoke() {
  if ($('karaoke').hidden) return;
  $('karaoke').hidden = true; $('toggle-lyr').classList.remove('on'); document.body.classList.remove('k-open');
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  K.i = -2;
}
$('toggle-lyr').onclick = () => ($('karaoke').hidden ? openKaraoke() : closeKaraoke());
$('lyr-open').onclick = openKaraoke; $('k-close').onclick = closeKaraoke;
$('k-full').onclick = () => { const p = document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen?.(); p?.catch(() => {}); };

finishLogin().then((ok) => ok && boot());
