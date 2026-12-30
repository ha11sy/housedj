"""Per-user and shared app data kept in SQLite."""
import json
import secrets
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (user_id TEXT, k TEXT, v TEXT, PRIMARY KEY (user_id, k));
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS shared (id TEXT PRIMARY KEY, owner TEXT, title TEXT, created REAL);
CREATE TABLE IF NOT EXISTS shared_members (pid TEXT, user_id TEXT, PRIMARY KEY (pid, user_id));
CREATE TABLE IF NOT EXISTS shared_items (id INTEGER PRIMARY KEY AUTOINCREMENT, pid TEXT, track TEXT, added_by TEXT);
CREATE TABLE IF NOT EXISTS remotes (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT UNIQUE, user_id TEXT, name TEXT, created REAL);
CREATE TABLE IF NOT EXISTS lyrics (track TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS invites (token TEXT PRIMARY KEY, pid TEXT, created REAL);
CREATE TABLE IF NOT EXISTS cast_tokens (token TEXT PRIMARY KEY, user_id TEXT, expires REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS lyrics_fts USING fts5(track UNINDEXED, body);
"""


class Store:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.executescript(SCHEMA)

    def get(self, uid: str, k: str, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE user_id=? AND k=?", (uid, k)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, uid: str, k: str, v):
        self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?)", (uid, k, json.dumps(v)))

    def toggle(self, uid: str, k: str, value: str, on: bool) -> list[str]:
        items = [x for x in self.get(uid, k, []) if x != value]
        if on:
            items.insert(0, value)
        self.put(uid, k, items[:2000])
        return items

    def seen(self, uid: str, name: str):
        self.db.execute("INSERT OR REPLACE INTO users VALUES (?,?)", (uid, name))

    def users(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT id, name FROM users ORDER BY name"))

    # ---------- remote controllers ----------
    def remote_add(self, h: str, uid: str, name: str):
        self.db.execute("INSERT INTO remotes (hash, user_id, name, created) VALUES (?,?,?,?)", (h, uid, name, time.time()))

    def remote_user(self, h: str) -> str | None:
        row = self.db.execute("SELECT user_id FROM remotes WHERE hash=?", (h,)).fetchone()
        return row[0] if row else None

    def remote_list(self, uid: str) -> list[dict]:
        return [{"id": i, "name": n, "created": c} for i, n, c in
                self.db.execute("SELECT id, name, created FROM remotes WHERE user_id=? ORDER BY id DESC", (uid,))]

    def remote_delete(self, uid: str, rid: int):
        self.db.execute("DELETE FROM remotes WHERE user_id=? AND id=?", (uid, rid))

    # ---------- collaborative playlists ----------
    def shared_create(self, uid: str, title: str, members: list[str]) -> str:
        pid = secrets.token_hex(6)
        self.db.execute("INSERT INTO shared VALUES (?,?,?,?)", (pid, uid, title, time.time()))
        self.shared_invite(pid, [uid, *members])
        return pid

    def shared_invite(self, pid: str, members: list[str]):
        known = self.users()
        self.db.executemany("INSERT OR IGNORE INTO shared_members VALUES (?,?)", [(pid, m) for m in members if m in known])

    def shared_list(self, uid: str) -> list[dict]:
        rows = self.db.execute("SELECT s.id, s.owner, s.title FROM shared s JOIN shared_members m ON m.pid=s.id "
                               "WHERE m.user_id=? ORDER BY s.created DESC", (uid,)).fetchall()
        names = self.users()
        out = []
        for pid, owner, title in rows:
            members = [r[0] for r in self.db.execute("SELECT user_id FROM shared_members WHERE pid=?", (pid,))]
            count = self.db.execute("SELECT COUNT(*) FROM shared_items WHERE pid=?", (pid,)).fetchone()[0]
            out.append({"id": pid, "title": title, "owner": owner, "mine": owner == uid, "track_count": count,
                        "members": [{"id": m, "name": names.get(m, "Someone")} for m in members]})
        return out

    def shared_get(self, uid: str, pid: str) -> dict | None:
        return next((p for p in self.shared_list(uid) if p["id"] == pid), None)

    def shared_get_any(self, pid: str) -> bool:
        return self.db.execute("SELECT 1 FROM shared WHERE id=?", (pid,)).fetchone() is not None

    def shared_items(self, pid: str) -> list[tuple]:
        return self.db.execute("SELECT id, track, added_by FROM shared_items WHERE pid=? ORDER BY id", (pid,)).fetchall()

    def shared_add(self, pid: str, uid: str, keys: list[str]):
        have = {k for _, k, _ in self.shared_items(pid)}
        new = [k for k in dict.fromkeys(keys) if k not in have][:max(0, 1000 - len(have))]
        self.db.executemany("INSERT INTO shared_items (pid, track, added_by) VALUES (?,?,?)", [(pid, k, uid) for k in new])

    def shared_remove(self, pid: str, item: int):
        self.db.execute("DELETE FROM shared_items WHERE pid=? AND id=?", (pid, item))

    def invite_link(self, pid: str) -> str:
        self.db.execute("DELETE FROM invites WHERE created < ?", (time.time() - 7 * 86400,))
        token = secrets.token_urlsafe(9)
        self.db.execute("INSERT INTO invites VALUES (?,?,?)", (token, pid, time.time()))
        return token

    def invite_pid(self, token: str) -> str | None:
        row = self.db.execute("SELECT pid FROM invites WHERE token=? AND created>?", (token, time.time() - 7 * 86400)).fetchone()
        return row[0] if row else None

    def cast_token(self, uid: str) -> str:
        self.db.execute("DELETE FROM cast_tokens WHERE expires < ?", (time.time(),))
        token = secrets.token_urlsafe(18)
        self.db.execute("INSERT INTO cast_tokens VALUES (?,?,?)", (token, uid, time.time() + 12 * 3600))
        return token

    def cast_user(self, token: str) -> str | None:
        row = self.db.execute("SELECT user_id FROM cast_tokens WHERE token=? AND expires>?", (token, time.time())).fetchone()
        return row[0] if row else None

    def shared_leave(self, pid: str, uid: str, owner: bool):
        if owner:
            self.db.execute("DELETE FROM shared WHERE id=?", (pid,))
            self.db.execute("DELETE FROM shared_members WHERE pid=?", (pid,))
            self.db.execute("DELETE FROM shared_items WHERE pid=?", (pid,))
            self.db.execute("DELETE FROM invites WHERE pid=?", (pid,))
        else:
            self.db.execute("DELETE FROM shared_members WHERE pid=? AND user_id=?", (pid, uid))

    # ---------- lyrics index ----------
    def has_lyrics(self, key: str, filled: bool = False) -> bool:
        q = "SELECT 1 FROM lyrics WHERE track=?" + (" AND body!=''" if filled else "")
        return self.db.execute(q, (key,)).fetchone() is not None

    def add_lyrics(self, key: str, body: str):
        if self.has_lyrics(key):
            if not body:
                return
            self.db.execute("DELETE FROM lyrics_fts WHERE track=?", (key,))
        self.db.execute("INSERT OR REPLACE INTO lyrics VALUES (?,?)", (key, body))
        if body:
            self.db.execute("INSERT INTO lyrics_fts VALUES (?,?)", (key, body))

    def find_lyrics(self, words: list[str], n=10) -> list[tuple[str, str]]:
        q = '"' + " ".join(words) + '"'
        return self.db.execute("SELECT track, body FROM lyrics_fts WHERE lyrics_fts MATCH ? ORDER BY rank LIMIT ?",
                               (q, n)).fetchall()
