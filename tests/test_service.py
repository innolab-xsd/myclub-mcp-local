import asyncio
from dataclasses import replace
import pytest
from myclub_mcp.domain import DomainError, Principal

async def prepared(rig,key='r1'):
    s,a,p=rig
    return await s.prepare(p,'demo-member','demo-training','yes',key)

async def test_success_verified_and_exactly_once(rig):
    s,a,p=rig
    op=await prepared(rig)
    assert op['status']=='pending'
    assert op['preview']['member_name']=='Demo Child'
    assert 'confirmation_url' in op
    assert a.submissions==0
    results=await asyncio.gather(s.confirm(p,op['operation_id']),s.confirm(p,op['operation_id']))
    assert all(r['status']=='succeeded' for r in results)
    assert a.submissions==1
    assert (await prepared(rig))['operation_id']==op['operation_id']
    assert (await s.prepare(p,'demo-member','demo-training','yes','r2'))['status']=='succeeded'
    assert a.submissions==1

async def test_readonly_and_cross_owner_and_client(rig):
    s,a,p=rig
    ro=replace(p,scopes=frozenset({'myclub:read'}))
    with pytest.raises(DomainError): await s.prepare(ro,'demo-member','demo-training','yes','x')
    op=await prepared(rig)
    with pytest.raises(DomainError): s.operation(replace(p,user_id='bob'),op['operation_id'])
    with pytest.raises(DomainError): s.operation(replace(p,client_id='chatgpt'),op['operation_id'])
    with pytest.raises(DomainError): await s.confirm(replace(p,user_id='bob'),op['operation_id'])
    assert a.submissions==0

@pytest.mark.parametrize('field,value',[('location','Different field'),('member_id','other'),('starts_at','2030-01-01T01:00:00+02:00'),('attendance','no'),('registration_open',False)])
async def test_changed_target_fails_closed(rig,field,value):
    s,a,p=rig
    op=await prepared(rig)
    a.data[p.user_id]=replace(a.data[p.user_id],**{field:value})
    assert (await s.confirm(p,op['operation_id']))['status']=='failed'
    assert a.submissions==0

async def test_expiry_reconnection_revocation(rig):
    s,a,p=rig
    op=await prepared(rig)
    s.clock=lambda:op['expires_at']+1
    assert (await s.confirm(p,op['operation_id']))['status']=='failed'
    s.clock=lambda:0
    op=await prepared(rig,'new')
    s.store.save_state(p.user_id,{'demo':True})
    assert (await s.confirm(p,op['operation_id']))['status']=='failed'
    op=await prepared(rig,'third')
    s.store.revoke(p.user_id,p.client_id)
    with pytest.raises(DomainError): await s.confirm(p,op['operation_id'])
    assert a.submissions==0

async def test_key_collision_rejected(rig):
    s,a,p=rig
    await prepared(rig)
    with pytest.raises(DomainError): await s.prepare(p,'demo-member','demo-training','no','r1')

async def test_timeout_after_write_is_unknown_and_never_retried(rig):
    s,a,p=rig
    op=await prepared(rig)
    submit=a.submit
    async def ambiguous(*args):
        await submit(*args)
        raise TimeoutError('not exposed')
    a.submit=ambiguous
    result=await s.confirm(p,op['operation_id'])
    assert result['status']=='unknown'
    await s.confirm(p,op['operation_id'])
    assert a.submissions==1
    with pytest.raises(DomainError): await s.prepare(p,'demo-member','demo-training','no','next')
    result=await s.reconcile(p,op['operation_id'])
    assert result['status']=='succeeded'
    assert a.submissions==1

async def test_unknown_with_old_state_remains_blocked(rig):
    s,a,p=rig
    op=await prepared(rig)
    async def timeout(*args): raise TimeoutError()
    a.submit=timeout
    assert (await s.confirm(p,op['operation_id']))['status']=='unknown'
    assert (await s.reconcile(p,op['operation_id']))['status']=='unknown'
    with pytest.raises(DomainError): await s.prepare(p,'demo-member','demo-training','no','next')

async def test_connection_data_encrypted_and_scoped(rig):
    s,a,p=rig
    assert b'demo' not in s.store.connection('alice')['state']
    assert s.store.connection('bob') is None
    await s.disconnect(p)
    assert s.store.connection('alice') is None

async def test_range_validation(rig):
    s,a,p=rig
    for start,end in [('bad','2026-11-30'),('2026-11-30','2026-11-01'),('2026-11-01','2026-12-31')]:
        with pytest.raises(DomainError): await s.events(p,'demo-member',start,end)

async def test_serial_writes(rig):
    s,a,p=rig
    first=await prepared(rig)
    second=await s.prepare(p,'demo-member','demo-training','no','different')
    results=await asyncio.gather(s.confirm(p,first['operation_id']),s.confirm(p,second['operation_id']))
    assert [r['status'] for r in results]==['succeeded','failed']
    assert a.submissions==1
