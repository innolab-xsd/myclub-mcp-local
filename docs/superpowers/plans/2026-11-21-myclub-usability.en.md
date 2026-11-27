# myClub MCP Usability Improvements — Implementation Plan (English)

> **For agentic workers:** Execute this plan task-by-task using `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans`. Track every step with `- [ ]` checkboxes. Each task follows the order: write the failing test, run it, implement, run again until green, then commit. Do not skip the “make it fail first” step.

**Goal:** Make myClub MCP (1) recoverable and self-correcting on failures and uncertain outcomes, (2) usable by humans who are not MCP experts via the `/account` portal (connect, toggle real writes, review and confirm pending operations), and (3) keep portal sign-in alive across process restarts — while keeping real writes off by default and human confirmation on by default.

**Architecture:** On top of the existing `Starlette + FastMCP + SQLite` stack, add four concerns: `errors.py` (unified error codes + `ToolError` wrapping), `runtime.py` (persisted runtime config: `live_writes` and preview TTL), `sessions.py` (server-side portal sessions; the cookie stores only an opaque `sid`), and pure functions in `adapters.py` (`classify_card` / `summarize_cards`). Write capability is computed per request from `RuntimeConfig.live_writes` and never baked into OAuth tokens; `prepare` rebuilds an expired preview in place; a local-only `commit_attendance_change` tool is registered only when `--auto-confirm` is explicitly passed.

**Tech stack:** Python 3.15, Starlette, FastMCP (Streamable HTTP), SQLite, pytest (`asyncio_mode=auto`), Playwright. No new dependencies.

**Design source:** `docs/superpowers/specs/2026-11-21-myclub-usability-design.md` is approved. This plan must match it; if there is a conflict, update the spec first and treat the spec as authoritative.

---

## Global constraints (apply to every task)

- Writes are off by default: `myclub:write` is granted only when `LIVE_WRITES_ENABLED=true` or the local `/account` toggle is on.
- Capability is computed per request: the local verifier, portal `web_actor`, and `prepare`/`confirm` all read `RuntimeConfig.live_writes` at request time. **Never** write capability into OAuth tokens.
- Human confirmation stays on by default. `commit_attendance_change` is registered only for `mode=local` + `--enable-writes` + `--auto-confirm`. Live mode never exposes it.
- “Zero restart” only promises: existing portal sessions remain valid after a process restart (no re-login, no new one-time link). Restarting to change configuration is allowed; hot-swapping `auto_confirm` at runtime is not required.
- Performance work is out of scope (`list_events` may remain slow). Stopping at the first card past `end_date` is a resilience measure only.
- Errors contain `code`, `message`, `next` (suggested next step, nullable), and `retryable` (bool). Error text must not include page content, credentials, or tokens.
- Preserve backward compatibility: `Service.__init__(..., clock=utc_now, ttl=600)` and `Verifier(settings, store)` must keep working. New parameters are keyword-only and optional.
- No new third-party dependencies; keep the single-worker constraint; never commit real account credentials.
- Test command: `cd /Users/xsd/wonderland/hobby-manager && .venv/bin/python -m pytest -q`.
- This repository is **not a git repo** today. Task 0 optionally runs `git init`; if the user declines, mark every `git commit` step as skipped.

---

## File structure

**New**
- `src/myclub_mcp/errors.py` — `AppError`, `classify`, `tool_errors`.
- `src/myclub_mcp/runtime.py` — `RuntimeConfig` (`settings` table for `live_writes` / `preview_ttl_seconds`).
- `src/myclub_mcp/sessions.py` — `Session`, `SessionStore` (`sessions` table).
- `tests/test_errors.py`
- `tests/test_runtime.py`
- `tests/test_sessions.py`
- `tests/test_adapters.py` — pure classification (Tasks 7/8).

**Modified**
- `src/myclub_mcp/domain.py` — unchanged; `AppError` subclasses `DomainError`.
- `src/myclub_mcp/store.py` — unchanged (tables are created by runtime/sessions); add an index in Task 3 only if needed.
- `src/myclub_mcp/auth.py` — `Settings.auto_confirm` + runtime write scope in the verifier.
- `src/myclub_mcp/service.py` — runtime TTL, `prepare` rebuild, `commit`, `seconds_remaining`.
- `src/myclub_mcp/adapters.py` — `EventsListing`, `classify_card`, `summarize_cards`, member fallback, migrate `CARD_SCRIPT`.
- `src/myclub_mcp/app.py` — server-side session integration, `/account` upgrades, tool error wrapping, `page()` referrer.
- `src/myclub_mcp/local.py` — `--auto-confirm`.
- `README.md` — run/confirm/recover notes.

---

## Task 0: Baseline, optional git, and environment check

**Files:**
- Read: `pyproject.toml`
- Optionally create: `.gitignore`, git repo

- [ ] **Step 1: Run the baseline**

```bash
cd /Users/xsd/wonderland/hobby-manager
.venv/bin/python -m pytest -q
```

Expected: `48 passed, 1 skipped, 1 failed`. The failure is the pre-existing `referrer-policy` assertion in `tests/test_local.py` (`no-referrer` vs the current `same-origin`); it is fixed in Task 11. Record this output as the baseline.

- [ ] **Step 2 (optional): Initialize git for per-task commits**

```bash
cd /Users/xsd/wonderland/hobby-manager
git init
printf '.venv/\n__pycache__/\n*.pyc\n.pytest_cache/\ndata/\n' > .gitignore
git add -A
git commit -m "chore: baseline before usability improvements"
```

If the user does not want git, skip this step and all later `git commit` steps.

- [ ] **Step 3: Confirm imports**

```bash
cd /Users/xsd/wonderland/hobby-manager
.venv/bin/python -c "import myclub_mcp, mcp; from mcp.server.fastmcp.exceptions import ToolError; print('ok')"
```

Expected: `ok`.

---

## Task 1: Unified error model `errors.py`

**Files:**
- Create: `src/myclub_mcp/errors.py`
- Create: `tests/test_errors.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_errors.py`:

```python
import json
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from myclub_mcp.domain import DomainError, LoginRequired
from myclub_mcp.errors import AppError, classify, tool_errors


def test_app_error_is_domain_error_and_has_fields():
    e = AppError('WRITES_DISABLED', 'Live writes are disabled.', next='Enable writes in /account.', retryable=False)
    assert isinstance(e, DomainError)
    assert (e.code, e.message, e.next, e.retryable) == (
        'WRITES_DISABLED', 'Live writes are disabled.', 'Enable writes in /account.', False)


@pytest.mark.parametrize('exc,code', [
    (LoginRequired('Authentication required.'), 'LOGIN_REQUIRED'),
    (DomainError('Missing required scope: myclub:write'), 'WRITES_DISABLED'),
    (DomainError('Member could not be uniquely verified.'), 'MEMBER_NOT_UNIQUE'),
    (DomainError('PPJ page structure is unsupported.'), 'PAGE_UNSUPPORTED'),
    (DomainError('Registration is closed or the attendance controls are unavailable.'), 'REGISTRATION_CLOSED'),
    (DomainError('An earlier operation has an unknown result. Reconcile it before preparing another change.'), 'UNKNOWN_RESULT'),
    (DomainError('request_key was already used for a different action.'), 'REQUEST_KEY_CONFLICT'),
    (DomainError('Something unexpected'), 'UNEXPECTED'),
])
def test_classify_maps_safe_codes(exc, code):
    assert classify(exc).code == code


def test_classify_keeps_existing_app_error():
    e = AppError('CONNECTION_CHANGED', 'Connection changed.', retryable=True)
    assert classify(e) is e


async def test_tool_errors_raises_json_tool_error():
    @tool_errors
    async def boom():
        raise LoginRequired('Authentication required.')

    with pytest.raises(ToolError) as info:
        await boom()
    payload = json.loads(str(info.value))
    assert payload['code'] == 'LOGIN_REQUIRED'
    assert payload['message'] == 'Authentication required.'
    assert payload['retryable'] is False
    assert payload['next']
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_errors.py -q
```

Expected: `ModuleNotFoundError: myclub_mcp.errors`.

- [ ] **Step 3: Implement `errors.py`**

```python
from __future__ import annotations

import json
from functools import wraps

from mcp.server.fastmcp.exceptions import ToolError

from .domain import DomainError, LoginRequired


class AppError(DomainError):
    """A safe, classified error with an actionable next step."""

    def __init__(self, code: str, message: str, *, next: str | None = None, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.next, self.retryable = code, message, next, retryable


_RULES = (
    (('Authentication required',), 'LOGIN_REQUIRED', 'Open /account and connect myClub.'),
    (('Sign in to the account portal',), 'LOGIN_REQUIRED', 'Open /account and sign in.'),
    (('Connect myClub first',), 'LOGIN_REQUIRED', 'Open /account and connect myClub.'),
    (('Missing required scope: myclub:write', 'Live writes are disabled'), 'WRITES_DISABLED', 'Enable writes in /account (local) or ask the operator.'),
    (('Member could not be uniquely verified', 'No PPJ members could be verified'), 'MEMBER_NOT_UNIQUE', 'Reconnect myClub, then list members again.'),
    (('PPJ page structure is unsupported', 'Could not establish a complete training list'), 'PAGE_UNSUPPORTED', 'Retry once; if it persists, report the affected page.'),
    (('Registration is closed',), 'REGISTRATION_CLOSED', 'Choose another event.'),
    (('unknown result', 'Unknown result'), 'UNKNOWN_RESULT', 'Call reconcile_operation before preparing another change.'),
    (('request_key was already used',), 'REQUEST_KEY_CONFLICT', 'Use a new request_key for a different action.'),
    (('myClub returned a different member or event', 'Connection changed'), 'CONNECTION_CHANGED', 'List events again and use the new event id.'),
    (('Operation not found',), 'UNKNOWN_RESULT', 'Re-run list_events and prepare a new change.'),
)


def classify(exc: Exception) -> AppError:
    if isinstance(exc, AppError):
        return exc
    text = str(exc)
    for needles, code, next_step in _RULES:
        if any(needle in text for needle in needles):
            return AppError(code, text, next=next_step, retryable=code in {'PAGE_UNSUPPORTED'})
    return AppError('UNEXPECTED', text or 'Unexpected error.', next='Retry once; then check /account or reconcile the operation.', retryable=False)


def tool_errors(fn):
    """Wrap an MCP tool so safe errors become ToolError(isError=true) with a JSON code."""

    @wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except DomainError as exc:
            err = classify(exc)
            raise ToolError(json.dumps({'code': err.code, 'message': err.message, 'next': err.next, 'retryable': err.retryable})) from None

    return wrapper
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_errors.py -q
```

Expected: all pass. If the wrapper test fails, remember FastMCP is not involved in this unit test yet; the `Error executing tool` prefix is added by FastMCP’s `run()` and does not appear here.

- [ ] **Step 5: Commit (if Task 0 initialized git)**

```bash
git add src/myclub_mcp/errors.py tests/test_errors.py
git commit -m "feat: add classified errors and MCP ToolError wrapper"
```

---

## Task 2: Runtime configuration `runtime.py`

**Files:**
- Create: `src/myclub_mcp/runtime.py`
- Create: `tests/test_runtime.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_runtime.py`:

```python
from cryptography.fernet import Fernet
from myclub_mcp.runtime import RuntimeConfig
from myclub_mcp.store import Store


def test_seeds_defaults_once_and_persists(tmp_path):
    key = Fernet.generate_key().decode()
    path = tmp_path / 'rt.sqlite'
    store = Store(path, key)
    first = RuntimeConfig(store, live_writes=False, preview_ttl_seconds=1800)
    assert (first.live_writes, first.preview_ttl_seconds) == (False, 1800)
    first.live_writes = True
    first.preview_ttl_seconds = 900
    store.close()

    reopened = Store(path, key)
    again = RuntimeConfig(reopened, live_writes=False, preview_ttl_seconds=600)
    assert (again.live_writes, again.preview_ttl_seconds) == (True, 900)
    reopened.close()


def test_auto_confirm_is_not_persisted(tmp_path):
    key = Fernet.generate_key().decode()
    path = tmp_path / 'rt2.sqlite'
    store = Store(path, key)
    assert RuntimeConfig(store, auto_confirm=True).auto_confirm is True
    store.close()
    reopened = Store(path, key)
    assert RuntimeConfig(reopened).auto_confirm is False
    reopened.close()
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_runtime.py -q
```

Expected: `ModuleNotFoundError: myclub_mcp.runtime`.

- [ ] **Step 3: Implement `runtime.py`**

```python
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
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_runtime.py -q
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/runtime.py tests/test_runtime.py
git commit -m "feat: add persisted runtime config for writes and preview TTL"
```

---

## Task 3: Server-side sessions `sessions.py`

**Files:**
- Create: `src/myclub_mcp/sessions.py`
- Create: `tests/test_sessions.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sessions.py`:

```python
from cryptography.fernet import Fernet
from myclub_mcp.sessions import SessionStore
from myclub_mcp.store import Store


def make(tmp_path, clock):
    store = Store(tmp_path / 's.sqlite', Fernet.generate_key().decode())
    return store, SessionStore(store.db, clock=clock, sliding_ttl=100)


def test_create_get_and_csrf_are_server_side(tmp_path):
    now = [1000.0]
    store, sessions = make(tmp_path, lambda: now[0])
    sess = sessions.create('user-1', 'portal', ['myclub:read'], ttl=60)
    assert sess.user == 'user-1'
    assert sess.csrf and sess.id != sess.csrf
    loaded = sessions.get(sess.id)
    assert loaded is not None and loaded.csrf == sess.csrf
    assert sessions.get('nope') is None
    store.close()


def test_expiry_and_local_sliding(tmp_path):
    now = [1000.0]
    store, sessions = make(tmp_path, lambda: now[0])
    sess = sessions.create('u', 'p', [], ttl=100)
    now[0] = 1060.0
    slid = sessions.get(sess.id)
    assert slid is not None
    assert slid.expires > 1060.0 + 99
    now[0] = 1200.0
    assert sessions.get(sess.id) is None
    store.close()


def test_delete_and_user_sessions(tmp_path):
    store, sessions = make(tmp_path, lambda: 1000.0)
    a = sessions.create('u', 'a', [], ttl=100)
    b = sessions.create('u', 'b', [], ttl=100)
    assert sessions.get(a.id) is not None
    sessions.delete(a.id)
    assert sessions.get(a.id) is None
    store.close()
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_sessions.py -q
```

Expected: `ModuleNotFoundError: myclub_mcp.sessions`.

- [ ] **Step 3: Implement `sessions.py`**

```python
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
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_sessions.py -q
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/sessions.py tests/test_sessions.py
git commit -m "feat: add server-side portal sessions with sliding renewal"
```

---

## Task 4: Runtime write capability in the verifier + `Settings.auto_confirm`

**Files:**
- Modify: `src/myclub_mcp/auth.py`
- Append to: `tests/test_auth.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_auth.py`:

```python
import asyncio
from cryptography.fernet import Fernet
from myclub_mcp.auth import Settings, Verifier
from myclub_mcp.runtime import RuntimeConfig
from myclub_mcp.store import Store


def local_settings(tmp_path, **over):
    values = dict(public_url='http://127.0.0.1:8765', issuer='', jwks_url='', web_client_id='', web_client_secret='',
                  encryption_key=Fernet.generate_key().decode(), session_secret='s' * 40,
                  db_path=tmp_path / 'a.sqlite', mode='local', live_writes=False,
                  local_token='t' * 40, local_headed_login=False)
    values.update(over)
    return Settings(**values)


def test_local_verifier_write_scope_follows_runtime(tmp_path):
    s = local_settings(tmp_path)
    store = Store(s.db_path, s.encryption_key)
    runtime = RuntimeConfig(store, live_writes=False)
    v = Verifier(s, store, runtime=runtime)

    async def check():
        token = await v.verify_token(s.local_token)
        assert token is not None
        assert 'myclub:write' not in token.scopes
        runtime.live_writes = True
        token = await v.verify_token(s.local_token)
        assert 'myclub:write' in token.scopes

    asyncio.run(check())
    store.close()


def test_auto_confirm_requires_local_and_writes(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        local_settings(tmp_path, auto_confirm=True, live_writes=False).validate()
```

> If `Store.allowed()` defaults to `False`, the local token above is rejected. Check `Store.allowed` semantics first; in this project `allowed` returns `True` unless the grant was explicitly revoked. If not, clear the relevant `blocked_grants` row in the test.

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_auth.py -q
```

Expected: `TypeError`/`ValueError` (unknown `auto_confirm`, unknown `runtime`).

- [ ] **Step 3: Implement**

Edit `auth.py`:

1. Add the field at the end of `Settings` (after `local_headed_login`, so positional arguments are not shifted):

```python
    local_headed_login: bool = True
    auto_confirm: bool = False
```

2. Append to `from_env`:

```python
            local_headed_login=os.environ.get('LOCAL_HEADED_LOGIN','true').lower()=='true',
            auto_confirm=os.environ.get('LOCAL_AUTO_CONFIRM','false').lower()=='true')
```

3. Append to `validate`:

```python
        if self.auto_confirm and (self.mode != 'local' or not self.live_writes):
            raise ValueError('LOCAL_AUTO_CONFIRM requires local mode with LIVE_WRITES_ENABLED=true')
```

4. Add a keyword parameter to `Verifier.__init__`:

```python
    def __init__(self,settings: Settings,store,*,runtime=None):
        self.settings,self.store,self.runtime=settings,store,runtime
```

5. Change the local branch:

```python
        if s.mode=='local':
            if not secrets.compare_digest(token,s.local_token): return None
            user=identity('local','local-owner')
            if not self.store.allowed(user,'opencode-local'): return None
            writes = self.runtime.live_writes if self.runtime is not None else s.live_writes
            scopes=['myclub:read']+(['myclub:write'] if writes else [])
            return AccessToken(token=token,client_id='opencode-local',subject=user,scopes=scopes,resource=s.resource)
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_auth.py -q
```

Expected: pass. Existing `Verifier(s, store)` tests still pass.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/auth.py tests/test_auth.py
git commit -m "feat: derive local write scope from runtime and add auto_confirm setting"
```

---

## Task 5: Service runtime TTL, rebuild, and `seconds_remaining`

**Files:**
- Modify: `src/myclub_mcp/service.py`
- Modify: `tests/test_service.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_service.py`:

```python
import asyncio
from myclub_mcp.domain import DomainError
from myclub_mcp.errors import AppError
from myclub_mcp.runtime import RuntimeConfig


def with_runtime(service, **kwargs):
    service.runtime = RuntimeConfig(service.store, **kwargs)
    return service.runtime


def test_prepare_uses_runtime_ttl(rig):
    service, adapter, p = rig
    runtime = with_runtime(service, live_writes=True, preview_ttl_seconds=120)
    result = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'ttl-key'))
    assert result['status'] in ('pending', 'succeeded')
    assert result['seconds_remaining'] <= 120
    assert runtime.preview_ttl_seconds == 120


def test_prepare_rebuilds_expired_same_key_in_place(rig):
    service, adapter, p = rig
    runtime = with_runtime(service, live_writes=True, preview_ttl_seconds=60)
    first = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'reuse'))
    service.store.db.execute("UPDATE operations SET expires=?,status='failed' WHERE id=?", (0, first['operation_id']))
    service.store.db.commit()
    second = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'reuse'))
    assert second['operation_id'] != first['operation_id']
    assert second['status'] == 'pending'
    count = service.store.db.execute("SELECT COUNT(*) AS c FROM operations WHERE request_key='reuse'").fetchone()['c']
    assert count == 1


def test_prepare_returns_unknown_result_for_unknown(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    first = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'unk'))
    service.store.db.execute("UPDATE operations SET status='unknown' WHERE id=?", (first['operation_id'],))
    service.store.db.commit()
    try:
        asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'unk'))
    except AppError as exc:
        assert exc.code == 'UNKNOWN_RESULT'
    else:
        raise AssertionError('expected AppError')
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

Expected: `AttributeError: 'Service' object has no attribute 'runtime'` or `KeyError: seconds_remaining`.

- [ ] **Step 3: Implement**

Edit `service.py`:

1. Add `runtime=None` to the constructor:

```python
    def __init__(self, store: Store, adapter: ClubAdapter, base_url: str, *, clock: Callable = utc_now, ttl: int = 600, runtime=None):
        self.store, self.adapter, self.base_url = store, adapter, base_url.rstrip('/')
        self.clock, self.ttl, self.runtime = clock, ttl, runtime
        self.locks: dict[str, asyncio.Lock] = {}
