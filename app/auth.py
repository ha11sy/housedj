"""Plex sign-in (PIN flow) and per-user sessions."""
import asyncio
import hashlib
import json
import logging
import secrets
import sqlite3
import time
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlencode

import httpx

from .config import Settings
from .plex_client import PlexClient, PlexError
from .store import Store

log = logging.getLogger("hits-radio")
PIN_TTL = 15 * 60
IDLE_TTL = 60 * 60


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass
class User:
    id: str
    name: str
    owner: bool
    client: PlexClient


@dataclass
class Pending:
    pin_id: str
    client_id: str
    expires: float


class Auth:
    def __init__(self, settings: Settings, catalog: PlexClient, transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.catalog = catalog
        self.transport = transport
        Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
        db_path = Path(settings.data_dir) / "radio.db"
        db_path.touch(mode=0o600, exist_ok=True)
        self.db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, user_id TEXT, name TEXT,
                owner INTEGER, token TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS prefs (user_id TEXT PRIMARY KEY, data TEXT);
        """)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(sessions)")}
        if "provider" not in cols:
            self.db.execute("ALTER TABLE sessions ADD COLUMN provider TEXT DEFAULT 'plex'")
        self.store = Store(self.db)
        self.db.execute("INSERT OR IGNORE INTO users SELECT user_id, name FROM sessions")
        self.tv = httpx.AsyncClient(base_url=settings.plex_tv_url, transport=transport, timeout=15, headers={
            "Accept": "application/json", "X-Plex-Product": "HouseDJ",
            "X-Plex-Device-Name": "HouseDJ"})
        self.pending: dict[str, Pending] = {}
        self.clients: dict[str, tuple[PlexClient, float]] = {}

    async def close(self):
        for c, _ in self.clients.values():
            await c.close()
        await self.tv.aclose()
        self.db.close()

    async def _tv(self, method: str, path: str, client_id: str, token: str = "", **kw):
        headers = {"X-Plex-Client-Identifier": client_id}
        if token:
            headers["X-Plex-Token"] = token
        try:
            r = await self.tv.request(method, path, headers=headers, **kw)
        except httpx.HTTPError:
            raise PlexError("Can't reach plex.tv to sign you in.", 503)
        if r.status_code == 404:
            raise PlexError("That sign-in expired. Please try again.", 410, 404)
        if r.status_code >= 400:
            raise PlexError(f"Plex sign-in failed ({r.status_code}).", 502, r.status_code)
        try:
            return r.json()
        except ValueError:
            raise PlexError("plex.tv sent an unexpected response.")

    def _client(self, user_id: str, token: str, owner: bool, provider: str = "plex"):
        from .extras import apply_lists
        from .sources import user_client
        c = user_client(self.s, provider, token, user_id, owner, self.catalog, self.transport)
        c.store = self.store
        apply_lists(self.store, user_id, c)
        return c

    async def jellyfin_login(self, username: str, password: str) -> str:
        from .sources import jellyfin_login, mode_of
        if mode_of(self.s) == "plex":
            raise PlexError("This server is set up for Plex.", 400)
        info = await jellyfin_login(self.s.jellyfin_url, username, password, self.transport)
        uid = f"jellyfin:{info['user_id']}" if mode_of(self.s) == "both" else info["user_id"]
        client = self._client(info["user_id"], info["token"], info["owner"], "jellyfin")
        try:
            await client.connect()
        except PlexError:
            await client.close()
            raise
        await self._drop(uid)
        self.clients[uid] = (client, time.time())
        sid = secrets.token_urlsafe(32)
        self.db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
        self.db.execute("INSERT INTO sessions (id, user_id, name, owner, token, expires, provider) VALUES (?,?,?,?,?,?,?)",
                        (_hash(sid), uid, info["name"], int(info["owner"]), info["token"],
                         time.time() + self.s.session_days * 86400, "jellyfin"))
        self.store.seen(uid, info["name"])
        log.info("Signed in %s", info["name"])
        return sid

    # ---------- sign-in ----------
    async def start(self, return_url: str) -> tuple[str, str]:
        now = time.time()
        self.pending = {k: p for k, p in self.pending.items() if p.expires > now}
        if len(self.pending) > 50:
            raise PlexError("Too many sign-in attempts. Try again in a few minutes.", 429)
        client_id = f"cpr-{secrets.token_hex(12)}"
        pin = await self._tv("POST", "/api/v2/pins", client_id, params={"strong": "true"})
        handle = secrets.token_urlsafe(24)
        self.pending[handle] = Pending(str(pin["id"]), client_id, now + PIN_TTL)
        query = urlencode({"clientID": client_id, "code": pin["code"], "forwardUrl": return_url,
                           "context[device][product]": "HouseDJ"})
        return handle, f"{self.s.plex_auth_url}#?{query}"

    async def finish(self, handle: str) -> str | None:
        """Return a new session id once Plex approves, or None while waiting."""
        p = self.pending.get(handle)
        if not p or p.expires < time.time():
            self.pending.pop(handle, None)
            raise PlexError("That sign-in expired. Please try again.", 410)
        account = (await self._tv("GET", f"/api/v2/pins/{p.pin_id}", p.client_id)).get("authToken")
        if not account:
            return None
        self.pending.pop(handle, None)
        await self.catalog.connect()
        me, resources = await asyncio.gather(
            self._tv("GET", "/api/v2/user", p.client_id, account),
            self._tv("GET", "/api/v2/resources", p.client_id, account, params={"includeHttps": 1}))
        server = next((r for r in resources if r.get("clientIdentifier") == self.catalog.machine_id), None)
        if not server or not server.get("accessToken"):
            raise PlexError("This Plex account doesn't have access to this server.", 403)
        # Keep only the token scoped to this server.
        token, owner, uid = server["accessToken"], bool(server.get("owned")), str(me["id"])
        name = me.get("friendlyName") or me.get("title") or me.get("username") or "Plex user"
        client = self._client(uid, token, owner)
        try:
            await client.connect()
        except PlexError:
            await client.close()
            raise
        old = self.clients.get(uid)
        if old and not old[0].revoked and old[0].s.plex_token == token:
            await client.close()
            client = old[0]
        else:
            await self._drop(uid)
        self.clients[uid] = (client, time.time())
        sid = secrets.token_urlsafe(32)
        self.db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
        self.db.execute("INSERT INTO sessions (id, user_id, name, owner, token, expires, provider) VALUES (?,?,?,?,?,?,?)",
                        (_hash(sid), uid, name, int(owner), token, time.time() + self.s.session_days * 86400, "plex"))
        self.store.seen(uid, name)
        log.info("Signed in %s", name)
        return sid

    # ---------- sessions ----------
    def renew(self, sid: str) -> None:
        """Keep an in-use session alive."""
        self.db.execute("UPDATE sessions SET expires=? WHERE id=? AND expires>?",
                        (time.time() + self.s.session_days * 86400, _hash(sid), time.time()))

    async def user(self, sid: str | None) -> User:
        row = sid and self.db.execute(
            "SELECT user_id, name, owner, token, provider FROM sessions WHERE id=? AND expires>?",
            (_hash(sid), time.time())).fetchone()
        if not row:
            raise PlexError("Please sign in.", 401)
        uid, name, owner, token, provider = row
        provider = provider or "plex"
        now = time.time()
        for k, (c, seen) in list(self.clients.items()):
            if c.revoked or now - seen > IDLE_TTL:
                await self._drop(k)
        if uid in self.clients:
            client = self.clients[uid][0]
        else:
            raw = uid.split(":", 1)[-1] if provider == "jellyfin" else uid
            client = self._client(raw, token, bool(owner), provider)
        self.clients[uid] = (client, now)
        return User(uid, name, bool(owner), client)

    async def user_by_id(self, uid: str) -> User:
        """Act for a linked controller using that listener's latest sign-in."""
        row = self.db.execute("SELECT name, owner, token, provider FROM sessions WHERE user_id=? AND expires>? "
                              "ORDER BY expires DESC LIMIT 1", (uid, time.time())).fetchone()
        if not row:
            raise PlexError("Sign in to HouseDJ again.", 403)
        name, owner, token, provider = row
        provider = provider or "plex"
        entry = self.clients.get(uid)
        if entry and entry[0].revoked:
            await self._drop(uid)
            entry = None
        raw = uid.split(":", 1)[-1] if provider == "jellyfin" else uid
        client = entry[0] if entry else self._client(raw, token, bool(owner), provider)
        self.clients[uid] = (client, time.time())
        return User(uid, name, bool(owner), client)

    async def _drop(self, uid: str):
        if entry := self.clients.pop(uid, None):
            await entry[0].close()

    def logout(self, sid: str | None):
        if sid:
            self.db.execute("DELETE FROM sessions WHERE id=?", (_hash(sid),))

    # ---------- preferences ----------
    def prefs(self, uid: str) -> dict:
        row = self.db.execute("SELECT data FROM prefs WHERE user_id=?", (uid,)).fetchone()
        return json.loads(row[0]) if row else {}

    def save_prefs(self, uid: str, data: dict):
        self.db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (uid, json.dumps(data)))
