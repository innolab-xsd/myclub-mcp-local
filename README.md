# PPJ myClub MCP

An MCP server for PPJ myClub training attendance, supporting **end-to-end local usage** (real `ppj.myclub.fi` via Playwright + encrypted SQLite) with **in-chat Yes/No confirmation cards** (MCP Apps for Antigravity, Claude, etc.) and **browser confirmation** (for TUI/CLI clients like OpenCode).

## Quick Start (Local — End-to-End, no repo clone needed)

Requires Python 3.12+.

1. **Install the package:**
   ```sh
   pipx install git+https://github.com/innolab-xsd/myclub-mcp-local.git
   ```
   *(Or `uv tool install git+https://github.com/innolab-xsd/myclub-mcp-local.git` / `pip install ...`)*

2. **Register `myclub-local` in your AI client (one time):**
   ```sh
   mml agy        # Antigravity (auto-starting plugin + inline Yes/No cards)
   mml claude     # Claude Desktop
   mml cursor     # Cursor
   mml opencode   # OpenCode
   ```
   *(Full command name: `myclub-mcp-local`.)*

3. **Connect your myClub account (one time, or when your myClub session expires):**
   ```sh
   mml connect
   ```
   - Automatically installs Playwright Chromium on first run and opens the local portal in your browser.
   - Click **Open local portal** -> **Connect myClub** -> sign in to PPJ -> **Finish — I have signed in**.
   - You can also configure AI clients from the **Connect an AI client** buttons on `http://127.0.0.1:8765/account`.

4. **Use it in chat:**
   - Ask your agent: *"Check my myClub connection, list my members, and show upcoming trainings for the next 14 days."*
   - Refresh MCP Servers in your client if needed. The client plugin/bridge auto-starts the background server whenever a chat needs it—no need to keep a terminal open.

> **From a cloned repo:** You can also run `./scripts/start-local.sh --enable-writes` instead of `pipx`.

## Components

- Official MCP Python SDK 1.30, Streamable HTTP at `/mcp` (plus `myclub-mcp-bridge` / `stdio_bridge` auto-starting stdio bridge for local clients).
- MCP Apps (`ui://myclub/confirm-attendance.html`) inline Yes/No confirmation card with optional absence reason (*Poissaolon syy*), un-toggling `Yes` back to `unanswered`, background queue + live status polling, and state sync across chat switches.
- External OAuth authorization server (`APP_MODE=live`); Authlib handles portal OIDC authorization-code login with PKCE.
- Playwright Chromium: isolated context per task/user, fixed `ppj.myclub.fi` origin.
- SQLite: operation state, server-side portal sessions (30-day sliding TTL in local mode), per-client revocations, and Fernet-encrypted browser state.

## Run synthetic demo locally (testing only, no real myClub)

Requires Python 3.12+ (Node is only needed for one synthetic JS test).

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
export APP_MODE=demo
export PUBLIC_URL=http://127.0.0.1:8000
export DB_PATH=data/demo.sqlite
export STATE_ENCRYPTION_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export SESSION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export DEMO_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
myclub-mcp
```

Open `http://127.0.0.1:8000/account`, sign in to the explicitly synthetic demo and
click **Connect myClub**. This creates synthetic data, not a real account connection.
The demo has one member `demo-member` and event `demo-training`, seven days from the
server date. Configure a local MCP development client with URL
`http://127.0.0.1:8000/mcp` and bearer token from `DEMO_TOKEN`.
Demo binds only to loopback. It has no real OAuth server and must not be published,
proxied or used to claim ChatGPT/Claude OAuth compatibility.

Use `prepare_attendance_change` with member `demo-member`, event `demo-training`,
target `yes` and a unique stable `request_key`. Open its confirmation URL, inspect
**Demo Child** and event facts, then confirm. Query `get_operation_status` afterward.
The model cannot commit: no commit/approve MCP tool is exposed.

## Live OAuth / authorization-server setup

Use a mature external provider (for example Keycloak or a hosted provider capable of
remote MCP client authorization). This repository deliberately does **not** implement
an OAuth authorization server, user registration or provider consent UI.

1. Create a resource/API with audience exactly `https://YOUR_HOST/mcp` and scopes
   `myclub:read`, `myclub:write`. Access tokens must be RS256 JWTs with `iss`, `sub`,
   `aud`, `iat`, `exp`, space-delimited `scope`, and `client_id` or `azp`.
2. Create a confidential OIDC web client for the portal, callback exactly
   `https://YOUR_HOST/auth/callback`. Enable code flow, PKCE S256 and permissions for
   the MCP resource. The web client's access token must use that same resource audience.