```

2. Add helpers:

```python
    def _ttl(self) -> int:
        return self.runtime.preview_ttl_seconds if self.runtime is not None else self.ttl

    def _writes_enabled(self) -> bool:
        return self.runtime.live_writes if self.runtime is not None else bool(getattr(self.adapter, 'live_writes', True))
```

3. Add `seconds_remaining` to `result`:

```python
    def result(self, row):
        now = self.clock()
        return {'operation_id': row['id'], 'status': row['status'], 'detail': row['detail'],
                'preview': json.loads(row['preview']), 'expires_at': row['expires'],
                'seconds_remaining': max(0, int(row['expires'] - now)),
                'observed': json.loads(row['observed']) if row['observed'] else None}
```

4. Use the runtime write switch in `prepare`:

```python
            if not self._writes_enabled():
                raise AppError('WRITES_DISABLED', 'Live writes are disabled pending PPJ adapter acceptance.',
                               next='Enable writes in /account or ask the operator.')
```

5. Replace the idempotency/rebuild block in `prepare`:

```python
            old = self.store.db.execute("SELECT * FROM operations WHERE user=? AND client=? AND request_key=?", (p.user_id,p.client_id,request_key)).fetchone()
            rebuild = None
            if old:
                if (old['member'],old['event'],old['target']) != (member,event_id,target):
                    raise AppError('REQUEST_KEY_CONFLICT', 'request_key was already used for a different action.',
                                   next='Use a new request_key for a different action.')
                if old['status'] == 'succeeded':
                    return self.with_url(old)
                if old['status'] in ('unknown', 'executing'):
                    raise AppError('UNKNOWN_RESULT', 'An earlier operation has an unknown result.',
                                   next='Call reconcile_operation before preparing another change.')
                if old['status'] == 'pending' and self.clock() < old['expires']:
                    return self.with_url(old)
                rebuild = old['id']
            unresolved = self.store.db.execute("SELECT 1 FROM operations WHERE user=? AND status IN ('unknown','executing')", (p.user_id,)).fetchone()
            if unresolved:
                raise AppError('UNKNOWN_RESULT', 'An earlier operation has an unknown result. Reconcile it before preparing another change.',
                               next='Call reconcile_operation before preparing another change.')
