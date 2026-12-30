"""FastAPI application."""
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Path as PathParam, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import browse, config, discover, extras, filter_engine
from . import remote
from .live import Hub
from .auth import PIN_TTL, Auth, User
from .config import settings
from .models import (Filters, GenerateRequest, GenerateResponse, NowPlaying, PlaybackRequest,
                     NewPlaylist, Playlist, PlaylistRequest, PlaylistResponse, Prefs, RatingRequest, SearchResponse, Track, TrackDetails)
from .plex_client import PlexClient, PlexError
from .sources import apply_setup, build_catalog, configured, jellyfin_login, mode_of, save_setup

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("hits-radio")
STATIC = Path(__file__).resolve().parent.parent / "static"
Key = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9:_-]{1,80}$")]
SESSION, PENDING = "cpr_session", "cpr_login"


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = apply_setup(settings)
    app.state.settings = cfg
    app.state.plex = build_catalog(cfg)
    app.state.auth = Auth(cfg, app.state.plex)
    app.state.hub = Hub()
    app.state.hub.store = app.state.auth.store
    app.state.pairing = remote.Pairing()
    app.state.plex.store = app.state.auth.store
    tag_client = getattr(app.state.plex, "plex", app.state.plex)
    app.state.plex.tags = browse.TagIndex(tag_client, Path(cfg.data_dir) / "tags.json")
    app.state.plex.on_load = app.state.plex.tags.start

    async def warm():
        try:
            await app.state.plex.library()
            if cfg.lyrics_index:
                await asyncio.sleep(60)
                await browse.index_lyrics(app.state.plex, cfg.lyrics_index)
        except PlexError as e:
            log.warning("Startup: %s", e.message)

    task = asyncio.create_task(warm())
    yield
    task.cancel()
    if app.state.plex.tags and app.state.plex.tags.task:
        app.state.plex.tags.task.cancel()
    await app.state.auth.close()
    await app.state.plex.close()


