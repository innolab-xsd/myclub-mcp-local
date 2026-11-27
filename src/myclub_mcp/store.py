from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from cryptography.fernet import Fernet


class Store:
    def __init__(self, path: Path, key: str):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        os.chmod(path, 0o600)
        self.cipher = Fernet(key.encode())
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS connections(
            user TEXT PRIMARY KEY, state BLOB NOT NULL, version INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS operations(
            id TEXT PRIMARY KEY, user TEXT NOT NULL, client TEXT NOT NULL,
            request_key TEXT NOT NULL, member TEXT NOT NULL, event TEXT NOT NULL,
            target TEXT NOT NULL, preview TEXT NOT NULL, fingerprint TEXT NOT NULL,
            connection_version INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', detail TEXT NOT NULL DEFAULT '',
            observed TEXT, UNIQUE(user, client, request_key));
        CREATE UNIQUE INDEX IF NOT EXISTS one_inflight_per_user ON operations(user)
            WHERE status='executing';
        CREATE TABLE IF NOT EXISTS blocked_grants(
            user TEXT NOT NULL, client TEXT NOT NULL, PRIMARY KEY(user,client));
        """)


    def connection(self, user: str):
        return self.db.execute("SELECT * FROM connections WHERE user=?", (user,)).fetchone()

    def save_state(self, user: str, state: dict) -> None:
        encrypted = self.cipher.encrypt(json.dumps(state).encode())
        self.db.execute("""INSERT INTO connections(user,state) VALUES(?,?)
            ON CONFLICT(user) DO UPDATE SET state=excluded.state,version=version+1""", (user, encrypted))
        self.db.execute("UPDATE operations SET status='failed',detail='myClub connection changed; create a new preview.' WHERE user=? AND status='pending'", (user,))

    def load_state(self, user: str) -> dict:
        row = self.connection(user)
        if row is None:
            from .domain import LoginRequired
            raise LoginRequired("Connect myClub in the account portal first.")
        return json.loads(self.cipher.decrypt(row['state']))

    def drop_state(self, user: str) -> None:
        self.db.execute("DELETE FROM connections WHERE user=?", (user,))
        self.db.execute("UPDATE operations SET status='failed',detail='myClub disconnected.' WHERE user=? AND status='pending'", (user,))

    def allowed(self, user: str, client: str) -> bool:
        return self.db.execute("SELECT 1 FROM blocked_grants WHERE user=? AND client=?", (user, client)).fetchone() is None

    def revoke(self, user: str, client: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO blocked_grants VALUES(?,?)", (user, client))
        self.db.execute("UPDATE operations SET status='failed',detail='Client authorization revoked.' WHERE user=? AND client=? AND status='pending'", (user, client))

    def close(self):
        self.db.close()
