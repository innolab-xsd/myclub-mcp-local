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


def with_runtime(service, **kwargs):
    from myclub_mcp.runtime import RuntimeConfig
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
    with_runtime(service, live_writes=True, preview_ttl_seconds=60)
    first = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'reuse'))
    service.store.db.execute("UPDATE operations SET expires=?,status='failed' WHERE id=?", (0, first['operation_id']))
    service.store.db.commit()
    second = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'reuse'))
    assert second['operation_id'] != first['operation_id']
    assert second['status'] == 'pending'
    count = service.store.db.execute("SELECT COUNT(*) AS c FROM operations WHERE request_key='reuse'").fetchone()['c']
    assert count == 1


def test_prepare_returns_unknown_result_for_unknown(rig):
    from myclub_mcp.errors import AppError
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


def test_commit_prepare_then_confirm_and_mark_detail(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    result = asyncio.run(service.commit(p, 'demo-member', 'demo-training', 'yes', 'auto-1'))
    assert result['status'] == 'succeeded'
    row = service.store.db.execute('SELECT detail FROM operations WHERE id=?', (result['operation_id'],)).fetchone()
    assert '[auto-confirmed (local dev)]' in row['detail']


def test_confirm_allows_switching_target_from_card(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    prep = asyncio.run(service.prepare(p, 'demo-member', 'demo-training', 'yes', 'switch-1'))
    assert prep['status'] == 'pending'
    confirmed = asyncio.run(service.confirm(p, prep['operation_id'], target='no'))
    assert confirmed['status'] == 'succeeded'
    assert confirmed['preview']['target'] == 'no'
    assert confirmed['observed']['attendance'] == 'no'
    # Switching again on a succeeded operation creates and confirms the opposite choice.
    switched = asyncio.run(service.confirm(p, prep['operation_id'], target='yes'))
    assert switched['status'] == 'succeeded'
    assert switched['preview']['target'] == 'yes'
    assert switched['observed']['attendance'] == 'yes'


async def test_enqueue_confirm_processes_sequentially_in_background(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    first = await service.prepare(p, 'demo-member', 'demo-training', 'yes', 'q-1')
    second = await service.prepare(p, 'demo-member', 'demo-training', 'no', 'q-2')
    r1 = await service.enqueue_confirm(p, first['operation_id'])
    r2 = await service.enqueue_confirm(p, second['operation_id'])
    assert r1['status'] == 'queued'
    assert r2['status'] == 'queued'
    for _ in range(50):
        s1 = service.result(service.operation(p, first['operation_id']))
        s2 = service.result(service.operation(p, second['operation_id']))
        if s1['status'] == 'succeeded' and s2['status'] in ('succeeded', 'failed'):
            break
        await asyncio.sleep(0.01)
    assert s1['status'] == 'succeeded'
    assert s2['status'] == 'failed'
    assert 'changed' in s2['detail']
    await service.close()


async def test_confirm_and_enqueue_pass_absence_comment(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    prep = await service.prepare(p, 'demo-member', 'demo-training', 'yes', 'reason-1')
    queued = await service.enqueue_confirm(p, prep['operation_id'], target='no', comment='Family trip')
    assert queued['status'] == 'queued'
    for _ in range(50):
        res = service.result(service.operation(p, prep['operation_id']))
        if res['status'] == 'succeeded':
            break
        await asyncio.sleep(0.01)
    assert res['status'] == 'succeeded'
    assert res['preview']['comment'] == 'Family trip'
    assert adapter.last_comment == 'Family trip'

    # Updating the reason on an already-confirmed 'no' operation also works.
    queued2 = await service.enqueue_confirm(p, prep['operation_id'], target='no', comment='Sick')
    assert queued2['status'] == 'queued'
    for _ in range(50):
        res2 = service.result(service.operation(p, queued2['operation_id']))
        if res2['status'] == 'succeeded':
            break
        await asyncio.sleep(0.01)
    assert res2['status'] == 'succeeded'
    assert adapter.last_comment == 'Sick'
    await service.close()


async def test_confirm_can_untoggle_yes_to_unanswered(rig):
    service, adapter, p = rig
    with_runtime(service, live_writes=True)
    prep = await service.prepare(p, 'demo-member', 'demo-training', 'yes', 'untoggle-1')
    confirmed = await service.confirm(p, prep['operation_id'])
    assert confirmed['observed']['attendance'] == 'yes'
    cleared = await service.confirm(p, confirmed['operation_id'], target='unanswered')
    assert cleared['status'] == 'succeeded'
    assert cleared['observed']['attendance'] == 'unanswered'
    latest = service.card_state(p, prep['operation_id'])
    assert latest['operation_id'] == cleared['operation_id']
    assert latest['observed']['attendance'] == 'unanswered'