app = FastAPI(title="HouseDJ", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


async def current_user(request: Request) -> User:
    return await request.app.state.auth.user(request.cookies.get(SESSION))


async def plex(user: User = Depends(current_user)) -> PlexClient:
    return user.client


@app.exception_handler(PlexError)
async def plex_error(request: Request, e: PlexError):
    resp = JSONResponse({"detail": e.message}, status_code=e.status)
    if e.status == 401 and e.upstream == 401:
        request.app.state.auth.logout(request.cookies.get(SESSION))
        resp.delete_cookie(SESSION)
    return resp


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    # Stop other websites from triggering playlist writes or scrobbles.
    if request.method == "POST":
        ctype = request.headers.get("content-type", "")
        if request.headers.get("sec-fetch-site") == "cross-site" or not ctype.startswith("application/json"):
            return JSONResponse({"detail": "Cross-site or non-JSON request refused."}, status_code=403)
    return await call_next(request)


@app.get("/api/ping", include_in_schema=False)
async def ping():
    return {"ok": True}


@app.get("/api/setup")
async def setup_status(request: Request):
    s = request.app.state.auth.s
    return {"needed": not configured(s), "plex": bool(s.plex_token), "jellyfin": bool(s.jellyfin_token),
            "mode": mode_of(s) if configured(s) else ""}


@app.post("/api/setup")
async def setup_save(request: Request, body: dict):
    s = request.app.state.auth.s
    if configured(s):
        raise PlexError("This server is already set up.", 409)
    mode = body.get("mode")
    if mode not in ("plex", "jellyfin", "both"):
        raise PlexError("Choose Plex, Jellyfin, or both.", 400)
    data = {"library": (body.get("plex_library") or "Music").strip(),
            "jellyfin_library": (body.get("jellyfin_library") or "Music").strip()}
    if mode in ("plex", "both"):
        data["plex_url"] = (body.get("plex_url") or "").rstrip("/")
        data["plex_token"] = (body.get("plex_token") or "").strip()
        if not data["plex_url"] or not data["plex_token"]:
            raise PlexError("Enter the Plex address and token.", 400)
    if mode in ("jellyfin", "both"):
        url = (body.get("jellyfin_url") or "").rstrip("/")
        info = await jellyfin_login(url, body.get("jellyfin_user") or "", body.get("jellyfin_password") or "")
        data.update(jellyfin_url=url, jellyfin_token=info["token"], jellyfin_user_id=info["user_id"])
    cfg = save_setup(s, data)
    await request.app.state.plex.close()
    await request.app.state.auth.close()
    request.app.state.settings = cfg
    request.app.state.plex = build_catalog(cfg)
    request.app.state.auth = Auth(cfg, request.app.state.plex)
    request.app.state.hub.store = request.app.state.auth.store
    request.app.state.plex.store = request.app.state.auth.store
    tag_client = getattr(request.app.state.plex, "plex", request.app.state.plex)
    request.app.state.plex.tags = browse.TagIndex(tag_client, Path(cfg.data_dir) / "tags.json")
    request.app.state.plex.on_load = request.app.state.plex.tags.start
    return {"ok": True, "mode": mode}


@app.post("/api/auth/jellyfin")
async def auth_jellyfin(request: Request, body: dict):
    sid = await request.app.state.auth.jellyfin_login(body.get("username") or "", body.get("password") or "")
    request.app.state.auth.logout(request.cookies.get(SESSION))
    resp = JSONResponse({"signed_in": True})
    _cookie(resp, request, SESSION, sid, request.app.state.auth.s.session_days * 86400)
    return resp


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def _cookie(resp: Response, request: Request, name: str, value: str, age: int):
    resp.set_cookie(name, value, max_age=age, httponly=True, samesite="lax", secure=_secure(request))


@app.post("/api/auth/start")
async def auth_start(request: Request):
    origin = request.headers.get("origin") or f"{'https' if _secure(request) else 'http'}://{request.url.netloc}"
    handle, url = await request.app.state.auth.start(f"{origin.rstrip('/')}/?login=1")
    resp = JSONResponse({"url": url})
    _cookie(resp, request, PENDING, handle, PIN_TTL)
    return resp


@app.post("/api/auth/finish")
async def auth_finish(request: Request):
    auth = request.app.state.auth
    sid = await auth.finish(request.cookies.get(PENDING, ""))
    if not sid:
        return {"signed_in": False}
    auth.logout(request.cookies.get(SESSION))
    resp = JSONResponse({"signed_in": True})
    _cookie(resp, request, SESSION, sid, auth.s.session_days * 86400)
    resp.delete_cookie(PENDING)
    return resp


@app.post("/api/auth/renew")
async def auth_renew(request: Request, user: User = Depends(current_user)):
    request.app.state.auth.renew(request.cookies.get(SESSION))
    return {"ok": True}


@app.post("/api/auth/logout")
async def auth_logout(request: Request):
    request.app.state.auth.logout(request.cookies.get(SESSION))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION)
    return resp


@app.get("/api/playback")
async def get_playback(request: Request, user: User = Depends(current_user)):
    return request.app.state.hub.latest(user.id)


@app.post("/api/playback")
async def save_playback(request: Request, body: dict, user: User = Depends(current_user)):
    from .live import _clean_state
    state = _clean_state(body)
    if not state.get("queue"):
        return {"ok": True}
    state.update(at=time.time(), device=str(body.get("device") or "")[:60])
    request.app.state.auth.store.put(user.id, "playback", state)
    return {"ok": True, "at": state["at"]}


@app.post("/api/prefs")
async def save_prefs(request: Request, body: Prefs, user: User = Depends(current_user)):
    request.app.state.auth.save_prefs(user.id, body.model_dump())
    return {"ok": True}


