"""The Crowd Pleaser Gate, queue ordering and fallback relaxation."""
import math
import random
import re
import time

from . import config
from .models import Filters, FilterStats, GenerateRequest, GenerateResponse, Track
from .plex_client import Library, PlexClient, norm

_VERSION = re.compile(r"\s*[\(\[][^\)\]]*(remaster|version|edit|mono|stereo|deluxe|feat|ft\.)[^\)\]]*[\)\]]|\s+-\s+.*(remaster|version|edit|mono|stereo).*$", re.I)
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)


def artist_id(name: str) -> str:
    return norm(_FEAT.sub("", name)) or name.lower()


def song_id(t: Track) -> tuple[str, str]:
    return artist_id(t.artist), norm(_VERSION.sub("", t.title)) or t.title.lower()


def excluded(t: Track, f: Filters, now: float) -> bool:
    if f.max_skips is not None and t.skip_count >= f.max_skips:
        return True
    if f.exclude_recent_hours and t.last_viewed_at and now - t.last_viewed_at < f.exclude_recent_hours * 3600:
        return True
    return False


def gate(t: Track, f: Filters, now: float | None = None) -> list[str] | None:
    """Return the rules a track matched, or None if it fails the gate."""
    if excluded(t, f, now or time.time()):
        return None
    rules = []
    if f.use_popularity:
        rules.append(("popular", t.rating_count >= f.min_rating_count))
    if f.use_rating:
        rules.append(("rated", t.user_rating >= f.min_stars * 2))
    if f.use_plays:
        rules.append(("played", t.view_count >= f.min_plays))
    if not rules:
        return []
    passed = [name for name, ok in rules if ok]
    if f.match == "all":
        return passed if len(passed) == len(rules) else None
    return passed or None


def apply_gate(tracks, f: Filters, tag: str | None = None) -> list[Track]:
    now, out = time.time(), []
    for t in tracks:
        reasons = gate(t, f, now)
        if reasons is not None:
            out.append(t.model_copy(update={"reasons": reasons + ([tag] if tag else [])}))
    return out


def score(t: Track) -> float:
    return math.log10(t.rating_count + 1) + t.user_rating / 4 + math.log2(t.view_count + 1) / 2


class Pool:
    """Ordered, de-duplicated set of accepted tracks."""

    def __init__(self, blocked: list[Track] = (), blocked_keys=(), hidden=None):
        self.hidden = hidden or (lambda t: False)
        self.keys = set(blocked_keys) | {t.rating_key for t in blocked}
        self.songs = {song_id(t) for t in blocked}
        self.items: list[Track] = []

    def fresh(self, tracks) -> list[Track]:
        return [t for t in tracks if t.rating_key not in self.keys and song_id(t) not in self.songs
                and not self.hidden(t)]

    def add(self, tracks):
        for t in tracks:
            sid = song_id(t)
            if t.rating_key in self.keys or sid in self.songs or self.hidden(t):
                continue
            self.keys.add(t.rating_key)
            self.songs.add(sid)
            self.items.append(t)

    def __len__(self):
        return len(self.items)


def space_artists(tracks: list[Track], spacing: int, limit: int, recent: list[str] = ()) -> list[Track]:
    """Keep the given order where possible while separating tracks by the same artist."""
    pending = list(tracks)
    history = [artist_id(a) for a in recent]
    out: list[Track] = []
    while pending and len(out) < limit:
        window = set(history[-spacing:]) if spacing else set()
        idx = next((i for i, t in enumerate(pending) if artist_id(t.artist) not in window), None)
        if idx is None:
            # Not enough variety left: take the artist heard longest ago.
            last = {a: i for i, a in enumerate(history)}
            idx = min(range(len(pending)), key=lambda i: last.get(artist_id(pending[i].artist), -1))
        t = pending.pop(idx)
        out.append(t)
        history.append(artist_id(t.artist))
    return out