3. Configure chat clients separately, using their documented redirect URIs and PKCE
   requirements. Support pre-registration or a provider registration mechanism compatible
   with the chosen clients. Metadata alone does not make a provider support arbitrary
   clients. Validate both ChatGPT and Claude independently.
4. Configure the provider to show real consent and allow read-only vs read/write scopes.
   The service advertises both in RFC 9728 protected-resource metadata and enforces scope
   in each tool. Issuer discovery lives at the provider; HTTP 401 points clients to the
   resource metadata at `/.well-known/oauth-protected-resource/mcp`.
5. Set `.env` values from `.env.example` through the deployment secret mechanism.
   Invite subjects are exact provider `sub` values; no implicit email-based linking.
   MCP and portal identity are derived from the same issuer/sub pair.

Login and consent to **this service** are distinct from logging into myClub. This is
not official myClub OAuth or an endorsed myClub integration. No credentials or access
from ChatGPT's cloud browser are transferred or reused.

## Phone-only myClub connection

After signing in to `/account`, choose **Connect myClub**. The service opens its own
isolated headless browser. `/connection/browser` shows a mobile-scaled image. Tap a
field, enter its value in the password-style input, send it, and use **Press Enter**
or tap the myClub button in the image. Refresh the view as needed. Choose **Finish**
only when myClub shows the signed-in account. The server verifies the account menu,
saves browser state encrypted, then closes this temporary context.

This surface is implemented but **not tested against real myClub or a real phone**.
The screenshot UI is intentionally basic; scrolling/complex MFA/CAPTCHA interactions
are not supported. Login contexts expire after ten minutes on the next access; process
shutdown closes them. An abandoned context currently remains allocated until another
access or shutdown; a background reaper is a production follow-up.

Password text traverses HTTPS and the application process to fill the server browser.
It is not persisted in SQLite, passed to an LLM, or intentionally logged. Therefore
operators of the server remain in the trust boundary. Disable proxy/app body logs,
Playwright traces, video, session replay and analytics on these routes. Cookies/state
are also credentials. Protect encrypted database backups and keep the key separate.
First-time login is necessary; phone Safari logging into myClub directly does not
create a session on this server.

## Tools

| Tool | Scope | Behavior |
|---|---|---|
| `get_connection_status` | read | Reports saved state presence, not proof of validity |
| `list_members` | read | Available PPJ members |
| `list_events` | read | Events plus `complete` and warning; at most 31 inclusive days |
| `get_event_details` | read | Expanded event details: category, venue address, description, counts, saved comment |
| `prepare_attendance_change` | write | Saves a bounded preview, renders inline Yes/No card (MCP Apps), and returns `confirmation_url` |
| `get_operation_status` | read | Read result belonging to requesting user and client |
| `reconcile_operation` | read | Re-read an unknown result without submitting |
| `disconnect_myclub` | read | Erase this user's saved myClub session |
| `revoke_this_client` | read | Block all tokens for this user/client locally |

The owner portal can restore a locally revoked client. Authorization-server grants
and refresh tokens are not revoked remotely; the local deny record rejects all its
resource requests immediately until restored. Removing an account at the provider is
an additional administrative action, not implemented here.

## Write completion contract

- Bind member ID **and displayed member name**, event ID, times, venue, deadline,
  current attendance, target and connection version to the approval.
- The page requires OIDC owner login, write scope, same-origin POST and CSRF token.
  A link identifier grants no access by itself. It expires after ten minutes.
- Re-read and compare the event immediately before execution; changed facts require
  a fresh preview. The adapter checks the fresh card again just before clicking.
- Serialize each user's writes. A stable request key cannot change meaning. Persist
  `executing` before submission; retries never repeat an executing/terminal action.
- Open a fresh browser context to verify the persisted attendance. Report `succeeded`
  only for a matching member/event and target. Timeout or mismatch is `unknown`.
- Restart converts interrupted `executing` records to `unknown` after the worker lock.
  Unknown operations block new changes for that user. Reconciliation never clicks.
- If an unknown operation still does not match after read-only reconciliation, it stays
  blocked. An operator must investigate the upstream account and resolve the incident;
  there is intentionally no chatbot override. There is no implemented operator recovery
  UI yet. Do not delete records or re-submit just to clear the block.

Website changes between the final check and click cannot be made transactional by
this service. Post-click identity/state validation is required, but it cannot provide
an absolute guarantee that a third-party website never changes concurrently.