@app.get("/api/health")
async def health(request: Request, user: User = Depends(current_user)):
    c = user.client
    base = {
        "defaults": {
            "filters": Filters().model_dump(),
            "max_distance": config.DEFAULT_MAX_DISTANCE,
            "limit": config.DEFAULT_QUEUE_LENGTH,
            "refill_threshold": config.REFILL_THRESHOLD,
            "scrobble_fraction": config.SCROBBLE_FRACTION,
            "scrobble_max_ms": config.SCROBBLE_MAX_MS,
        },
        "playlist_name": request.app.state.auth.s.playlist_name,
        "user": {"id": user.id, "name": user.name},
    }
    try:
        lib = await c.library()
    except PlexError as e:
        if e.status == 401:
            raise
        return JSONResponse({**base, "ok": False, "detail": e.message}, status_code=503)
    try:
        prefs = Prefs(**request.app.state.auth.prefs(user.id))
    except ValueError:
        prefs = Prefs()
    return {**base, "prefs": prefs, "recent": [lib.tracks[k] for k in prefs.recent if k in lib.tracks], "ok": True, "library": c.library_name, "track_count": len(lib.tracks),
            "artist_count": len(lib.artists)}


@app.post("/api/library/refresh")
async def refresh(c: PlexClient = Depends(plex)):
    lib = await c.library(force=True)
    return {"track_count": len(lib.tracks)}


@app.get("/api/search", response_model=SearchResponse)
async def search(q: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=50), c: PlexClient = Depends(plex)):
    tracks, artists = await c.search(q, limit)
    albums = await browse.search_albums(c, q)
    lib = await c.library()
    fixed = None
    if len(tracks) < 3 and not artists and not albums:
        fixed = await asyncio.to_thread(discover.correct, lib, q)
        if fixed:
            t2, a2 = await c.search(fixed, limit)
            seen = {t.rating_key for t in tracks}
            tracks, artists, albums = tracks + [t for t in t2 if t.rating_key not in seen], a2, await browse.search_albums(c, fixed)
            if not (t2 or a2 or albums):
                fixed = None
    return SearchResponse(tracks=tracks[:limit], artists=artists, albums=albums, corrected=fixed,
                          lyrics=discover.lyric_hits(c, lib, q))


@app.get("/api/suggestions", response_model=list[Track])
async def suggestions(c: PlexClient = Depends(plex)):
    """A handful of tracks to start from, led by this listener's favourites."""
    lib = await c.library()
    usable = [t for t in lib.tracks.values() if t.analyzed and not c.blocked(t)]
    mine = sorted((t for t in usable if t.user_rating >= 6 or t.view_count >= 2),
                  key=filter_engine.score, reverse=True)[:80]
    picks = filter_engine.space_artists(filter_engine._weighted_shuffle(mine, 40), 10, 8)
    seen = {filter_engine.artist_id(t.artist) for t in picks}
    top = sorted((t for t in usable if filter_engine.artist_id(t.artist) not in seen),
                 key=filter_engine.score, reverse=True)[:300]
    return picks + filter_engine.space_artists(filter_engine._weighted_shuffle(top, 60), 10, 12 - len(picks))


@app.post("/api/rate")
async def rate(body: RatingRequest, c: PlexClient = Depends(plex)):
    await c.rate(body.rating_key, body.rating)
    return {"ok": True, "user_rating": body.rating}


# ---------- browsing ----------
C = Depends(plex)
Kind = PathParam(pattern="^(genre|style|mood|decade)$")
Sort = Query("popular", pattern="^(popular|name|added|newest|oldest)$")
Offset = Query(0, ge=0)
Limit = Query(60, ge=1, le=200)


@app.get("/api/home")
async def home(day: date | None = None, c: PlexClient = C):
    return await browse.home(c, day or date.today())


@app.get("/api/categories")
async def categories(c: PlexClient = C):
    return await browse.categories(c)


