# myClub MCP 易用性改进设计

- 日期：2026-11-21
- 状态：待用户评审（设计草稿）
- 范围：本地 `local` 模式的可恢复性/人类确认体验；不改 live OAuth 与 demo 语义
- 方案：B（服务端会话 + 运行时能力开关）＋ 本地 `--auto-confirm` 折中

## 1. 背景与问题

在一次真实报名流程中暴露了这些问题：

- 写权限/会话 scope 失效：启用写权限后，确认页报 `Missing required scope: myclub:write`。
- 重启后需手动重登：会话有效期短，一次性 bootstrap 链接每进程 10 分钟。
- 页面结构变化导致整次调用失败：任意一张卡片边界识别失败即抛错。
- 链接/预览过期：预览 TTL 600s，过期后需重启/重来。
- 错误信息不指导操作：`DomainError` 直接作为文本返回。

性能（`list_events` ~12s）明确**暂缓**，不作为本次目标。

## 2. 根因（代码定位）

- Scope 写死：`app.py:158` 在 bootstrap 时把 scope 固化进会话 cookie；`app.py:106-109` 直接使用会话中的 scopes。
- 会话短命：`app.py:158` 会话 1 小时；`app.py:316` 一次性链接 10 分钟。
- 解析过严：`adapters.py:220` 单卡 `error` 即抛；`adapters.py:70-100` 成员菜单强依赖 `.dropdown`。
- 预览短命：`service.py:15` 默认 `ttl=600`；过期后无法续期。
- 提示不结构化：错误仅文本，无 `next`。

## 3. 目标与非目标

目标：

- 重启后浏览器**零重登**、**零一次性链接**，直接打开 `/account` 即可确认。
- 门户**免重启**切换写权限，即时生效。
- 页面异常卡片不再使整次 `list_events` 失败；返回 `complete` + `warnings`。
- 所有工具错误含稳定 `code` 与可执行 `next`。
- 过期预览可用同 `request_key` 无痛重建。
- 默认仍要求人工确认；另提供仅本地的显式 `--auto-confirm` 开发模式。

非目标：

- 性能优化（按用户选择暂缓）。
- 运行时切换 `auto_confirm`（仅 CLI）。
- 改变 live OAuth 与 demo 模式行为。

## 4. 设计

### 4.1 架构与会话/能力模型

运行时配置（可热改）：

- 新增 `settings` 表（key/value）：`live_writes`、`preview_ttl_seconds`。
- 启动加载为进程内 `RuntimeConfig`（可变，单一来源）。
- `LIVE_WRITES_ENABLED` 仅作为首次初始化默认值；之后以 DB 为准。
- 门户 `/account` 提供写权限开关（仅本地 owner + CSRF），改动即时生效。

能力即读（消除 scope 失效）：

- 会话/令牌只承载身份，不写死 scope。
- `myclub:read`：已认证 owner 恒有。
- `myclub:write`：每次请求按 `RuntimeConfig.live_writes` 现算（本地 MCP 验证器、`web_actor`、`prepare/confirm` 统一读取）。
- 写关闭时，`prepare` 返回 `WRITES_DISABLED` + next，而不是 scope 报错。

服务端会话（重启零重登）：

- 新增 `sessions` 表：`id`、`user`、`client`、`scopes`(live 用；JSON 数组文本，本地可空)、`csrf`、`created`、`last_seen`、`expires`。
- 浏览器 cookie 仅存不透明 `sid`（HttpOnly、SameSite=Lax；loopback http 不加 Secure）；`SESSION_SECRET` 来自持久化 `secrets.json`。
- 本地 owner 会话有效期 30 天；每次请求校验时若剩余不足一半，则续到 `now + 30d`（滑动续期）；支持服务端吊销。
- 一次性 bootstrap 链接仅用于首次建立会话；之后不再依赖。

安全不变量（不可削弱）：

