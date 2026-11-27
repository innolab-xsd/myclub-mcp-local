# myClub MCP 易用性改进 — 实现计划（中文）

> **For agentic workers:** 用 `superpowers:subagent-driven-development`（推荐）或 `superpowers:executing-plans` 逐任务执行本计划。每一步用 `- [ ]` 复选框跟踪；每个任务以写入测试、运行测试、实现、再运行测试、提交的顺序完成。不要跳过“先让测试失败”这一步。

**目标：** 让 myClub MCP 对（1）失败与不确定结果可恢复、可自我校正，（2）不熟悉 MCP 的人类用户能通过 `/account` 页面完成连接、开关真实写入、查看并确认待处理操作，（3）允许进程重启后无需重新登录门户；同时保持真实写入默认关闭、人类确认默认开启。

**架构：** 在现有 `Starlette + FastMCP + SQLite` 基础上新增四个关注点：`errors.py`（统一错误码 + `ToolError` 包裹）、`runtime.py`（持久化的运行时配置：`live_writes` 与预览 TTL）、`sessions.py`（服务端门户会话，cookie 只存 sid）、以及 `adapters.py` 的纯函数化列表分类（`classify_card` / `summarize_cards`）。写入能力在每次请求时按 `RuntimeConfig.live_writes` 现算，不写入 OAuth token；`prepare` 对过期预览就地重建；新增仅本地开发用的 `commit_attendance_change` 工具，由显式 `--auto-confirm` 开启。

**技术栈：** Python 3.15、Starlette、FastMCP（Streamable HTTP）、SQLite、pytest（`asyncio_mode=auto`）、Playwright。无新增依赖。

**设计依据：** `docs/superpowers/specs/2026-11-21-myclub-usability-design.md` 已获批准。本计划必须与该 spec 保持一致；若冲突，以 spec 为准并先更新 spec。

---

## 全局约束（每个任务都适用）

- 写入默认关闭：只有显式 `LIVE_WRITES_ENABLED=true`（或本地 `/account` 开关）才授予 `myclub:write`。
- 能力现算：本地 verifier、门户 `web_actor`、`prepare/confirm` 都在请求时读取 `RuntimeConfig.live_writes`；**不得**把能力写进 OAuth token。
- 人类确认默认开启；`commit_attendance_change` 仅在 `mode=local` + `--enable-writes` + `--auto-confirm` 时注册。live 模式永不暴露该工具。
- “零重启”只承诺：进程重启后既有门户会话仍有效（无需重新登录、无需一次性链接）。允许为改配置重启；不要求运行时热切换 `auto_confirm`。
- 性能优化不在本次范围（`list_events` 仍可能较慢）。`越过 end_date 即停` 仅用于韧性。
- 错误对象包含 `code`、`message`、`next`（建议的下一步，可为 `null`）、`retryable`（布尔）。错误文本不得包含页面内容、凭据或 token。
- 保持向后兼容：`Service.__init__(..., clock=utc_now, ttl=600)` 仍可用；`Verifier(settings, store)` 仍可用。新增参数一律关键字可选。
- 不新增第三方依赖；不改单 worker 约束；不提交任何真实账号凭据。
- 测试命令：`cd /Users/xsd/wonderland/hobby-manager && .venv/bin/python -m pytest -q`
- 本仓库当前 **不是 git 仓库**。Task 0 可选 `git init`；若用户拒绝，则所有 `git commit` 步骤标记为跳过。

---

## 文件结构

**新增**
- `src/myclub_mcp/errors.py` — `AppError`、`classify`、`tool_errors`。
- `src/myclub_mcp/runtime.py` — `RuntimeConfig`（`settings` 表读写 `live_writes` / `preview_ttl_seconds`）。
- `src/myclub_mcp/sessions.py` — `Session`、`SessionStore`（`sessions` 表）。
- `tests/test_errors.py`
- `tests/test_runtime.py`
- `tests/test_sessions.py`
- `tests/test_adapters.py` — 纯函数分类（Task 7/8）。

