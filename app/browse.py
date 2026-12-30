"""Library browsing: home shelves, artists, albums, genres, moods and release dates."""
import asyncio
import json
import logging
import random
from collections import Counter
from datetime import date
from pathlib import Path

from .filter_engine import Pool, artist_id, score
from .models import Album, Artist, Track
from .plex_client import Library, PlexClient, PlexError, _tags, norm

log = logging.getLogger("hits-radio")
FEATURED_MOODS = ["Energetic", "Laid-Back/Mellow", "Happy", "Party/Celebratory", "Romantic", "Melancholy",
                  "Aggressive", "Fun", "Relaxed", "Intense", "Sentimental", "Cheerful", "Exuberant", "Reflective",
                  "Carefree", "Sensual", "Angry", "Dreamy", "Brooding", "Uplifting"]


class TagIndex:
    """Moods and styles, which Plex only returns on per-item lookups."""

    def __init__(self, client: PlexClient, path: Path | None = None):
        self.client, self.path = client, path
        self.moods: dict[str, list[str]] = {}    # track -> moods
        self.styles: dict[str, list[str]] = {}   # album -> styles
        self.kinds: dict[str, str] = {}          # album -> kind
        self.task: asyncio.Task | None = None
        self.ready = False
        if path and path.exists():
            try:
                d = json.loads(path.read_text())
                self.moods, self.styles, self.kinds = d["moods"], d["styles"], d["kinds"]
                self.ready = True
            except (ValueError, KeyError, OSError):
                pass

    def start(self, lib: Library):
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self.build(lib))

    async def _batch(self, keys: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(keys), 200):
            c = await self.client._get(f"/library/metadata/{','.join(keys[i:i + 200])}", excludeElements="Media")
            out += c.get("Metadata", [])
            await asyncio.sleep(0.05)
        return out

    async def build(self, lib: Library):
        if not hasattr(self.client, "_media"):
            self.ready = True
            return
        try:
            albums = [k for k in lib.albums if k not in self.styles]
            tracks = [k for k in lib.tracks if k not in self.moods]
            for a in await self._batch(albums):
                k = str(a["ratingKey"])
                self.styles[k] = _tags(a, "Style")
                kind = (_tags(a, "Subformat") or _tags(a, "Format") or ["Album"])[0]
                if kind != "Album":
                    self.kinds[k] = kind
            for m in await self._batch(tracks):
                self.moods[str(m["ratingKey"])] = _tags(m, "Mood")
            self.ready = True
            if self.path and (albums or tracks):
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"moods": self.moods, "styles": self.styles, "kinds": self.kinds}))
                tmp.replace(self.path)
                log.info("Indexed moods and styles")
        except (PlexError, OSError) as e:
            log.warning("Tag indexing failed: %s", e)

    async def wait(self, timeout: float = 20):
        if not self.ready and self.task:
            try:
                await asyncio.wait_for(asyncio.shield(self.task), timeout)
            except asyncio.TimeoutError:
                pass


def _album(c: PlexClient, a: Album) -> Album:
    kind = c.tags.kinds.get(a.rating_key) if c.tags else None
    return a.model_copy(update={"kind": kind}) if kind else a


def _albums(c, items) -> list[Album]:
    return [_album(c, a) for a in items]


def _pop(x):
    return -x.popularity


def unique(tracks, n: int, per_artist: int = 0) -> list[Track]:
    pool, seen = Pool(), Counter()
    for t in tracks:
        a = artist_id(t.artist)
        if per_artist and seen[a] >= per_artist:
            continue
        before = len(pool)
        pool.add([t])
        seen[a] += len(pool) - before
        if len(pool) >= n:
            break
    return pool.items


def _mine(lib: Library) -> list[Track]:
    return [t for t in lib.tracks.values() if t.last_viewed_at or t.user_rating or t.view_count]


def _recent_albums(lib: Library, n=18) -> list[Album]:
    out: dict[str, Album] = {}
    for t in sorted((t for t in _mine(lib) if t.last_viewed_at), key=lambda t: -t.last_viewed_at):
        if t.album_key in lib.albums:
            out.setdefault(t.album_key, lib.albums[t.album_key])
        if len(out) >= n:
            break
    return list(out.values())


def _top_artists(lib: Library, n=18) -> list[Artist]:
    w = Counter()
    for t in _mine(lib):
        if t.artist_key in lib.artists and norm(lib.artists[t.artist_key].title) != "various artists":
            w[t.artist_key] += t.view_count + (3 if t.user_rating >= 8 else 0)
    return [lib.artists[k] for k, v in w.most_common(n) if v > 0]


def _on_day(lib: Library, today: date) -> list[Album]:
    day = today.strftime("%m-%d")
    if day == "01-01":  # Plex's placeholder for an unknown release day
        return []
    return [a for a in lib.albums.values() if a.released and a.released[5:10] == day
            and a.released[:4] < str(today.year)]


