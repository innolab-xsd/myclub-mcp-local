from dataclasses import replace
import re
import secrets
import time
from cryptography.fernet import Fernet
import pytest
from starlette.testclient import TestClient
from myclub_mcp.app import create_app
from myclub_mcp.auth import Settings,Verifier,identity
from myclub_mcp.adapters import DemoAdapter,PlaywrightAdapter
from myclub_mcp.local import load_secrets


def local_settings(tmp_path):
    return Settings('http://127.0.0.1:8765','','','','',Fernet.generate_key().decode(),secrets.token_urlsafe(48),tmp_path/'local.sqlite',mode='local',local_token=secrets.token_urlsafe(48))


def local_client(app,**kwargs):
    return TestClient(app,base_url='http://127.0.0.1:8765',client=('127.0.0.1',40000),**kwargs)


def csrf(response):
    return re.search('name="csrf" value="([^"]+)"',response.text)[1]


def test_local_real_adapter_and_default_readonly(tmp_path):
    s=local_settings(tmp_path);app=create_app(s)
    assert isinstance(app.state.service.adapter,PlaywrightAdapter)
    assert app.state.service.adapter.headed_login
    assert not app.state.service.adapter.live_writes
    app.state.service.store.close()


@pytest.mark.parametrize('patch',[{'public_url':'http://0.0.0.0:8765'},{'public_url':'http://localhost:8765'},{'public_url':'https://127.0.0.1:8765'},{'public_url':'http://127.0.0.1:8765/path'},{'public_url':'http://user:pass@127.0.0.1:8765'},{'local_token':'short'}])
def test_local_rejects_noncanonical_config(tmp_path,patch):
    with pytest.raises(ValueError): create_app(replace(local_settings(tmp_path),**patch))


@pytest.mark.parametrize('headers',[{'Host':'evil.example'},{'Origin':'https://evil.example'},{'Origin':'null'},{'Origin':'http://localhost:8765'},{'X-Forwarded-For':'127.0.0.1'},{'Forwarded':'for=127.0.0.1'},{'Sec-Fetch-Site':'cross-site'}])
def test_local_rejects_rebinding_cross_origin_and_proxies(tmp_path,headers):
    app=create_app(local_settings(tmp_path),adapter_factory=DemoAdapter)
    with local_client(app) as c:
        assert c.get('/health',headers=headers).status_code==403


def test_local_rejects_actual_nonloopback_peer(tmp_path):
    app=create_app(local_settings(tmp_path),adapter_factory=DemoAdapter)
    with TestClient(app,base_url='http://127.0.0.1:8765',client=('192.0.2.1',40000)) as c:
        assert c.get('/health').status_code==403


def test_local_portal_bootstrap_one_time_csrf_and_no_oauth(tmp_path):
    s=local_settings(tmp_path);app=create_app(s,adapter_factory=DemoAdapter)
    token=app.state.bootstrap.token
    with local_client(app) as c:
        response=c.get('/auth/login')
        assert response.status_code==401
        assert 'One-time' in response.text or 'one-time' in response.text
        assert c.get('/account',follow_redirects=False).status_code==303
        response=c.get('/local/bootstrap')
        assert token not in response.text
        assert response.headers['referrer-policy']=='same-origin'
        assert response.headers['cache-control']=='no-store'
        code=csrf(response)
        assert c.post('/local/bootstrap',data={'token':token,'csrf':'wrong'},headers={'Origin':s.public_url}).status_code==400
        assert not app.state.bootstrap.consumed
        assert c.post('/local/bootstrap',data={'token':'wrong','csrf':code},headers={'Origin':s.public_url}).status_code==401
        assert not app.state.bootstrap.consumed
        response=c.post('/local/bootstrap',data={'token':token,'csrf':code},headers={'Origin':s.public_url})
        assert response.status_code==200
        assert app.state.bootstrap.consumed
        assert app.state.bootstrap.token==''
        assert c.get('/account').status_code==200
        # Another browser can never reuse the one-time token.
        other=local_client(app)
        othercsrf=csrf(other.get('/local/bootstrap'))
        assert other.post('/local/bootstrap',data={'token':token,'csrf':othercsrf},headers={'Origin':s.public_url}).status_code==401
        other.close()
        assert c.get('/.well-known/oauth-protected-resource/mcp').status_code in (401,404,405)


def test_local_bootstrap_expiry(tmp_path):
    app=create_app(local_settings(tmp_path),adapter_factory=DemoAdapter)
    token=app.state.bootstrap.token;app.state.bootstrap.expires=time.time()-1
    with local_client(app) as c:
        code=csrf(c.get('/local/bootstrap'))
        assert c.post('/local/bootstrap',data={'token':token,'csrf':code},headers={'Origin':app.state.settings.public_url}).status_code==401


