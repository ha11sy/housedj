"""Scoped remote control for Stream Deck and similar controllers."""
import hashlib
import secrets
import time

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .auth import User
from .extras import U
from .live import COMMANDS
from .plex_client import PlexError

router = APIRouter(prefix="/api/remote")
CODE_TTL = 600
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _h(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


class Pairing:
    def __init__(self):
        self.codes: dict[str, tuple[str, str, float]] = {}
        self.fails: list[float] = []


class Pair(BaseModel):
    code: str = Field(max_length=20)
    name: str = Field("Stream Deck", max_length=60)


class Cmd(BaseModel):
    cmd: str = Field(max_length=20)
    value: float = 0


async def controller(request: Request) -> User:
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    auth = request.app.state.auth
    row = token and auth.store.remote_user(_h(token))
    if not row:
        raise PlexError("This controller isn't linked.", 401)
    return await auth.user_by_id(row)


def _target(request: Request, uid: str):
    devs = [d for d in request.app.state.hub.mine(uid) if d.state.get("queue")]
    return max(devs, key=lambda d: (d.state.get("playing", False), d.active), default=None)


def _track(d):
    return d.state["queue"][d.state["idx"]] if d else None


@router.post("/code")
async def new_code(request: Request, u: U):
    p, now = request.app.state.pairing, time.time()
    p.codes = {k: v for k, v in p.codes.items() if v[2] > now and v[0] != u.id}
    code = "".join(secrets.choice(ALPHABET) for _ in range(6))
    p.codes[code] = (u.id, u.name, now + CODE_TTL)
    return {"code": code}


@router.post("/pair")
async def pair(request: Request, body: Pair):
    p, now = request.app.state.pairing, time.time()
    p.fails = [t for t in p.fails if now - t < 60]
    if len(p.fails) >= 10:
        raise PlexError("Too many attempts. Wait a minute.", 429)
    hit = p.codes.pop(body.code.strip().upper().replace(" ", ""), None)
    if not hit or hit[2] < now:
        p.fails.append(now)
        raise PlexError("That code is wrong or has expired.", 400)
    token = secrets.token_urlsafe(32)
    request.app.state.auth.store.remote_add(_h(token), hit[0], body.name)
    return {"token": token, "user": hit[1]}


@router.get("/links")
async def links(request: Request, u: U):
    return request.app.state.auth.store.remote_list(u.id)


@router.post("/links/{rid}/delete")
async def unlink(request: Request, rid: int, u: U):
    request.app.state.auth.store.remote_delete(u.id, rid)
    return {"ok": True}


@router.get("/state")
async def state(request: Request, u: User = Depends(controller)):
    d = _target(request, u.id)
    if not d:
        return {"connected": False}
    lib, t, s = await u.client.library(), _track(d), d.state
    real = lib.tracks.get(str(t["rating_key"]))
    if not real:
        return {"connected": False}
    return {"connected": True, "device": d.name, "playing": s["playing"], "volume": round(s.get("volume", 0.8) * 100),
            "shuffle": s.get("shuffle", False), "liked": real.user_rating >= 8,
            "track": {"key": real.rating_key, "title": real.title, "artist": real.artist,
                      "art": (real.album_key or real.rating_key) if real.has_art else None}}


@router.post("/cmd")
async def cmd(request: Request, body: Cmd, u: User = Depends(controller)):
    d = _target(request, u.id)
    if not d:
        raise PlexError("Open HouseDJ and play something first.", 409)
    if body.cmd == "like":
        key = str(_track(d)["rating_key"])
        t = (await u.client.library()).tracks.get(key)
        if not t:
            raise PlexError("Track not found.", 404)
        rating = 0 if t.user_rating >= 8 else 10
        await u.client.rate(key, rating)
        await d.send({"type": "rated", "key": key, "rating": rating})
    elif body.cmd in COMMANDS:
        await d.send({"type": "cmd", "cmd": body.cmd, "value": max(-100, min(100, body.value))})
    else:
        raise PlexError("Unknown command.", 400)
    return {"ok": True}


@router.get("/art")
async def art(request: Request, u: User = Depends(controller)):
    d = _target(request, u.id)
    t = d and (await u.client.library()).tracks.get(str(_track(d)["rating_key"]))
    if not t:
        raise PlexError("No artwork.", 404)
    r = await u.client.art(t.album_key or t.rating_key, 144)
    return Response(r.content, media_type=r.headers.get("content-type", "image/jpeg"))