@app.get("/api/category/{kind}")
async def category(name: str = Query(max_length=120), kind: str = Kind, c: PlexClient = C):
    return await browse.category(c, kind, name)


@app.get("/api/artists")
async def artists(sort: str = Sort, q: str = Query("", max_length=100), offset: int = Offset, limit: int = Limit, c: PlexClient = C):
    return await browse.artists(c, sort, q, offset, limit)


@app.get("/api/albums")
async def albums(sort: str = Sort, q: str = Query("", max_length=100), offset: int = Offset, limit: int = Limit, c: PlexClient = C):
    return await browse.albums(c, sort, q, offset, limit)


@app.get("/api/songs")
async def songs(sort: str = Query("popular", pattern="^(popular|name|artist|added|newest|oldest|played)$"),
                q: str = Query("", max_length=100), offset: int = Offset, limit: int = Limit, c: PlexClient = C):
    return await browse.songs(c, sort, q, offset, limit)


@app.get("/api/artist/{key}")
async def artist(key: Key, c: PlexClient = C):
    return await browse.artist(c, key)


@app.get("/api/album/{key}")
async def album(key: Key, c: PlexClient = C):
    return await browse.album(c, key)


@app.get("/api/collection/{name}", response_model=list[Track])
async def collection(name: str, c: PlexClient = C):
    return await browse.collection(c, name)


# ---------- playlists ----------
@app.get("/api/playlists", response_model=list[Playlist])
async def playlists(c: PlexClient = C):
    return await c.all_playlists()


@app.post("/api/playlists")
async def create_playlist(body: NewPlaylist, c: PlexClient = C):
    return {"rating_key": await c.create_playlist(body.title.strip() or "My playlist", body.rating_keys)}


@app.get("/api/playlist/{key}")
async def playlist(key: Key, c: PlexClient = C):
    p, tracks = await c.playlist(key)
    return {"playlist": p, "tracks": tracks}


@app.post("/api/playlist/{key}/add")
async def playlist_add(body: PlaylistRequest, key: Key, c: PlexClient = C):
    await c.add_to_playlist(key, body.rating_keys)
    return {"ok": True}


@app.post("/api/playlist/{key}/remove/{item_id}")
async def playlist_remove(key: Key, item_id: str = PathParam(pattern=r"^[A-Za-z0-9:_-]{1,80}$"), c: PlexClient = C):
    await c.remove_from_playlist(key, item_id)
    return {"ok": True}


@app.get("/api/now-playing", response_model=list[NowPlaying])
async def now_playing(c: PlexClient = Depends(plex)):
    return await c.now_playing()


@app.post("/api/radio/generate", response_model=GenerateResponse)
async def generate(body: GenerateRequest, c: PlexClient = Depends(plex)):
    return await filter_engine.generate(c, body)


@app.post("/api/radio/sync-playlist", response_model=PlaylistResponse)
async def sync_playlist(body: PlaylistRequest, c: PlexClient = Depends(plex)):
    return await c.sync_playlist(body.rating_keys)


@app.post("/api/player/scrobble")
async def scrobble(body: PlaybackRequest, c: PlexClient = Depends(plex)):
    counted = await c.playback(body.rating_key, body.play_id, body.state,
                                           body.time_ms, body.duration_ms, body.scrobble)
    return {"ok": True, "scrobbled": counted}


@app.get("/api/track/{rating_key}", response_model=TrackDetails)
async def track(rating_key: Key, c: PlexClient = Depends(plex)):
    return await c.details(rating_key)


@app.get("/api/stream/{rating_key}")
async def stream(request: Request, rating_key: Key, transcode: bool = False, offset: float = Query(0, ge=0),
                 bitrate: int = Query(0, ge=0, le=320), c: PlexClient = Depends(plex)):
    up = await c.stream(rating_key, request.headers.get("range"), transcode, offset, bitrate)
    headers = {h: up.headers[h] for h in ("content-type", "content-length", "content-range", "accept-ranges")
               if h in up.headers}
    if "content-encoding" in up.headers:
        headers.pop("content-length", None)
    headers["cache-control"] = "no-store"
    return StreamingResponse(up.aiter_bytes(64 * 1024), status_code=up.status_code, headers=headers,
                             background=BackgroundTask(up.aclose))