async def test_local_token_readonly_write_optin_and_revoke(tmp_path):
    s=local_settings(tmp_path);app=create_app(s,adapter_factory=DemoAdapter)
    verifier=app.state.verifier
    assert await verifier.verify_token('bad') is None
    token=await verifier.verify_token(s.local_token)
    assert token.subject==identity('local','local-owner')
    assert token.scopes==['myclub:read']
    app.state.service.store.revoke(token.subject,'opencode-local')
    assert await verifier.verify_token(s.local_token) is None
    app.state.service.store.close()
    s=replace(local_settings(tmp_path/'write'),live_writes=True)
    app=create_app(s,adapter_factory=DemoAdapter)
    assert 'myclub:write' in (await app.state.verifier.verify_token(s.local_token)).scopes
    app.state.service.store.close()


def test_persistent_local_secrets(tmp_path):
    path=tmp_path/'state'
    first=load_secrets(path);second=load_secrets(path)
    assert first==second
    assert (path/'secrets.json').stat().st_mode & 0o777==0o600
    assert path.stat().st_mode & 0o777==0o700
    assert len(first['mcp_token'])>=32


def test_local_mcp_requires_bearer(tmp_path):
    s=local_settings(tmp_path);app=create_app(s,adapter_factory=DemoAdapter)
    payload={'jsonrpc':'2.0','id':1,'method':'tools/list'}
    headers={'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-06-18'}
    with local_client(app) as c:
        denied=c.post('/mcp',json=payload,headers=headers)
        assert denied.status_code==401
        assert 'resource_metadata' not in denied.headers.get('www-authenticate','')
        assert c.post('/mcp',json=payload,headers=headers|{'Authorization':'Bearer bad'}).status_code==401
        success=c.post('/mcp',json=payload,headers=headers|{'Authorization':'Bearer '+s.local_token})
        assert success.status_code==200,success.text
        assert 'list_members' in {t['name'] for t in success.json()['result']['tools']}


async def test_local_sdk_read_works_write_is_denied(tmp_path):
    import httpx
    import json
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    s=local_settings(tmp_path);app=create_app(s,adapter_factory=DemoAdapter)
    async with app.router.lifespan_context(app):
        app.state.service.store.save_state(identity('local','local-owner'),{'demo':True})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',45678)),base_url=s.public_url,headers={'Authorization':'Bearer '+s.local_token}) as http:
            async with streamable_http_client(s.resource,http_client=http) as (read,write,_):
                async with ClientSession(read,write) as session:
                    await session.initialize()
                    result=await session.call_tool('list_members',{})
                    assert not result.isError
                    result=await session.call_tool('prepare_attendance_change',{'member_id':'demo-member','event_id':'demo-training','target':'yes','request_key':'denied'})
                    assert result.isError
                    assert app.state.service.adapter.submissions==0


def test_opencode_launcher_receives_only_mcp_secret(tmp_path,monkeypatch):
    from myclub_mcp.local import main
    monkeypatch.setenv('STATE_ENCRYPTION_KEY','must-not-propagate')
    monkeypatch.setenv('SESSION_SECRET','must-not-propagate')
    monkeypatch.setenv('OIDC_WEB_CLIENT_SECRET','must-not-propagate')
    captured={}
    def fake_call(command,env):
        captured.update(env)
        assert command==['opencode']
        return 7
    monkeypatch.setattr('myclub_mcp.local.subprocess.call',fake_call)
    assert main(['--opencode','--state-dir',str(tmp_path/'local-state')])==7
    assert captured['MYCLUB_MCP_TOKEN']==load_secrets(tmp_path/'local-state')['mcp_token']
    assert not {'STATE_ENCRYPTION_KEY','SESSION_SECRET','OIDC_WEB_CLIENT_SECRET'} & captured.keys()


def make_local(tmp_path, **over):
    values = dict(public_url='http://127.0.0.1:8765', issuer='', jwks_url='', web_client_id='', web_client_secret='',
                  encryption_key=Fernet.generate_key().decode(), session_secret='s' * 40,
                  db_path=tmp_path / 'local.sqlite', mode='local', live_writes=True,
                  local_token='t' * 40, local_headed_login=False)
    values.update(over)
    return Settings(**values)


def test_portal_session_survives_restart(tmp_path):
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


def test_account_shows_write_toggle_and_pending(tmp_path):
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        app = c.app
        code = csrf(c.get('/local/bootstrap'))
        c.post('/local/bootstrap', data={'csrf': code, 'token': app.state.bootstrap.token},
               headers={'origin': s.public_url}, follow_redirects=False)
        html = c.get('/account').text
        assert 'Writing to myClub is' in html
        assert 'Confirm now' in html or 'No pending confirmations' in html


def test_page_referrer_policy_is_same_origin(tmp_path):
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        assert c.get('/').headers['referrer-policy'] == 'same-origin'


