"""Personal mixes, playlist suggestions, listening stats and fuzzy search."""
import asyncio
import difflib
import math
import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from .browse import unique
from .filter_engine import artist_id, score, song_id, space_artists
from .models import Track
from .plex_client import Library, PlexClient, PlexError, norm


def taste(c: PlexClient, lib: Library) -> Counter:
    """Affinity per artist key."""
    w = Counter()
    for t in lib.tracks.values():
        if (t.view_count or t.user_rating >= 6) and not c.blocked(t):
            w[t.artist_key] += t.view_count + (3 if t.user_rating >= 8 else 1 if t.user_rating >= 6 else 0)
    for k in c.followed:
        w[k] += 10
    for k in list(w):
        a = lib.artists.get(k)
        if not a or norm(a.title) == "various artists" or k in c.hidden_artists:
            del w[k]
    return w


def _style(c: PlexClient, lib: Library, artist: str) -> str:
    n = Counter()
    for k in lib.artist_albums.get(artist, []):
        n.update(c.tags.styles.get(k, [])[:3] if c.tags else [])
    if n:
        return n.most_common(1)[0][0]
    return (lib.artist_genres.get(artist) or ["Mixed"])[0]


def _pick(rng: random.Random, tracks, n: int) -> list[Track]:
    return sorted(tracks, key=lambda t: rng.random() ** (1 / (1 + score(t))), reverse=True)[:n]


async def neighbours(c: PlexClient, lib: Library, seeds: list[Track]) -> list[Track]:
    async def one(t):
        try:
            found = await c.nearest(t.rating_key, 150, 0.35) if t.analyzed else []
            if not found:
                found = [x for _, _, src in (await c.related(t))[:2] for x in src[:200]]
            return found
        except PlexError:
            return []
    hits, best = Counter(), {}
    for group in await asyncio.gather(*(one(t) for t in seeds)):
        for t in group:
            t = lib.tracks.get(t.rating_key)
            if t and not c.blocked(t):
                hits[t.rating_key] += 1
                best[t.rating_key] = t
    return sorted(best.values(), key=lambda t: -(hits[t.rating_key] * 1.5 + score(t)))


def _artist_tracks(c, lib, k, n=8):
    ts = [lib.tracks[x] for x in lib.artist_tracks.get(k, []) if not c.blocked(lib.tracks[x])]
    return unique(sorted(ts, key=score, reverse=True), n)


async def suggest(c: PlexClient, tracks: list[Track], n=10, salt="") -> list[Track]:
    lib = await c.library()
    if not tracks:
        return []
    rng = random.Random(f"{salt}{len(tracks)}{tracks[0].rating_key}")
    pool = [t for t in tracks if t.analyzed] or tracks
    seeds = rng.sample(pool, min(3, len(pool)))
    have = {song_id(t) for t in tracks}
    cands = [t for t in await neighbours(c, lib, seeds) if song_id(t) not in have]
    return unique(_pick(rng, cands[:80], 60), n, per_artist=1)