## Experimental PPJ adapter boundaries

The historical cloud-browser check established that a real parent can read training
cards, click **Osallistun**, and see green state persist after reload. It did not
validate this implementation. This adapter is built from those observed controls.

- Fixed host `ppj.myclub.fi`, with `id.myclub.fi` allowed during browser login.
- Numeric member/event identifiers only; reject unsupported or duplicate member names.
- Only `Treenit / Training`, upcoming 31 days for writes; games, courses, payments and
  contracts are excluded.
- DOM card extraction only finds events with edit controls. It can omit closed or
  otherwise non-actionable trainings. Infinite-scroll page exhaustion is unverified.
  **Live `list_events` always returns `complete=false`; never present it as a complete
  schedule.** This is an unfinished MVP requirement, not an accepted limitation.
- Selected member is checked by verified menu membership and unique name. It still
  needs real-page calibration and numeric selected-ID verification where available.
- Live writes stay off until the deployed adapter is tested against the real account.
  A blocked preparation is an honest error, not simulated success.

## Server deployment

```sh
cp .env.example .env
# Supply real host, identity provider, invited subjects and secrets; do not commit .env.
docker compose -f deploy/compose.yaml up --build -d
```

The Dockerfile installs matching Playwright browsers, runs non-root and persists
`/app/data`. Chromium sandboxing is enabled; the host/container must support non-root
user namespaces. Validate it on the deployment host. Do not disable sandboxing to
work around host restrictions. The image and TLS proxy configuration have not been
built or validated in this execution environment.

Publish through HTTPS reverse proxy (example Caddyfile supplied); keep the application
port bound to loopback. Run **one application process/worker per database**. A flock
prevents a second running worker from recovering in-flight operations. This is a
single-instance MVP; replicas require a different locking/worker architecture.
Keep proxy timeouts long enough for browser calls, apply edge rate limits and request
size limits, and keep credentials out of request/error logs. These operational controls
require deployment configuration and are not claimed as implemented in-app.

## Tests and acceptance

```sh
pytest -q
# In an environment with an available runnable Chromium:
playwright install chromium
RUN_BROWSER_TESTS=1 pytest -q tests/test_dom.py
```

Normal tests cover domain state, fake browser data, encryption, identity/scope checks,
JWT failures, CSRF/owner/HTML escaping, RFC 9728 discovery and actual official SDK
initialize/list-tools/call-tool using in-process ASGI transport. That is protocol
integration, not a network deployment or OAuth consent roundtrip.

`tests/test_dom.py` includes Node compilation/execution of the actual card script
against a synthetic DOM and an opt-in browser fixture test. Browser fixture uses
`CHROMIUM_EXECUTABLE_PATH` if set, then system `/usr/bin/chromium` if present, otherwise
Playwright's managed Chromium. In the development environment, managed download
returned corrupt archives and system Chromium was blocked by `socket(): Operation not
permitted`. The real-browser test is **blocked/skipped**, not passed.

Release gates still open:

1. Real provider setup, read/write consent and ChatGPT + Claude OAuth interoperability.
2. Phone login, real PPJ selectors, exhaustive event listing and saved-session recovery.
3. Explicitly authorized live yes/no change with fresh-context verification.
4. Container browser sandbox, TLS deployment, restart/backup/restore and server limits.
5. Operator path to investigate and safely close an unresolved unknown operation.

Do not publish this prototype to public users before these gates are closed.

## Local validation on your Mac with OpenCode (no OAuth setup)

`APP_MODE=local` uses the **real experimental Playwright adapter**, not demo data.
It is a single-user, loopback-only development path. It is **not** the hosted
OAuth flow and cannot be connected directly from ChatGPT/Claude cloud services.
No model API key is needed by this server; OpenCode uses your existing model setup.
All live acceptance gaps above still apply, including incomplete schedule extraction.

1. Install Python 3.12+ and ensure OpenCode is already working. Extract this project
   into a permanent directory. In Terminal, `cd` into that directory and run:

   ```sh
   ./scripts/start-local.sh
   # If your Python executable is named differently:
   # MYCLUB_PYTHON=python3 ./scripts/start-local.sh
   ```

   The first run creates `.venv`, installs this package and Playwright Chromium.
   Failed installation is retried on the next run. The script creates and reuses
   `~/Library/Application Support/myclub-mcp/secrets.json` on macOS (directory 0700,
   file 0600), together with its local encrypted database. **Do not delete or regenerate
   this file between runs**: its key decrypts your saved myClub session. Linux uses
   `~/.local/share/myclub-mcp`. `--state-dir /absolute/path` can select a separate store.
   For local convenience the keys and encrypted state share your protected user
   directory; this does not protect against an attacker already running as your user.

