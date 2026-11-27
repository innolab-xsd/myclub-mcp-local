# Independent acceptance review

Reviewer: parent agent, independently of the development agent.
Date: 2026-11-15

## Verdict

Runnable development prototype; the full agreed MVP is **not accepted for production**.
No public deployment or real-account mutation was performed during this implementation.

## Evidence

Executed from the project directory:

```sh
../.venv-myclub/bin/python -m pytest -q
```

Result: **27 passed, 1 skipped**, two dependency deprecation warnings.
The skipped test is a real Chromium synthetic-page integration test. Browser launch
was attempted and failed because the execution environment denied socket creation;
the Playwright browser download also failed in the development environment.
The JavaScript extractor has a separate synthetic Node test, which is not a
substitute for the skipped real-browser test.

Independently exercised the earlier core service implementation for verified success,
repeat confirmation without duplicate submission, owner isolation, changed-event
rejection, and revocation during the pre-submission check. These checks passed.

Reviewed domain, storage, authorization, HTTP, and browser adapter code. Findings
sent back to the developer included member-name disclosure in the confirmation,
restart recovery before process locking, demo network exposure, browser selector
validation, immediate pre-click checks, and incomplete schedule extraction.

## What the tests establish

- The MCP server can initialize, list tools, and invoke a tool using the SDK with
  an in-process HTTP transport. This is not a ChatGPT or Claude live connection.
- Synthetic signed JWTs are checked for issuer, audience, expiry, invitation,
  client identity, and local revocation.
- Read-only permissions, user/client separation, CSRF, and escaped confirmation
  content have automated coverage.
- Confirmation is bound to a specific operation, member, event details, connection,
  target, and expiry; repeat confirmation does not repeat the write.
- Ambiguous submission outcomes are kept unknown, and are reconciled by reads
  rather than automatically submitting again.

## Required before MVP acceptance

1. Configure an actual external OAuth/OIDC authorization server, client registration,
   audience/scopes, consent, invitations, HTTPS, and secrets. Verify the complete
   discovery/authorization/revocation flows in both target clients.
2. Run the real-browser test on a supported host. Validate the current PPJ DOM,
   including complete loading and events without attendance controls. Live query
   results currently explicitly report `complete: false`.
3. Validate mobile remote login, saved-session restart, expiry, reconnection, and
   browser/user isolation on the deployment host.
4. With the owner selecting the exact activities, test actual yes/no writes,
   persistence after fresh navigation, changed-event rejection, and timeout
   reconciliation. Live writes remain disabled by default.
5. Run two-account end-to-end isolation tests and deploy with one application
   worker, durable protected storage, and separate encryption/session secrets.

Previously completed ChatGPT cloud-browser registration is evidence of website
feasibility only. It does not validate this new Playwright adapter or OAuth service.

## Local validation update — 2026-11-15

The local-only OpenCode path was subsequently added and independently reviewed.
The latest independently executed suite reports **49 passed, 1 skipped**, with
the same two dependency warnings. Python compilation and shell syntax checks pass.
The skipped real-browser test and all external acceptance gates above remain open.

Additional coverage checks canonical loopback configuration, actual non-loopback
peer rejection, Host/Origin/forwarded-header restrictions, missing/invalid bearer
tokens, one-time portal bootstrap and CSRF, expiry, read-only defaults, write opt-in,
revocation, persistent secret permissions, and not passing encryption/session
secrets into OpenCode. Existing demo/live tests still pass.

Local mode is not OAuth or multi-user acceptance evidence. Its portal bootstraps
from a short-lived one-time fragment link; the real myClub login takes place in a
separate visible Chromium window on the user's Mac. Follow the README local section
and version-specific OpenCode examples. No Mac login or real myClub action was
performed by the reviewer in this update.
