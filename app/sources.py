"""Choose Plex, Jellyfin, or both, and save the choice from the setup page."""
import json
import os
from dataclasses import replace
from pathlib import Path

import httpx

from .config import Settings
from .jellyfin_client import AUTH, JellyfinClient
from .models import Album, Artist, Track
from .plex_client import Library, PlexClient, PlexError, norm


def setup_path(data_dir: str) -> Path:
    return Path(data_dir) / "setup.json"


def configured(s: Settings) -> bool:
    return bool(s.plex_token or (s.jellyfin_url and s.jellyfin_token and s.jellyfin_user_id))


def apply_setup(s: Settings) -> Settings:
    path = setup_path(s.data_dir)
    if configured(s) or not path.is_file():
        return s
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return s
    return replace(s, **{k: data[k] for k in (
        "plex_url", "plex_token", "library", "jellyfin_url", "jellyfin_token", "jellyfin_user_id", "jellyfin_library") if k in data})


def mode_of(s: Settings) -> str:
    plex, jelly = bool(s.plex_token), bool(s.jellyfin_url and s.jellyfin_token)
    return "both" if plex and jelly else "jellyfin" if jelly else "plex"


def build_catalog(s: Settings, transport=None):
    mode = mode_of(s)
    if mode == "jellyfin":
        return JellyfinClient(s, transport)
    if mode == "both":
        return CombinedClient(PlexClient(s, transport), JellyfinClient(s, transport))
    return PlexClient(s, transport)