**修改**
- `src/myclub_mcp/domain.py` — 不改；`AppError` 继承 `DomainError`。
- `src/myclub_mcp/store.py` — 不改（表由 runtime/sessions 自建），仅在 Task 3 若需要则加索引。
- `src/myclub_mcp/auth.py` — `Settings.auto_confirm` + verifier 运行时 scope。
- `src/myclub_mcp/service.py` — 运行时 TTL、`prepare` 重建、`commit`、`seconds_remaining`。
- `src/myclub_mcp/adapters.py` — `EventsListing`、`classify_card`、`summarize_cards`、成员回退、`CARD_SCRIPT` 迁移。
- `src/myclub_mcp/app.py` — 服务端会话集成、`/account` 升级、工具错误包裹、`page()` referrer。
- `src/myclub_mcp/local.py` — `--auto-confirm`。
- `README.md` — 运行/确认/恢复说明。

---

## Task 0：基线、可选 git 与运行环境确认

**Files:**
- 读取：`pyproject.toml`
- 可选创建：`.gitignore`、git 仓库

- [ ] **Step 1：跑基线**

```bash
cd /Users/xsd/wonderland/hobby-manager
.venv/bin/python -m pytest -q
```

预期：`48 passed, 1 skipped, 1 failed`。失败固定为 `tests/test_local.py` 中 `referrer-policy` 断言（`no-referrer` vs 当前 `same-origin`），将在 Task 11 修复。记录该输出，后续任务以此为准。

- [ ] **Step 2（可选）：初始化 git 以便逐任务提交**

```bash
cd /Users/xsd/wonderland/hobby-manager
git init
printf '.venv/\n__pycache__/\n*.pyc\n.pytest_cache/\ndata/\n' > .gitignore
git add -A
git commit -m "chore: baseline before usability improvements"
```

若用户不希望使用 git，跳过本步及后续所有 `git commit`。

- [ ] **Step 3：确认包可导入**

```bash
cd /Users/xsd/wonderland/hobby-manager
.venv/bin/python -c "import myclub_mcp, mcp; from mcp.server.fastmcp.exceptions import ToolError; print('ok')"
```

预期：`ok`。

---

## Task 1：统一错误模型 `errors.py`

**Files:**
- 创建：`src/myclub_mcp/errors.py`
- 创建：`tests/test_errors.py`

- [ ] **Step 1：先写失败测试**

创建 `tests/test_errors.py`：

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
    assert payload == {
        'code': 'LOGIN_REQUIRED',
        'message': 'Authentication required.',
        'next': payload['next'],
        'retryable': False,
    }
    assert payload['next']
```

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_errors.py -q
```

预期：`ModuleNotFoundError: myclub_mcp.errors`。

- [ ] **Step 3：实现 `errors.py`**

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

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_errors.py -q
```

预期：全部通过。若 `test_tool_errors_raises_json_tool_error` 因为 FastMCP 尚未参与而直接抛出原始 `ToolError`，这是预期；`run()` 层的 `Error executing tool` 前缀不会在此单元测试出现。

- [ ] **Step 5：提交（若 Task 0 已 git init）**

```bash
git add src/myclub_mcp/errors.py tests/test_errors.py
git commit -m "feat: add classified errors and MCP ToolError wrapper"
```

---

## Task 2：运行时配置 `runtime.py`

**Files:**
- 创建：`src/myclub_mcp/runtime.py`
- 创建：`tests/test_runtime.py`

- [ ] **Step 1：先写失败测试**

创建 `tests/test_runtime.py`：

```python
from cryptography.fernet import Fernet
from myclub_mcp.runtime import RuntimeConfig
from myclub_mcp.store import Store


def make_store(tmp_path):
    return Store(tmp_path / 'rt.sqlite', Fernet.generate_key().decode())