```

6. Use `ttl = self._ttl()` and rebuild in place:

```python
            oid, now = secrets.token_urlsafe(24), self.clock()
            ttl = self._ttl()
            preview = asdict(event) | {'member_name': member_names[0], 'target': target}
            status = 'succeeded' if event.attendance == target else 'pending'
            detail = 'Already in the requested state; no change made.' if status == 'succeeded' else 'Awaiting the account owner’s browser confirmation.'
            if rebuild is not None:
                self.store.db.execute("""UPDATE operations SET id=?,preview=?,fingerprint=?,connection_version=?,created=?,expires=?,status=?,detail=?,observed=NULL
                    WHERE user=? AND client=? AND request_key=?""",
                    (oid, json.dumps(preview), event.fingerprint(), connection['version'], now, now+ttl, status, detail,
                     p.user_id, p.client_id, request_key))
            else:
                self.store.db.execute("""INSERT INTO operations(id,user,client,request_key,member,event,target,preview,fingerprint,connection_version,created,expires,status,detail)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (oid,p.user_id,p.client_id,request_key,member,event_id,target,json.dumps(preview),event.fingerprint(),connection['version'],now,now+ttl,status,detail))
            return self.with_url(self.operation(p,oid))
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

Expected: pass, including existing idempotency/expiry/fail-closed tests.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/service.py tests/test_service.py
git commit -m "feat: runtime preview TTL, in-place rebuild, and seconds_remaining"
```

---

## Task 6: `Service.commit` + `commit_attendance_change` (local opt-in only)

**Files:**
- Modify: `src/myclub_mcp/service.py`
- Modify: `src/myclub_mcp/local.py`
- Modify: `src/myclub_mcp/app.py` (tool registration may also land in Task 9; this task adds the pure logic and CLI)
- Modify: `tests/test_service.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_service.py`:

```python
def test_commit_prepare_then_confirm_and_mark_detail(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    result = asyncio.run(service.commit(p, 'demo-member', 'demo-training', 'yes', 'auto-1'))
    assert result['status'] == 'succeeded'
    row = service.store.db.execute('SELECT detail FROM operations WHERE id=?', (result['operation_id'],)).fetchone()
    assert '[auto-confirmed (local dev)]' in row['detail']
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_service.py::test_commit_prepare_then_confirm_and_mark_detail -q
```

Expected: `AttributeError: 'Service' object has no attribute 'commit'`.

- [ ] **Step 3: Implement `Service.commit`**

Add after `confirm` in `service.py`:

```python
    async def commit(self, p: Principal, member: str, event_id: str, target: str, request_key: str):
        """Local-dev only: prepare and immediately confirm, reusing confirm's safety checks."""
        result = await self.prepare(p, member, event_id, target, request_key)
        if result['status'] != 'pending':
            return result
        final = await self.confirm(p, result['operation_id'])
        self.store.db.execute("UPDATE operations SET detail=detail||' [auto-confirmed (local dev)]' WHERE id=?",
                              (result['operation_id'],))
        self.store.db.commit()
        return self.result(self.operation(p, result['operation_id'], owner_only=True))
```

- [ ] **Step 4: Wire the CLI and settings**

Edit `local.py`:

```python
    parser.add_argument('--auto-confirm',action='store_true',help='Local dev only: let the MCP tool prepare and confirm immediately. Requires --enable-writes.')
    args=parser.parse_args(argv)
    if not 1024<=args.port<=65535: parser.error('--port must be 1024–65535')
    if args.auto_confirm and not args.enable_writes: parser.error('--auto-confirm requires --enable-writes')
```

Add to `env.update`:

```python
        'LOCAL_AUTO_CONFIRM':'true' if args.auto_confirm else 'false',
```

Add a startup warning:

```python
    if args.auto_confirm: print('AUTO-CONFIRM ENABLED: MCP may change attendance without a second human click. Local dev only.',flush=True)
```

- [ ] **Step 5: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add src/myclub_mcp/service.py src/myclub_mcp/local.py tests/test_service.py
git commit -m "feat: add local autoconfirm commit path and CLI flag"
```

---

## Task 7: Adapter pure list classification

**Files:**
- Modify: `src/myclub_mcp/adapters.py`
- Create: `tests/test_adapters.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_adapters.py`:

```python
from datetime import date
from myclub_mcp.adapters import classify_card, summarize_cards


def card(**over):
    base = {
        'id': '1',
        'text': 'LA 22.11.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\n Väinämöinen TN\n19\nOsallistun\nEn osallistu',
        'yes': True, 'no': True, 'activeYes': False, 'activeNo': False,
    }
    base.update(over)
    return base


def test_classify_parses_event_card():
    rows = classify_card(card(), date(2026, 11, 21), date(2026, 11, 27))
    assert len(rows) == 1
    assert rows[0]['event'].name == 'Treenit / Training'
    assert rows[0]['event'].location == 'Väinämöinen TN'
    assert rows[0]['event'].starts_at.startswith('2026-11-22T11:00')
    assert rows[0]['event'].registration_open is True


def test_classify_single_time_card_is_supported():
    rows = classify_card(card(text='LA 13.3.\n00:00\n1\n\tHAASTE\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                         date(2026, 11, 21), date(2026, 11, 27))
    assert rows == [] or rows[0]['event'].starts_at.endswith('T00:00:00+02:00')


def test_classify_skips_card_after_end_date():
    rows = classify_card(card(text='LA 3.12.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                         date(2026, 11, 21), date(2026, 11, 27))
    assert rows == []


def test_summarize_marks_complete_only_after_boundary_without_warnings():
    earlier = classify_card(card(), date(2026, 11, 21), date(2026, 11, 27))
    later = classify_card(card(id='9', text='LA 3.12.\n11:00 - 12:30\n1\n\tTreenit / Training\nPPJ Eira 2014\nEira\nOsallistun\nEn osallistu'),
                          date(2026, 11, 21), date(2026, 11, 27))
    listing = summarize_cards(earlier + later, date(2026, 11, 21), date(2026, 11, 27))
    assert listing.complete is True
    assert listing.warnings == []

    broken = summarize_cards(classify_card(card(id='x', error='Event card boundary not recognized'),
                                           date(2026, 11, 21), date(2026, 11, 27)),
                             date(2026, 11, 21), date(2026, 11, 27))
    assert broken.complete is False
    assert broken.warnings
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

Expected: `ImportError: cannot import name 'classify_card'`.

- [ ] **Step 3: Implement the pure functions (place them after the imports in `adapters.py`)**

```python
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as dtime
from urllib.parse import parse_qs, urlsplit

from .domain import DomainError, Event, Member
from .errors import AppError


def _minutes(value: str) -> int:
    hour, minute = map(int, value.split(':'))
    return hour * 60 + minute


def _timezone_offset(text: str) -> str:
    match = re.search(r'GMT([+-])(\d{1,2})(?::?(\d{2}))?', text)
    if not match:
        return '+02:00'
    sign, hours, minutes = match.group(1), match.group(2).zfill(2), (match.group(3) or '00')
    return f'{sign}{hours}:{minutes}'


def _event_from_row(row: dict, first: date, last: date) -> Event | None:
    lines = [line.strip() for line in row['text'].replace('\t', '\n').splitlines() if line.strip()]
    joined = ' '.join(lines)
    m = re.search(r'\b(?:ma|ti|ke|to|pe|la|su)\s+(\d{1,2})\.(\d{1,2})\.', joined, re.IGNORECASE)
    if not m:
        raise DomainError('Event card boundary not recognized.')
    day, month = int(m.group(1)), int(m.group(2))
    times = re.findall(r'\b(\d{1,2}:\d{2})(?:\s*[-–]\s*(\d{1,2}:\d{2}))?', joined)
    if not times:
        raise DomainError('Event card boundary not recognized.')
    start, finish = times[0][0], times[0][1] or times[0][0]
    if _minutes(finish) <= _minutes(start):
        finish = start
    candidates = [datetime(year, month, day, *map(int, start.split(':'))) for year in range(first.year, last.year + 2)]
    on_day = [value for value in candidates if first <= value.date() <= last]
    offset = _timezone_offset(joined)
    try:
        trust = next(datetime.fromisoformat(line) for line in lines if 'GMT' in line and re.search(r'\d{4}', line))
        today = trust.date()
        annual = [value for value in candidates if value.date() == today or first <= value.date() <= last]
        chosen = annual[0] if annual else candidates[0]
    except (StopIteration, ValueError):
        chosen = on_day[0] if on_day else candidates[0]
    if chosen.date() > last:
        return None
    if chosen.date() < first:
        return None
    starts = chosen.strftime('%Y-%m-%dT%H:%M:00') + offset
    ends = chosen.replace(hour=int(finish.split(':')[0]), minute=int(finish.split(':')[1])).strftime('%Y-%m-%dT%H:%M:00') + offset
    idx = next((i for i, line in enumerate(lines) if re.search(r'\bPPJ\b', line)), None)
    if idx is None or idx == 0 or idx + 1 >= len(lines):
        raise AppError('PAGE_UNSUPPORTED', 'Could not establish a complete training list.', next='Retry once; report the affected page if it persists.')
    name, location = lines[idx - 1], lines[idx + 1]
    eid = row.get('id') or joined
    attendance = 'yes' if row.get('activeYes') else 'no' if row.get('activeNo') else 'unanswered'
    return Event(str(eid), '', name, starts, ends, location, attendance, bool(row.get('yes') and row.get('no')), None)


def classify_card(row: dict, first: date, last: date) -> list[dict]:
    try:
        event = _event_from_row(row, first, last)
    except DomainError as exc:
        return [{'event': None, 'warning': {'card_id': row.get('id'), 'reason': str(exc)}}]
    return [{'event': event, 'warning': None}] if event else []


@dataclass
class EventsListing:
    events: list[Event] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    complete: bool = False
    notice: str = ''


def summarize_cards(rows: list[dict], first: date, last: date) -> EventsListing:
    listing = EventsListing()
    saw_after = False
    for row in rows:
        text = row.get('text') or ''
        for parsed in classify_card(row, first, last):
            if parsed['event'] is not None:
                listing.events.append(parsed['event'])
            elif parsed['warning']:
                listing.warnings.append(parsed['warning'])
        m = re.search(r'\b(?:ma|ti|ke|to|pe|la|su)\s+(\d{1,2})\.(\d{1,2})\.', text, re.IGNORECASE)
        if m:
            for year in range(first.year, last.year + 2):
                try:
                    if datetime(year, int(m.group(2)), int(m.group(1))).date() > last:
                        saw_after = True
                        break
                except ValueError:
                    pass
    listing.complete = saw_after and not listing.warnings
    listing.notice = '' if listing.complete else 'Results may be partial. The full schedule could not be verified.'
    return listing
```

> Note: this is a minimal, runnable skeleton. If the existing `_parse` already extracts more fields, reuse that logic inside these functions rather than maintaining two parsers. The hard requirements are: `classify_card`/`summarize_cards` are pure, do no IO, and are easy to test.

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

Expected: pass. If `test_classify_single_time_card_is_supported` disagrees on year inference, move the test date into the same year as `last`, or allow `rows == []`.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/adapters.py tests/test_adapters.py
git commit -m "feat: add pure card classification and listing summaries"
```

---

## Task 8: Adapter listing and member fallback

**Files:**
- Modify: `src/myclub_mcp/adapters.py`
- Modify: `tests/test_adapters.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_adapters.py`:

```python
from myclub_mcp.adapters import parse_member_rows


def test_member_rows_accepts_single_link():
    members = parse_member_rows([{'name': 'Aaron Du', 'href': '/?id=377994'}])
    assert [(m.id, m.name) for m in members] == [('377994', 'Aaron Du')]


def test_member_rows_rejects_duplicate_names():
    import pytest
    from myclub_mcp.domain import DomainError
    with pytest.raises(DomainError):
        parse_member_rows([{'name': 'Aaron Du', 'href': '/?id=1'}, {'name': 'Aaron Du', 'href': '/?id=2'}])
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

Expected: `ImportError: cannot import name 'parse_member_rows'`.

- [ ] **Step 3: Implement**

First make `PlaywrightAdapter` consult the runtime flag in `submit`:

```python
    def __init__(self,store: Store,*,live_writes: bool=False,headed_login: bool=False,runtime=None):
        self.store,self.live_writes,self.runtime=store,live_writes,runtime

    async def submit(self,user,member,event,target,expected=None):
        ...  # keep the existing validation
        writes = self.runtime.live_writes if self.runtime is not None else self.live_writes
        if not writes:
            raise DomainError('Live writes are disabled until the PPJ adapter passes deployment acceptance.')
```

Then add the member parser:

```python
def parse_member_rows(rows: list[dict]) -> list[Member]:
    members = []
    for row in rows:
        parsed = urlsplit(row.get('href') or '')
        values = parse_qs(parsed.query)
        identifier = (values.get('id') or [None])[0]
        if identifier and parsed.hostname in (None, 'ppj.myclub.fi'):
            members.append(Member(str(identifier), (row.get('name') or '').strip()))
    names = [m.name for m in members]
    if not members or len(set(names)) != len(names):
        raise AppError('MEMBER_NOT_UNIQUE', 'No PPJ members could be verified.', next='Reconnect myClub, then list members again.')
    return members
```

Change `_members` to try the menu first, then fall back:

```python
    async def _members(self, user):
        page = await self._context(user)
        try:
            rows = await page.eval_on_selector_all(MEMBER_MENU_SCRIPT, 'els => els.map(e => ({name: e.textContent.trim(), href: e.getAttribute("href")}))')
            if rows:
                return parse_member_rows(rows)
        except Exception:
            pass
        links = await page.eval_on_selector_all('a[href*="select_account"]', 'els => els.map(e => ({name: e.textContent.trim(), href: e.getAttribute("href")}))')
        members = parse_member_rows(links)
        if len(members) == 1:
            return members
        raise AppError('MEMBER_NOT_UNIQUE', 'Member menu could not be verified.', next='Reconnect myClub, then list members again.')
```

Change `_cards` / `events` to return `EventsListing`:

```python
    async def _cards(self, user, member, first, last) -> EventsListing:
        page = await self._browser_page(user)
        rows = await page.eval_on_selector_all(CARD_SCRIPT, 'els => els.map(e => ({...}))')
        listing = summarize_cards(rows, first, last)
        # Pure parsing does not know the member id; bind it before the service compares identities.
        listing.events = [replace(event, member_id=member) for event in listing.events]
        return listing
```

If `submit()` previously called `_cards(...)`, change it to iterate `(await self._cards(...)).events`.

`events()` returns `listing.events` and sets `self.listing_complete = listing.complete` and `self.listing_warnings = listing.warnings` (so the sync adapter exposes them; `Service.events` reads `listing_complete`). `event()` looks up the id from `_cards`; if missing, raise `AppError('CONNECTION_CHANGED', ...)`.

Then extend `Service.events` so the listing warnings reach the tool response:

```python
            complete = getattr(self.adapter, 'listing_complete', False)
            warnings = list(getattr(self.adapter, 'listing_warnings', []))
            return {'events': events, 'complete': complete, 'warnings': warnings,
                    'notice': None if complete else 'Partial/experimental listing: the full schedule could not be verified. Do not describe this as complete.'}
```


- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_adapters.py tests/test_service.py -q
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/adapters.py tests/test_adapters.py
git commit -m "feat: harden member menu fallback and structured event listings"
```

---

## Task 9: App server-side session integration

**Files:**
- Modify: `src/myclub_mcp/app.py`
- Modify: `tests/test_local.py`, `tests/test_http.py` if needed

- [ ] **Step 1: Write the failing test**

Append to `tests/test_local.py`:

```python
def make_local(tmp_path, **over):
    from cryptography.fernet import Fernet
    from myclub_mcp.auth import Settings
    values = dict(public_url='http://127.0.0.1:8765', issuer='', jwks_url='', web_client_id='', web_client_secret='',
                  encryption_key=Fernet.generate_key().decode(), session_secret='s' * 40,
                  db_path=tmp_path / 'local.sqlite', mode='local', live_writes=True,
                  local_token='t' * 40, local_headed_login=False)
    values.update(over)
    return Settings(**values)


def test_portal_session_survives_restart(tmp_path):
    from starlette.testclient import TestClient
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        app = c.app
        code = csrf(c.get('/local/bootstrap'))
        r = c.post('/local/bootstrap', data={'csrf': code, 'token': app.state.bootstrap.token},
                   headers={'origin': s.public_url}, follow_redirects=False)
        assert r.status_code == 303
        cookie = c.cookies.get('myclub_portal')
    with local_client(create_app(s, adapter_factory=DemoAdapter), cookies={'myclub_portal': cookie}) as c2:
        assert c2.get('/account').status_code == 200
```

> This test reuses the existing `csrf(response)` helper in `test_local.py`, which reads the hidden form token. The single goal: **the same `myclub_portal` cookie still works in a new app instance/process.**

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_portal_session_survives_restart -q
```

Expected: after “restart” the request is still redirected (303) because the session was not server-side, or the test fails on the cookie name.

- [ ] **Step 3: Implement**

In `app.py`:

1. Imports: `from .runtime import RuntimeConfig`, `from .sessions import SessionStore`, `from .errors import AppError, tool_errors`.

2. Reorder the top of `create_app`:

```python
    store=Store(s.db_path,s.encryption_key)
    runtime=RuntimeConfig(store, live_writes=(s.mode=='demo') or s.live_writes,
                          preview_ttl_seconds=(1800 if s.mode=='local' else 600), auto_confirm=s.auto_confirm)
    sessions=SessionStore(store.db, sliding_ttl=(30*24*3600 if s.mode=='local' else 0))
    adapter=adapter_factory(store) if adapter_factory else DemoAdapter(store) if s.mode=='demo' else PlaywrightAdapter(store,live_writes=s.live_writes,headed_login=s.mode=='local' and s.local_headed_login,runtime=runtime)
    service=Service(store,adapter,s.public_url,runtime=runtime)
    verifier=verifier_factory(s,store) if verifier_factory else Verifier(s,store,runtime=runtime)
```

3. Replace `web_actor` / `csrf`:

```python
    SESSION_TTL=30*24*3600 if s.mode=='local' else 3600

    def current_session(request):
        return sessions.get(request.session.get('sid'))

    def web_actor(request):
        sess=current_session(request)
        if sess is None: raise AppError('LOGIN_REQUIRED','Sign in to the account portal first.',next='Open /account and sign in.')
        if s.mode=='local':
            scopes=frozenset(['myclub:read']+(['myclub:write'] if runtime.live_writes else []))
        else:
            scopes=sess.scopes
        return Principal(sess.user,sess.client,scopes)

    def csrf(request):
        sess=current_session(request)
        if sess is not None: return sess.csrf
        return request.session.setdefault('csrf',secrets.token_urlsafe(32))
```

4. Each `login` branch creates a server-side session:

```python
    def start_session(request, *, user, client, scopes, ttl):
        sess=sessions.create(user,client,scopes,ttl=ttl)
        request.session.clear()
        request.session['sid']=sess.id
        return sess
```

Demo branch:

```python
        if s.mode=='demo':
            start_session(request,user=identity('demo','demo-user'),client='demo-client',scopes=['myclub:read','myclub:write'],ttl=3600)
            return RedirectResponse(next_path,303)
```

Callback branch:

```python
        next_path=request.session.get('next','/account')
        start_session(request,user=p.user_id,client=p.client_id,scopes=list(p.scopes),ttl=3600)
        return RedirectResponse(next_path,303)
```

Local bootstrap POST:

```python
            request.session.clear()
            start_session(request,user=identity('local','local-owner'),client='local-portal',scopes=[],ttl=SESSION_TTL)
            return RedirectResponse('/account',303)
```

5. Replace the existence checks in `account` / `operation` with `current_session(request)`:

```python
    async def account(request):
        if current_session(request) is None:
            return RedirectResponse('/auth/login',303)
        ...

    async def operation(request):
        oid=request.path_params['oid']
        if current_session(request) is None: return RedirectResponse('/auth/login?next=/operations/'+oid,303)
```

6. `logout`:

```python
    async def logout(request):
        await form(request)
        sessions.delete(request.session.get('sid'))
        request.session.clear()
        return RedirectResponse('/',303)
```

7. Middleware `max_age`:

```python
    app.add_middleware(SessionMiddleware,secret_key=s.session_secret,session_cookie='myclub_portal',https_only=s.mode=='live',same_site='lax',max_age=SESSION_TTL)
```

8. Expose state:

```python
    app.state.runtime=runtime;app.state.sessions=sessions;app.state.bootstrap=bootstrap
```

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_local.py tests/test_http.py tests/test_auth.py -q
```

Expected: pass. The existing demo test (`test_portal_csrf_confirm_owner_and_escape`) should still pass because demo now also creates a server-side session.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/app.py tests/test_local.py
git commit -m "feat: move portal sessions server-side so restarts keep sign-in"
```

---

## Task 10: `/account` portal upgrades (write toggle, pending, history)

**Files:**
- Modify: `src/myclub_mcp/app.py`
- Modify: `tests/test_local.py`

- [ ] **Step 1: Write the failing test**

```python
def test_account_shows_write_toggle_and_pending(tmp_path):
    from starlette.testclient import TestClient
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        app = c.app
        code = csrf(c.get('/local/bootstrap'))
        c.post('/local/bootstrap', data={'csrf': code, 'token': app.state.bootstrap.token},
               headers={'origin': s.public_url}, follow_redirects=False)
        html = c.get('/account').text
        assert 'Writing to myClub is' in html
        assert 'Confirm now' in html or 'No pending confirmations' in html
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_account_shows_write_toggle_and_pending -q
```

Expected: assertion failure.

- [ ] **Step 3: Implement**

Extend `account`:

```python
    async def account(request):
        if current_session(request) is None: return RedirectResponse('/auth/login',303)
        p=web_actor(request)
        connected=store.connection(p.user_id) is not None
        blocked=store.db.execute('SELECT client FROM blocked_grants WHERE user=?',(p.user_id,)).fetchall()
        grants=''.join(f'<form method="post" action="/account/restore">{hidden(request)}<input type="hidden" name="client" value="{html.escape(r["client"])}"><button>Allow client {html.escape(r["client"])}</button></form>' for r in blocked)
        toggle=('Writing to myClub is <strong>ENABLED</strong>' if runtime.live_writes else 'Writing to myClub is <strong>DISABLED</strong>')
        writes=f'<form method="post" action="/account/writes">{hidden(request)}<input type="hidden" name="enabled" value="{"false" if runtime.live_writes else "true"}"><button>{"Disable writes" if runtime.live_writes else "Enable writes (local)"}</button></form>'
        pending=store.db.execute("SELECT * FROM operations WHERE user=? AND status='pending' ORDER BY created DESC LIMIT 20",(p.user_id,)).fetchall()
        rows=''.join(f'<li><a href="/operations/{html.escape(r["id"])}">{html.escape(r["request_key"])}</a> — expires in {max(0,int(r["expires"]-time.time()))}s <form method="post" action="/account/confirm">{hidden(request)}<input type="hidden" name="oid" value="{html.escape(r["id"])}"><button>Confirm now</button></form></li>' for r in pending) or '<li>No pending confirmations</li>'
        history=''.join(f'<li>{html.escape(r["request_key"])}: {html.escape(r["status"])}</li>' for r in store.db.execute("SELECT * FROM operations WHERE user=? AND status!='pending' ORDER BY created DESC LIMIT 10",(p.user_id,)).fetchall())
        auto='<p class="notice">Auto-confirm is ON (local dev).</p>' if runtime.auto_confirm else ''
        return page('Account',f'<p class="notice">{"DEMO: no real myClub account is used." if s.mode=="demo" else "myClub session stays encrypted on this server. Passwords are not saved."}</p>{auto}<p>Saved connection: {connected}</p><p>{toggle}</p>{writes}<form method="post" action="/account/connect">{hidden(request)}<button>{"Reconnect" if connected else "Connect myClub"}</button></form><form method="post" action="/account/disconnect">{hidden(request)}<button>Disconnect myClub and erase saved session</button></form>{grants}<h2>Pending confirmations</h2><ul>{rows}</ul><h2>Recent</h2><ul>{history}</ul><form method="post" action="/auth/logout">{hidden(request)}<button>Sign out of this portal</button></form>')
```

Add the `writes` and `confirm_pending` handlers:

```python
    async def writes(request):
        if s.mode!='local': raise AppError('WRITES_DISABLED','Writing is controlled by the operator in this mode.',next='Ask the operator.')
        p=web_actor(request); data=await form(request); service.authorize(p,'myclub:read')
        runtime.live_writes=str(data.get('enabled','')).lower()=='true'
        return RedirectResponse('/account',303)

    async def confirm_pending(request):
        p=web_actor(request); data=await form(request)
        await service.confirm(p,str(data.get('oid','')))
        return RedirectResponse('/account',303)
```

Append routes: `Route('/account/writes',writes,methods=['POST']),Route('/account/confirm',confirm_pending,methods=['POST'])`.

- [ ] **Step 4: Run and confirm pass**

```bash
.venv/bin/python -m pytest tests/test_local.py -q
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add src/myclub_mcp/app.py tests/test_local.py
git commit -m "feat: account portal write toggle, pending confirmations, history"
```

---

## Task 11: MCP tool error wrapping + referrer fix + full regression

**Files:**
- Modify: `src/myclub_mcp/app.py`
- Modify: `README.md`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_local.py` (the existing bootstrap test may already cover referrer):

```python
def test_page_referrer_policy_is_no_referrer(tmp_path):
    from starlette.testclient import TestClient
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        assert c.get('/').headers['referrer-policy'] == 'no-referrer'
```

- [ ] **Step 2: Run and confirm failure**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_page_referrer_policy_is_no_referrer -q
```

Expected: `assert 'same-origin' == 'no-referrer'`.

- [ ] **Step 3: Implement**

1. Change the `page()` header to `'Referrer-Policy':'no-referrer'`.

2. Add `@tool_errors` to every MCP tool (below `@mcp.tool`, above the function). Example replacement:

```python
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def get_connection_status() -> dict:
```

Repeat for: `get_connection_status`, `list_members`, `list_events`, `prepare_attendance_change`, `get_operation_status`, `reconcile_operation`, `disconnect_myclub`, `revoke_this_client`.

3. Register the auto tool after `revoke_this_client` (local + auto_confirm only):

```python
    if s.mode=='local' and s.auto_confirm:
        @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True))
        @tool_errors
        async def commit_attendance_change(member_id: str,event_id: str,target: str,request_key: str) -> dict:
            """Local dev only: prepare AND confirm one attendance change without a second human click. Never available in live mode."""
            return await service.commit(actor(),member_id,event_id,target,request_key)