2. Open the one-time portal URL printed in that terminal. Its random fragment token
   is distinct from the MCP bearer token, expires after ten minutes and is consumed
   only when you click **Open local portal**. The page removes it from the address bar
   before posting and the server grants a signed HttpOnly portal session. Do not share
   the link or your secrets file. Anonymous `/auth/login` does not grant local access.

3. In the portal click **Connect myClub**. A dedicated visible Chromium window opens
   on your Mac. Sign into PPJ there manually; return to the portal and click **Finish —
   I have signed in**. The server checks the signed-in menu and saves encrypted browser
   state; it never saves your password. Future query tasks use isolated headless
   contexts with that saved state. This is not your existing personal Chrome profile.

4. Check your OpenCode version with `opencode --version`. Merge only the `myclub-local`
   entry from the matching example into your existing `opencode.json`/`opencode.jsonc`:

   - **OpenCode V2:** `examples/opencode-v2.json` uses `mcp.servers.myclub-local`.
     Servers connect by default; V2 uses `disabled`, not V1's `enabled`.
   - **OpenCode V1:** `examples/opencode-v1.json` uses `mcp.myclub-local` and `enabled`.
     This is the legacy schema, not the current V2 layout. Validate against your
     installed version before using it.

   Both use `type: remote` because the transport is HTTP, despite the server being
   local. `oauth: false` and `Authorization: Bearer {env:MYCLUB_MCP_TOKEN}` select the
   local bearer credential. Do not put the token in the URL or copy the actual secret
   into the JSON file. Current official documentation was checked at
   <https://opencode.ai/docs/mcp-servers/>; schemas change, so installed-version output
   and that version's schema are authoritative.

5. Keep the server running in the first terminal. From a **second terminal** in your
   project directory, launch OpenCode with the saved token automatically supplied:

   ```sh
   /absolute/path/to/myclub-mcp/scripts/start-opencode.sh
   ```

   The wrapper reads the same secrets file and passes the token only in the child
   process environment. It does not change or replace your OpenCode configuration.
   If you used a custom `--state-dir`, pass that same option to this wrapper.
   Use `opencode mcp list` in an environment with the same token if troubleshooting.
   Start by asking: "Use myclub-local to check the connection and list my members."
   Then query a short training date range. Treat `complete=false` as a partial result.

6. **Writes are disabled by default**, including write scope on the local token.
   After read-only verification and a decision to test a specifically chosen real
   training, stop the server and explicitly restart:

   ```sh
   ./scripts/start-local.sh --enable-writes
   ```

   This preserves secrets and saved myClub state. OpenCode still only prepares a
   preview; you must open and approve the specific browser confirmation page.
   Post-submit verification, fingerprint checks, deduplication and unknown-state
   blocking remain unchanged. Only test an activity you actually intend to change.
   Do not enable writes merely to make a failing read-only query disappear.

The portal session lasts 30 days (sliding) in local mode and survives server restarts. If you sign out or lose the session, restart the local server (`mml connect`) to obtain a new one-time portal link; the launcher retains all keys and saved myClub state. Reconnect myClub only when its own session expires.
An explicitly chosen `--port` changes the local URL; update the OpenCode example URL
accordingly. Default is `http://127.0.0.1:8765`; use exactly that host rather than
`localhost`.

Local mode binds to `127.0.0.1`, disables proxy-header trust, and checks the actual
socket peer, exact Host and Origin on every HTTP route. It rejects non-loopback
peers, untrusted/null origins, cross-site fetch metadata and forwarding headers.
Do not expose it using a tunnel, reverse proxy, LAN bind or container port publishing.
All local clients share the single `opencode-local` grant; per-client OAuth consent
and multi-user isolation must be validated through live mode separately.

## Local dev auto-confirm

Run `python -m myclub_mcp.local --enable-writes --auto-confirm`. This exposes `commit_attendance_change` and skips the second click. Local only; never use for live.

## Recovering from failures

Errors return a JSON `code` and `next`. `UNKNOWN_RESULT` means call `reconcile_operation`; `WRITES_DISABLED` means enable writes in `/account`; an expired preview must be prepared again with the same `request_key`.

Portal sign-in survives a restart (server-side sessions). The one-time `/local/bootstrap` link is only needed for a new browser, not after a restart. Use `./scripts/restart-local.sh` if you need to stop a manually started background server.