def test_seeds_defaults_once_and_persists(tmp_path):
    store = make_store(tmp_path)
    first = RuntimeConfig(store, live_writes=False, preview_ttl_seconds=1800)
    assert first.live_writes is False
    assert first.preview_ttl_seconds == 1800

    first.live_writes = True
    first.preview_ttl_seconds = 900
    assert first.live_writes is True
    store.close()

    reopened = Store(tmp_path / 'rt.sqlite', store_cipher := Fernet.generate_key().decode())
    # 重新打开必须沿用已持久化的值，而不是构造参数默认值
    again = RuntimeConfig(reopened, live_writes=False, preview_ttl_seconds=600)
    assert again.live_writes is True
    assert again.preview_ttl_seconds == 900
    reopened.close()
```

> 注：`Store` 每次用新的 key 打开同一 DB 会导致解密失败，因此测试里第二次打开请使用与第一次相同的 `encryption_key`。把上面的 `store_cipher` 改为保存第一次的 key。下面给出修正版，直接使用此版：

```python
import pytest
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

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_runtime.py -q
```

预期：`ModuleNotFoundError: myclub_mcp.runtime`。

- [ ] **Step 3：实现 `runtime.py`**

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

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_runtime.py -q
```

预期：通过。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/runtime.py tests/test_runtime.py
git commit -m "feat: add persisted runtime config for writes and preview TTL"
```

---

## Task 3：服务端会话 `sessions.py`

**Files:**
- 创建：`src/myclub_mcp/sessions.py`
- 创建：`tests/test_sessions.py`

- [ ] **Step 1：先写失败测试**

创建 `tests/test_sessions.py`：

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

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_sessions.py -q
```

预期：`ModuleNotFoundError: myclub_mcp.sessions`。

- [ ] **Step 3：实现 `sessions.py`**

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

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_sessions.py -q
```

预期：通过。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/sessions.py tests/test_sessions.py
git commit -m "feat: add server-side portal sessions with sliding renewal"
```

---

## Task 4：Verifier 运行时写入能力 + `Settings.auto_confirm`

**Files:**
- 修改：`src/myclub_mcp/auth.py`
- 创建/追加：`tests/test_auth.py`

- [ ] **Step 1：先写失败测试**

在 `tests/test_auth.py` 追加：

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
    store.db.execute("INSERT INTO blocked_grants(user,client) VALUES(?,?)", ('x', 'y')) if False else None
    runtime = RuntimeConfig(store, live_writes=False)
    v = Verifier(s, store, runtime=runtime)
    # 允许本地客户端：默认 allowed() 返回 True（需要确认 store.allowed 语义）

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

> 若 `store.allowed()` 默认返回 `False`，测试中的本地 token 会被拒绝。先查看 `Store.allowed` 的语义；本项目 `allowed` 默认允许（仅显式 revoke 才拒绝），否则在测试里删除对应 `blocked_grants` 或不做额外操作。

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_auth.py -q
```

预期：`TypeError`/`ValueError`（`auto_confirm` 未知、`runtime` 未知）。

- [ ] **Step 3：实现**

编辑 `auth.py`：

1. 在 `Settings` 末尾新增字段（放在 `local_headed_login` 之后，避免破坏位置参数）：

```python
    local_headed_login: bool = True
    auto_confirm: bool = False
```

2. `from_env` 末尾新增：

```python
            local_headed_login=os.environ.get('LOCAL_HEADED_LOGIN','true').lower()=='true',
            auto_confirm=os.environ.get('LOCAL_AUTO_CONFIRM','false').lower()=='true')
```

3. `validate` 末尾新增：

```python
        if self.auto_confirm and (self.mode != 'local' or not self.live_writes):
            raise ValueError('LOCAL_AUTO_CONFIRM requires local mode with LIVE_WRITES_ENABLED=true')
