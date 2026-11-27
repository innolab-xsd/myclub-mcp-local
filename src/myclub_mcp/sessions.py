from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Session:
    id: str
    user: str
    client: str
    scopes: frozenset[str]
    csrf: str
    created: float
    last_seen: float
    expires: float


class SessionStore:
    """Server-side portal sessions; the cookie only carries an opaque id."""

    def __init__(self, db, *, clock=time.time, sliding_ttl: int = 0):
        self.db, self.clock, self.sliding_ttl = db, clock, sliding_ttl
        db.execute('''CREATE TABLE IF NOT EXISTS sessions(
            id TEXT PRIMARY KEY, user TEXT NOT NULL, client TEXT NOT NULL, scopes TEXT NOT NULL,
            csrf TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL)''')
        db.execute('DELETE FROM sessions WHERE expires<=?', (clock(),))
        db.commit()

    def create(self, user: str, client: str, scopes, *, ttl: int) -> Session:
        now = self.clock()
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.db.execute('INSERT INTO sessions(id,user,client,scopes,csrf,created,last_seen,expires) VALUES(?,?,?,?,?,?,?,?)',
                        (sid, user, client, json.dumps(sorted(scopes or [])), csrf, now, now, now + ttl))
        self.db.commit()
        loaded = self.get(sid)
        assert loaded is not None
        return loaded

    def get(self, sid: str | None) -> Session | None:
        if not sid:
            return None
        row = self.db.execute('SELECT * FROM sessions WHERE id=?', (sid,)).fetchone()
        if not row:
            return None
        now = self.clock()
        if row['expires'] <= now:
            self.delete(sid)
            return None
        expires = row['expires']
        if self.sliding_ttl and expires - now < self.sliding_ttl / 2:
            expires = now + self.sliding_ttl
        self.db.execute('UPDATE sessions SET last_seen=?,expires=? WHERE id=?', (now, expires, sid))
        self.db.commit()
        return Session(row['id'], row['user'], row['client'], frozenset(json.loads(row['scopes'])),
                       row['csrf'], row['created'], now, expires)

    def delete(self, sid: str) -> None:
        self.db.execute('DELETE FROM sessions WHERE id=?', (sid,))
        self.db.commit()

    def delete_user(self, user: str) -> None:
        self.db.execute('DELETE FROM sessions WHERE user=?', (user,))
        self.db.commit()
