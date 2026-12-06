import re
import secrets
from datetime import date,timedelta
from dataclasses import replace
from cryptography.fernet import Fernet
from starlette.testclient import TestClient
from myclub_mcp.app import create_app
from myclub_mcp.auth import Settings,identity
from myclub_mcp.domain import Principal


def settings(tmp_path):
    return Settings('http://127.0.0.1:8000','','','','',Fernet.generate_key().decode(),secrets.token_urlsafe(48),tmp_path/'http.sqlite',mode='demo',demo_token=secrets.token_urlsafe(40))

def csrf(client,path='/account'):
    response=client.get(path)
    return re.search('name="csrf" value="([^"]+)"',response.text)[1]

def test_auth_discovery_and_mcp_tool_list(tmp_path):
    s=settings(tmp_path)
    with TestClient(create_app(s),base_url=s.public_url) as c:
        response=c.post('/mcp',json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'test','version':'1'}}})
        assert response.status_code==401
        assert 'resource_metadata=' in response.headers['www-authenticate']
        meta=c.get('/.well-known/oauth-protected-resource/mcp').json()
        assert meta['resource']==s.resource
        assert meta['authorization_servers']==[s.public_url+'/'] or meta['authorization_servers']==[s.public_url]
        headers={'Authorization':'Bearer '+s.demo_token,'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-06-18'}
        result=c.post('/mcp',headers=headers,json={'jsonrpc':'2.0','id':2,'method':'tools/list'})
        assert result.status_code==200,result.text
        tools=result.json()['result']['tools']
        model_names={t['name'] for t in tools if (t.get('_meta') or {}).get('ui',{}).get('visibility')!=['app']}
        assert 'prepare_attendance_change' in model_names
        assert not any('commit' in n or 'confirm' in n for n in model_names)
        prep=next(t for t in tools if t['name']=='prepare_attendance_change')
        assert prep['_meta']['ui']['resourceUri']=='ui://myclub/confirm-attendance.html'
        app_confirm=next(t for t in tools if t['name']=='confirm_attendance_from_app')
        assert app_confirm['_meta']['ui']['visibility']==['app']


def test_portal_csrf_confirm_owner_and_escape(tmp_path):
    s=settings(tmp_path)
    app=create_app(s)
    p=Principal(identity('demo','demo-user'),'demo-client',frozenset({'myclub:read','myclub:write'}))
    with TestClient(app,base_url=s.public_url) as c:
        assert c.get('/account',follow_redirects=False).status_code==303
        c.get('/auth/login')
        token=csrf(c)
        assert c.post('/account/connect',data={'csrf':token},headers={'Origin':'https://evil.example'}).status_code!=303
        assert app.state.service.store.connection(p.user_id) is None
        c.post('/account/connect',data={'csrf':token},headers={'Origin':s.public_url})
        op=c.portal.call(app.state.service.prepare,p,'demo-member','demo-training','yes','r1')
        path='/operations/'+op['operation_id']
        anonymous=TestClient(app,base_url=s.public_url)
        assert anonymous.get(path,follow_redirects=False).status_code==303
        response=c.get(path)
        assert 'Demo Child' in response.text
        assert response.headers['cache-control']=='no-store'
        assert 'frame-ancestors' in response.headers['content-security-policy']
        c.post(path+'/confirm',data={'csrf':'wrong'},headers={'Origin':s.public_url})
        assert app.state.service.adapter.submissions==0
        response=c.post(path+'/confirm',data={'csrf':token},headers={'Origin':s.public_url})
        assert 'succeeded' in response.text
        assert app.state.service.adapter.submissions==1
        c.post(path+'/confirm',data={'csrf':token},headers={'Origin':s.public_url})
        assert app.state.service.adapter.submissions==1
        # Upstream names/venues are untrusted HTML, including in status/confirmation views.
        app.state.service.store.db.execute("UPDATE operations SET preview=? WHERE id=?",('{"location":"<script>alert(1)</script>"}',op['operation_id']))
        assert '<script>alert(1)</script>' not in c.get(path).text
        assert '&lt;script&gt;' in c.get(path).text


def test_demo_refuses_public_url_and_live_writes(tmp_path):
    import pytest
    s=settings(tmp_path)
    for bad in [replace(s,public_url='https://public.example'),replace(s,live_writes=True),replace(s,demo_token='short')]:
        with pytest.raises(ValueError): create_app(bad)


async def test_official_sdk_roundtrip(tmp_path):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    s=settings(tmp_path)
    app=create_app(s)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=s.public_url,headers={'Authorization':'Bearer '+s.demo_token}) as http:
            async with streamable_http_client(s.resource,http_client=http) as (read,write,_):
                async with ClientSession(read,write) as session:
                    initialized=await session.initialize()
                    assert initialized.serverInfo.name=='PPJ myClub'
                    names={t.name for t in (await session.list_tools()).tools}
                    assert 'list_events' in names
                    result=await session.call_tool('get_connection_status',{})
                    assert not result.isError
                    assert __import__('json').loads(result.content[0].text)['mode']=='demo'
                    result=await session.call_tool('list_members',{})
                    assert result.isError  # no connected session yet
                    store=app.state.service.store
                    user=identity('demo','demo-user')
                    store.save_state(user,{'demo':True})
                    result=await session.call_tool('list_members',{})
                    assert not result.isError
                    details=await session.call_tool('get_event_details',{'member_id':'demo-member','event_id':'demo-training'})
                    assert not details.isError
                    assert __import__('json').loads(details.content[0].text)['venue_address']=='DEMO field'
                    op=await session.call_tool('prepare_attendance_change',{'member_id':'demo-member','event_id':'demo-training','target':'yes','request_key':'sdk'})
                    assert not op.isError
                    prepared=__import__('json').loads(op.content[0].text)
                    assert prepared['status']=='pending'
                    assert app.state.service.adapter.submissions==0
                    res=await session.read_resource('ui://myclub/confirm-attendance.html')
                    assert res.contents[0].mimeType=='text/html;profile=mcp-app'
                    assert 'confirm_attendance_from_app' in res.contents[0].text
                    confirmed=await session.call_tool('confirm_attendance_from_app',{'operation_id':prepared['operation_id'],'target':'no'})
                    assert not confirmed.isError
                    confirmed_json=__import__('json').loads(confirmed.content[0].text)
                    assert confirmed_json['status'] in ('queued','succeeded')
                    for _ in range(50):
                        polled=await session.call_tool('get_operation_status',{'operation_id':prepared['operation_id']})
                        polled_json=__import__('json').loads(polled.content[0].text)
                        if polled_json['status']=='succeeded':
                            break
                        await __import__('asyncio').sleep(0.01)
                    assert polled_json['status']=='succeeded'
                    assert polled_json['observed']['attendance']=='no'
                    assert app.state.service.adapter.submissions==1