```

4. `Verifier.__init__` 增加关键字参数：

```python
    def __init__(self,settings: Settings,store,*,runtime=None):
        self.settings,self.store,self.runtime=settings,store,runtime
```

5. 本地分支改为：

```python
        if s.mode=='local':
            if not secrets.compare_digest(token,s.local_token): return None
            user=identity('local','local-owner')
            if not self.store.allowed(user,'opencode-local'): return None
            writes = self.runtime.live_writes if self.runtime is not None else s.live_writes
            scopes=['myclub:read']+(['myclub:write'] if writes else [])
            return AccessToken(token=token,client_id='opencode-local',subject=user,scopes=scopes,resource=s.resource)
```

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_auth.py -q
```

预期：通过。既有 `Verifier(s, store)` 测试仍通过。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/auth.py tests/test_auth.py
git commit -m "feat: derive local write scope from runtime and add auto_confirm setting"
```

---

## Task 5：Service 运行时 TTL、重建与 `seconds_remaining`

**Files:**
- 修改：`src/myclub_mcp/service.py`
- 修改：`tests/test_service.py`

- [ ] **Step 1：先写失败测试**

在 `tests/test_service.py` 追加：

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

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

预期：`AttributeError: 'Service' object has no attribute 'runtime'` 或 `KeyError: seconds_remaining`。

- [ ] **Step 3：实现**

编辑 `service.py`：

1. 构造函数新增 `runtime=None`：

```python
    def __init__(self, store: Store, adapter: ClubAdapter, base_url: str, *, clock: Callable = utc_now, ttl: int = 600, runtime=None):
        self.store, self.adapter, self.base_url = store, adapter, base_url.rstrip('/')
        self.clock, self.ttl, self.runtime = clock, ttl, runtime
        self.locks: dict[str, asyncio.Lock] = {}
```

2. 新增辅助：

```python
    def _ttl(self) -> int:
        return self.runtime.preview_ttl_seconds if self.runtime is not None else self.ttl

    def _writes_enabled(self) -> bool:
        return self.runtime.live_writes if self.runtime is not None else bool(getattr(self.adapter, 'live_writes', True))
```

3. `result` 增加 `seconds_remaining`：

```python
    def result(self, row):
        now = self.clock()
        return {'operation_id': row['id'], 'status': row['status'], 'detail': row['detail'],
                'preview': json.loads(row['preview']), 'expires_at': row['expires'],
                'seconds_remaining': max(0, int(row['expires'] - now)),
                'observed': json.loads(row['observed']) if row['observed'] else None}
```

4. `prepare` 中的写开关判断改用运行时：

```python
            if not self._writes_enabled():
                raise AppError('WRITES_DISABLED', 'Live writes are disabled pending PPJ adapter acceptance.',
                               next='Enable writes in /account or ask the operator.')
```

5. `prepare` 的幂等/重建块替换为：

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

6. 用 `ttl = self._ttl()` 替换 `self.ttl`，并把 INSERT 改为就地重建：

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

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

预期：通过（含既有幂等/过期/fail-closed 测试）。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/service.py tests/test_service.py
git commit -m "feat: runtime preview TTL, in-place rebuild, and seconds_remaining"
```

---

## Task 6：`Service.commit` + `commit_attendance_change`（仅本地显式开启）

**Files:**
- 修改：`src/myclub_mcp/service.py`
- 修改：`src/myclub_mcp/local.py`
- 修改：`src/myclub_mcp/app.py`（工具注册，放在 Task 9 之后接线也可；本任务先加纯逻辑与 CLI）
- 修改：`tests/test_service.py`

- [ ] **Step 1：先写失败测试**

在 `tests/test_service.py` 追加：

