from __future__ import annotations

import html
import json
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from authlib.integrations.starlette_client import OAuth
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route

from .adapters import DemoAdapter, PlaywrightAdapter
from .auth import Settings, Verifier, identity, principal
from .domain import DomainError, Principal
from .errors import AppError, tool_errors
from .runtime import RuntimeConfig
from .service import Service
from .sessions import SessionStore
from .store import Store
from .local_security import Bootstrap, LocalBoundary


def page(title: str,body: str,nonce: str | None=None,*,status_code: int=200):
    nonce=nonce or secrets.token_urlsafe(16)
    return HTMLResponse(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
    <style nonce="{nonce}">
    *{{box-sizing:border-box}}
    body{{font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f4f7f9;color:#142b38;margin:0;padding:32px 16px}}
    .wrap{{max-width:720px;margin:0 auto}}
    .topbar{{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:20px}}
    .brand{{font-size:13px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#526571}}
    h1{{font-size:24px;font-weight:700;margin:4px 0 0;color:#0f232e}}
    h2{{font-size:16px;font-weight:600;margin:0 0 10px;color:#0f232e}}
    .card{{background:#fff;border:1px solid #e1e8ed;border-radius:12px;padding:18px 20px;margin-bottom:14px;box-shadow:0 2px 8px rgba(15,35,46,.04)}}
    .muted{{color:#526571;font-size:14px;margin:4px 0 0}}
    .row{{display:flex;flex-wrap:wrap;gap:10px;align-items:center}}
    .between{{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}}
    .grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin-top:10px}}
    form{{margin:0}}
    form.inline{{display:inline-block}}
    button,input{{font:inherit}}
    input[type="password"],input[type="text"]{{width:100%;padding:10px 12px;border:1px solid #cbd5dc;border-radius:8px;margin:6px 0 10px}}
    button{{background:#126664;color:#fff;border:1px solid #126664;border-radius:8px;padding:9px 15px;font-weight:600;cursor:pointer;transition:background .15s ease}}
    button:hover{{background:#0e5250}}
    button.sec{{background:#fff;color:#142b38;border-color:#cbd5dc}}
    button.sec:hover{{background:#f0f4f7}}
    button.danger{{background:#fff;color:#b42318;border-color:#f3c6c2}}
    button.danger:hover{{background:#fef3f2}}
    button.full{{width:100%;text-align:left;display:flex;justify-content:space-between;align-items:center}}
    a{{color:#126664;text-decoration:none;font-weight:500}}
    a:hover{{text-decoration:underline}}
    .pill{{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;letter-spacing:.02em}}
    .pill.ok{{background:#dff5e6;color:#136f3a}}
    .pill.warn{{background:#fff4d6;color:#8a5300}}
    .pill.off{{background:#eef2f5;color:#526571}}
    .notice{{padding:11px 14px;border-radius:10px;background:#fff6db;border:1px solid #f2dfa0;color:#5c4300;font-size:14px;margin-bottom:14px}}
    .notice.ok{{background:#e7f7ed;border-color:#b7e4c7;color:#135c32}}
    .list{{list-style:none;padding:0;margin:0}}
    .list li{{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:10px 0;border-top:1px solid #eef2f5}}
    .list li:first-child{{border-top:0;padding-top:0}}
    .list li:last-child{{padding-bottom:0}}
    pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
    label{{display:block;font-weight:500}}
    img{{max-width:100%;border-radius:8px;border:1px solid #cbd5dc;margin:10px 0}}
    dt{{font-weight:600;color:#526571;font-size:13px}}
    dd{{margin:2px 0 10px}}
    </style>
    <div class="wrap"><div class="topbar"><div><div class="brand">PPJ myClub MCP</div><h1>{html.escape(title)}</h1></div></div>{body}</div></html>''',status_code=status_code,headers={'Cache-Control':'no-store','Referrer-Policy':'same-origin',
    'Content-Security-Policy':f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",'X-Content-Type-Options':'nosniff'})


def _package_stamp() -> str:
    import hashlib
    root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for rel in ('app.py', 'service.py', 'adapters.py', 'auth.py', 'errors.py', 'runtime.py', 'sessions.py', 'local.py', 'static/confirm.html'):
        f = root / rel
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def create_app(settings: Settings | None=None,*,adapter_factory=None,verifier_factory=None):
    s=settings or Settings.from_env()
    s.validate()
    store=Store(s.db_path,s.encryption_key)
    runtime=RuntimeConfig(store, live_writes=(s.mode=='demo') or s.live_writes,
                          preview_ttl_seconds=(1800 if s.mode=='local' else 600), auto_confirm=s.auto_confirm)
    sessions=SessionStore(store.db, sliding_ttl=(30*24*3600 if s.mode=='local' else 0))
    adapter=adapter_factory(store) if adapter_factory else DemoAdapter(store) if s.mode=='demo' else PlaywrightAdapter(store,live_writes=s.live_writes,headed_login=s.mode=='local' and s.local_headed_login,runtime=runtime)
    service=Service(store,adapter,s.public_url,runtime=runtime)
    verifier=verifier_factory(s,store) if verifier_factory else Verifier(s,store,runtime=runtime)
    oauth=OAuth()
    if s.mode=='live':
        oauth.register('identity',client_id=s.web_client_id,client_secret=s.web_client_secret,
            server_metadata_url=s.issuer.rstrip('/')+'/.well-known/openid-configuration',
            client_kwargs={'scope':'openid profile myclub:read myclub:write','code_challenge_method':'S256'})
    issuer=s.issuer if s.mode=='live' else s.public_url
    bootstrap=Bootstrap() if s.mode=='local' else None
    oauth_kwargs={} if s.mode=='local' else {'token_verifier':verifier,'auth':AuthSettings(issuer_url=AnyHttpUrl(issuer),resource_server_url=AnyHttpUrl(s.resource),required_scopes=['myclub:read'],validate_token_resource=True)}
    instructions=(
        'Only PPJ training attendance is supported. '
        'When the user asks for upcoming trainings, present the trainings clearly first before preparing any change. '
        'prepare_attendance_change renders an inline confirmation card with both Yes and No buttons in MCP Apps clients (like Antigravity): '
        'tell the user to click Yes or No on the card, and do not mention the browser URL or ask them to prepare a separate step for No. '
        'Only give confirmation_url if the client is text-only/TUI (like OpenCode) with no inline card, or if the user asks for a browser link. '
        'Never claim success until status is succeeded. Pending is not success. Unknown results must be reconciled without resubmitting.'
    )
    if s.mode=='local' and s.auto_confirm:
        instructions='Only PPJ training attendance is supported. When commit_attendance_change is available, always summarize the member, event, date/time, and target attendance change and ask the user to confirm in chat before calling commit_attendance_change. Never claim success until status is succeeded. Unknown results must be reconciled without resubmitting.'
    mcp=FastMCP('PPJ myClub',instructions=instructions,
        **oauth_kwargs,
        stateless_http=True,json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,allowed_hosts=[__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(s.public_url).netloc],allowed_origins=[s.public_url]))

    def actor(): return principal(get_access_token())

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def get_connection_status() -> dict:
        """Use to check whether the caller has connected myClub. The portal is for human login only."""
        p=actor(); service.authorize(p,'myclub:read')
        return {'has_saved_session':store.connection(p.user_id) is not None,'portal_url':s.public_url+'/account','mode':s.mode,
                'note':'A saved session is not proof that myClub still accepts it; the next query checks live authentication.'}

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def list_members() -> list[dict]:
        """List the PPJ members available in the caller's connected parent account."""
        return await service.members(actor())

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def list_events(member_id: str,start_date: str,end_date: str) -> dict:
        """List PPJ training events for one member and an inclusive YYYY-MM-DD range, at most 31 days. Times include Europe/Helsinki offsets. Non-training activities are excluded. If complete=false, explicitly warn the user that results are partial."""
        return await service.events(actor(),member_id,start_date,end_date)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def get_event_details(member_id: str,event_id: str) -> dict:
        """Fetch expanded details for one PPJ training event: category, full venue street address, coach/organizer description, going/not-going counts, and your saved comment."""
        return await service.event_details(actor(),member_id,event_id)

    CONFIRM_APP_URI='ui://myclub/confirm-attendance.html'
    CONFIRM_APP_HTML=(Path(__file__).resolve().parent/'static'/'confirm.html').read_text(encoding='utf-8')

    @mcp.resource(CONFIRM_APP_URI,name='myClub attendance confirmation',mime_type='text/html;profile=mcp-app',meta={'ui':{'prefersBorder':True}})
    def confirm_app_html() -> str:
        return CONFIRM_APP_HTML

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=True),meta={'ui':{'resourceUri':CONFIRM_APP_URI}})
    @tool_errors
    async def prepare_attendance_change(member_id: str,event_id: str,target: str,request_key: str) -> dict:
        """Prepare ONE training attendance change (target yes/no). Use a stable request_key for retries. Renders an inline Yes/No confirmation card in MCP Apps clients, and returns confirmation_url as fallback for TUI/browser clients. No myClub write occurs here."""
        return await service.prepare(actor(),member_id,event_id,target,request_key)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True),meta={'ui':{'visibility':['app']}})
    @tool_errors
    async def confirm_attendance_from_app(operation_id: str,target: str | None=None,comment: str | None=None) -> dict:
        """App-only: queue a prepared attendance change (yes or no, with optional absence reason) from the inline confirmation card."""
        return await service.enqueue_confirm(actor(),operation_id,target=target,comment=comment)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True),meta={'ui':{'visibility':['app']}})
    @tool_errors
    async def refresh_attendance_from_app(operation_id: str) -> dict:
        """App-only: fetch the live attendance status from myClub for the inline confirmation card."""
        return await service.refresh(actor(),operation_id)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True),meta={'ui':{'visibility':['app']}})
    @tool_errors
    async def get_card_state_from_app(operation_id: str) -> dict:
        """App-only: read the latest persisted state for this card's event from SQLite."""
        return service.card_state(actor(),operation_id)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def get_operation_status(operation_id: str) -> dict:
        """Read the requesting client's operation status. Only succeeded is verified completion."""
        p=actor(); service.authorize(p,'myclub:read')
        return service.result(service.operation(p,operation_id))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    @tool_errors
    async def reconcile_operation(operation_id: str) -> dict:
        """Read myClub again for an unknown operation. Does not resubmit or change attendance."""
        return await service.reconcile(actor(),operation_id)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True))
    @tool_errors
    async def disconnect_myclub() -> dict:
        """Disconnect myClub and delete this user's stored browser session. Does not change any attendance."""
        return await service.disconnect(actor())

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True))
    @tool_errors
    async def revoke_this_client() -> dict:
        """Revoke THIS chat client's access to the service immediately; all its tokens are then rejected. Reconnection requires account-portal approval."""
        p=actor(); service.authorize(p,'myclub:read')
        async with service.lock(p.user_id): store.revoke(p.user_id,p.client_id)
        return {'revoked':True}

    if s.mode=='local' and s.auto_confirm:
        @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=True))
        @tool_errors
        async def commit_attendance_change(member_id: str,event_id: str,target: str,request_key: str) -> dict:
            """Local dev only: prepare AND confirm one attendance change without a second human click. Never available in live mode."""
            return await service.commit(actor(),member_id,event_id,target,request_key)

    SESSION_TTL=30*24*3600 if s.mode=='local' else 3600

    def current_session(request):
        return sessions.get(request.session.get('sid'))

    def web_actor(request: Request):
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

    async def form(request):
        # Only requests from this origin, with a session-bound CSRF token, can mutate.
        if request.headers.get('origin')!=s.public_url.rstrip('/'):
            raise DomainError('Invalid request origin.')
        data=await request.form(max_fields=10,max_files=0)
        sess=current_session(request)
        expected=sess.csrf if sess is not None else request.session.get('csrf')
        if not expected or not secrets.compare_digest(str(data.get('csrf','')),expected):
            raise DomainError('Invalid form token.')
        return data

    def hidden(request): return f'<input type="hidden" name="csrf" value="{html.escape(csrf(request))}">'

    def start_session(request, *, user, client, scopes, ttl):
        sess=sessions.create(user,client,scopes,ttl=ttl)
        request.session.clear()
        request.session['sid']=sess.id
        return sess

    async def home(request):
        return page('PPJ myClub MCP',f'<p>{"DEMO — synthetic data only." if s.mode=="demo" else "Private PPJ training assistant connector."}</p><p><a href="/account">Account and myClub connection</a></p><p>MCP endpoint: <code>{html.escape(s.resource)}</code></p>')

    async def login(request):
        next_path=request.query_params.get('next','/account')
        if not next_path.startswith(('/operations/','/account')) or next_path.startswith('//'):
            next_path='/account'
        request.session['next']=next_path
        if s.mode=='local':
            return page('Local portal sign-in','<p>Open the one-time portal link printed in the local server terminal. It expires after ten minutes and can be used once. Restart the server to issue another link; saved myClub state is retained.</p>',status_code=401)
        if s.mode=='demo':
            start_session(request,user=identity('demo','demo-user'),client='demo-client',scopes=['myclub:read','myclub:write'],ttl=3600)
            return RedirectResponse(next_path,303)
        return await oauth.identity.authorize_redirect(request,s.public_url+'/auth/callback',resource=s.resource,audience=s.resource)

    async def callback(request):
        if s.mode!='live': raise DomainError('OAuth is not used in this mode.')
        token=await oauth.identity.authorize_access_token(request)
        verified=await verifier.verify_token(token.get('access_token',''))
        p=principal(verified)
        # Bind UI to the very same issuer/sub identity as the MCP resource token.
        next_path=request.session.pop('next','/account')
        start_session(request,user=p.user_id,client=p.client_id,scopes=list(p.scopes),ttl=3600)
        return RedirectResponse(next_path,303)

    async def local_bootstrap(request):
        if s.mode!='local': return Response(status_code=404)
        if request.method=='POST':
            data=await form(request)
            if not bootstrap.consume(str(data.get('token',''))):
                return page('Local sign-in failed','<p>The one-time link is invalid, expired or already used. Restart the server to issue a new link.</p>',status_code=401)
            request.session.clear()
            start_session(request,user=identity('local','local-owner'),client='local-portal',scopes=[],ttl=SESSION_TTL)
            return RedirectResponse('/account',303)
        nonce=secrets.token_urlsafe(16)
        body=f'''<div class="card">
        <span class="pill off">One-time browser link</span>
        <h2>Sign in to your local myClub portal</h2>
        <p class="muted">Authorize this browser to manage your myClub connection, write permissions, and AI client setup. This link works once.</p>
        <div class="row" style="margin-top:16px">
        <form method="post" action="/local/bootstrap">{hidden(request)}<input type="hidden" name="token" id="bootstrap-token"><button>Open local portal</button></form>
        </div></div>
        <script nonce="{nonce}">const token=location.hash.slice(1);history.replaceState(null,'','/local/bootstrap');document.getElementById('bootstrap-token').value=token;</script>'''
        return page('Local portal sign-in',body,nonce)

    async def account(request):
        if current_session(request) is None:
            return RedirectResponse('/auth/login',303)
        p=web_actor(request)
        connected=store.connection(p.user_id) is not None
        blocked=store.db.execute('SELECT client FROM blocked_grants WHERE user=?',(p.user_id,)).fetchall()
        grants=''.join(f'<form class="inline" method="post" action="/account/restore">{hidden(request)}<input type="hidden" name="client" value="{html.escape(r["client"])}"><button class="sec">Allow client {html.escape(r["client"])}</button></form>' for r in blocked)
        conn_pill='<span class="pill ok">Connected</span>' if connected else '<span class="pill warn">Not connected</span>'
        toggle=('Writing to myClub is <strong>ENABLED</strong>' if runtime.live_writes else 'Writing to myClub is <strong>DISABLED</strong>')
        writes_pill='<span class="pill ok">Enabled</span>' if runtime.live_writes else '<span class="pill off">Disabled</span>'
        writes=f'<form class="inline" method="post" action="/account/writes">{hidden(request)}<input type="hidden" name="enabled" value="{"false" if runtime.live_writes else "true"}"><button class="sec">{"Disable writes" if runtime.live_writes else "Enable writes (local)"}</button></form>'
        pending=store.db.execute("SELECT * FROM operations WHERE user=? AND status='pending' ORDER BY created DESC LIMIT 20",(p.user_id,)).fetchall()
        rows=''.join(f'<li><div><a href="/operations/{html.escape(r["id"])}">{html.escape(r["request_key"])}</a><div class="muted">Expires in {max(0,int(r["expires"]-time.time()))}s</div></div><form class="inline" method="post" action="/account/confirm">{hidden(request)}<input type="hidden" name="oid" value="{html.escape(r["id"])}"><button>Confirm now</button></form></li>' for r in pending) or '<li class="muted">No pending confirmations</li>'
        history=''.join(f'<li><span>{html.escape(r["request_key"])}</span><span class="pill {"ok" if r["status"]=="succeeded" else "warn" if r["status"]=="unknown" else "off"}">{html.escape(r["status"])}</span></li>' for r in store.db.execute("SELECT * FROM operations WHERE user=? AND status!='pending' ORDER BY created DESC LIMIT 10",(p.user_id,)).fetchall()) or '<li class="muted">No recent operations</li>'
        auto='<p class="notice">Auto-confirm is ON (local dev).</p>' if runtime.auto_confirm else ''
        setup_notice='<p class="notice ok">'+html.escape(request.query_params.get('setup_msg',''))+'</p>' if request.query_params.get('setup_msg') else ''
        client_setup=''
        if s.mode=='local':
            client_setup=f'''<div class="card"><h2>Connect an AI client</h2><p class="muted">One-click setup, then refresh MCP in your client.</p><div class="grid2">
            <form method="post" action="/account/setup/antigravity">{hidden(request)}<button class="sec full"><span>Install for Antigravity</span><span class="muted">Cards</span></button></form>
            <form method="post" action="/account/setup/claude">{hidden(request)}<button class="sec full"><span>Install for Claude Desktop</span><span class="muted">MCP</span></button></form>
            <form method="post" action="/account/setup/cursor">{hidden(request)}<button class="sec full"><span>Install for Cursor</span><span class="muted">Editor</span></button></form>
            <form method="post" action="/account/setup/opencode">{hidden(request)}<button class="sec full"><span>Install for OpenCode</span><span class="muted">TUI</span></button></form>
            </div></div>'''
        info_banner='DEMO: no real myClub account is used.' if s.mode=='demo' else 'myClub session stays encrypted on this server. Passwords are not saved.'
        return page('Account',f'''{setup_notice}<p class="notice">{info_banner}</p>{auto}
        <div class="card"><div class="between"><div><h2>myClub connection</h2><p class="muted">Status: {conn_pill}</p></div><div class="row">
        <form class="inline" method="post" action="/account/connect">{hidden(request)}<button>{"Reconnect" if connected else "Connect myClub"}</button></form>
        <form class="inline" method="post" action="/account/disconnect">{hidden(request)}<button class="danger">Disconnect</button></form>
        </div></div></div>
        <div class="card"><div class="between"><div><h2>Attendance writes</h2><p class="muted">{toggle} {writes_pill}</p></div><div class="row">{writes}</div></div>{f'<div class="row" style="margin-top:10px">{grants}</div>' if grants else ''}</div>
        {client_setup}
        <div class="card"><h2>Pending confirmations</h2><ul class="list">{rows}</ul></div>
        <div class="card"><h2>Recent</h2><ul class="list">{history}</ul></div>
        <div class="row"><form class="inline" method="post" action="/auth/logout">{hidden(request)}<button class="sec">Sign out of this portal</button></form></div>''')

    async def setup_client(request):
        if s.mode!='local': raise DomainError('Client setup is only available in local mode.')
        p=web_actor(request); await form(request); service.authorize(p,'myclub:read')
        client=request.path_params['client']
        from urllib.parse import quote, urlsplit
        from .local import install_antigravity, install_claude, install_cursor, install_opencode
        port=urlsplit(s.public_url).port or 8765
        state_dir=s.db_path.parent
        if client=='antigravity':
            install_antigravity(state_dir,port)
            msg='Installed Antigravity plugin. Click Refresh under MCP Servers in Antigravity.'
        elif client=='claude':
            install_claude(state_dir,port)
            msg='Installed Claude Desktop MCP config. Restart Claude Desktop to load myclub-local.'
        elif client=='cursor':
            install_cursor(state_dir,port)
            msg='Installed Cursor MCP config (~/.cursor/mcp.json). Reload Cursor MCP servers.'
        elif client=='opencode':
            install_opencode(state_dir,port)
            msg='Installed OpenCode MCP config (~/.config/opencode/opencode.json).'
        else:
            raise DomainError('Unknown client.')
        return RedirectResponse('/account?setup_msg='+quote(msg),303)

    async def writes(request):
        if s.mode!='local': raise AppError('WRITES_DISABLED','Writing is controlled by the operator in this mode.',next='Ask the operator.')
        p=web_actor(request); data=await form(request); service.authorize(p,'myclub:read')
        runtime.live_writes=str(data.get('enabled','')).lower()=='true'
        return RedirectResponse('/account',303)

    async def confirm_pending(request):
        p=web_actor(request); data=await form(request)
        await service.confirm(p,str(data.get('oid','')))
        return RedirectResponse('/account',303)

    async def connect(request):
        p=web_actor(request); await form(request); service.authorize(p,'myclub:read')
        async with service.lock(p.user_id):
            if s.mode=='demo':
                store.save_state(p.user_id,{'demo':True})
                return RedirectResponse('/account',303)
            await adapter.start_login(p.user_id)
        return RedirectResponse('/connection/browser',303)

    async def disconnect(request):
        p=web_actor(request); await form(request)
        await service.disconnect(p)
        return RedirectResponse('/account',303)

    async def restore(request):
        p=web_actor(request); data=await form(request)
        async with service.lock(p.user_id): store.db.execute('DELETE FROM blocked_grants WHERE user=? AND client=?',(p.user_id,str(data.get('client',''))))
        return RedirectResponse('/account',303)

    async def logout(request):
        await form(request)
        sessions.delete(request.session.get('sid'))
        request.session.clear()
        return RedirectResponse('/',303)

    async def operation(request):
        oid=request.path_params['oid']
        if current_session(request) is None: return RedirectResponse('/auth/login?next=/operations/'+oid,303)
        p=web_actor(request)
        row=service.operation(p,oid,owner_only=True)
        preview=json.loads(row['preview'])
        fields=''.join(f'<dt>{html.escape(key)}</dt><dd>{html.escape(str(value))}</dd>' for key,value in preview.items())
        body=f'<p>Requesting client: {html.escape(row["client"])}</p><dl>{fields}</dl><p>Status: <strong>{html.escape(row["status"])}</strong></p><p>{html.escape(row["detail"])}</p>'
        if row['status']=='pending' and time.time()<row['expires']:
            body+=f'<form method="post" action="/operations/{oid}/confirm">{hidden(request)}<button>Confirm this attendance change</button></form><p>Confirmation expires in {max(0,int(row["expires"]-time.time()))} seconds. Closing this page makes no change.</p>'
        body+='<p><a href="/account">Account</a></p>'
        return page('Confirm attendance change',body)

    async def confirm(request):
        p=web_actor(request); await form(request)
        await service.confirm(p,request.path_params['oid'])
        return RedirectResponse('/operations/'+request.path_params['oid'],303)

    async def remote_browser(request):
        p=web_actor(request)
        if s.mode not in ('live','local'): raise DomainError('No real browser is available in demo mode.')
        async with service.lock(p.user_id): await adapter.login_page(p.user_id)
        if s.mode=='local' and s.local_headed_login:
            return page('Finish local myClub login',f'''<div class="card"><span class="pill ok">Browser window open</span><h2>Sign in to PPJ myClub</h2><p class="muted">A dedicated Chromium window opened on your machine. Sign in to PPJ myClub there, then return here and click Finish. Your password is entered directly in myClub and is never collected by this portal.</p><div class="row" style="margin-top:16px"><form class="inline" method="post" action="/connection/finish">{hidden(request)}<button>Finish — I have signed in</button></form><form class="inline" method="post" action="/connection/cancel">{hidden(request)}<button class="sec">Cancel login</button></form></div></div>''')
        nonce=secrets.token_urlsafe(16)
        body=f'''<p>Remote server browser. Click the image to focus a field, enter its value below, then send it. Finish only after myClub shows the signed-in account. This window expires after 10 minutes.</p>
        <img id="screen" src="/connection/screenshot" alt="myClub remote login browser">
        <form id="input" method="post" action="/connection/input">{hidden(request)}<input id="action" name="action" type="hidden" value="type"><input id="x" name="x" type="hidden"><input id="y" name="y" type="hidden"><label>Text to enter into the focused field<input id="value" name="value" type="password" autocomplete="off" maxlength="512"></label><button>Send to focused field</button><button type="button" id="enter">Press Enter</button><button type="button" id="refresh">Refresh view</button></form>
        <form method="post" action="/connection/finish">{hidden(request)}<button>Finish — I have signed in</button></form><form method="post" action="/connection/cancel">{hidden(request)}<button>Cancel login</button></form>
        <script nonce="{nonce}">
        const img=document.getElementById('screen'),f=document.getElementById('input');
        function refresh(){{img.src='/connection/screenshot?t='+Date.now();}}
        async function send(action,x='',y=''){{const d=new FormData(f);d.set('action',action);d.set('x',x);d.set('y',y);try{{let r=await fetch('/connection/input',{{method:'POST',body:d}});if(!r.ok)alert('Action failed. Refresh or restart login.');}}finally{{document.getElementById('value').value='';refresh();}}}}
        img.onclick=e=>{{let r=img.getBoundingClientRect();send('click',Math.round((e.clientX-r.left)*img.naturalWidth/r.width),Math.round((e.clientY-r.top)*img.naturalHeight/r.height));}};
        f.onsubmit=e=>{{e.preventDefault();send('type');}};
        document.getElementById('enter').onclick=()=>send('enter');document.getElementById('refresh').onclick=refresh;
        </script>'''
        return page('Connect myClub securely',body,nonce)

    async def remote_screenshot(request):
        p=web_actor(request)
        async with service.lock(p.user_id):
            browser_page=await adapter.login_page(p.user_id)
            return Response(await browser_page.screenshot(),media_type='image/png',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    async def remote_input(request):
        p=web_actor(request); data=await form(request)
        async with service.lock(p.user_id):
            browser_page=await adapter.login_page(p.user_id)
            action=data.get('action')
            if action=='click':
                x,y=int(data.get('x',-1)),int(data.get('y',-1))
                if not (0<=x<=900 and 0<=y<=1100): raise DomainError('Click is out of bounds.')
                await browser_page.mouse.click(x,y)
            elif action=='type':
                text=str(data.get('value',''))
                if len(text)>512: raise DomainError('Input is too long.')
                # Only login input fields, never page scripts/URLs. No logging of input.
                focused=browser_page.locator('input:focus')
                if await focused.count()!=1 or (await focused.get_attribute('type')) not in ('email','password','text','tel',None):
                    raise DomainError('Click a login input field first.')
                try:
                    await focused.fill(text)
                except Exception:
                    raise DomainError('Browser input could not complete. Refresh the view before trying again.') from None
            elif action=='enter': await browser_page.keyboard.press('Enter')
            else: raise DomainError('Unknown browser action.')
        return JSONResponse({'ok':True},headers={'Cache-Control':'no-store'})

    async def finish_login(request):
        p=web_actor(request); await form(request)
        async with service.lock(p.user_id): await adapter.finish_login(p.user_id)
        return RedirectResponse('/account',303)

    async def cancel_login(request):
        p=web_actor(request); await form(request)
        async with service.lock(p.user_id): await adapter.cancel_login(p.user_id)
        return RedirectResponse('/account',303)

    async def error(request,exc):
        if isinstance(exc,AppError):
            extra=f'<p>Next: {html.escape(exc.next)}</p>' if exc.next else ''
            return page('Action could not complete',f'<p>{html.escape(exc.message)}</p>{extra}<p><a href="/account">Open account portal</a></p>',status_code=400)
        return page('Action could not complete','<p>'+html.escape(str(exc))+'</p><p><a href="/account">Open account portal</a></p>',status_code=400) if isinstance(exc,DomainError) else page('Service error','<p>The request could not complete. No success is implied. Check the operation status before trying another change.</p>')

    mcp_app=mcp.streamable_http_app()
    if s.mode=='local':
        from starlette.middleware.authentication import AuthenticationMiddleware
        from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend,RequireAuthMiddleware
        from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
        mcp_app=AuthenticationMiddleware(AuthContextMiddleware(RequireAuthMiddleware(mcp_app,['myclub:read'])),backend=BearerAuthBackend(verifier,resource_server_url=AnyHttpUrl(s.resource)))
    @asynccontextmanager
    async def lifespan(app):
        # Exactly one worker per database/browser service. See deployment notes.
        import os, sys
        lease=open(str(s.db_path)+'.lock','a')
        pid_path=s.db_path.parent/'server.pid'
        try:
            if sys.platform=='win32':
                import msvcrt
                msvcrt.locking(lease.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            lease.close(); raise RuntimeError('Only one application worker may use this database.')
        try:
            pid_path.write_text(str(os.getpid()))
            store.db.execute("UPDATE operations SET status='unknown',detail='Service restarted during execution; read-only reconciliation required.' WHERE status='executing'")
            store.db.execute("UPDATE operations SET status='failed',detail='Service restarted before execution; nothing submitted.' WHERE status='queued'")
            async with mcp.session_manager.run(): yield
        finally:
            pid_path.unlink(missing_ok=True)
            await service.close(); await adapter.close(); store.close(); lease.close()

    app_stamp=_package_stamp()
    from mcp.server.auth.routes import create_protected_resource_routes
    metadata_routes=[] if s.mode=='local' else create_protected_resource_routes(AnyHttpUrl(s.resource),[AnyHttpUrl(issuer)],scopes_supported=['myclub:read','myclub:write'],resource_name='PPJ myClub')
    routes=metadata_routes+[Route('/local/bootstrap',local_bootstrap,methods=['GET','POST']),Route('/',home),Route('/health',lambda r:JSONResponse({'ok':True,'mode':s.mode,'stamp':app_stamp})),Route('/auth/login',login),Route('/auth/callback',callback),Route('/auth/logout',logout,methods=['POST']),Route('/account',account),Route('/account/connect',connect,methods=['POST']),Route('/account/disconnect',disconnect,methods=['POST']),Route('/account/restore',restore,methods=['POST']),Route('/account/writes',writes,methods=['POST']),Route('/account/confirm',confirm_pending,methods=['POST']),Route('/account/setup/{client}',setup_client,methods=['POST']),Route('/operations/{oid}',operation),Route('/operations/{oid}/confirm',confirm,methods=['POST']),Route('/connection/browser',remote_browser),Route('/connection/screenshot',remote_screenshot),Route('/connection/input',remote_input,methods=['POST']),Route('/connection/finish',finish_login,methods=['POST']),Route('/connection/cancel',cancel_login,methods=['POST']),Mount('/',app=mcp_app)]
    app=Starlette(routes=routes,lifespan=lifespan,exception_handlers={DomainError:error})
    app.add_middleware(SessionMiddleware,secret_key=s.session_secret,session_cookie='myclub_portal',https_only=s.mode=='live',same_site='lax',max_age=SESSION_TTL)
    if s.mode=='local': app.add_middleware(LocalBoundary,origin=s.public_url)
    app.state.runtime=runtime;app.state.sessions=sessions;app.state.bootstrap=bootstrap
    app.state.service=service;app.state.mcp=mcp;app.state.verifier=verifier;app.state.settings=s
    return app


def main():
    import os
    import threading
    import uvicorn
    import webbrowser
    settings=Settings.from_env()
    app=create_app(settings)
    if settings.mode=='local':
        bootstrap_url=settings.public_url+'/local/bootstrap#'+app.state.bootstrap.token
        print('One-time local portal link (expires in 10 minutes; do not share): '+bootstrap_url,flush=True)
        if os.environ.get('LOCAL_AUTO_OPEN','false').lower()=='true' and app.state.service.store.connection(identity('local','local-owner')) is None:
            threading.Timer(1.0,webbrowser.open,args=(bootstrap_url,)).start()
    from urllib.parse import urlsplit
    port=urlsplit(settings.public_url).port or (443 if settings.public_url.startswith('https:') else 8000)
    uvicorn.run(app,host='127.0.0.1' if settings.mode in ('demo','local') else '0.0.0.0',port=port if settings.mode=='local' else 8000,workers=1,access_log=False,proxy_headers=settings.mode!='local')


if __name__=='__main__': main()
