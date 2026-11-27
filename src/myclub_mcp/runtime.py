from __future__ import annotations

import time

from .store import Store


class RuntimeConfig:
    """Persisted runtime switches. Only the first initialization seeds defaults."""

    def __init__(self, store: Store, *, live_writes: bool = False, preview_ttl_seconds: int = 600, auto_confirm: bool = False):
        self.store = store
        self.auto_confirm = auto_confirm
        db = store.db
        db.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL)')
        db.execute('INSERT OR IGNORE INTO settings(key,value,updated) VALUES(?,?,?)', ('live_writes', 'true' if live_writes else 'false', time.time()))
        db.execute('INSERT OR IGNORE INTO settings(key,value,updated) VALUES(?,?,?)', ('preview_ttl_seconds', str(preview_ttl_seconds), time.time()))
        db.commit()

    def _get(self, key: str) -> str | None:
        row = self.store.db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return row['value'] if row else None

    def _set(self, key: str, value: str) -> None:
        self.store.db.execute('INSERT INTO settings(key,value,updated) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated=excluded.updated', (key, value, time.time()))
        self.store.db.commit()

    @property
    def live_writes(self) -> bool:
        return self._get('live_writes') == 'true'

    @live_writes.setter
    def live_writes(self, enabled: bool) -> None:
        self._set('live_writes', 'true' if enabled else 'false')

    @property
    def preview_ttl_seconds(self) -> int:
        return int(self._get('preview_ttl_seconds') or 600)

    @preview_ttl_seconds.setter
    def preview_ttl_seconds(self, seconds: int) -> None:
        if not 60 <= seconds <= 86400:
            raise ValueError('preview TTL must be between 60 and 86400 seconds')
        self._set('preview_ttl_seconds', str(int(seconds)))