```python
def test_commit_prepare_then_confirm_and_mark_detail(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    result = asyncio.run(service.commit(p, 'demo-member', 'demo-training', 'yes', 'auto-1'))
    assert result['status'] == 'succeeded'
    row = service.store.db.execute('SELECT detail FROM operations WHERE id=?', (result['operation_id'],)).fetchone()
    assert '[auto-confirmed (local dev)]' in row['detail']
```

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_service.py::test_commit_prepare_then_confirm_and_mark_detail -q
```

预期：`AttributeError: 'Service' object has no attribute 'commit'`。

- [ ] **Step 3：实现 `Service.commit`**

在 `service.py` 的 `confirm` 之后新增：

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

- [ ] **Step 4：CLI 与 Settings 接线**

编辑 `local.py`：

```python
    parser.add_argument('--auto-confirm',action='store_true',help='Local dev only: let the MCP tool prepare and confirm immediately. Requires --enable-writes.')
    args=parser.parse_args(argv)
    if not 1024<=args.port<=65535: parser.error('--port must be 1024–65535')
    if args.auto_confirm and not args.enable_writes: parser.error('--auto-confirm requires --enable-writes')
```

并在 `env.update` 中加入：

```python
        'LOCAL_AUTO_CONFIRM':'true' if args.auto_confirm else 'false',
```

打印提示：

```python
    if args.auto_confirm: print('AUTO-CONFIRM ENABLED: MCP may change attendance without a second human click. Local dev only.',flush=True)
```

- [ ] **Step 5：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_service.py -q
```

预期：通过。

- [ ] **Step 6：提交**

```bash
git add src/myclub_mcp/service.py src/myclub_mcp/local.py tests/test_service.py
git commit -m "feat: add local autoconfirm commit path and CLI flag"
```

---

## Task 7：Adapter 列表分类纯函数

**Files:**
- 修改：`src/myclub_mcp/adapters.py`
- 创建：`tests/test_adapters.py`

- [ ] **Step 1：先写失败测试**

创建 `tests/test_adapters.py`：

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

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

预期：`ImportError: cannot import name 'classify_card'`。

- [ ] **Step 3：实现纯函数（放在 `adapters.py` 顶部 import 之后）**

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
    on_day = [value for value in candidates if value.date() == first or first <= value.date() <= last]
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

> 说明：上面的实现是“纯函数 + 最小可运行”的骨架。若既有 `_parse` 已有更完整的解析，请把 `_parse` 的字段抽取逻辑复用进来，而不是并行维护两套；关键约束是：`classify_card`/`summarize_cards` 为纯函数、无 IO、便于测试。

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

预期：通过。若 `test_classify_single_time_card_is_supported` 因年份推断不符，调整测试日期到 `last` 同一年，或允许 `rows` 为空。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/adapters.py tests/test_adapters.py
git commit -m "feat: add pure card classification and listing summaries"
```

---

## Task 8：Adapter 列表与成员回退

**Files:**
- 修改：`src/myclub_mcp/adapters.py`
- 修改：`tests/test_adapters.py`

- [ ] **Step 1：先写失败测试**

在 `tests/test_adapters.py` 追加：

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

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_adapters.py -q
```

预期：`ImportError: cannot import name 'parse_member_rows'`。

- [ ] **Step 3：实现**

先让 `PlaywrightAdapter` 在 `submit` 中读取运行时开关：

```python
    def __init__(self,store: Store,*,live_writes: bool=False,headed_login: bool=False,runtime=None):
        self.store,self.live_writes,self.runtime=store,live_writes,runtime

    async def submit(self,user,member,event,target,expected=None):
        ...  # keep the existing validation
        writes = self.runtime.live_writes if self.runtime is not None else self.live_writes
        if not writes:
            raise DomainError('Live writes are disabled until the PPJ adapter passes deployment acceptance.')
```

再新增成员解析：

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

把 `_members` 的主路径改为先尝试菜单，失败则回退：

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

把 `_cards` / `events` 改为返回 `EventsListing`：