def relaxed_filters(f: Filters):
    """Progressively looser versions of the gate. Exclusions always stay on."""
    if f.use_popularity and f.min_rating_count > 0:
        for step in config.RELAX_STEPS:
            n = int(f.min_rating_count * step)
            yield f"Lowered popularity to {n:,}", f.model_copy(update={"min_rating_count": n})
    if f.match == "all":
        yield "Switched to matching any rule", f.model_copy(update={"match": "any"})
    if not f.use_popularity:
        loose = f.model_copy(update={
            "match": "any", "min_stars": max(0.5, f.min_stars - 1), "min_plays": max(1, f.min_plays // 2),
        })
        yield "Loosened rating and play rules", loose


def liked(t: Track) -> bool:
    return "rated" in t.reasons or "played" in t.reasons


def _weighted_shuffle(tracks: list[Track], n: int, favor: bool = False) -> list[Track]:
    keyed = sorted(tracks, key=lambda t: random.random() ** (1 / ((1 + score(t)) * (4 if favor and liked(t) else 1))),
                   reverse=True)
    return keyed[:n]


def _radio_order(tracks: list[Track], favor: bool = False) -> list[Track]:
    # Mostly closest-first, with a little shuffle so repeats of a seed vary.
    return sorted(tracks, key=lambda t: (t.distance or 0) + random.uniform(0, 0.06)
                  - (0.12 if favor and liked(t) else 0))


def _top(tracks, f: Filters, tag: str, n: int) -> list[Track]:
    now = time.time()
    ok = sorted((t for t in tracks if not excluded(t, f, now)), key=score, reverse=True)
    return [t.model_copy(update={"reasons": [tag]}) for t in ok[:n]]


async def generate(client: PlexClient, req: GenerateRequest) -> GenerateResponse:
    lib = await client.library()
    if req.seed_rating_key is None:
        return _shuffle(lib, req, client.blocked)
    return await _radio(client, lib, req)


def _blocked(lib: Library, req: GenerateRequest) -> list[Track]:
    return [lib.tracks[k] for k in req.exclude_keys if k in lib.tracks]


def _shuffle(lib: Library, req: GenerateRequest, hidden=None) -> GenerateResponse:
    f = req.filters
    pool = Pool(_blocked(lib, req), req.exclude_keys, hidden)
    candidates = pool.fresh(lib.tracks.values())
    passed = apply_gate(candidates, f)
    stats = FilterStats(total_sonic_candidates=len(candidates), passed_count=len(passed))
    if req.preview:
        return GenerateResponse(mode="shuffle", title="Library Hits", tracks=[], stats=stats)
    pool.add(passed)
    need = min(config.MIN_SURVIVORS, req.limit)
    if len(pool) < need:
        for label, loose in relaxed_filters(f):
            extra = apply_gate(pool.fresh(candidates), loose, "relaxed")
            if extra:
                pool.add(extra)
                stats.fallback_steps.append(label)
            if len(pool) >= need:
                break
        if len(pool) < need:
            pool.add(_top(pool.fresh(candidates), f, "top", need - len(pool)))
            stats.fallback_steps.append("Added the library's best-known tracks")
    picked = _weighted_shuffle(pool.items, req.limit * 4, f.favor_personal)
    tracks = space_artists(picked, f.artist_spacing, req.limit, req.recent_artists)
    stats.relaxed_fallback_used = bool(stats.fallback_steps)
    stats.returned_count = len(tracks)
    return GenerateResponse(mode="shuffle", title="Library Hits", tracks=tracks, stats=stats)


async def _radio(client: PlexClient, lib: Library, req: GenerateRequest) -> GenerateResponse:
    f = req.filters
    seed = await client.seed(req.seed_rating_key)
    width = req.candidates or max(config.MIN_CANDIDATES, min(config.MAX_CANDIDATES, req.limit * 4))
    pool = Pool([seed, *_blocked(lib, req)], req.exclude_keys, client.blocked)

    source = seed.rating_key
    found = await client.nearest(source, width, req.max_distance)
    borrowed = None
    if not found:
        # This copy may be unanalysed while another copy of the song is.
        sid = song_id(seed)
        twins = [t for t in lib.by_artist.get(norm(seed.artist), [])
                 if t.analyzed and t.rating_key != source and song_id(t) == sid][:2]
        for twin in twins:
            if found := await client.nearest(twin.rating_key, width, req.max_distance):
                source, borrowed = twin.rating_key, twin
                break
    candidates = pool.fresh(found)
    passed = apply_gate(candidates, f)
    stats = FilterStats(total_sonic_candidates=len(candidates), passed_count=len(passed),
                        effective_max_distance=req.max_distance, sonic_available=bool(candidates))
    if borrowed:
        stats.fallback_steps.append(f"Used sonic data from the copy on {borrowed.album or 'another album'}")
    title = f"{seed.title} Radio"
    if req.preview:
        return GenerateResponse(mode="radio", title=title, seed=seed, tracks=[], stats=stats)

    pool.add(_radio_order(passed, f.favor_personal))
    need = min(config.MIN_SURVIVORS, req.limit)

    # 1. Widen the sonic net.
    if len(pool) < need and req.max_distance < 1.0:
        wider = max(config.RELAXED_DISTANCE, round(min(1.0, req.max_distance + 0.15), 2))
        more = await client.nearest(source, max(width, config.MAX_CANDIDATES), wider)
        known = {t.rating_key for t in candidates}
        candidates = candidates + [t for t in pool.fresh(more) if t.rating_key not in known]
        stats.sonic_available = bool(candidates) or stats.sonic_available
        before = len(pool)
        pool.add(_radio_order(apply_gate(pool.fresh(candidates), f), f.favor_personal))
        if len(pool) > before:
            stats.effective_max_distance = wider
            stats.fallback_steps.append(f"Widened sonic distance to {wider:.2f}")

    # 2. Gradually relax the popularity bar.
    if len(pool) < need:
        for label, loose in relaxed_filters(f):
            extra = apply_gate(pool.fresh(candidates), loose, "relaxed")
            if extra:
                pool.add(sorted(extra, key=score, reverse=True)[:max(need, req.limit) - len(pool)])
                stats.fallback_steps.append(label)
            if len(pool) >= need:
                break

    # 3. Similar artists, then shared mood, style and genre.
    if len(pool) < need:
        sources = list(await client.related(seed))
        genres = set(lib.genres_for(seed))
        same_genre = [t for t in lib.tracks.values() if genres & set(lib.genres_for(t))] if genres else []
        if same_genre:
            sources.append(("genre", " / ".join(sorted(genres)[:2]), same_genre))
        labels = {"similar": "Added hits from artists similar to {}", "mood": "Added hits with a similar mood ({})",
                  "style": "Added hits in a similar style ({})", "genre": "Added hits from {} (genre)"}
        for kind, name, src in sources:
            before = len(pool)
            room = req.limit - before
            if kind == "genre" and before >= need:
                break
            ok = apply_gate(pool.fresh(src), f, kind)
            # Leave space for mood matches so similar artists don't fill everything.
            take = max(need, room * 2 // 3) if kind == "similar" and len(sources) > 1 else room
            if kind in ("mood", "style"):
                cut = max(take * 2, 40)
                ok = ok[:cut] + ([t for t in ok[cut:] if liked(t)] if f.favor_personal else [])
            pool.add(_weighted_shuffle(ok, min(take, room), f.favor_personal))
            if len(pool) > before:
                stats.fallback_steps.append(labels[kind].format(name))
            # Top up with another close match; only use broad genre when short.
            if len(pool) >= (need if kind != "similar" else req.limit):
                break
        if len(pool) < need:
            for kind, name, src in sources:
                before = len(pool)
                pool.add(_top(pool.fresh(src), f, kind, need - before))
                if len(pool) > before:
                    stats.fallback_steps.append(f"Added top tracks from {name} ({kind})")
                if len(pool) >= need:
                    break

    # 4. Last resort so the radio keeps going.
    if len(pool) < need:
        before = len(pool)
        pool.add(_top(pool.fresh(candidates), f, "top", need - before))
        if len(pool) < need:
            pool.add(_top(pool.fresh(lib.tracks.values()), f, "top", need - len(pool)))
        if len(pool) > before:
            stats.fallback_steps.append("Filled in with the best-known tracks available")

    head = [seed.model_copy(update={"reasons": ["seed"]})] if req.include_seed else []
    recent = [*req.recent_artists, *(t.artist for t in head)]
    tracks = head + space_artists(pool.items, f.artist_spacing, req.limit - len(head), recent)
    stats.relaxed_fallback_used = bool(stats.fallback_steps)
    stats.returned_count = len(tracks)
    return GenerateResponse(mode="radio", title=title, seed=seed, tracks=tracks, stats=stats)