def _tag_counts(c: PlexClient, lib: Library, kind: str) -> Counter:
    if kind == "genre":
        return Counter(g for a in lib.albums.values() for g in a.genres)
    if kind == "decade":
        return Counter(f"{a.year // 10 * 10}s" for a in lib.albums.values() if a.year)
    if kind == "style":
        return Counter(s for k in lib.albums for s in c.tags.styles.get(k, []))
    if kind == "mood":
        return Counter(m for k in lib.tracks for m in c.tags.moods.get(k, []))
    raise PlexError("Unknown category.", 404)


def _tagged(c: PlexClient, lib: Library, kind: str, name: str) -> tuple[list[Album], list[Track]]:
    if kind == "mood":
        tracks = [t for k, t in lib.tracks.items() if name in c.tags.moods.get(k, ())]
        counts = Counter(t.album_key for t in tracks)
        albums = [lib.albums[k] for k, _ in counts.most_common() if k in lib.albums]
        albums.sort(key=lambda a: -(counts[a.rating_key] >= 3))
        return albums, tracks
    if kind == "genre":
        albums = [a for a in lib.albums.values() if name in a.genres]
    elif kind == "style":
        albums = [a for k, a in lib.albums.items() if name in c.tags.styles.get(k, ())]
    elif kind == "decade":
        albums = [a for a in lib.albums.values() if a.year and f"{a.year // 10 * 10}s" == name]
    else:
        raise PlexError("Unknown category.", 404)
    return albums, [lib.tracks[k] for a in albums for k in lib.album_tracks.get(a.rating_key, [])]


def _tag_list(c, lib, kind, n=None):
    counts = _tag_counts(c, lib, kind)
    if kind == "decade":
        items = sorted(counts.items(), reverse=True)
    elif kind == "mood":
        items = sorted(counts.items(), key=lambda kv: (FEATURED_MOODS.index(kv[0]) if kv[0] in FEATURED_MOODS else 99, -kv[1]))
    else:
        items = counts.most_common(n)
    return [{"name": k, "count": v} for k, v in items[:n]]


async def home(c: PlexClient, today: date) -> dict:
    lib = await c.library()
    mine = _mine(lib)
    albums = list(lib.albums.values())
    day = [a for a in _on_day(lib, today) if a.artist_key not in c.hidden_artists]
    rng = random.Random(f"{today}{c.user_id}")
    pool = sorted((a for a in albums if a.artist_key not in c.hidden_artists), key=_pop)[:600]
    return {
        "recent": _albums(c, _recent_albums(lib)),
        "top_artists": _top_artists(lib),
        "most_played": unique(sorted((t for t in mine if t.view_count), key=lambda t: (-t.view_count, -score(t))), 12),
        "on_this_day": _albums(c, sorted(day, key=_pop)[:18]),
        "added": _albums(c, sorted(albums, key=lambda a: -a.added_at)[:18]),
        "rediscover": _albums(c, rng.sample(pool, min(18, len(pool)))),
        "popular_artists": sorted((a for a in lib.artists.values() if a.track_count and a.rating_key not in c.hidden_artists), key=_pop)[:18],
        "moods": _tag_list(c, lib, "mood", 12),
    }


async def categories(c: PlexClient) -> dict:
    lib = await c.library()
    return {k: _tag_list(c, lib, k) for k in ("genre", "decade", "mood", "style")} | {"indexing": not c.tags.ready}


async def category(c: PlexClient, kind: str, name: str) -> dict:
    lib = await c.library()
    if kind in ("mood", "style"):
        await c.tags.wait()
    albums, tracks = _tagged(c, lib, kind, name)
    albums = sorted(albums, key=_pop)
    w = Counter()
    for t in tracks:
        if t.artist_key in lib.artists:
            w[t.artist_key] = max(w[t.artist_key], t.rating_count + 1)
    return {
        "kind": kind, "name": name, "track_count": len(tracks),
        "tracks": unique(sorted((t for t in tracks if not c.blocked(t)), key=score, reverse=True), 100, per_artist=4),
        "albums": _albums(c, albums[:120]),
        "artists": [lib.artists[k] for k, _ in w.most_common(24)],
    }


def _sorted(items, sort: str):
    keys = {"popular": _pop, "name": lambda x: norm(x.title).removeprefix("the "),
            "added": lambda x: -getattr(x, "added_at", 0), "newest": lambda x: -(getattr(x, "year", 0) or 0),
            "oldest": lambda x: getattr(x, "year", 0) or 9999}
    return sorted(items, key=keys.get(sort, _pop))


def _page(items, offset, limit):
    return {"total": len(items), "items": items[offset:offset + limit]}


async def artists(c, sort, q, offset, limit):
    lib = await c.library()
    items = [a for a in lib.artists.values() if a.track_count and norm(q) in norm(a.title)]
    return _page(_sorted(items, sort), offset, limit)


async def albums(c, sort, q, offset, limit):
    lib = await c.library()
    nq = norm(q)
    items = [a for a in lib.albums.values() if not nq or nq in norm(f"{a.title} {a.artist}")]
    page = _page(_sorted(items, sort), offset, limit)
    return page | {"items": _albums(c, page["items"])}


