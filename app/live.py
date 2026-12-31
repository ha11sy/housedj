"""WebSocket hub for device handoff, remote control and listening together."""
import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

COMMANDS = ("toggle", "next", "prev", "pause", "volume", "mute", "shuffle")


@dataclass(eq=False)
class Device:
    ws: WebSocket
    id: str
    user: str
    user_name: str
    name: str
    state: dict = field(default_factory=dict)
    at: float = 0.0
    active: float = 0.0
    room: str | None = None

    async def send(self, msg: dict):
        try:
            await asyncio.wait_for(self.ws.send_text(json.dumps(msg)), 5)
        except Exception:
            pass


@dataclass
class Room:
    id: str
    host: Device
    members: list[Device] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    at: float = 0.0


def _clean_state(s) -> dict:
    if not isinstance(s, dict):
        return {}
    q = [t for t in (s.get("queue") or [])[:300] if isinstance(t, dict) and str(t.get("rating_key", "")).isdigit()]
    radio = s.get("radio") if isinstance(s.get("radio"), dict) else None
    if radio:
        radio = {k: v for k, v in radio.items() if k != "tracks"}
    repeat = s.get("repeat") if s.get("repeat") in ("off", "all", "one") else "off"
    try:
        return {"queue": q, "idx": max(0, min(int(s.get("idx") or 0), max(len(q) - 1, 0))),
                "pos": max(0.0, float(s.get("pos") or 0)), "playing": bool(s.get("playing")),
                "source": str(s.get("source") or "")[:200],
                "volume": max(0.0, min(1.0, float(s.get("volume", 0.8)))), "shuffle": bool(s.get("shuffle")),
                "repeat": repeat, "autoplay": bool(s.get("autoplay")), "ctx": str(s.get("ctx") or "")[:200],
                "id": str(s.get("id") or "")[:64], "radio": radio}
    except (TypeError, ValueError):
        return {}


