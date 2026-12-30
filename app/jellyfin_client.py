"""Jellyfin library client with the same calls HouseDJ already makes for Plex."""
import asyncio
import logging
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime

import httpx

from .config import Settings
from .lyrics import OnlineLyrics, bundle, parse_lyrics, rank
from .models import Album, Artist, NowPlaying, Playlist, PlaylistResponse, Track, TrackDetails
from .plex_client import BLANK, DIRECT_CODECS, Library, PlayState, PlexError, norm

log = logging.getLogger("hits-radio")
AUTH = 'MediaBrowser Client="HouseDJ", Device="HouseDJ", DeviceId="housedj", Version="1.0.0"'
FIELDS = "Genres,DateCreated,MediaSources,Path,Overview,PremiereDate,ParentId"


def _ticks_ms(v) -> int:
    try:
        return int(v) // 10_000
    except (TypeError, ValueError):
        return 0


def _when(v) -> int | None:
    if not v:
        return None
    try:
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


class JellyfinClient:
    plex_tags = False

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None,
                 catalog: "JellyfinClient | None" = None, user_id: str = "", owner: bool = False):
        self.s = settings
        self.catalog = catalog
        self.user_id = user_id or settings.jellyfin_user_id
        self.owner = owner or not catalog
        self.token = settings.jellyfin_token
        self.revoked = False
        self.http = httpx.AsyncClient(base_url=settings.jellyfin_url, transport=transport,
                                      timeout=httpx.Timeout(30, connect=5),
                                      headers={"Accept": "application/json", "X-Emby-Token": self.token,
                                               "Authorization": f'{AUTH}, Token="{self.token}"'})
        self.library_name = settings.jellyfin_library
        self.library_id = ""
        self.machine_id = "jellyfin"
        self._lib: Library | None = None
        self._lib_lock = asyncio.Lock()
        self._refresh: asyncio.Task | None = None
        self._playlist_lock = asyncio.Lock()
        self._play_lock = asyncio.Lock()
        self._plays = {}
        self._nearest = {}
        self._art = catalog._art if catalog else {}
        self._related = catalog._related if catalog else {}
        self.online = catalog.online if catalog else (OnlineLyrics() if settings.lyrics_online else None)
        self.tags = catalog.tags if catalog else None
        self.on_load = None
        self.hidden_tracks: set[str] = set()
        self.hidden_artists: set[str] = set()
        self.followed: set[str] = set()
        self.store = catalog.store if catalog else None
        self._hist = (0, [])
        self._items: dict[str, dict] = {}

    async def close(self):
        if self._refresh:
            self._refresh.cancel()
        await self.http.aclose()
        if self.online and not self.catalog:
            await self.online.close()

    def blocked(self, t: Track) -> bool:
        return bool(self.hidden_tracks or self.hidden_artists) and (
            t.rating_key in self.hidden_tracks or t.artist_key in self.hidden_artists)

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        if not self.token or not self.s.jellyfin_url:
            raise PlexError("Jellyfin is not set up yet.", 503)
        try:
            r = await self.http.request(method, path, **kw)
        except httpx.TimeoutException:
            raise PlexError("Jellyfin took too long to respond.", 504)
        except httpx.HTTPError:
            raise PlexError(f"Can't reach Jellyfin at {self.s.jellyfin_url}.", 503)
        if r.status_code == 401:
            if self.catalog:
                self.revoked = True
                raise PlexError("Your Jellyfin sign-in expired. Please sign in again.", 401, 401)
            raise PlexError("Jellyfin rejected the saved sign-in.", 502, 401)
        if r.status_code == 404:
            raise PlexError("That item wasn't found in Jellyfin.", 404, 404)
        if r.status_code >= 400:
            raise PlexError(f"Jellyfin returned an error ({r.status_code}).", 502, r.status_code)
        return r

    async def _json(self, method: str, path: str, **kw):
        r = await self._request(method, path, **kw)
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            raise PlexError("Jellyfin sent an unexpected response.")

    async def connect(self):
        if self.library_id:
            return
        views = (await self._json("GET", f"/Users/{self.user_id}/Views")).get("Items", [])
        music = [v for v in views if v.get("CollectionType") == "music"]
        match = next((v for v in music if v.get("Name", "").lower() == self.s.jellyfin_library.lower()), None)
        if not match and len(music) == 1:
            match = music[0]
        if not match:
            names = ", ".join(v.get("Name", "") for v in music) or "none"
            raise PlexError(f"Music library '{self.s.jellyfin_library}' not found. Available: {names}.", 503)
        self.library_id = match["Id"]
        self.library_name = match.get("Name") or self.library_name

    async def _items_page(self, types: str) -> list[dict]:
        await self.connect()
        out, start = [], 0
        while True:
            page = await self._json("GET", f"/Users/{self.user_id}/Items", params={
                "ParentId": self.library_id, "IncludeItemTypes": types, "Recursive": "true",
                "Fields": FIELDS, "StartIndex": start, "Limit": 500, "EnableUserData": "true"})
            items = page.get("Items", [])
            out.extend(items)
            start += len(items)
            if not items or start >= int(page.get("TotalRecordCount") or start):
                return out

    def _track(self, m: dict) -> Track:
        data = m.get("UserData") or {}
        artists = m.get("ArtistItems") or []
        artist = (artists[0].get("Name") if artists else "") or (m.get("Artists") or ["Unknown artist"])[0]
        rating = float(data.get("Rating") or 0)
        if data.get("IsFavorite") and rating < 8:
            rating = 10
        community = float(m.get("CommunityRating") or 0)
        t = Track(
            rating_key=m["Id"], title=m.get("Name") or "Unknown track", artist=artist,
            album_artist=m.get("AlbumArtist") or artist, artist_key=(artists[0].get("Id") if artists else "") or "",
            album=m.get("Album") or "", album_key=m.get("AlbumId") or "",
            year=m.get("ProductionYear"), duration=_ticks_ms(m.get("RunTimeTicks")),
            has_art=bool((m.get("ImageTags") or {}).get("Primary") or m.get("AlbumId")),
            rating_count=int(community * 10000) if community else int(data.get("PlayCount") or 0),
            user_rating=rating, view_count=int(data.get("PlayCount") or 0),
            last_viewed_at=_when(data.get("LastPlayedDate")),
            index=int(m.get("IndexNumber") or 0), disc=int(m.get("ParentIndexNumber") or 1) or 1,
            item_id=m.get("PlaylistItemId"), analyzed=False)
        self._items[t.rating_key] = m
        if t.album_key:
            self._art[t.album_key] = t.album_key
        if t.artist_key:
            self._art[t.artist_key] = t.artist_key
        self._art[t.rating_key] = t.album_key or t.rating_key
        return t

    async def _load(self) -> Library:
        tracks, albums, artists = await asyncio.gather(
            self._items_page("Audio"), self._items_page("MusicAlbum"), self._items_page("MusicArtist"))
        lib = Library(loaded_at=time.time(), has_analysis=False)
        for a in albums:
            k = a["Id"]
            genres = a.get("Genres") or []
            lib.album_genres[k] = genres
            lib.albums[k] = Album(rating_key=k, title=a.get("Name") or "Unknown album",
                                  artist=a.get("AlbumArtist") or "", artist_key=((a.get("ArtistItems") or [{}])[0].get("Id") or ""),
                                  year=a.get("ProductionYear"), released=(a.get("PremiereDate") or "")[:10] or None,
                                  added_at=_when(a.get("DateCreated")) or 0, has_art=True, genres=genres)
            lib.album_keys.add(k)
            self._items[k] = a
        for a in artists:
            k = a["Id"]
            lib.artists[k] = Artist(rating_key=k, title=a.get("Name") or "Unknown artist", has_art=True, genres=a.get("Genres") or [])
            lib.artist_genres[k] = a.get("Genres") or []
            self._items[k] = a
        for m in tracks:
            t = self._track(m)
            if self.catalog and not self.owner:
                pass
            lib.tracks[t.rating_key] = t
            lib.album_tracks.setdefault(t.album_key, []).append(t.rating_key)
            lib.artist_tracks.setdefault(t.artist_key, []).append(t.rating_key)
            lib.by_artist.setdefault(norm(t.artist), []).append(t)
            lib.index.append((norm(f"{t.title} {t.artist} {t.album}"), t))
            if t.album_key and t.album_key not in lib.albums:
                lib.albums[t.album_key] = Album(rating_key=t.album_key, title=t.album or "Unknown album",
                                                artist=t.album_artist, artist_key=t.artist_key, year=t.year, has_art=True)
                lib.album_keys.add(t.album_key)
            if t.artist_key and t.artist_key not in lib.artists:
                lib.artists[t.artist_key] = Artist(rating_key=t.artist_key, title=t.album_artist or t.artist, has_art=True)
            if t.album_key in lib.albums:
                al = lib.albums[t.album_key]
                al.track_count += 1
                al.popularity = max(al.popularity, t.rating_count)
            if t.artist_key in lib.artists:
                ar = lib.artists[t.artist_key]
                ar.track_count += 1
                ar.popularity = max(ar.popularity, t.rating_count)
            if t.album_key and t.artist_key:
                lib.artist_albums.setdefault(t.artist_key, [])
                if t.album_key not in lib.artist_albums[t.artist_key]:
                    lib.artist_albums[t.artist_key].append(t.album_key)
            for g in lib.genres_for(t):
                lib.vocab[g] += 1
        self._lib = lib
        if self.on_load:
            self.on_load(lib)
        log.info("Loaded %d tracks from Jellyfin %s", len(lib.tracks), self.library_name)
        return lib

    async def library(self, force: bool = False) -> Library:
        if force or self._lib is None:
            async with self._lib_lock:
                if force or self._lib is None:
                    return await self._load()
        if time.time() - self._lib.loaded_at > self.s.cache_seconds and (self._refresh is None or self._refresh.done()):
            self._refresh = asyncio.create_task(self._refresh_later())
        return self._lib

    async def _refresh_later(self):
        try:
            async with self._lib_lock:
                await self._load()
        except PlexError as e:
            log.warning("Jellyfin refresh failed: %s", e.message)

    async def _item(self, key: str) -> dict:
        if key in self._items:
            m = self._items[key]
        else:
            m = await self._json("GET", f"/Users/{self.user_id}/Items/{key}")
            self._items[key] = m
        return {"summary": m.get("Overview") or "", "studio": "",
                "Genre": [{"tag": g} for g in m.get("Genres") or []],
                "Style": [], "Mood": [], "Similar": [], "type": "track" if m.get("Type") == "Audio" else (m.get("Type") or "").lower()}

    async def seed(self, key: str) -> Track:
        lib = await self.library()
        if key in lib.tracks:
            return lib.tracks[key]
        keys = lib.artist_tracks.get(key) or lib.album_tracks.get(key) or []
        if not keys:
            raise PlexError("Pick a track, artist or album to start radio.", 400)
        return max((lib.tracks[k] for k in keys), key=lambda t: (t.rating_count, t.user_rating, t.view_count))

    async def search(self, q: str, limit: int = 20):
        lib = await self.library()
        qn = norm(q)
        words = qn.split()
        if not words:
            return [], []
        hits = [t for text, t in lib.index if all(w in text for w in words)]
        hits.sort(key=lambda t: (0 if norm(t.title) == qn else 1, -t.rating_count, -t.view_count))
        arts = [a for a in lib.artists.values() if a.track_count and all(w in norm(a.title) for w in words)]
        return hits[:limit], arts[:8]

    async def now_playing(self) -> list[NowPlaying]:
        sessions = await self._json("GET", "/Sessions")
        out = []
        for s in sessions if isinstance(sessions, list) else []:
            item = s.get("NowPlayingItem") or {}
            if item.get("Type") != "Audio" or item.get("Id") not in (self._lib.tracks if self._lib else {}):
                continue
            out.append(NowPlaying(track=self._lib.tracks[item["Id"]], player=s.get("DeviceName") or s.get("Client") or "",
                                  user=s.get("UserName") or "", state="paused" if (s.get("PlayState") or {}).get("IsPaused") else "playing"))
        return out

    async def nearest(self, key: str, limit: int, max_distance: float) -> list[Track]:
        lib = await self.library()
        try:
            page = await self._json("GET", f"/Items/{key}/InstantMix", params={"UserId": self.user_id, "Limit": limit})
        except PlexError:
            return []
        out = []
        for i, m in enumerate(page.get("Items") or []):
            t = lib.tracks.get(m.get("Id"))
            if t and t.rating_key != key:
                out.append(t.model_copy(update={"distance": min(max_distance, (i + 1) / max(limit, 1)), "analyzed": True}))
        return out

    async def related(self, seed: Track):
        lib = await self.library()
        genres = set(lib.genres_for(seed))
        same = [t for t in lib.tracks.values() if t.rating_key != seed.rating_key and genres & set(lib.genres_for(t))]
        same.sort(key=lambda t: -t.rating_count)
        artist = [t for t in lib.by_artist.get(norm(seed.artist), []) if t.rating_key != seed.rating_key]
        out = []
        if artist:
            out.append(("similar", seed.artist, artist[:24]))
        if same:
            out.append(("style", ", ".join(sorted(genres)[:2]), same[:80]))
        return out

    async def details(self, key: str) -> TrackDetails:
        lib = await self.library()
        t = lib.tracks.get(key)
        if not t:
            raise PlexError("That item isn't a music track.", 400)
        async def local():
            try:
                body = (await self._request("GET", f"/Audio/{key}/Lyrics")).json()
            except (PlexError, ValueError):
                return bundle([], "")
            lines = body.get("Lyrics") or []
            text = "\n".join(x.get("Text") or "" for x in lines)
            return bundle(parse_lyrics(text), "Jellyfin")
        lyr = await local()
        if self.online:
            other = await self.online.find(t)
            if rank(other) > rank(lyr):
                lyr = other
        if self.store and lyr.lines and not self.store.has_lyrics(key, filled=True):
            self.store.add_lyrics(key, "\n".join(ln.text for ln in lyr.lines))
        return TrackDetails(track=t, genres=lib.genres_for(t), lyrics=lyr.lines, lyrics_synced=lyr.synced,
                            lyrics_word_synced=lyr.word_synced, lyrics_source=lyr.source, lyrics_credit=lyr.credit)

    async def audio_info(self, key: str) -> dict:
        m = self._items.get(key) or {}
        src = (m.get("MediaSources") or [{}])[0]
        codec = (src.get("Container") or "").lower()
        direct = codec in DIRECT_CODECS or codec in ("m4a", "m4b")
        types = {"mp3": "audio/mpeg", "aac": "audio/mp4", "m4a": "audio/mp4", "flac": "audio/flac",
                 "opus": "audio/ogg", "ogg": "audio/ogg", "wav": "audio/wav"}
        return {"gain": None, "bitrate": int(src.get("Bitrate") or 0) // 1000, "direct": direct,
                "type": types.get(codec, "audio/mpeg")}

    async def stream(self, key: str, range_header: str | None, transcode: bool, offset: float, bitrate: int = 0):
        await self.library()
        headers = {"Accept": "*/*"}
        if range_header and not transcode and not bitrate:
            headers["Range"] = range_header
        if transcode or bitrate:
            path = f"/Audio/{key}/universal"
            params = {"UserId": self.user_id, "DeviceId": "housedj", "audioCodec": "mp3",
                      "transcodingContainer": "mp3", "transcodingProtocol": "http",
                      "audioBitRate": (bitrate or 320) * 1000, "startTimeTicks": int(offset * 10_000_000)}
        else:
            path, params = f"/Audio/{key}/stream", {"static": "true", "UserId": self.user_id}
        req = self.http.build_request("GET", path, headers=headers, params=params)
        try:
            r = await self.http.send(req, stream=True)
        except httpx.HTTPError:
            raise PlexError("Can't reach Jellyfin.", 503)
        if r.status_code >= 400 and r.status_code != 416:
            await r.aclose()
            raise PlexError(f"Jellyfin couldn't stream this ({r.status_code}).", 502, r.status_code)
        return r

    async def art(self, key: str, size: int) -> httpx.Response:
        lib = await self.library()
        item = key if key in lib.albums or key in lib.artists or key in lib.tracks else self._art.get(key)
        if not item:
            raise PlexError("No artwork.", 404)
        if item in lib.tracks:
            item = lib.tracks[item].album_key or item
        return await self._request("GET", f"/Items/{item}/Images/Primary", params={"maxWidth": size, "maxHeight": size},
                                   headers={"Accept": "image/*"})

    def _update(self, key: str, **changes):
        lib = self._lib
        if lib and key in lib.tracks:
            old = lib.tracks[key]
            new = lib.tracks[key] = old.model_copy(update=changes)
            group = lib.by_artist.get(norm(old.artist), [])
            group[:] = [new if t is old else t for t in group]
            lib.index = [(text, new if t is old else t) for text, t in lib.index]

    async def playback(self, key: str, play_id: str, state: str, time_ms: int, duration_ms: int, scrobble: bool) -> bool:
        counted = False
        body = {"ItemId": key, "PositionTicks": time_ms * 10_000, "PlaySessionId": play_id, "IsPaused": state != "playing"}
        path = "/Sessions/Playing/Stopped" if state == "stopped" else "/Sessions/Playing/Progress" if state != "playing" or time_ms else "/Sessions/Playing"
        try:
            await self._request("POST", path, json=body)
        except PlexError as e:
            log.warning("Jellyfin progress failed: %s", e.message)
        if scrobble:
            async with self._play_lock:
                st = self._plays.get(play_id)
                if st is None or not st.scrobbled:
                    await self._request("POST", f"/Users/{self.user_id}/PlayedItems/{key}")
                    self._plays[play_id] = PlayState(0, True)
                    self._update(key, view_count=((self._lib.tracks[key].view_count + 1) if self._lib and key in self._lib.tracks else 1),
                                 last_viewed_at=int(time.time()))
                    counted = True
        return counted

    async def rate(self, key: str, rating: float):
        if rating >= 8:
            await self._request("POST", f"/Users/{self.user_id}/FavoriteItems/{key}")
        else:
            await self._request("DELETE", f"/Users/{self.user_id}/FavoriteItems/{key}")
        self._update(key, user_rating=rating)

    async def playlists(self) -> list[Playlist]:
        await self.connect()
        page = await self._json("GET", f"/Users/{self.user_id}/Items", params={
            "IncludeItemTypes": "Playlist", "Recursive": "true", "Fields": "Genres"})
        return [Playlist(rating_key=p["Id"], title=p.get("Name") or "Untitled playlist",
                         track_count=int(p.get("ChildCount") or 0), has_art=bool((p.get("ImageTags") or {}).get("Primary")))
                for p in page.get("Items", []) if (p.get("MediaType") or "Audio") == "Audio"]

    async def all_playlists(self) -> list[Playlist]:
        return await self.playlists()

    async def set_global(self, pid: str, on: bool):
        raise PlexError("Global playlists are a Plex feature.", 400)

    async def playlist(self, pid: str):
        lists = {p.rating_key: p for p in await self.playlists()}
        if pid not in lists:
            raise PlexError("That playlist wasn't found in your Jellyfin account.", 404)
        page = await self._json("GET", f"/Playlists/{pid}/Items", params={"UserId": self.user_id, "Fields": FIELDS})
        lib = await self.library()
        tracks = []
        for m in page.get("Items", []):
            t = lib.tracks.get(m.get("Id"))
            if t:
                tracks.append(t.model_copy(update={"item_id": m.get("PlaylistItemId") or m.get("Id")}))
        return lists[pid], tracks

    async def create_playlist(self, title: str, keys: list[str]) -> str:
        created = await self._json("POST", "/Playlists", params={"Name": title, "UserId": self.user_id, "MediaType": "Audio"},
                                   json={"Name": title, "Ids": keys, "UserId": self.user_id, "MediaType": "Audio"})
        return created.get("Id") or ""

    async def add_to_playlist(self, pid: str, keys: list[str]):
        await self._request("POST", f"/Playlists/{pid}/Items", params={"Ids": ",".join(keys), "UserId": self.user_id})

    async def remove_from_playlist(self, pid: str, item_id: str):
        await self._request("DELETE", f"/Playlists/{pid}/Items", params={"EntryIds": item_id})

    async def move_in_playlist(self, pid: str, item_id: str, after: str | None):
        _, tracks = await self.playlist(pid)
        ids = [t.item_id for t in tracks]
        if item_id not in ids:
            raise PlexError("That playlist entry wasn't found.", 404)
        ids.remove(item_id)
        idx = ids.index(after) + 1 if after in ids else 0
        await self._request("POST", f"/Playlists/{pid}/Items/{item_id}/Move/{idx}")

    async def rename_playlist(self, pid: str, title: str):
        await self._request("POST", f"/Playlists/{pid}", json={"Name": title})

    async def delete_playlist(self, pid: str):
        await self._request("DELETE", f"/Items/{pid}")

    async def sync_playlist(self, keys: list[str]) -> PlaylistResponse:
        name = self.s.playlist_name
        keys = list(dict.fromkeys(keys))
        async with self._playlist_lock:
            existing = next((p for p in await self.playlists() if p.title == name), None)
            if existing:
                await self.delete_playlist(existing.rating_key)
            pid = await self.create_playlist(name, keys)
        return PlaylistResponse(name=name, rating_key=pid, count=len(keys), created=not existing)

    async def history(self) -> list[tuple[str, int]]:
        lib = await self.library()
        return sorted(((t.rating_key, t.last_viewed_at) for t in lib.tracks.values() if t.last_viewed_at), key=lambda x: x[1])