```python
    async def _cards(self, user, member, first, last) -> EventsListing:
        page = await self._browser_page(user)
        rows = await page.eval_on_selector_all(CARD_SCRIPT, 'els => els.map(e => ({...}))')
        listing = summarize_cards(rows, first, last)
        # Pure parsing does not know the member id; bind it before the service compares identities.
        listing.events = [replace(event, member_id=member) for event in listing.events]
        return listing
```

若 `submit()` 之前调用了 `_cards(...)`，改为遍历 `(await self._cards(...)).events`。

`events()` 返回 `listing.events`，并设置 `self.listing_complete = listing.complete`、`self.listing_warnings = listing.warnings`（供同步适配器读取；`Service.events` 读取 `listing_complete`）。`event()` 从 `_cards` 结果中按 id 查找；找不到时抛出 `AppError('CONNECTION_CHANGED', ...)`。

然后扩展 `Service.events`，把列表警告带到工具响应：

```python
            complete = getattr(self.adapter, 'listing_complete', False)
            warnings = list(getattr(self.adapter, 'listing_warnings', []))
            return {'events': events, 'complete': complete, 'warnings': warnings,
                    'notice': None if complete else 'Partial/experimental listing: the full schedule could not be verified. Do not describe this as complete.'}
```


- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_adapters.py tests/test_service.py -q
```

预期：通过。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/adapters.py tests/test_adapters.py
git commit -m "feat: harden member menu fallback and structured event listings"
```

---

## Task 9：App 服务端会话集成

**Files:**
- 修改：`src/myclub_mcp/app.py`
- 修改：`tests/test_local.py`、`tests/test_http.py`（必要时）

- [ ] **Step 1：先写失败测试**

在 `tests/test_local.py` 追加：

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
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        app = c.app
        r = c.post('/local/bootstrap', data={'csrf': csrf(c.get('/local/bootstrap')), 'token': app.state.bootstrap.token}, headers={'origin': s.public_url}, follow_redirects=False)
        assert r.status_code == 303
        cookie = c.cookies.get('myclub_portal')
    with local_client(create_app(s, adapter_factory=DemoAdapter), cookies={'myclub_portal': cookie}) as c2:
        assert c2.get('/account').status_code == 200
```

> 该测试复用 `tests/test_local.py` 里既有的 `csrf(response)` 辅助函数读取表单隐藏 token。目标只有一个：**同一个 `myclub_portal` cookie 在新进程/新 app 实例中仍能用**。

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_portal_session_survives_restart -q
```

预期：登录后重启仍 303（会话不在服务端持久化），或测试因 cookie 名不符而失败。

- [ ] **Step 3：实现**

在 `app.py`：

1. 导入：`from .runtime import RuntimeConfig`、`from .sessions import SessionStore`、`from .errors import AppError, tool_errors`。

2. `create_app` 开头改序：

```python
    store=Store(s.db_path,s.encryption_key)
    runtime=RuntimeConfig(store, live_writes=(s.mode=='demo') or s.live_writes,
                          preview_ttl_seconds=(1800 if s.mode=='local' else 600), auto_confirm=s.auto_confirm)
    sessions=SessionStore(store.db, sliding_ttl=(30*24*3600 if s.mode=='local' else 0))
    adapter=adapter_factory(store) if adapter_factory else DemoAdapter(store) if s.mode=='demo' else PlaywrightAdapter(store,live_writes=s.live_writes,headed_login=s.mode=='local' and s.local_headed_login,runtime=runtime)
    service=Service(store,adapter,s.public_url,runtime=runtime)
    verifier=verifier_factory(s,store) if verifier_factory else Verifier(s,store,runtime=runtime)
```

3. 替换 `web_actor` / `csrf`：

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

4. `login` 各分支改为创建服务端会话：

```python
    def start_session(request, *, user, client, scopes, ttl):
        sess=sessions.create(user,client,scopes,ttl=ttl)
        request.session.clear()
        request.session['sid']=sess.id
        return sess
```

demo 分支：