1. 默认无模型提交路径；仅 owner 确认或显式 `--auto-confirm` 本地模式。
2. 确认需 owner 身份 + CSRF + Origin 校验。
3. 提交前校验连接版本、目标 fingerprint、`registration_open`、成员/事件唯一；随后 CAS 置 `executing`。
4. 写开关只能 owner 在门户切换；MCP 无此能力。
5. `auto_confirm` 仅 `mode=local` + loopback + 显式 CLI；默认不注册工具；审计标注。
6. 会话可服务端吊销（`disconnect_myclub`/`revoke_this_client` 清理 sessions）。
7. 错误与日志不含凭据或页面敏感内容。

### 4.2 韧性解析与可执行错误模型

`_cards` 返回 `{events, warnings, complete}`，逐卡分类：

- `ok` → 纳入
- `out_of_range`（日期可解析且不在区间）→ 跳过，不告警
- `unsupported`（非 `Treenit / Training`）→ 跳过
- `unknown`（缺字段/日期不明）→ 记 `warnings`，不纳入
- `boundary_error`（卡片边界识别失败）→ 记 warning

完整性：按时间升序扫描到首张晚于 `end_date` 的卡片且边界前无 `unknown/boundary_error` → `complete=true`；否则 `complete=false`。响应保留 `notice`，新增 `warnings: [{card_id?, reason}]`（去敏感）。

安全边界：`prepare/confirm` 对目标事件仍严格（唯一、字段齐全），否则失败关闭，绝不写。

成员菜单：`.dropdown` 主路径；回退为单成员判定（恰一个 `select_account` 链接且匹配当前账号），使单成员账户无需依赖下拉结构。仍以数字 ID 唯一校验。

错误模型：

- 新增 `AppError(code, message, next, retryable)`；`DomainError` 保持兼容。
- MCP 工具统一包裹：异常 → `isError=true` 且 `structuredContent.error={code,message,next,retryable}`；技术细节只进日志。
- 稳定错误码 → next：
  - `LOGIN_REQUIRED` → 打开 /account 重连
  - `WRITES_DISABLED` → owner 在 /account 开启写权限
  - `OPERATION_EXPIRED` / `CONNECTION_CHANGED` → 同 `request_key` 重新 prepare
  - `PAGE_UNSUPPORTED` / `MEMBER_NOT_UNIQUE` → 重试/缩小范围/人工检查
  - `REGISTRATION_CLOSED` → 无法报名
  - `UNKNOWN_RESULT` → 调 `reconcile_operation`，切勿重复提交

滚动：循环加入“越过 `end_date` 即停”，降低无关卡片暴露面（不追求极致性能）。

### 4.3 人类确认体验

`/account`（owner + CSRF）：

- 状态区：myClub 是否已连接、写权限 on/off、`auto_confirm`（只读）、最近活动。
- 待确认列表：每行显示 成员 · 事件（时间/地点）· `当前 → 目标` · 剩余时间 · 确认按钮（复用 `POST /operations/{id}/confirm`）；确认后原地刷新为 `succeeded/failed` 并展示 `observed`。
- 历史操作：最近若干条 status/detail。
- 写权限开关：即时更新 `RuntimeConfig`，下次请求生效，无需重启。

预览生命周期：

- 本地 `preview_ttl_seconds` 默认 1800（live 保持 600）；`prepare` 返回 `expires_at` + `seconds_remaining`。
- 同 `request_key` 幂等优先级：`succeeded` 且 tuple 相同 → 原样返回；`pending` 且未过期 → 原样返回；否则（过期/失败且 tuple 相同）→ 就地重建（新 `id`、刷新 `preview/fingerprint/expires/status`）；tuple 不同 → 冲突报错。
- `confirm` 遇过期 → `failed` + next（重新 prepare）。

免重登 / 重连：

- 服务端长期会话 + 持久 `SESSION_SECRET`：重启后 cookie 继续有效。
- myClub 登录失效时工具返回 `LOGIN_REQUIRED`，门户一键 Reconnect（沿用现有流程）。

状态语义不变：`pending ≠ success`；只有 `succeeded`（重新加载 myClub 校验）才算完成。

### 4.4 自动确认（仅本地开发）

