"""Routes for personalisation, mixes, stats, playlist editing and sharing."""
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Path, Query, Request, WebSocket
from pydantic import BaseModel, Field

from . import discover
from .auth import User
from .models import RatingKey
from .plex_client import PlexError

router = APIRouter()
SESSION = "cpr_session"
Key = Annotated[str, Path(pattern=r"^[A-Za-z0-9:_-]{1,80}$")]
Sid = Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")]
LISTS = {"hidden_tracks": "hidden_tracks", "hidden_artists": "hidden_artists", "followed": "followed", "saved": None}


async def me(request: Request) -> User:
    return await request.app.state.auth.user(request.cookies.get(SESSION))


U = Annotated[User, Depends(me)]


def apply_lists(store, uid, client):
    for k, attr in LISTS.items():
        if attr:
            setattr(client, attr, set(store.get(uid, k, [])))


class Toggle(BaseModel):
    list: Literal["hidden_tracks", "hidden_artists", "followed", "saved"]
    key: RatingKey
    on: bool = True


class Move(BaseModel):
    item_id: RatingKey
    after: RatingKey | None = None


class Title(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class NewShared(Title):
    members: list[str] = Field(default_factory=list, max_length=50)
    rating_keys: list[RatingKey] = Field(default_factory=list, max_length=1000)


class Members(BaseModel):
    members: list[str] = Field(max_length=50)


class Keys(BaseModel):
    rating_keys: list[RatingKey] = Field(min_length=1, max_length=1000)


def _store(request: Request):
    return request.app.state.auth.store


@router.get("/api/me/lists")
async def lists(request: Request, u: U):
    lib, st = await u.client.library(), _store(request)
    src = {"hidden_tracks": lib.tracks, "hidden_artists": lib.artists, "followed": lib.artists, "saved": lib.albums}
    return {k: [src[k][x] for x in st.get(u.id, k, []) if x in src[k]] for k in LISTS}


@router.post("/api/me/lists")
async def toggle(request: Request, body: Toggle, u: U):
    st = _store(request)
    st.toggle(u.id, body.list, body.key, body.on)
    apply_lists(st, u.id, u.client)
    return {"ok": True}


@router.get("/api/mixes")
async def mixes(u: U, day: date | None = None):
    return [{k: v for k, v in m.items() if k != "tracks"} for m in await discover.mixes(u.client, day or date.today())]


@router.get("/api/mix/{mid}")
async def mix(mid: str, u: U, day: date | None = None):
    m = next((m for m in await discover.mixes(u.client, day or date.today()) if m["id"] == mid), None)
    if not m:
        raise PlexError("That mix is no longer available.", 404)
    return m


@router.get("/api/stats")
async def stats(u: U, period: str = Query("30d", max_length=8), tz: int = Query(0, ge=-840, le=840)):
    return await discover.stats(u.client, period, tz)


@router.get("/api/audio/{key}")
async def audio(key: Key, u: U):
    return await u.client.audio_info(key)


@router.post("/api/playlist/{key}/move")
async def move(key: Key, body: Move, u: U):
    await u.client.move_in_playlist(key, body.item_id, body.after)
    return {"ok": True}


@router.post("/api/playlist/{key}/rename")
async def rename(key: Key, body: Title, u: U):
    await u.client.rename_playlist(key, body.title.strip() or "My playlist")
    return {"ok": True}


@router.post("/api/playlist/{key}/delete")
async def delete(key: Key, u: U):
    await u.client.delete_playlist(key)
    return {"ok": True}


@router.get("/api/playlist/{key}/suggest")
async def suggest(key: Key, u: U, salt: str = Query("", max_length=20)):
    _, tracks = await u.client.playlist(key)
    return await discover.suggest(u.client, tracks, salt=salt)


class Publish(BaseModel):
    on: bool


@router.post("/api/playlist/{key}/global")
async def publish(key: Key, body: Publish, u: U):
    await u.client.set_global(key, body.on)
    return {"ok": True}


# ---------- collaborative playlists ----------
def _shared(request, u, pid):
    st = _store(request)
    p = st.shared_get(u.id, pid)
    if not p:
        raise PlexError("That shared playlist wasn't found.", 404)
    return st, p


@router.get("/api/people")
async def people(request: Request, u: U):
    return [{"id": k, "name": v} for k, v in _store(request).users().items() if k != u.id]


@router.get("/api/shared")
async def shared(request: Request, u: U):
    return _store(request).shared_list(u.id)


@router.post("/api/shared")
async def shared_new(request: Request, body: NewShared, u: U):
    st = _store(request)
    pid = st.shared_create(u.id, body.title.strip() or "Shared playlist", body.members)
    st.shared_add(pid, u.id, body.rating_keys)
    return {"id": pid}


@router.get("/api/shared/{pid}")
async def shared_one(request: Request, pid: Sid, u: U):
    st, p = _shared(request, u, pid)
    lib, names = await u.client.library(), st.users()
    tracks = [{**lib.tracks[k].model_dump(), "item_id": str(i), "added_by": names.get(by, "Someone")}
              for i, k, by in st.shared_items(pid) if k in lib.tracks]
    return {"playlist": p, "tracks": tracks}


@router.post("/api/shared/{pid}/add")
async def shared_add(request: Request, pid: Sid, body: Keys, u: U):
    st, _ = _shared(request, u, pid)
    st.shared_add(pid, u.id, body.rating_keys)
    return {"ok": True}


@router.post("/api/shared/{pid}/remove/{item}")
async def shared_remove(request: Request, pid: Sid, item: int, u: U):
    st, _ = _shared(request, u, pid)
    st.shared_remove(pid, item)
    return {"ok": True}


@router.post("/api/shared/{pid}/invite")
async def shared_invite(request: Request, pid: Sid, body: Members, u: U):
    st, p = _shared(request, u, pid)
    if not p["mine"]:
        raise PlexError("Only the playlist's owner can invite people.", 403)
    st.shared_invite(pid, body.members)
    return {"ok": True}


@router.post("/api/shared/{pid}/link")
async def shared_link(request: Request, pid: Sid, u: U):
    st, p = _shared(request, u, pid)
    if not p["mine"]:
        raise PlexError("Only the playlist's owner can make an invite link.", 403)
    return {"token": st.invite_link(pid)}


@router.post("/api/shared/join/{token}")
async def shared_join(request: Request, u: U, token: str = Path(pattern=r"^[A-Za-z0-9_-]{8,32}$")):
    st = _store(request)
    pid = st.invite_pid(token)
    if not pid or not st.shared_get_any(pid):
        raise PlexError("That invite link has expired.", 404)
    st.shared_invite(pid, [u.id])
    return {"id": pid}


@router.get("/api/listening")
async def listening(request: Request, u: U):
    return {"people": request.app.state.hub.listening(), "share": _store(request).get(u.id, "share_playing", True)}


@router.post("/api/listening")
async def share_listening(request: Request, body: dict, u: U):
    _store(request).put(u.id, "share_playing", bool(body.get("share", True)))
    await request.app.state.hub.listening_changed()
    return {"ok": True}


@router.post("/api/shared/{pid}/leave")
async def shared_leave(request: Request, pid: Sid, u: U):
    st, p = _shared(request, u, pid)
    st.shared_leave(pid, u.id, p["mine"])
    return {"ok": True}


@router.websocket("/api/live")
async def live(ws: WebSocket, name: str = ""):
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host"):
        return await ws.close(code=4403)
    try:
        u = await ws.app.state.auth.user(ws.cookies.get(SESSION))
    except PlexError:
        return await ws.close(code=4401)
    await ws.app.state.hub.serve(ws, u.id, u.name, name)