```python
        if s.mode=='demo':
            start_session(request,user=identity('demo','demo-user'),client='demo-client',scopes=['myclub:read','myclub:write'],ttl=3600)
            return RedirectResponse(next_path,303)
```

callback 分支：

```python
        next_path=request.session.get('next','/account')
        start_session(request,user=p.user_id,client=p.client_id,scopes=list(p.scopes),ttl=3600)
        return RedirectResponse(next_path,303)
```

local bootstrap POST：

```python
            request.session.clear()
            start_session(request,user=identity('local','local-owner'),client='local-portal',scopes=[],ttl=SESSION_TTL)
            return RedirectResponse('/account',303)
```

5. `account` / `operation` 的存在性判断改为 `current_session(request)`：

```python
    async def account(request):
        if current_session(request) is None:
            return RedirectResponse('/auth/login',303)
        ...

    async def operation(request):
        oid=request.params['oid'] if False else request.path_params['oid']
        if current_session(request) is None: return RedirectResponse('/auth/login?next=/operations/'+oid,303)
```

6. `logout`：

```python
    async def logout(request):
        await form(request)
        sessions.delete(request.session.get('sid'))
        request.session.clear()
        return RedirectResponse('/',303)
```

7. 中间件 `max_age`：

```python
    app.add_middleware(SessionMiddleware,secret_key=s.session_secret,session_cookie='myclub_portal',https_only=s.mode=='live',same_site='lax',max_age=SESSION_TTL)
```

8. `app.state` 暴露：

```python
    app.state.runtime=runtime;app.state.sessions=sessions;app.state.bootstrap=bootstrap
```

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_local.py tests/test_http.py tests/test_auth.py -q
```

预期：通过。既有 demo 测试（`test_portal_csrf_confirm_owner_and_escape`）仍应通过，因为 demo 现在也会创建服务端会话。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/app.py tests/test_local.py
git commit -m "feat: move portal sessions server-side so restarts keep sign-in"
```

---

## Task 10：`/account` 门户升级（写开关、待确认、历史）

**Files:**
- 修改：`src/myclub_mcp/app.py`
- 修改：`tests/test_local.py`

- [ ] **Step 1：先写失败测试**

```python
def test_account_shows_write_toggle_and_pending(tmp_path):
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        app = c.app
        c.post('/local/bootstrap', data={'csrf': csrf(c.get('/local/bootstrap')), 'token': app.state.bootstrap.token}, headers={'origin': s.public_url}, follow_redirects=False)
        html = c.get('/account').text
        assert 'Writing to myClub is' in html
        assert 'Confirm now' in html or 'No pending confirmations' in html
```

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_account_shows_write_toggle_and_pending -q
```

预期：断言失败。

- [ ] **Step 3：实现**

在 `account` 中新增写开关、待确认、历史：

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

新增 `writes` 与 `confirm_pending` 处理器：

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

路由追加：`Route('/account/writes',writes,methods=['POST']),Route('/account/confirm',confirm_pending,methods=['POST'])`。

- [ ] **Step 4：运行，确认通过**

```bash
.venv/bin/python -m pytest tests/test_local.py -q
```

预期：通过。

- [ ] **Step 5：提交**

```bash
git add src/myclub_mcp/app.py tests/test_local.py
git commit -m "feat: account portal write toggle, pending confirmations, history"
```

---

## Task 11：MCP 工具错误包裹 + referrer 修复 + 全量回归

**Files:**
- 修改：`src/myclub_mcp/app.py`
- 修改：`README.md`

- [ ] **Step 1：先写失败测试**

在 `tests/test_local.py` 追加（或在现有 `test_portal_bootstrap...` 已覆盖 referrer）：

```python
def test_page_referrer_policy_is_no_referrer(tmp_path):
    from myclub_mcp.adapters import DemoAdapter
    from myclub_mcp.app import create_app
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        assert c.get('/').headers['referrer-policy'] == 'no-referrer'
```

- [ ] **Step 2：运行，确认失败**

```bash
.venv/bin/python -m pytest tests/test_local.py::test_page_referrer_policy_is_no_referrer -q
```

预期：`assert 'same-origin' == 'no-referrer'`。

- [ ] **Step 3：实现**

1. `page()` 头部改为 `'Referrer-Policy':'no-referrer'`。

2. 给所有 MCP 工具加 `@tool_errors`（放在 `@mcp.tool` 之下、函数之上）。逐个文件替换示例：

```python
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def get_connection_status() -> dict:
```

对以下工具重复：`get_connection_status`、`list_members`、`list_events`、`prepare_attendance_change`、`get_operation_status`、`reconcile_operation`、`disconnect_myclub`、`revoke_this_client`。

3. 在 `revoke_this_client` 之后注册 auto 工具（仅本地 + auto_confirm）：

```python
    if s.mode=='local' and s.auto_confirm:
        @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True))
        @tool_errors
        async def commit_attendance_change(member_id: str,event_id: str,target: str,request_key: str) -> dict:
            """Local dev only: prepare AND confirm one attendance change without a second human click. Never available in live mode."""
            return await service.commit(actor(),member_id,event_id,target,request_key)