async def _build(c: PlexClient, lib: Library, kind: str, period: str) -> list[dict]:
    rng = random.Random(f"{c.user_id}{period}")
    w = taste(c, lib)
    top = [k for k, _ in w.most_common(30)]
    if not top:  # new listener: start from well-known artists
        top = [a.rating_key for a in sorted(lib.artists.values(), key=lambda a: -a.popularity)
               if a.rating_key not in c.hidden_artists and norm(a.title) != "various artists"][:30]
    if kind == "weekly":
        known = {k for k, _ in w.most_common(60)}
        seeds = [ts[0] for k in rng.sample(top[:15], min(6, len(top))) if (ts := _artist_tracks(c, lib, k, 1))]
        cands = [t for t in await neighbours(c, lib, seeds)
                 if not (t.view_count or t.user_rating or t.last_viewed_at) and (t.duration == 0 or t.duration >= 20000)]
        fresh = [t for t in cands if t.artist_key not in known] + [t for t in cands if t.artist_key in known]
        picks = unique(_pick(rng, fresh[:150], 120), 30, per_artist=2)
        rng.shuffle(picks)
        return [{"id": "weekly", "title": "Weekly Discovery", "subtitle": "Songs you haven't heard, picked for you",
                 "keys": [t.rating_key for t in picks]}] if picks else []

    groups: dict[str, list[str]] = defaultdict(list)
    for k in top:
        groups[_style(c, lib, k)].append(k)
    clusters = sorted(groups.items(), key=lambda kv: -sum(w[k] + 1 for k in kv[1]))
    merged, rest = [], []
    for name, ks in clusters:
        (merged if len(ks) >= 2 and len(merged) < 5 else rest).append((name, ks))
    left = [k for _, ks in rest for k in ks]
    if left and len(merged) < 5:
        merged.append(("Mixed", left[:8]))

    async def mix(i, name, ks):
        own = [t for k in ks[:8] for t in _pick(rng, _artist_tracks(c, lib, k), 4)]
        seeds = [ts[0] for k in ks[:3] if (ts := _artist_tracks(c, lib, k, 1))]
        near = unique(await neighbours(c, lib, seeds), 120, per_artist=3)
        tracks = unique(_pick(rng, own, 20) + _pick(rng, near, 60), 40, per_artist=4)
        rng.shuffle(tracks)
        tracks = space_artists(tracks, 3, 40)
        names = [lib.artists[k].title for k in ks[:3]]
        return {"id": f"daily{i + 1}", "title": f"Daily Mix {i + 1}", "subtitle": ", ".join(names) + " and more",
                "keys": [t.rating_key for t in tracks]}
    return [m for m in await asyncio.gather(*(mix(i, n, ks) for i, (n, ks) in enumerate(merged))) if m["keys"]]


_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def _hydrate(c, lib, m) -> dict:
    ts = [lib.tracks[k] for k in m["keys"] if k in lib.tracks and not c.blocked(lib.tracks[k])]
    covers = list(dict.fromkeys(t.album_key for t in ts if t.has_art and t.album_key))[:4]
    return {"id": m["id"], "title": m["title"], "subtitle": m["subtitle"], "covers": covers, "tracks": ts}


async def mixes(c: PlexClient, today: date) -> list[dict]:
    lib = await c.library()
    y, wk, _ = today.isocalendar()
    out = []
    async with _locks[c.user_id]:
        for kind, period in (("weekly", f"{y}-W{wk}"), ("daily", today.isoformat())):
            saved = c.store.get(c.user_id, f"mix:{kind}")
            if not saved or saved["period"] != period:
                saved = {"period": period, "mixes": await _build(c, lib, kind, period)}
                if saved["mixes"]:
                    c.store.put(c.user_id, f"mix:{kind}", saved)
            out += saved["mixes"]
    return [_hydrate(c, lib, m) for m in out]


# ---------- stats ----------
def _periods(now: datetime, first: datetime | None) -> list[dict]:
    out = [{"id": "30d", "label": "Last 30 days"}, {"id": "6m", "label": "Last 6 months"}]
    start = first.year if first else now.year
    out += [{"id": str(y), "label": str(y)} for y in range(now.year, start - 1, -1)]
    return out + [{"id": "all", "label": "All time"}]


def _persona(hours: Counter, variety: float, plays: int) -> tuple[str, str]:
    def share(r):
        return sum(hours[h] for h in r) / max(plays, 1)
    if share([22, 23, 0, 1, 2, 3]) > 0.35:
        return "The Night Owl", "Your best listening happens after dark."
    if share(range(5, 10)) > 0.35:
        return "The Early Riser", "You start the day with the volume up."
    if variety > 0.6:
        return "The Explorer", "You're always chasing the next song."
    if variety < 0.25:
        return "The Loyalist", "When you love a song, you play it again and again."
    return "The All-Rounder", "A healthy mix of old favourites and new finds."


