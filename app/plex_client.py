"""Async wrapper around the Plex REST API. The token never leaves the server."""
import asyncio
import logging
import re
import re
import time
import unicodedata
import uuid
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace

import httpx

from . import config
from .config import Settings
from .lyrics import OnlineLyrics, bundle, parse_lyrics, plex_credit, rank
from .models import Album, Artist, NowPlaying, Playlist, PlaylistResponse, Track, TrackDetails

log = logging.getLogger("hits-radio")
logging.getLogger("httpx").setLevel(logging.WARNING)

IDENTIFIER = "com.plexapp.plugins.library"
PAGE_SIZE = 2000
PLAYLIST_CHUNK = 100
# Formats browsers can usually play directly.
DIRECT_CODECS = {"mp3", "aac", "flac", "opus", "vorbis", "mp4", "pcm"}
# Plex counts a play by itself near the end of a track. We scrobble explicitly,
# so keep reported progress below that point to avoid counting twice.
TIMELINE_CAP = 0.8
PERSONAL = ("userRating", "viewCount", "lastViewedAt", "skipCount")
BLANK = {"user_rating": 0.0, "view_count": 0, "skip_count": 0, "last_viewed_at": None}


class PlexError(Exception):
    def __init__(self, message: str, status: int = 502, upstream: int | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.upstream = upstream


def _int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


_APOS = re.compile(r"['’‘`]")
_PUNCT = re.compile(r"[\W_]+")


def norm(text: str) -> str:
    """Fold accents and punctuation so 'blink-182' finds 'blink‐182'."""
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(ch))
    return _PUNCT.sub(" ", _APOS.sub("", text)).strip()


def _tag_id(tag: dict) -> str:
    return str(tag.get("id") or str(tag.get("filter", "")).partition("=")[2])


def _tags(item: dict, name: str) -> list[str]:
    return [t["tag"] for t in item.get(name) or [] if t.get("tag")]


def parse_track(m: dict) -> Track:
    album_artist = m.get("grandparentTitle") or ""
    return Track(
        rating_key=str(m["ratingKey"]),
        title=m.get("title") or "Unknown track",
        artist=m.get("originalTitle") or album_artist or "Unknown artist",
        album_artist=album_artist,
        artist_key=str(m.get("grandparentRatingKey") or ""),
        album=m.get("parentTitle") or "",
        album_key=str(m.get("parentRatingKey") or ""),
        year=_int(m.get("parentYear") or m.get("year"), None),
        duration=_int(m.get("duration")),
        has_art=bool(m.get("parentThumb") or m.get("thumb") or m.get("grandparentThumb")),
        rating_count=_int(m.get("ratingCount")),
        user_rating=_float(m.get("userRating")),
        view_count=_int(m.get("viewCount")),
        skip_count=_int(m.get("skipCount")),
        last_viewed_at=_int(m.get("lastViewedAt"), None),
        distance=_float(m.get("distance"), None),
        index=_int(m.get("index")),
        disc=_int(m.get("parentIndex"), 1) or 1,
        item_id=str(m["playlistItemID"]) if m.get("playlistItemID") else None,
        analyzed=bool(m.get("musicAnalysisVersion")),
    )


@dataclass
class Library:
    tracks: dict[str, Track] = field(default_factory=dict)
    artists: dict[str, Artist] = field(default_factory=dict)
    album_genres: dict[str, list[str]] = field(default_factory=dict)
    artist_genres: dict[str, list[str]] = field(default_factory=dict)
    index: list[tuple[str, Track]] = field(default_factory=list)
    by_artist: dict[str, list[Track]] = field(default_factory=dict)
    has_analysis: bool = False
    album_keys: set[str] = field(default_factory=set)
    albums: dict[str, Album] = field(default_factory=dict)
    album_tracks: dict[str, list[str]] = field(default_factory=dict)
    artist_albums: dict[str, list[str]] = field(default_factory=dict)
    artist_tracks: dict[str, list[str]] = field(default_factory=dict)
    vocab: Counter = field(default_factory=Counter)
    loaded_at: float = 0.0

    def genres_for(self, t: Track) -> list[str]:
        return self.album_genres.get(t.album_key) or self.artist_genres.get(t.artist_key) or []


@dataclass
class PlayState:
    baseline: int
    scrobbled: bool = False


class PlexClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 catalog: "PlexClient | None" = None, user_id: str = "", owner: bool = False):
        self.s = settings
        # A signed-in user's client borrows shared metadata from `catalog` (the
        # server owner's client) and layers this user's own stats on top.
        self.catalog = catalog
        self.user_id = user_id
        self.owner = owner
        self.client_id = f"{config.CLIENT_ID}-{user_id}" if user_id else config.CLIENT_ID
        self.revoked = False
        self.http = httpx.AsyncClient(
            base_url=settings.plex_url,
            transport=transport,
            timeout=httpx.Timeout(30, connect=5),
            headers={
                "Accept": "application/json",
                "X-Plex-Token": settings.plex_token,
                "X-Plex-Client-Identifier": self.client_id,
                "X-Plex-Product": "HouseDJ",
                "X-Plex-Device-Name": "HouseDJ",
                "X-Plex-Platform": "Chrome",
            },
        )
        self.machine_id = ""
        self.section = ""
        self.library_name = settings.library
        self._lib: Library | None = None
        self._lib_lock = asyncio.Lock()
        self._refresh: asyncio.Task | None = None
        self._playlist_lock = asyncio.Lock()
        self._play_lock = asyncio.Lock()
        self._plays: OrderedDict[str, PlayState] = OrderedDict()
        self._nearest: OrderedDict[tuple, tuple[float, list[Track]]] = OrderedDict()
        self._art: dict[str, str] = catalog._art if catalog else {}
        self._related: OrderedDict[str, tuple] = catalog._related if catalog else OrderedDict()
        self.online = catalog.online if catalog else (OnlineLyrics() if settings.lyrics_online else None)
        self.tags = catalog.tags if catalog else None
        self.on_load = None
        self._list_art: dict[str, str] = {}
        self.hidden_tracks: set[str] = set()
        self.hidden_artists: set[str] = set()
        self.followed: set[str] = set()
        self.store = catalog.store if catalog else None
        self._hist: tuple[float, list] = (0, [])
        self._global: tuple[float, list] = (0, [])

    async def close(self):
        if self._refresh:
            self._refresh.cancel()
        await self.http.aclose()
        if self.online and not self.catalog:
            await self.online.close()

    def blocked(self, t: Track) -> bool:
        return bool(self.hidden_tracks or self.hidden_artists) and (
            t.rating_key in self.hidden_tracks or t.artist_key in self.hidden_artists)

    # ---------- transport ----------
    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        if not self.s.plex_token:
            raise PlexError("PLEX_TOKEN is not set. Add it to .env and restart.", 503)
        try:
            r = await self.http.request(method, path, **kw)
        except httpx.TimeoutException:
            raise PlexError("Plex took too long to respond.", 504)
        except httpx.HTTPError:
            raise PlexError(f"Can't reach Plex at {self.s.plex_url}.", 503)
        if r.status_code == 401:
            if self.catalog:
                self.revoked = True
                raise PlexError("Your Plex sign-in expired. Please sign in again.", 401, 401)
            raise PlexError("Plex rejected the token. Check PLEX_TOKEN.", 502, 401)
        if r.status_code == 404:
            raise PlexError("That item wasn't found in Plex.", 404, 404)
        if r.status_code >= 400:
            raise PlexError(f"Plex returned an error ({r.status_code}).", 502, r.status_code)
        return r

    async def _get(self, path: str, method: str = "GET", **params) -> dict:
        r = await self._request(method, path, params=params or None)
        if not r.content:
            return {}
        try:
            return r.json().get("MediaContainer", {})
        except ValueError:
            raise PlexError("Plex sent an unexpected response. Check PLEX_URL.")

    async def connect(self):
        if self.section:
            return
        root = await self._get("/")
        sections = (await self._get("/library/sections")).get("Directory", [])
        music = [d for d in sections if d.get("type") == "artist"]
        match = next((d for d in music if d.get("title", "").lower() == self.s.library.lower()), None)
        if not match and self.catalog:
            raise PlexError(f"This Plex account doesn't have access to the {self.s.library} library.", 403)
        if not match:
            names = ", ".join(d.get("title", "") for d in music) or "none"
            raise PlexError(f"Music library '{self.s.library}' not found. Available: {names}.", 503)
        self.machine_id = root.get("machineIdentifier", "")
        self.section = str(match["key"])
        self.library_name = match["title"]

    async def _all(self, type_: int, **params) -> list[dict]:
        await self.connect()
        return (await self._get(f"/library/sections/{self.section}/all", type=type_, **params)).get("Metadata", [])

    async def _paged(self, type_: int) -> list[dict]:
        await self.connect()
        out, start = [], 0
        while True:
            c = await self._get(
                f"/library/sections/{self.section}/all", type=type_,
                **{"X-Plex-Container-Start": start, "X-Plex-Container-Size": PAGE_SIZE},
            )
            page = c.get("Metadata", [])
            out.extend(page)
            start += len(page)
            total = _int(c.get("totalSize"), start)
            if not page or start >= total:
                return out

    # ---------- library cache ----------
    def _remember(self, m: dict) -> Track:
        t = parse_track(m)
        art = m.get("parentThumb") or m.get("thumb") or m.get("grandparentThumb")
        if art:
            self._art[t.album_key or t.rating_key] = art
        if m.get("grandparentThumb") and t.artist_key:
            self._art[t.artist_key] = m["grandparentThumb"]
        return t

    async def _load(self) -> Library:
        if self.catalog:
            return await self._load_personal()
        return await self._load_full(strip=True)

    async def _load_personal(self) -> Library:
        await self.connect()
        path = f"/library/sections/{self.section}/all"
        query = "type=10&push=1&" + "&or=1&".join(f"{f}>>=0" for f in PERSONAL) + "&pop=1"
        try:
            base = await self.catalog.library()
            count, mine = await asyncio.gather(
                self._get(path, type=10, **{"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 0}),
                self._get(f"{path}?{query}"))
        except PlexError as e:
            if self.revoked or e.upstream is None:
                raise
            return await self._load_full()
        if _int(count.get("totalSize"), -1) != len(base.tracks):
            # Restricted access or a library change: load exactly what this user can see.
            return await self._load_full()
        tracks = dict(base.tracks)
        for m in mine.get("Metadata", []):
            k = str(m["ratingKey"])
            if k in tracks:
                t = parse_track(m)
                tracks[k] = tracks[k].model_copy(update={f: getattr(t, f) for f in BLANK})
        self._lib = replace(
            base, tracks=tracks, loaded_at=time.time(),
            index=[(text, tracks[t.rating_key]) for text, t in base.index],
            by_artist={a: [tracks[t.rating_key] for t in ts] for a, ts in base.by_artist.items()})
        return self._lib

    async def _load_full(self, strip: bool = False) -> Library:
        tracks, albums, artists = await asyncio.gather(self._paged(10), self._paged(9), self._paged(8))
        lib = Library(loaded_at=time.time())
        for a in albums:
            k = str(a["ratingKey"])
            g = _tags(a, "Genre")
            if g:
                lib.album_genres[k] = g
            if a.get("thumb"):
                self._art[k] = a["thumb"]
            lib.albums[k] = Album(
                rating_key=k, title=a.get("title") or "Unknown album", artist=a.get("parentTitle") or "",
                artist_key=str(a.get("parentRatingKey") or ""), year=_int(a.get("year"), None),
                released=a.get("originallyAvailableAt"), added_at=_int(a.get("addedAt")),
                has_art=bool(a.get("thumb")), genres=g)
        for a in artists:
            k = str(a["ratingKey"])
            if a.get("thumb"):
                self._art[k] = a["thumb"]
            if g := _tags(a, "Genre"):
                lib.artist_genres[k] = g
            lib.artists[k] = Artist(rating_key=k, title=a.get("title", ""), has_art=bool(a.get("thumb")), genres=g)
        lib.has_analysis = any(m.get("musicAnalysisVersion") for m in tracks)
        for m in tracks:
            t = self._remember(m)
            t.analyzed = t.analyzed or not lib.has_analysis
            if strip:
                for f, v in BLANK.items():
                    setattr(t, f, v)
            lib.tracks[t.rating_key] = t
            lib.album_keys.add(t.album_key)
            lib.by_artist.setdefault(norm(t.artist), []).append(t)
            lib.index.append((norm(f"{t.title} {t.artist} {t.album}"), t))
            lib.album_tracks.setdefault(t.album_key, []).append(t.rating_key)
            lib.artist_tracks.setdefault(t.artist_key, []).append(t.rating_key)
            if t.album_key and t.album_key not in lib.albums:
                lib.albums[t.album_key] = Album(rating_key=t.album_key, title=t.album or "Unknown album",
                                                has_art=t.has_art)
            if al := lib.albums.get(t.album_key):
                al.artist = al.artist or t.album_artist
                al.artist_key = al.artist_key or t.artist_key
                al.year = al.year or t.year
                al.has_art = al.has_art or t.has_art
                al.track_count += 1
                al.popularity = max(al.popularity, t.rating_count)
            if t.artist_key in lib.artists:
                ar = lib.artists[t.artist_key]
                ar.track_count += 1
                ar.popularity = max(ar.popularity, t.rating_count)
        lib.albums = {k: a for k, a in lib.albums.items() if a.track_count}
        for k, ks in lib.album_tracks.items():
            ks.sort(key=lambda x: (lib.tracks[x].disc, lib.tracks[x].index))
        for al in lib.albums.values():
            al.genres = al.genres or lib.artist_genres.get(al.artist_key, [])
            lib.artist_albums.setdefault(al.artist_key, []).append(al.rating_key)
            if al.artist_key in lib.artists:
                lib.artists[al.artist_key].album_count += 1
        self._lib = lib
        if self.on_load:
            self.on_load(lib)
        log.info("Loaded %d tracks from %s", len(lib.tracks), self.library_name)
        return lib

    async def library(self, force: bool = False) -> Library:
        if force and self.catalog:
            await self.catalog.library(force=True)
            self._nearest.clear()
        if force or self._lib is None:
            async with self._lib_lock:
                if force or self._lib is None:
                    return await self._load()
        stale = time.time() - self._lib.loaded_at > self.s.cache_seconds
        if stale and (self._refresh is None or self._refresh.done()):
            self._refresh = asyncio.create_task(self._background_refresh())
        return self._lib

    async def _background_refresh(self):
        try:
            async with self._lib_lock:
                await self._load()
        except PlexError as e:
            log.warning("Library refresh failed: %s", e.message)
            if self._lib:
                self._lib.loaded_at = time.time() - self.s.cache_seconds + 60

    # ---------- lookup ----------
    async def _item(self, key: str) -> dict:
        items = (await self._get(f"/library/metadata/{key}")).get("Metadata", [])
        if not items:
            raise PlexError("That item wasn't found in Plex.", 404)
        return items[0]

    async def _track_item(self, key: str) -> dict:
        m = await self._item(key)
        if m.get("type") != "track":
            raise PlexError("That item isn't a music track.", 400)
        return m

    async def seed(self, key: str) -> Track:
        """Resolve a track, or pick the best-known track for an artist or album."""
        m = await self._item(key)
        if m.get("type") == "track":
            return self._with_analysis(self._remember(m))
        if m.get("type") not in ("artist", "album"):
            raise PlexError("Pick a track, artist or album to start radio.", 400)
        leaves = [self._remember(x) for x in (await self._get(f"/library/metadata/{key}/allLeaves")).get("Metadata", [])]
        if not leaves:
            raise PlexError("No tracks found for that selection.", 404)
        leaves = [self._with_analysis(t) for t in leaves]
        return max(leaves, key=lambda t: (t.analyzed, t.rating_count, t.user_rating, t.view_count))

    def _with_analysis(self, t: Track) -> Track:
        if self._lib and not self._lib.has_analysis:
            t.analyzed = True
        return t

    async def search(self, q: str, limit: int = 20) -> tuple[list[Track], list[Artist]]:
        lib = await self.library()
        q = norm(q)
        words = q.split()
        if not words:
            return [], []

        def rank(title: str):
            title = norm(title)
            return 0 if title == q else 1 if title.startswith(q) else 2 if q in title else 3

        hits = [t for text, t in lib.index if all(w in text for w in words)]
        hits.sort(key=lambda t: (rank(t.title), -t.rating_count, -t.view_count))
        arts = [a for a in lib.artists.values() if a.track_count and all(w in norm(a.title) for w in words)]
        arts.sort(key=lambda a: (rank(a.title), -a.popularity, -a.track_count))
        return hits[:limit], arts[:8]

    async def now_playing(self) -> list[NowPlaying]:
        await self.connect()
        # Only the server owner may list sessions, so look them up there and
        # keep just this user's.
        source = self.catalog or self
        mine = "1" if self.owner else self.user_id
        try:
            sessions = (await source._get("/status/sessions")).get("Metadata", [])
        except PlexError as e:
            if e.upstream in (401, 403):
                raise PlexError("Seeing active sessions needs the Plex server owner's token.", 403)
            raise
        out = []
        for m in sessions:
            player = m.get("Player") or {}
            if m.get("type") != "track" or str(player.get("machineIdentifier", "")).startswith(config.CLIENT_ID):
                continue
            if str(m.get("librarySectionID", self.section)) != self.section:
                continue
            if self.catalog:
                if str((m.get("User") or {}).get("id", "")) != mine:
                    continue
                m = {**await self._track_item(str(m["ratingKey"])), "User": m.get("User")}
            out.append(NowPlaying(
                track=self._remember(m),
                player=player.get("title") or player.get("product") or "",
                user=(m.get("User") or {}).get("title", ""),
                state=player.get("state", ""),
            ))
        out.sort(key=lambda n: n.state != "playing")
        return out

    # ---------- sonic ----------
    async def nearest(self, key: str, limit: int, max_distance: float) -> list[Track]:
        ck = (key, limit, round(max_distance, 3))
        hit = self._nearest.get(ck)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        try:
            c = await self._get(f"/library/metadata/{key}/nearest", limit=limit, maxDistance=max_distance)
            tracks = [self._remember(m).model_copy(update={"analyzed": True}) for m in c.get("Metadata", []) if str(m.get("ratingKey")) != key]
        except PlexError as e:
            if e.upstream is None or e.upstream == 401:
                raise
            log.info("No sonic data for %s (%s)", key, e.upstream)
            tracks = []
        self._nearest[ck] = (time.time(), tracks)
        while len(self._nearest) > 40:
            self._nearest.popitem(last=False)
        return tracks

    async def _tagged(self, field_: str, tag: dict) -> tuple[str, list[str]]:
        tid = _tag_id(tag)
        if not tid:
            return "", []
        try:
            items = await self._all(10, sort="ratingCount:desc", **{
                field_: tid, "X-Plex-Container-Start": 0, "X-Plex-Container-Size": 400})
        except PlexError as e:
            log.info("%s lookup failed: %s", field_, e.message)
            return "", []
        return tag.get("tag", ""), [str(m["ratingKey"]) for m in items]

    async def _item_or_empty(self, key: str) -> dict:
        if not key:
            return {}
        try:
            return await self._item(key)
        except PlexError:
            return {}

    async def related(self, seed: Track) -> list[tuple[str, str, list[Track]]]:
        """Non-sonic neighbours, closest first: similar artists, shared moods, shared styles."""
        lib = await self.library()
        hit = self._related.get(seed.rating_key)
        if not hit:
            compilation = norm(seed.album_artist) in ("various artists", "")
            artist_key = "" if compilation else seed.artist_key
            if compilation:
                same = lib.by_artist.get(norm(seed.artist), [])
                artist_key = next((t.artist_key for t in same if norm(t.album_artist) == norm(seed.artist)), "")
            track, album, artist = await asyncio.gather(
                self._item_or_empty(seed.rating_key),
                self._item_or_empty("" if compilation else seed.album_key),
                self._item_or_empty(artist_key))
            moods = (track.get("Mood") or album.get("Mood") or [])[:6]
            styles = album.get("Style") or artist.get("Style") or []
            field_ = "album.style" if album.get("Style") else "artist.style"
            results = await asyncio.gather(
                *(self._tagged("mood", m) for m in moods),
                *(self._tagged(field_, s) for s in styles[:5]))
            hit = self._related[seed.rating_key] = (
                [norm(n) for n in _tags(artist, "Similar")], results[:len(moods)], results[len(moods):])
            while len(self._related) > 30:
                self._related.popitem(last=False)
        similar, moods, styles = hit
        out = []
        near = [t for name in similar for t in sorted(lib.by_artist.get(name, []), key=lambda t: -t.rating_count)[:6]]
        if near:
            out.append(("similar", seed.artist, near))
        in_style = {k for _, ks in styles for k in ks}
        genres = set(lib.genres_for(seed))
        for kind, groups in (("mood", moods), ("style", styles)):
            groups = [(n, ks) for n, ks in groups if ks]
            if not groups:
                continue
            # Rarer tags say more; tracks sharing several tags rank highest.
            weight: dict[str, float] = {}
            for _, ks in groups:
                for k in ks:
                    weight[k] = weight.get(k, 0) + 1 / (len(ks) ** 0.5)
            if kind == "mood":
                # Moods cross genres, so favour tracks that also share a style or genre.
                for k in weight:
                    if k in in_style:
                        weight[k] *= 3
                    elif genres and k in lib.tracks and not genres & set(lib.genres_for(lib.tracks[k])):
                        weight[k] /= 3
            ranked = sorted(weight, key=weight.get, reverse=True)
            names = ", ".join(n for n, _ in sorted(groups, key=lambda g: len(g[1]))[:2])
            out.append((kind, names, [lib.tracks[k] for k in ranked if k in lib.tracks]))
        return out

    # ---------- details & media ----------
    @staticmethod
    def _media(m: dict) -> tuple[dict, dict]:
        media = (m.get("Media") or [{}])[0]
        return media, (media.get("Part") or [{}])[0]

    async def details(self, key: str) -> TrackDetails:
        m = await self._track_item(key)
        t = self._remember(m)
        media, part = self._media(m)
        async def from_plex():
            streams = [s for s in part.get("Stream", []) if _int(s.get("streamType")) == 4 and s.get("key")]
            streams.sort(key=lambda s: not (s.get("timed") in (1, "1", True) or s.get("codec") == "lrc"))
            for s in streams[:2]:
                try:
                    body = (await self._request("GET", s["key"])).text
                except PlexError:
                    continue
                if lines := parse_lyrics(body):
                    return bundle(lines, "Plex", plex_credit(body))
            return bundle([], "")

        if self.online:
            lyr, other = await asyncio.gather(from_plex(), self.online.find(t))
            if rank(other) > rank(lyr):
                lyr = other
        else:
            lyr = await from_plex()
        if self.store and lyr.lines and not self.store.has_lyrics(key, filled=True):
            self.store.add_lyrics(key, "\n".join(ln.text for ln in lyr.lines))
        genres = _tags(m, "Genre") or (self._lib.genres_for(t) if self._lib else [])
        return TrackDetails(
            track=t, genres=genres, moods=_tags(m, "Mood"),
            codec=media.get("audioCodec", ""), bitrate=_int(media.get("bitrate"), None),
            lyrics=lyr.lines, lyrics_synced=lyr.synced, lyrics_word_synced=lyr.word_synced,
            lyrics_source=lyr.source, lyrics_credit=lyr.credit,
        )

    async def _open(self, path: str, **kw) -> httpx.Response:
        if not self.s.plex_token:
            raise PlexError("PLEX_TOKEN is not set.", 503)
        req = self.http.build_request("GET", path, **kw)
        try:
            r = await self.http.send(req, stream=True)
        except httpx.HTTPError:
            raise PlexError("Can't reach Plex.", 503)
        if r.status_code >= 400 and r.status_code != 416:
            await r.aclose()
            raise PlexError(f"Plex couldn't stream this ({r.status_code}).", 502, r.status_code)
        return r

    async def audio_info(self, key: str) -> dict:
        media, part = self._media(await self._track_item(key))
        s = next((s for s in part.get("Stream", []) if _int(s.get("streamType")) == 2), {})
        codec = (media.get("audioCodec") or "").lower()
        types = {"mp3": "audio/mpeg", "aac": "audio/mp4", "flac": "audio/flac", "opus": "audio/ogg",
                 "vorbis": "audio/ogg", "pcm": "audio/wav", "mp4": "audio/mp4"}
        return {"gain": _float(s.get("gain"), None), "bitrate": _int(media.get("bitrate")),
                "direct": codec in DIRECT_CODECS, "type": types.get(codec, "audio/mpeg") if codec in DIRECT_CODECS else "audio/mpeg"}

    async def stream(self, key: str, range_header: str | None, transcode: bool, offset: float, bitrate: int = 0):
        media, part = self._media(await self._track_item(key))
        codec = (media.get("audioCodec") or "").lower()
        transcode = transcode or bool(bitrate)
        if not transcode and part.get("key") and (codec in DIRECT_CODECS or not codec):
            headers = {"Accept": "*/*", "Accept-Encoding": "identity"}
            if range_header:
                headers["Range"] = range_header
            container = re.sub(r"[^a-z0-9]", "", (media.get("container") or part.get("container") or "").lower())
            if container and codec:
                # Without a direct-play profile Plex answers 500 when it sees the
                # client (e.g. a Docker bridge address) as outside the LAN.
                headers["X-Plex-Client-Profile-Extra"] = (
                    f"add-direct-play-profile(type=musicProfile&container={container}&audioCodec={codec}&protocol=http)")
            return await self._open(part["key"], headers=headers)
        session = uuid.uuid4().hex
        params = {
            "path": f"/library/metadata/{key}", "mediaIndex": 0, "partIndex": 0,
            "protocol": "http", "directPlay": 0, "directStream": 0, "musicBitrate": bitrate or 320,
            "offset": max(0, int(offset)), "session": session,
            "X-Plex-Session-Identifier": session, "X-Plex-Client-Identifier": self.client_id,
            "X-Plex-Platform": "Chrome", "X-Plex-Product": "HouseDJ",
        }
        # Newer Plex servers refuse to start a transcode without a decision first.
        try:
            await self._request("GET", "/music/:/transcode/universal/decision", params=params)
        except PlexError as e:
            if e.upstream is None or self.revoked:
                raise
        return await self._open("/music/:/transcode/universal/start.mp3", headers={"Accept": "*/*"}, params=params)

    async def art(self, key: str, size: int) -> httpx.Response:
        path = self._art.get(key)
        if self.catalog and not self.owner and key in self.catalog._list_art and any(
                p.rating_key == key for p in await self._global_lists()):
            return await self.catalog.art(key, size)
        if key in self._list_art:
            path = self._list_art[key]
        elif self.catalog:
            lib = await self.library()
            if key not in lib.artists and key not in lib.tracks and key not in lib.album_keys:
                path = None
        if not path:
            m = await self._item(key)
            path = m.get("thumb") or m.get("parentThumb") or m.get("composite")
            if not path:
                raise PlexError("No artwork.", 404)
            self._art[key] = path
        return await self._request("GET", "/photo/:/transcode", headers={"Accept": "image/*"}, params={
            "url": path, "width": size, "height": size, "minSize": 1, "upscale": 1,
        })

    # ---------- playback ----------
    async def _timeline(self, key: str, state: str, time_ms: int, duration_ms: int, play_id: str):
        if duration_ms:
            time_ms = min(time_ms, int(duration_ms * TIMELINE_CAP))
        try:
            await self._request("POST", "/:/timeline", headers={"X-Plex-Session-Identifier": play_id}, params={
                "ratingKey": key, "key": f"/library/metadata/{key}", "identifier": IDENTIFIER,
                "state": state, "time": time_ms, "duration": duration_ms,
            })
        except PlexError as e:
            log.warning("Timeline update failed: %s", e.message)

    async def playback(self, key: str, play_id: str, state: str, time_ms: int, duration_ms: int, scrobble: bool) -> bool:
        """Report progress and, when asked, count the play once. Returns True if a play was counted."""
        pid = f"{key}:{play_id}"
        counted = False
        async with self._play_lock:
            st = self._plays.get(pid)
            if st is None:
                st = self._plays[pid] = PlayState(_int((await self._track_item(key)).get("viewCount")))
                while len(self._plays) > 200:
                    self._plays.popitem(last=False)
            if scrobble and not st.scrobbled:
                current = _int((await self._track_item(key)).get("viewCount"))
                if current <= st.baseline:
                    await self._request("GET", "/:/scrobble", params={"identifier": IDENTIFIER, "key": key})
                st.scrobbled = counted = True
                self._bump(key)
        await self._timeline(key, state, time_ms, duration_ms, play_id)
        return counted

    def _update(self, key: str, **changes):
        lib = self._lib
        if lib and key in lib.tracks:
            # Copy on write: untouched tracks are shared with other users.
            old = lib.tracks[key]
            new = lib.tracks[key] = old.model_copy(update=changes)
            group = lib.by_artist.get(norm(old.artist), [])
            group[:] = [new if t is old else t for t in group]
            lib.index = [(text, new if t is old else t) for text, t in lib.index]
        for t in (t for _, ts in self._nearest.values() for t in ts if t.rating_key == key):
            for f, v in changes.items():
                setattr(t, f, v)

    def _bump(self, key: str):
        self._hist = (0, [])
        t = self._lib.tracks.get(key) if self._lib else None
        if t is None:
            t = next((t for _, ts in self._nearest.values() for t in ts if t.rating_key == key), None)
        if t:
            self._update(key, view_count=t.view_count + 1, last_viewed_at=int(time.time()))

    async def rate(self, key: str, rating: float):
        await self._track_item(key)
        await self._request("PUT", "/:/rate", params={
            "identifier": IDENTIFIER, "key": key, "rating": rating if rating > 0 else -1})
        self._update(key, user_rating=rating)

    # ---------- playlist ----------
    def _uri(self, keys: list[str]) -> str:
        return f"server://{self.machine_id}/{IDENTIFIER}/library/metadata/{','.join(keys)}"

    async def sync_playlist(self, keys: list[str]) -> PlaylistResponse:
        await self.connect()
        keys = list(dict.fromkeys(keys))
        chunks = [keys[i:i + PLAYLIST_CHUNK] for i in range(0, len(keys), PLAYLIST_CHUNK)]
        name = self.s.playlist_name
        async with self._playlist_lock:
            lists = (await self._get("/playlists", playlistType="audio")).get("Metadata", [])
            existing = next((p for p in lists if p.get("title") == name and p.get("smart") not in (1, "1", True)), None)
            if existing:
                pid = str(existing["ratingKey"])
                # Make sure the new tracks exist before clearing the old ones.
                await self._get(f"/library/metadata/{','.join(chunks[0])}")
                try:
                    await self._request("DELETE", f"/playlists/{pid}/items")
                except PlexError as e:
                    if e.upstream is None:
                        raise
                    old = (await self._get(f"/playlists/{pid}/items")).get("Metadata", [])
                    for item in old:
                        await self._request("DELETE", f"/playlists/{pid}/items/{item['playlistItemID']}")
                for c in chunks:
                    await self._request("PUT", f"/playlists/{pid}/items", params={"uri": self._uri(c)})
            else:
                c = await self._get("/playlists", method="POST", type="audio", title=name, smart=0, uri=self._uri(chunks[0]))
                pid = str(c["Metadata"][0]["ratingKey"])
                for ch in chunks[1:]:
                    await self._request("PUT", f"/playlists/{pid}/items", params={"uri": self._uri(ch)})
        return PlaylistResponse(name=name, rating_key=pid, count=len(keys), created=not existing)

    # ---------- user playlists ----------
    @staticmethod
    def _playlist(p: dict) -> Playlist:
        return Playlist(rating_key=str(p["ratingKey"]), title=p.get("title") or "Untitled playlist",
                        track_count=_int(p.get("leafCount")), duration=_int(p.get("duration")),
                        smart=p.get("smart") in (1, "1", True), has_art=bool(p.get("composite") or p.get("thumb")),
                        updated_at=_int(p.get("updatedAt")))

    # ---------- global playlists: owner playlists everyone may play ----------
    def _is_global(self, p: Playlist) -> bool:
        chosen = self.store.get("*", "global_playlists", {}) if self.store else {}
        return chosen.get(p.rating_key, bool(re.search(self.s.global_playlists, p.title)))

    async def _global_lists(self) -> list[Playlist]:
        cat = self.catalog
        if time.time() - cat._global[0] > 60:
            try:
                cat._global = (time.time(), await cat._own_lists())
            except PlexError:
                cat._global = (time.time(), cat._global[1])
        return [p.model_copy(update={"is_global": True, "readonly": True}) for p in cat._global[1] if self._is_global(p)]

    async def all_playlists(self) -> list[Playlist]:
        mine = await self.playlists()
        return mine + await self._global_lists() if self.catalog and not self.owner else mine

    async def set_global(self, pid: str, on: bool):
        if not self.owner:
            raise PlexError("Only the server owner can publish global playlists.", 403)
        await self._own_playlist(pid)
        self.store.put("*", "global_playlists", {**self.store.get("*", "global_playlists", {}), pid: on})

    async def playlists(self) -> list[Playlist]:
        out = await self._own_lists()
        if self.catalog and self.owner:
            for p in out:
                p.is_global, p.can_publish = self._is_global(p), True
        return out

    async def _own_lists(self) -> list[Playlist]:
        await self.connect()
        items = (await self._get("/playlists", playlistType="audio")).get("Metadata", [])
        self._list_art = {str(p["ratingKey"]): p.get("composite") or p.get("thumb")
                          for p in items if p.get("composite") or p.get("thumb")}
        return [self._playlist(p) for p in items]

    async def _own_playlist(self, pid: str, editable: bool = False) -> Playlist:
        p = next((p for p in await self.playlists() if p.rating_key == pid), None)
        if not p:
            raise PlexError("That playlist wasn't found in your Plex account.", 404)
        if editable and p.smart:
            raise PlexError("Smart playlists are filled automatically by Plex and can't be edited here.", 400)
        return p

    async def playlist(self, pid: str) -> tuple[Playlist, list[Track]]:
        if self.catalog and not self.owner:
            g = next((p for p in await self._global_lists() if p.rating_key == pid), None)
            if g:
                lib = await self.library()
                c = await self.catalog._get(f"/playlists/{pid}/items", **{"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 1000})
                return g, [lib.tracks[k] for m in c.get("Metadata", []) if (k := str(m.get("ratingKey"))) in lib.tracks]
        p = await self._own_playlist(pid)
        c = await self._get(f"/playlists/{pid}/items", **{"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 1000})
        return p, [self._with_analysis(self._remember(m)) for m in c.get("Metadata", []) if m.get("type") == "track"]

    async def _add(self, pid: str, keys: list[str]):
        for i in range(0, len(keys), PLAYLIST_CHUNK):
            await self._request("PUT", f"/playlists/{pid}/items", params={"uri": self._uri(keys[i:i + PLAYLIST_CHUNK])})

    async def create_playlist(self, title: str, keys: list[str]) -> str:
        await self.connect()
        c = await self._get("/playlists", method="POST", type="audio", title=title, smart=0,
                            uri=self._uri(keys[:PLAYLIST_CHUNK]))
        pid = str(c["Metadata"][0]["ratingKey"])
        await self._add(pid, keys[PLAYLIST_CHUNK:])
        return pid

    async def add_to_playlist(self, pid: str, keys: list[str]):
        await self._own_playlist(pid, editable=True)
        await self._add(pid, keys)

    async def remove_from_playlist(self, pid: str, item_id: str):
        await self._own_playlist(pid, editable=True)
        await self._request("DELETE", f"/playlists/{pid}/items/{item_id}")

    async def move_in_playlist(self, pid: str, item_id: str, after: str | None):
        await self._own_playlist(pid, editable=True)
        await self._request("PUT", f"/playlists/{pid}/items/{item_id}/move", params={"after": after} if after else None)

    async def rename_playlist(self, pid: str, title: str):
        await self._own_playlist(pid, editable=True)
        await self._request("PUT", f"/playlists/{pid}", params={"title": title})

    async def delete_playlist(self, pid: str):
        await self._own_playlist(pid, editable=True)
        await self._request("DELETE", f"/playlists/{pid}")

    async def history(self) -> list[tuple[str, int]]:
        """This user's plays as (rating_key, timestamp), oldest first."""
        if time.time() - self._hist[0] < 300:
            return self._hist[1]
        await self.connect()
        acct = "1" if self.owner else self.user_id
        out, start = [], 0
        while start < 50000:
            c = await (self.catalog or self)._get("/status/sessions/history/all", **{
                "librarySectionID": self.section, "accountID": acct, "sort": "viewedAt:asc",
                "X-Plex-Container-Start": start, "X-Plex-Container-Size": 5000})
            page = c.get("Metadata", [])
            out += [(str(m["ratingKey"]), _int(m.get("viewedAt"))) for m in page
                    if m.get("ratingKey") and str(m.get("accountID")) == acct]
            start += len(page)
            if not page or start >= _int(c.get("totalSize"), start):
                break
        self._hist = (time.time(), out)
        return out