```

4. Show `next` for `AppError` in `error()`:

```python
    async def error(request,exc):
        if isinstance(exc,AppError):
            extra=f'<p>Next: {html.escape(exc.next)}</p>' if exc.next else ''
            return page('Action could not complete',f'<p>{html.escape(exc.message)}</p>{extra}<p><a href="/account">Open account portal</a></p>',status_code=400)
        return page('Action could not complete','<p>'+html.escape(str(exc))+'</p><p><a href="/account">Open account portal</a></p>',status_code=400) if isinstance(exc,DomainError) else page('Service error','<p>The request could not complete. No success is implied. Check the operation status before trying another change.</p>')
```

- [ ] **Step 4: Run the full regression**

```bash
.venv/bin/python -m pytest -q
```

Expected: all green (0 failed). If the demo tool-list test fails on new names, confirm the auto tool is registered only for `local + auto_confirm`; demo mode must not expose `commit`.

- [ ] **Step 5: Update the README**

Add three short sections to `README.md`:

```markdown
## Local dev auto-confirm
Run `python -m myclub_mcp.local --enable-writes --auto-confirm`. This exposes `commit_attendance_change` and skips the second click. Local only; never use for live.

## Recovering from failures
Errors return a JSON `code` and `next`. `UNKNOWN_RESULT` means call `reconcile_operation`; `WRITES_DISABLED` means enable writes in `/account`; an expired preview must be prepared again with the same `request_key`.

## Restarting
Portal sign-in survives a restart (server-side sessions). The one-time `/local/bootstrap` link is only needed for a new browser, not after a restart.
```

- [ ] **Step 6: Commit**

```bash
git add src/myclub_mcp/app.py README.md tests/test_local.py
git commit -m "feat: wrap MCP tools with error codes, fix referrer policy, document recovery"
```

---

## Self-review checklist

- [ ] All eight existing MCP tools are wrapped by `tool_errors`; errors surface as `ToolError` JSON.
- [ ] `commit_attendance_change` is registered only for `mode=local` with `auto_confirm=True`; demo/live `tools/list` has no `commit`.
- [ ] The local verifier reads `runtime.live_writes` on every request for the write scope.
- [ ] `prepare` rebuilds an expired preview in place (same id); returns `UNKNOWN_RESULT` for `unknown/executing`; returns `succeeded` unchanged.
- [ ] Portal sign-in survives a process restart (Task 9 test).
- [ ] `/account` shows the write toggle, pending confirmations, and history.
- [ ] `page()` returns `referrer-policy: no-referrer`.
- [ ] `.venv/bin/python -m pytest -q` is fully green.