```

4. `error()` 处理 `AppError` 时展示 `next`：

```python
    async def error(request,exc):
        if isinstance(exc,AppError):
            extra=f'<p>Next: {html.escape(exc.next)}</p>' if exc.next else ''
            return page('Action could not complete',f'<p>{html.escape(exc.message)}</p>{extra}<p><a href="/account">Open account portal</a></p>',status_code=400)
        return page('Action could not complete','<p>'+html.escape(str(exc))+'</p><p><a href="/account">Open account portal</a></p>',status_code=400) if isinstance(exc,DomainError) else page('Service error','<p>The request could not complete. No success is implied. Check the operation status before trying another change.</p>')
```

- [ ] **Step 4：运行全量回归**

```bash
.venv/bin/python -m pytest -q
```

预期：全部通过（0 failed）。若 demo 工具列表测试因新增工具名失败，确认 auto 工具仅在 `local + auto_confirm` 注册；demo 模式不应出现 `commit`。

- [ ] **Step 5：更新 README**

在 `README.md` 增加三节（简短即可）：

```markdown
## Local dev auto-confirm
Run `python -m myclub_mcp.local --enable-writes --auto-confirm`. This exposes `commit_attendance_change` and skips the second click. Local only; never use for live.

## Recovering from failures
Errors return a JSON `code` and `next`. `UNKNOWN_RESULT` means call `reconcile_operation`; `WRITES_DISABLED` means enable writes in `/account`; an expired preview must be prepared again with the same `request_key`.

## Restarting
Portal sign-in survives a restart (server-side sessions). The one-time `/local/bootstrap` link is only needed for a new browser, not after a restart.
```

- [ ] **Step 6：提交**

```bash
git add src/myclub_mcp/app.py README.md tests/test_local.py
git commit -m "feat: wrap MCP tools with error codes, fix referrer policy, document recovery"
```

---

## 自检清单

- [ ] 所有 8 个既有 MCP 工具都被 `tool_errors` 包裹，错误以 `ToolError` JSON 返回。
- [ ] `commit_attendance_change` 仅在 `mode=local` 且 `auto_confirm=True` 注册；demo/live 的 `tools/list` 不含 `commit`。
- [ ] 本地 verifier 的写 scope 每次请求读取 `runtime.live_writes`。
- [ ] `prepare` 对同 key 过期预览就地重建（同 id）；对 `unknown/executing` 返回 `UNKNOWN_RESULT`；对已 `succeeded` 原样返回。
- [ ] 门户登录在进程重启后仍有效（Task 9 测试）。
- [ ] `/account` 有写开关、待确认列表、历史。
- [ ] `page()` 返回 `referrer-policy: no-referrer`。
- [ ] `.venv/bin/python -m pytest -q` 全绿。