async def stats(c: PlexClient, period: str, tz: int) -> dict:
    lib = await c.library()
    zone = timezone(timedelta(minutes=tz))
    now = datetime.now(zone)
    hist = [(lib.tracks[k], datetime.fromtimestamp(ts, zone)) for k, ts in await c.history() if k in lib.tracks]
    first = hist[0][1] if hist else None
    periods = _periods(now, first)
    if period == "30d":
        lo, hi = now - timedelta(days=30), now
    elif period == "6m":
        lo, hi = now - timedelta(days=182), now
    elif period == "all":
        lo, hi = first or now, now
    elif period.isdigit() and 1990 < int(period) < 2200:
        lo, hi = datetime(int(period), 1, 1, tzinfo=zone), datetime(int(period) + 1, 1, 1, tzinfo=zone)
    else:
        raise PlexError("Unknown period.", 400)
    rows = [(t, d) for t, d in hist if lo <= d <= hi]
    base = {"period": period, "periods": periods, "since": first.date().isoformat() if first else None, "plays": len(rows)}
    if not rows:
        return base
    songs, arts, albs, genres, moods, decades, hours, days, months, wdays = (Counter() for _ in range(10))
    rep: dict = {}
    mins = 0.0
    for t, d in rows:
        sid = song_id(t)
        rep.setdefault(sid, t)
        songs[sid] += 1
        arts[artist_id(t.artist)] += 1
        albs[t.album_key] += 1
        genres.update((c.tags.styles.get(t.album_key, [])[:3] if c.tags else []) or lib.genres_for(t))
        moods.update(c.tags.moods.get(t.rating_key, [])[:5] if c.tags else [])
        if t.year:
            decades[f"{t.year // 10 * 10}s"] += 1
        hours[d.hour] += 1
        wdays[d.weekday()] += 1
        days[d.date()] += 1
        months[d.strftime("%Y-%m")] += t.duration / 60000
        mins += t.duration / 60000
    by_name = {norm(a.title): a for a in lib.artists.values()}
    sample = {artist_id(t.artist): t for t, _ in rows}
    top_artists = []
    for a, n in arts.most_common(10):
        t = sample[a]
        ar = by_name.get(norm(t.artist))
        amins = sum(x.duration for x, _ in rows if artist_id(x.artist) == a) / 60000
        top_artists.append({"name": t.artist, "plays": n, "minutes": round(amins),
                            "key": ar.rating_key if ar else t.artist_key, "has_art": ar.has_art if ar else t.has_art})
    streak = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        streak, prev = max(streak, run), d
    busiest = days.most_common(1)[0]
    title, blurb = _persona(hours, len(songs) / len(rows), len(rows))
    pairs = lambda cnt, n=5: [{"name": k, "plays": v} for k, v in cnt.most_common(n)]
    return base | {
        "minutes": round(mins), "unique_tracks": len(songs), "unique_artists": len(arts),
        "top_tracks": [{"track": rep[s], "plays": n} for s, n in songs.most_common(50)],
        "top_artists": top_artists,
        "top_albums": [{"album": lib.albums[k], "plays": n} for k, n in albs.most_common(10) if k in lib.albums],
        "genres": pairs(genres), "moods": pairs(moods), "decades": pairs(decades, 3),
        "hours": [hours[h] for h in range(24)], "weekdays": [wdays[i] for i in range(7)],
        "months": [{"month": m, "minutes": round(v)} for m, v in sorted(months.items())],
        "streak": streak, "active_days": len(days),
        "busiest_day": {"date": busiest[0].isoformat(), "plays": busiest[1]},
        "persona": {"title": title, "blurb": blurb},
    }


# ---------- fuzzy search ----------
def correct(lib: Library, q: str) -> str | None:
    vocab = lib.vocab
    if not vocab:
        for text, _ in lib.index:
            vocab.update(text.split())
    out, changed = [], False
    for w in norm(q).split():
        if w in vocab or len(w) < 3:
            out.append(w)
            continue
        cands = difflib.get_close_matches(w, vocab.keys(), n=5, cutoff=0.72)
        if not cands:
            out.append(w)
            continue
        out.append(max(cands, key=lambda x: difflib.SequenceMatcher(None, w, x).ratio() + 0.04 * math.log10(vocab[x] + 1)))
        changed = True
    return " ".join(out) if changed else None


def lyric_hits(c: PlexClient, lib: Library, q: str) -> list[dict]:
    words = norm(q).split()
    if len(words) < 3 or not c.store:
        return []
    phrase, out = " ".join(words), []
    for k, body in c.store.find_lyrics(words, 20):
        if k not in lib.tracks:
            continue
        lines = body.splitlines()
        line = next((ln for ln in lines if phrase in norm(ln)), None) or next(
            (f"{a} / {b}" for a, b in zip(lines, lines[1:]) if phrase in norm(f"{a} {b}")), lines[0] if lines else "")
        out.append({"track": lib.tracks[k], "line": line})
    return out[:8]