@app.get("/api/art/{rating_key}")
async def art(rating_key: Key, size: int = Query(300, ge=48, le=800), c: PlexClient = Depends(plex)):
    r = await c.art(rating_key, size)
    ctype = r.headers.get("content-type", "image/jpeg")
    if not ctype.startswith("image/"):
        raise PlexError("No artwork.", 404)
    return Response(r.content, media_type=ctype, headers={"Cache-Control": "private, max-age=604800"})


app.include_router(extras.router)
app.include_router(remote.router)


DOWNLOADS = Path(settings.data_dir) / "downloads"
CAST_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Range, Accept-Encoding",
    "Access-Control-Expose-Headers": "Content-Type, Content-Length, Content-Range, Accept-Ranges",
}


@app.options("/api/cast/stream/{rating_key}")
@app.options("/api/cast/art/{rating_key}")
async def cast_options(rating_key: Key):
    return Response(status_code=204, headers=CAST_CORS)


async def cast_client(request: Request, t: str = Query("", max_length=64)) -> PlexClient:
    uid = request.app.state.auth.store.cast_user(t)
    if not uid:
        raise PlexError("That cast link has expired.", 401)
    return (await request.app.state.auth.user_by_id(uid)).client


@app.post("/api/cast/token")
async def cast_token(request: Request, user: User = Depends(current_user)):
    return {"token": request.app.state.auth.store.cast_token(user.id)}


@app.get("/api/cast/info/{rating_key}")
async def cast_info(request: Request, rating_key: Key, t: str = Query("", max_length=64)):
    return await (await cast_client(request, t)).audio_info(rating_key)


@app.get("/api/cast/stream/{rating_key}")
async def cast_stream(request: Request, rating_key: Key, t: str = Query("", max_length=64),
                      bitrate: int = Query(0, ge=0, le=320)):
    c = await cast_client(request, t)
    up = await c.stream(rating_key, request.headers.get("range"), bool(bitrate), 0, bitrate)
    headers = {h: up.headers[h] for h in ("content-type", "content-length", "content-range", "accept-ranges") if h in up.headers}
    headers["cache-control"] = "no-store"
    headers.update(CAST_CORS)
    log.info("Cast stream %s", rating_key)
    return StreamingResponse(up.aiter_bytes(64 * 1024), status_code=up.status_code, headers=headers,
                             background=BackgroundTask(up.aclose))


@app.get("/api/cast/art/{rating_key}")
async def cast_art(request: Request, rating_key: Key, t: str = Query("", max_length=64)):
    c = await cast_client(request, t)
    r = await c.art(rating_key, 500)
    ctype = r.headers.get("content-type", "image/jpeg")
    if not ctype.startswith("image/"):
        raise PlexError("No artwork.", 404)
    return Response(r.content, media_type=ctype, headers=CAST_CORS)


@app.get("/api/app")
async def app_update():
    meta = DOWNLOADS / "HouseDJ.json"
    if not meta.is_file():
        return {}
    import json
    return json.loads(meta.read_text())


@app.get("/api/downloads")
async def downloads(user: User = Depends(current_user)):
    return [f.name for f in sorted(DOWNLOADS.glob("*")) if f.is_file() and not f.name.endswith(".json")] if DOWNLOADS.is_dir() else []


@app.get("/api/downloads/{name}")
async def download(name: str, user: User = Depends(current_user)):
    if name not in await downloads(user):
        raise PlexError("Download not found.", 404)
    return FileResponse(DOWNLOADS / name, filename=name, media_type="application/octet-stream")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


class Revalidated(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", Revalidated(directory=STATIC), name="static")