def save_setup(s: Settings, data: dict) -> Settings:
    path = setup_path(s.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    os.chmod(path, 0o600)
    return apply_setup(replace(s, plex_token="", jellyfin_token="", jellyfin_url="", jellyfin_user_id=""))


async def jellyfin_login(url: str, username: str, password: str, transport=None) -> dict:
    url = url.rstrip("/")
    async with httpx.AsyncClient(base_url=url, transport=transport, timeout=15) as http:
        try:
            r = await http.post("/Users/AuthenticateByName", json={"Username": username, "Pw": password},
                                headers={"Authorization": AUTH, "Content-Type": "application/json"})
        except httpx.HTTPError:
            raise PlexError(f"Can't reach Jellyfin at {url}.", 503)
    if r.status_code in (401, 403):
        raise PlexError("Jellyfin didn't accept that username and password.", 403)
    if r.status_code >= 400:
        raise PlexError(f"Jellyfin sign-in failed ({r.status_code}).", 502)
    body = r.json()
    user = body.get("User") or {}
    if not body.get("AccessToken") or not user.get("Id"):
        raise PlexError("Jellyfin sent an unexpected sign-in response.")
    return {"token": body["AccessToken"], "user_id": user["Id"], "name": user.get("Name") or username,
            "owner": bool((user.get("Policy") or {}).get("IsAdministrator"))}


def _prefix(kind: str, key: str) -> str:
    return f"{kind}:{key}" if key else ""


def _retag_track(kind: str, t: Track) -> Track:
    return t.model_copy(update={"rating_key": _prefix(kind, t.rating_key), "artist_key": _prefix(kind, t.artist_key),
                                "album_key": _prefix(kind, t.album_key),
                                "item_id": _prefix(kind, t.item_id) if t.item_id else None})


def _merge(plex: Library, jelly: Library) -> Library:
    lib = Library(loaded_at=max(plex.loaded_at, jelly.loaded_at), has_analysis=plex.has_analysis)
    for kind, src in (("p", plex), ("j", jelly)):
        for k, t in src.tracks.items():
            lib.tracks[_prefix(kind, k)] = _retag_track(kind, t)
        for k, a in src.artists.items():
            lib.artists[_prefix(kind, k)] = a.model_copy(update={"rating_key": _prefix(kind, k)})
        for k, a in src.albums.items():
            lib.albums[_prefix(kind, k)] = a.model_copy(update={
                "rating_key": _prefix(kind, k), "artist_key": _prefix(kind, a.artist_key)})
            lib.album_keys.add(_prefix(kind, k))
        for k, genres in src.album_genres.items():
            lib.album_genres[_prefix(kind, k)] = genres
        for k, genres in src.artist_genres.items():
            lib.artist_genres[_prefix(kind, k)] = genres
        for k, keys in src.album_tracks.items():
            lib.album_tracks[_prefix(kind, k)] = [_prefix(kind, x) for x in keys]
        for k, keys in src.artist_tracks.items():
            lib.artist_tracks[_prefix(kind, k)] = [_prefix(kind, x) for x in keys]
        for k, keys in src.artist_albums.items():
            lib.artist_albums[_prefix(kind, k)] = [_prefix(kind, x) for x in keys]
    for t in lib.tracks.values():
        lib.by_artist.setdefault(norm(t.artist), []).append(t)
        lib.index.append((norm(f"{t.title} {t.artist} {t.album}"), t))
    lib.vocab.update(plex.vocab)
    lib.vocab.update(jelly.vocab)
    return lib


class CombinedClient:
    """One HouseDJ library made from a Plex server and a Jellyfin server."""

    def __init__(self, plex, jelly, provider: str = ""):
        self.plex, self.jelly = plex, jelly
        self.provider = provider
        self.catalog = plex.catalog or jelly.catalog
        self.user_id = plex.user_id or jelly.user_id
        self.owner = plex.owner or jelly.owner
        self.library_name = "Plex and Jellyfin"
        self.store = plex.store or jelly.store
        self.tags = plex.tags
        self.on_load = None
        self.hidden_tracks, self.hidden_artists, self.followed = plex.hidden_tracks, plex.hidden_artists, plex.followed
        self._lib = None
        self.revoked = False

    def _side(self, key: str):
        kind, _, raw = key.partition(":")
        if kind == "p" and raw:
            return self.plex, raw
        if kind == "j" and raw:
            return self.jelly, raw
        raise PlexError("That item wasn't found.", 404)

    async def close(self):
        await self.plex.close()
        await self.jelly.close()

    async def connect(self):
        await self.plex.connect()
        await self.jelly.connect()

    def blocked(self, t: Track) -> bool:
        return bool(self.hidden_tracks or self.hidden_artists) and (
            t.rating_key in self.hidden_tracks or t.artist_key in self.hidden_artists)

    async def library(self, force: bool = False) -> Library:
        plex, jelly = await self.plex.library(force), await self.jelly.library(force)
        self._lib = _merge(plex, jelly)
        if self.on_load:
            self.on_load(self._lib)
        return self._lib

    async def search(self, q: str, limit: int = 20):
        lib = await self.library()
        words = norm(q).split()
        hits = [t for text, t in lib.index if words and all(w in text for w in words)]
        arts = [a for a in lib.artists.values() if a.track_count and words and all(w in norm(a.title) for w in words)]
        return hits[:limit], arts[:8]

    async def seed(self, key: str) -> Track:
        side, raw = self._side(key)
        t = await side.seed(raw)
        return _retag_track("p" if side is self.plex else "j", t)

    async def nearest(self, key: str, limit: int, max_distance: float):
        side, raw = self._side(key)
        kind = "p" if side is self.plex else "j"
        return [_retag_track(kind, t) for t in await side.nearest(raw, limit, max_distance)]

    async def related(self, seed: Track):
        side, raw = self._side(seed.rating_key)
        kind = "p" if side is self.plex else "j"
        plain = seed.model_copy(update={"rating_key": raw, "artist_key": seed.artist_key.partition(":")[2],
                                        "album_key": seed.album_key.partition(":")[2]})
        return [(k, n, [_retag_track(kind, t) for t in ts]) for k, n, ts in await side.related(plain)]

    async def details(self, key: str):
        side, raw = self._side(key)
        d = await side.details(raw)
        kind = "p" if side is self.plex else "j"
        return d.model_copy(update={"track": _retag_track(kind, d.track)})

    async def stream(self, key, range_header, transcode, offset, bitrate=0):
        side, raw = self._side(key)
        return await side.stream(raw, range_header, transcode, offset, bitrate)

    async def art(self, key, size):
        side, raw = self._side(key)
        return await side.art(raw, size)

    async def audio_info(self, key):
        side, raw = self._side(key)
        return await side.audio_info(raw)

    def _personal(self, key: str) -> bool:
        kind = key.partition(":")[0]
        signed = "j" if self.provider == "jellyfin" else "p"
        return kind == signed or self.owner

    async def playback(self, key, play_id, state, time_ms, duration_ms, scrobble):
        side, raw = self._side(key)
        return await side.playback(raw, play_id, state, time_ms, duration_ms, scrobble and self._personal(key))

    async def rate(self, key, rating):
        if not self._personal(key):
            raise PlexError("Sign in with that library to change this favourite.", 403)
        side, raw = self._side(key)
        await side.rate(raw, rating)

    async def _item(self, key):
        side, raw = self._side(key)
        return await side._item(raw)

    async def now_playing(self):
        out = []
        for side, kind in ((self.plex, "p"), (self.jelly, "j")):
            for n in await side.now_playing():
                out.append(n.model_copy(update={"track": _retag_track(kind, n.track)}))
        return out

    async def playlists(self):
        return await self.all_playlists()

    async def all_playlists(self):
        out = []
        for side, kind in ((self.plex, "p"), (self.jelly, "j")):
            for p in await side.all_playlists():
                out.append(p.model_copy(update={"rating_key": _prefix(kind, p.rating_key)}))
        return out

    async def playlist(self, pid):
        side, raw = self._side(pid)
        kind = "p" if side is self.plex else "j"
        p, tracks = await side.playlist(raw)
        return p.model_copy(update={"rating_key": _prefix(kind, p.rating_key)}), [_retag_track(kind, t) for t in tracks]

    async def create_playlist(self, title, keys):
        kinds = {k.partition(":")[0] for k in keys}
        if len(kinds) != 1:
            raise PlexError("A playlist can hold songs from one library at a time.", 400)
        side, _ = self._side(keys[0])
        kind = "p" if side is self.plex else "j"
        return _prefix(kind, await side.create_playlist(title, [k.partition(":")[2] for k in keys]))

    async def add_to_playlist(self, pid, keys):
        side, raw = self._side(pid)
        kind = "p" if side is self.plex else "j"
        if any(k.partition(":")[0] != kind for k in keys):
            raise PlexError("A playlist can hold songs from one library at a time.", 400)
        await side.add_to_playlist(raw, [k.partition(":")[2] for k in keys])

    async def remove_from_playlist(self, pid, item_id):
        side, raw = self._side(pid)
        await side.remove_from_playlist(raw, item_id.partition(":")[2] or item_id)

    async def move_in_playlist(self, pid, item_id, after):
        side, raw = self._side(pid)
        await side.move_in_playlist(raw, item_id.partition(":")[2] or item_id, (after or "").partition(":")[2] or after)

    async def rename_playlist(self, pid, title):
        side, raw = self._side(pid)
        await side.rename_playlist(raw, title)

    async def delete_playlist(self, pid):
        side, raw = self._side(pid)
        await side.delete_playlist(raw)

    async def set_global(self, pid, on):
        side, raw = self._side(pid)
        await side.set_global(raw, on)

    async def sync_playlist(self, keys):
        return await self.plex.sync_playlist([k.partition(":")[2] for k in keys if k.startswith("p:")])

    async def history(self):
        out = [("p:" + k, ts) for k, ts in await self.plex.history()]
        out += [("j:" + k, ts) for k, ts in await self.jelly.history()]
        return sorted(out, key=lambda x: x[1])


def user_client(settings: Settings, provider: str, token: str, user_id: str, owner: bool, catalog, transport=None):
    mode = mode_of(settings)
    if mode == "jellyfin":
        c = JellyfinClient(replace(settings, jellyfin_token=token, jellyfin_user_id=user_id), transport, catalog, user_id, owner)
    elif mode == "both":
        if provider == "jellyfin":
            plex = PlexClient(settings, transport, catalog.plex, "", False)
            jelly = JellyfinClient(replace(settings, jellyfin_token=token, jellyfin_user_id=user_id), transport, catalog.jelly, user_id, owner)
        else:
            plex = PlexClient(replace(settings, plex_token=token), transport, catalog.plex, user_id, owner)
            jelly = JellyfinClient(settings, transport, catalog.jelly, settings.jellyfin_user_id, False)
        plex.store = jelly.store = catalog.store
        c = CombinedClient(plex, jelly, provider)
    else:
        c = PlexClient(replace(settings, plex_token=token), transport, catalog, user_id, owner)
    c.store = catalog.store
    return c