def test_client_setup_merges_existing_config(tmp_path):
    import json
    from myclub_mcp.local import install_antigravity, install_opencode
    plugin_dir = tmp_path / 'plugins' / 'myclub'
    install_antigravity(tmp_path / 'state', port=8765, plugin_dir=plugin_dir)
    assert json.loads((plugin_dir / 'plugin.json').read_text())['name'] == 'myclub'
    agy_data = json.loads((plugin_dir / 'mcp_config.json').read_text())
    assert agy_data['mcpServers']['local']['args'] == ['-m', 'myclub_mcp.stdio_bridge', '--state-dir', str(tmp_path / 'state')]

    oc_cfg = tmp_path / 'opencode.json'
    oc_cfg.write_text(json.dumps({'mcp': {'servers': {'other': {'type': 'remote'}}}}))
    install_opencode(tmp_path / 'state', port=8766, config_path=oc_cfg)
    oc_data = json.loads(oc_cfg.read_text())
    assert 'other' in oc_data['mcp']['servers']
    assert oc_data['mcp']['servers']['myclub-local']['type'] == 'local'
    assert '--url' in oc_data['mcp']['servers']['myclub-local']['command']

    cur_cfg = tmp_path / 'cursor.json'
    from myclub_mcp.local import install_claude, install_cursor
    install_cursor(tmp_path / 'state', port=8765, config_path=cur_cfg)
    cur_data = json.loads(cur_cfg.read_text())
    assert cur_data['mcpServers']['myclub-local']['args'] == ['-m', 'myclub_mcp.stdio_bridge', '--state-dir', str(tmp_path / 'state')]

    claude_cfg = tmp_path / 'claude_desktop_config.json'
    install_claude(tmp_path / 'state', port=8765, config_path=claude_cfg)
    claude_data = json.loads(claude_cfg.read_text())
    assert claude_data['mcpServers']['myclub-local']['args'] == ['-m', 'myclub_mcp.stdio_bridge', '--state-dir', str(tmp_path / 'state')]


def test_account_shows_client_setup_buttons_in_local_mode(tmp_path):
    s = make_local(tmp_path)
    with local_client(create_app(s, adapter_factory=DemoAdapter)) as c:
        code = csrf(c.get('/local/bootstrap'))
        c.post('/local/bootstrap', data={'csrf': code, 'token': c.app.state.bootstrap.token},
               headers={'origin': s.public_url}, follow_redirects=False)
        html = c.get('/account').text
        assert '/account/setup/antigravity' in html
        assert '/account/setup/claude' in html
        assert '/account/setup/cursor' in html
        assert '/account/setup/opencode' in html


def test_ensure_server_guards_against_unnecessary_restart(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from myclub_mcp.stdio_bridge import _package_stamp, ensure_server
    from myclub_mcp.store import Store

    killed = []
    monkeypatch.setattr('myclub_mcp.stdio_bridge.os.kill', lambda pid, sig: killed.append((pid, sig)))

    def fake_get(stamp):
        return lambda url, timeout=1.0: SimpleNamespace(status_code=200, json=lambda: {'ok': True, 'stamp': stamp})

    # Matching stamp: never restarts.
    (tmp_path / 'server.pid').write_text('99999')
    monkeypatch.setattr('myclub_mcp.stdio_bridge.httpx.get', fake_get(_package_stamp()))
    ensure_server('http://127.0.0.1:8765/mcp', tmp_path)
    assert killed == []

    # Stale stamp with auto_restart=False: never restarts.
    monkeypatch.setattr('myclub_mcp.stdio_bridge.httpx.get', fake_get('old'))
    ensure_server('http://127.0.0.1:8765/mcp', tmp_path, auto_restart=False)
    assert killed == []

    # Stale stamp while an operation is executing/queued: never restarts.
    store = Store(tmp_path / 'myclub.sqlite', Fernet.generate_key().decode())
    store.db.execute(
        "INSERT INTO operations(id,user,client,request_key,member,event,target,preview,fingerprint,connection_version,created,expires,status,detail) "
        "VALUES('o1','u','c','k','m','e','yes','{}','fp',1,0,999,'executing','')"
    )
    store.close()
    ensure_server('http://127.0.0.1:8765/mcp', tmp_path)
    assert killed == []


def test_local_cli_shorthands(tmp_path, monkeypatch):
    import json
    from myclub_mcp import local
    cfg = tmp_path / 'cursor.json'
    monkeypatch.setattr(local, 'install_cursor', lambda state, port: (cfg.write_text(json.dumps({'ok': True, 'port': port})), cfg)[1])
    assert local.main(['cursor', '--port', '8766', '--state-dir', str(tmp_path)]) == 0
    assert json.loads(cfg.read_text())['port'] == 8766