class Hub:
    def __init__(self):
        self.devices: dict[str, Device] = {}
        self.rooms: dict[str, Room] = {}
        self.store = None

    def remember(self, d: Device):
        if self.store and d.state.get("queue"):
            self.store.put(d.user, "playback", {**d.state, "at": d.at, "device": d.name})

    def latest(self, user: str) -> dict:
        saved = self.store.get(user, "playback") if self.store else None
        saved = saved if isinstance(saved, dict) else {}
        best = None
        for d in self.mine(user):
            if d.state.get("queue") and (best is None or d.at >= best.at):
                best = d
        if best and best.at >= float(saved.get("at") or 0):
            st = dict(best.state)
            if st.get("playing"):
                st["pos"] = st.get("pos", 0) + time.time() - best.at
            return {**st, "at": best.at, "device": str(st.get("device") or best.name)}
        return saved

    def mine(self, user):
        return [d for d in self.devices.values() if d.user == user]

    async def _all(self, devs, msg):
        await asyncio.gather(*(d.send(msg) for d in list(devs)))

    async def devices_changed(self, user):
        devs = self.mine(user)
        out = []
        for d in devs:
            q, i = d.state.get("queue") or [], d.state.get("idx", 0)
            t = q[i] if i < len(q) else None
            out.append({"id": d.id, "name": str(d.state.get("device") or d.name)[:60], "playing": d.state.get("playing", False),
                        "track": {"title": t.get("title"), "artist": t.get("artist")} if t else None})
        await self._all(devs, {"type": "devices", "devices": out})

    def listening(self) -> list[dict]:
        out, seen = [], set()
        for d in self.devices.values():
            if d.user in seen or not d.state.get("playing"):
                continue
            if self.store and self.store.get(d.user, "share_playing", True) is False:
                continue
            q, i = d.state.get("queue") or [], d.state.get("idx", 0)
            t = q[i] if i < len(q) else None
            if not t:
                continue
            seen.add(d.user)
            out.append({"id": d.user, "name": d.user_name, "device": d.name,
                        "track": {"title": t.get("title"), "artist": t.get("artist"), "album": t.get("album"),
                                  "album_key": t.get("album_key") or t.get("rating_key"), "has_art": t.get("has_art"),
                                  "rating_key": t.get("rating_key")}})
        return out

    async def listening_changed(self):
        people = self.listening()
        if people == getattr(self, "_listening", None):
            return
        self._listening = people
        await self._all(self.devices.values(), {"type": "listening", "people": people})

    async def rooms_changed(self):
        await self._all(self.devices.values(), {"type": "rooms", "rooms": [
            {"id": r.id, "host": r.host.user_name, "count": len(r.members)} for r in self.rooms.values()]})

    def _room_msg(self, r: Room, d: Device) -> dict:
        st = dict(r.state)
        if st.get("playing"):
            st["pos"] = st.get("pos", 0) + time.time() - r.at
        return {"type": "room", "id": r.id, "host": d is r.host, "host_name": r.host.user_name,
                "members": [m.user_name for m in r.members], "state": st}

    async def room_changed(self, r: Room):
        await asyncio.gather(*(d.send(self._room_msg(r, d)) for d in list(r.members)))

    async def leave(self, d: Device):
        r = self.rooms.get(d.room or "")
        d.room = None
        if not r:
            return
        if r.host is d:
            del self.rooms[r.id]
            for m in r.members:
                m.room = None
            await self._all(r.members, {"type": "room_closed"})
        else:
            r.members.remove(d)
            await d.send({"type": "room_closed"})
            await self.room_changed(r)
        await self.rooms_changed()

    async def handle(self, d: Device, m: dict):
        kind = m.get("type")
        target = self.devices.get(str(m.get("to")))
        if target and target.user != d.user:
            target = None
        room = self.rooms.get(d.room or "")
        if kind == "state":
            was = d.state.get("playing")
            d.state, d.at = _clean_state(m.get("state")), time.time()
            if d.state.get("playing"):
                d.active = d.at
            self.remember(d)
            room_guest = room and room.host is not d
            if d.state.get("playing") and not was and not room_guest:
                for other in self.mine(d.user):
                    if other is d or (other.room and other.room == d.room):
                        continue
                    other.state["playing"] = False
                    await other.send({"type": "cmd", "cmd": "pause"})
            await self.devices_changed(d.user)
            await self.listening_changed()
            if room and room.host is d:
                room.state, room.at = d.state, time.time()
                await asyncio.gather(*(x.send(self._room_msg(room, x)) for x in room.members if x is not d))
        elif kind == "cmd" and target and m.get("cmd") in ("toggle", "next", "prev", "pause"):
            await target.send({"type": "cmd", "cmd": m["cmd"]})
        elif kind == "transfer" and target:
            src = self.devices.get(str(m.get("from") or d.id))
            if src and src.user == d.user and src is not target and src.state.get("queue"):
                drift = time.time() - src.at if src.state.get("playing") else 0
                moved = {**src.state, "pos": src.state.get("pos", 0) + drift, "playing": True}
                src.state["playing"] = False
                await src.send({"type": "cmd", "cmd": "yield"})
                await target.send({"type": "load", "state": moved})
                await self.devices_changed(d.user)
        elif kind == "host":
            await self.leave(d)
            r = Room(secrets.token_hex(4), d, [d], d.state, d.at or time.time())
            self.rooms[r.id] = r
            d.room = r.id
            await self.room_changed(r)
            await self.rooms_changed()
        elif kind == "join":
            r = self.rooms.get(str(m.get("room")))
            if r and r is not room:
                await self.leave(d)
                r.members.append(d)
                d.room = r.id
                await self.room_changed(r)
                await self.rooms_changed()
        elif kind == "leave":
            await self.leave(d)
        elif kind == "add" and room:
            t = m.get("track")
            if isinstance(t, dict) and str(t.get("rating_key", "")).isdigit():
                await room.host.send({"type": "add", "track": t, "by": d.user_name})

    async def serve(self, ws: WebSocket, user: str, user_name: str, name: str):
        await ws.accept()
        d = Device(ws, secrets.token_hex(6), user, user_name, name[:60] or "Device")
        self.devices[d.id] = d
        try:
            await d.send({"type": "hello", "id": d.id})
            await self.devices_changed(user)
            await self.rooms_changed()
            await self.listening_changed()
            while True:
                raw = await ws.receive_text()
                if len(raw) > 600_000:
                    continue
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(m, dict):
                    await self.handle(d, m)
        except Exception:
            pass
        finally:
            self.devices.pop(d.id, None)
            await self.leave(d)
            await self.devices_changed(user)
            await self.listening_changed()