- 仅当 `--enable-writes --auto-confirm` 且 `mode=local` 时启用；默认关闭。
- 启用时额外注册 MCP 工具 `commit_attendance_change`（`destructiveHint=true`），一次完成 prepare→submit→verify，返回最终 status。
- 未加 `--auto-confirm` 时该工具不出现在 `tools/list`。
- 实现上把 `confirm()` 中的“执行/校验”抽成可复用方法，供 owner-confirm 与 auto-commit 共用，确保 fingerprint/CAS/registration 校验一致。
- 审计：`operations.detail` 标注 `auto-confirmed (local dev)`。
- 门户只读显示该模式，防止误开。

## 5. 数据模型与迁移

新增（`CREATE TABLE IF NOT EXISTS`，幂等）：

```sql
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY, value TEXT NOT NULL, updated REAL NOT NULL);

CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, user TEXT NOT NULL, client TEXT NOT NULL,
  scopes TEXT, csrf TEXT NOT NULL,
  created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL);
```

- `connections` / `operations` / `blocked_grants` 结构不变。
- 预览就地重建：`UPDATE operations SET id=?, preview=?, fingerprint=?, connection_version=?, created=?, expires=?, status='pending', detail=?, observed=NULL WHERE user=? AND client=? AND request_key=?`（`UNIQUE(user,client,request_key)` 不受影响）。
- live 模式的 `scopes` 存于 `sessions.scopes`；本地 owner 忽略该列，按 `RuntimeConfig` 现算。
- 过期 sessions 在登录/校验时顺带清理。

过渡说明：升级后旧 cookie 无 `sid`，需**一次**重新 bootstrap；此后重启零重登。

## 6. 测试与验收

单元：

- `RuntimeConfig`：env 首次初始化→持久化；切换 `live_writes` 后 verifier/`web_actor` 现算 scope 正确。
- 会话：跨应用重建仍有效；滑动续期；`disconnect/revoke` 服务端吊销。
- `prepare` 幂等/重建：`pending` 未过期→同 op；过期→新 `id`、同 `request_key`；tuple 不同→冲突。
- 错误映射：每个 `DomainError` → 稳定 `code/next/retryable`。
- 适配器分类 fixture：正常卡 / 单时间卡 / 非训练卡 / 越界卡 / 缺字段卡 / 移动端菜单 / 单成员回退 / 坏边界卡；目标缺字段→失败关闭。
- auto-confirm：默认 `tools/list` 不含 `commit_attendance_change`；加 flag 后含之且一次完成。

集成（TestClient，local/demo 模拟）：

1. bootstrap 登录 + 重建应用实例 → 旧 cookie 直接访问 `/account`，无需一次性链接。
2. 开写→同周期 `prepare` 返回 `pending`、`confirm` 成功；关写→`prepare` 返回 `WRITES_DISABLED`。
3. 预览过期→`confirm` 返回 `OPERATION_EXPIRED`；同 `request_key` 再 `prepare` 得新 op 并可确认。
4. 页面异常卡→`list_events` 返回部分结果 + `warnings`，不抛错；目标不可解析→失败关闭。
5. 安全回归：无 CSRF/Origin 的确认被拒；非 owner 不能确认；写关闭时不能写。

验收：

- 重启后已登录浏览器打开 `/account` 可直接确认，零重登、零一次性链接。
- 门户切写开关即时生效，无需重启。
- 越界/无关异常卡片不再使 `list_events` 失败（返回 `complete` + `warnings`），目标事件仍严格。
- 所有工具错误含 `{code,message,next,retryable}`。
- 过期预览可用同 `request_key` 无痛重建。
- 原测试套件保持通过（顺带修复已存在的 `referrer-policy` 断言问题或明确说明）。

## 7. 风险与备注

- 服务端会话为新增持久化面；需确保 `disconnect/revoke` 清理对应 sessions，避免悬挂。
- 长期会话（30 天）仅限 loopback 本地模式；live 模式沿用短会话。
- 就地重建操作复用了 `request_key` 唯一约束下的同一行，需并发下仍由 `service.lock(user)` 串行化。
- 本目录非 git 仓库，设计文档仅落盘，不做 commit。