async def songs(c, sort, q, offset, limit):
    lib = await c.library()
    words = norm(q).split()
    items = [t for text, t in lib.index if all(w in text for w in words)] if words else list(lib.tracks.values())
    added = lambda t: lib.albums[t.album_key].added_at if t.album_key in lib.albums else 0
    keys = {"popular": lambda t: -t.rating_count, "name": lambda t: t.title.lower(), "artist": lambda t: (t.artist.lower(), t.title.lower()),
            "added": lambda t: -added(t), "newest": lambda t: -(t.year or 0), "oldest": lambda t: t.year or 9999,
            "played": lambda t: (-t.view_count, -t.rating_count)}
    return _page(sorted(items, key=keys[sort]), offset, limit)


async def search_albums(c, q: str, n=12) -> list[Album]:
    lib = await c.library()
    nq = norm(q)
    words = nq.split()
    if not words:
        return []
    hits = [a for a in lib.albums.values() if all(w in norm(f"{a.title} {a.artist}") for w in words)]
    hits.sort(key=lambda a: (nq not in norm(a.title), -a.popularity))
    return _albums(c, hits[:n])


async def artist(c: PlexClient, key: str) -> dict:
    lib = await c.library()
    if key not in lib.artists:
        raise PlexError("That artist wasn't found.", 404)
    m = await c._item(key)
    own = [lib.tracks[k] for k in lib.artist_tracks.get(key, [])]
    by_name = {norm(a.title): a for a in lib.artists.values() if a.track_count}
    similar = [by_name[n] for n in map(norm, _tags(m, "Similar")) if n in by_name and by_name[n].rating_key != key]
    disco = sorted((lib.albums[k] for k in lib.artist_albums.get(key, [])), key=lambda a: a.released or str(a.year or ""), reverse=True)
    appears = {t.album_key for t in lib.by_artist.get(norm(lib.artists[key].title), []) if t.artist_key != key}
    return {
        "artist": lib.artists[key], "summary": m.get("summary", ""),
        "genres": _tags(m, "Genre"), "styles": _tags(m, "Style")[:8],
        "tracks": unique(sorted(own, key=lambda t: (-t.rating_count, -score(t))), 50),
        "albums": _albums(c, disco),
        "appears_on": _albums(c, sorted((lib.albums[k] for k in appears if k in lib.albums), key=_pop)[:24]),
        "similar": [a for a in similar if a.rating_key not in c.hidden_artists][:18],
    }


async def album(c: PlexClient, key: str) -> dict:
    lib = await c.library()
    if key not in lib.albums:
        raise PlexError("That album wasn't found.", 404)
    a = lib.albums[key]
    m = await c._item(key)
    more = [lib.albums[k] for k in lib.artist_albums.get(a.artist_key, []) if k != key]
    return {
        "album": _album(c, a), "summary": m.get("summary", ""), "label": m.get("studio", ""),
        "styles": _tags(m, "Style")[:6], "moods": _tags(m, "Mood")[:6],
        "tracks": [lib.tracks[k] for k in lib.album_tracks.get(key, [])],
        "more": _albums(c, sorted(more, key=_pop)[:12]),
    }


async def collection(c: PlexClient, name: str) -> list[Track]:
    lib = await c.library()
    mine = _mine(lib)
    if name == "liked":
        return sorted((t for t in mine if t.user_rating >= 8), key=lambda t: (-t.user_rating, -(t.last_viewed_at or 0)))[:1000]
    if name == "recent":
        return sorted((t for t in mine if t.last_viewed_at), key=lambda t: -t.last_viewed_at)[:200]
    if name == "top":
        return sorted((t for t in mine if t.view_count), key=lambda t: -t.view_count)[:200]
    raise PlexError("Unknown collection.", 404)


async def index_lyrics(c: PlexClient, limit: int):
    """Slowly index Plex lyrics of played and well-known songs so they can be searched."""
    from .lyrics import parse_lyrics
    if not hasattr(c, "_media"):
        return
    try:
        lib = await c.library()
        top = unique(sorted(lib.tracks.values(), key=lambda t: (-bool(t.view_count), -t.rating_count)), limit)
        todo = [t.rating_key for t in top if not c.store.has_lyrics(t.rating_key)]
        for i in range(0, len(todo), 50):
            items = (await c._get(f"/library/metadata/{','.join(todo[i:i + 50])}")).get("Metadata", [])
            for m in items:
                _, part = c._media(m)
                s = next((s for s in part.get("Stream", []) if s.get("streamType") in (4, "4") and s.get("key")), None)
                body = ""
                if s:
                    try:
                        body = "\n".join(ln.text for ln in parse_lyrics((await c._request("GET", s["key"])).text))
                    except PlexError as e:
                        if e.upstream is None:
                            raise
                    await asyncio.sleep(0.5)
                c.store.add_lyrics(str(m["ratingKey"]), body)
    except PlexError as e:
        log.warning("Lyrics indexing stopped: %s", e.message)
