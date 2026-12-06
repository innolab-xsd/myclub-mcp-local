from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
from dataclasses import asdict
from typing import Callable

from .domain import ClubAdapter, DomainError, Event, Principal, checked_range, utc_now
from .errors import AppError
from .store import Store


class Service:
    def __init__(self, store: Store, adapter: ClubAdapter, base_url: str, *, clock: Callable = utc_now, ttl: int = 600, runtime=None):
        self.store, self.adapter, self.base_url = store, adapter, base_url.rstrip('/')
        self.clock, self.ttl, self.runtime = clock, ttl, runtime
        self.locks: dict[str, asyncio.Lock] = {}
        self.queues: dict[str, asyncio.Queue[tuple[Principal, str]]] = {}
        self.workers: dict[str, asyncio.Task] = {}

    def _ttl(self) -> int:
        return self.runtime.preview_ttl_seconds if self.runtime is not None else self.ttl

    def _writes_enabled(self) -> bool:
        return self.runtime.live_writes if self.runtime is not None else bool(getattr(self.adapter, 'live_writes', True))

    def lock(self, user: str) -> asyncio.Lock:
        return self.locks.setdefault(user, asyncio.Lock())

    def authorize(self, p: Principal, scope: str):
        p.require(scope)
        if not self.store.allowed(p.user_id, p.client_id):
            raise DomainError("This client's authorization was revoked.")

    async def members(self, p: Principal):
        self.authorize(p, 'myclub:read')
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            return [asdict(m) for m in await self.adapter.members(p.user_id)]

    async def events(self, p: Principal, member: str, start: str, end: str):
        self.authorize(p, 'myclub:read')
        first, last = checked_range(start, end)
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            events = [asdict(e) for e in await self.adapter.events(p.user_id, member, first, last)]
            complete = getattr(self.adapter, 'listing_complete', False)
            warnings = list(getattr(self.adapter, 'listing_warnings', []))
            return {'events': events, 'complete': complete, 'warnings': warnings,
                    'notice': None if complete else 'Partial/experimental listing: the full schedule could not be verified. Do not describe this as complete.'}

    async def event_details(self, p: Principal, member: str, event_id: str):
        self.authorize(p, 'myclub:read')
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            return await self.adapter.event_details(p.user_id, member, event_id)

    def operation(self, p: Principal, operation_id: str, *, owner_only: bool = False):
        row = self.store.db.execute("SELECT * FROM operations WHERE id=? AND user=?", (operation_id, p.user_id)).fetchone()
        if not row or (not owner_only and row['client'] != p.client_id):
            raise DomainError("Operation not found.")
        return row

    def result(self, row):
        now = self.clock()
        return {'operation_id': row['id'], 'status': row['status'], 'detail': row['detail'],
                'preview': json.loads(row['preview']), 'expires_at': row['expires'],
                'seconds_remaining': max(0, int(row['expires'] - now)),
                'observed': json.loads(row['observed']) if row['observed'] else None}

    async def prepare(self, p: Principal, member: str, event_id: str, target: str, request_key: str):
        self.authorize(p, 'myclub:write')
        if target not in ('yes','no','unanswered') or not 1 <= len(request_key) <= 128:
            raise DomainError("Target must be yes/no/unanswered and request_key must contain 1–128 characters.")
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:write')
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
            members = await self.adapter.members(p.user_id)
            member_names = [m.name for m in members if m.id == member]
            if len(member_names) != 1:
                raise DomainError('Member could not be uniquely verified.')
            if not self._writes_enabled():
                raise AppError('WRITES_DISABLED', 'Live writes are disabled pending PPJ adapter acceptance.',
                               next='Enable writes in /account or ask the operator.')
            event = await self.adapter.event(p.user_id,member,event_id)
            self._identity(event,member,event_id)
            if not event.registration_open and event.attendance != target:
                raise DomainError("Registration is closed or the attendance controls are unavailable.")
            connection = self.store.connection(p.user_id)
            if not connection:
                raise DomainError("Connect myClub first.")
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

    def with_url(self,row):
        result = self.result(row)
        if row['status']=='pending':
            # This URL is an identifier, not a bearer credential; OIDC owner login is required.
            result['confirmation_url'] = f"{self.base_url}/operations/{row['id']}"
        return result

    @staticmethod
    def _identity(event: Event,member: str,eid: str):
        if event.member_id != member or event.id != eid:
            raise DomainError("myClub returned a different member or event. No change made.")

    async def confirm(self, p: Principal, oid: str, *, target: str | None = None, comment: str | None = None):
        p.require('myclub:write')
        if target is not None and target not in ('yes', 'no', 'unanswered'):
            raise DomainError("Target must be yes/no/unanswered.")
        clean_comment = comment.strip()[:500] if isinstance(comment, str) and comment.strip() else None
        if target is not None:
            row = self.operation(p, oid, owner_only=True)
            if row['status'] == 'succeeded' and (row['target'] != target or (target == 'no' and clean_comment)):
                suffix = f"{target}:{secrets.token_hex(4)}" if row['target'] == target else target
                new_op = await self.prepare(p, row['member'], row['event'], target, f"{row['request_key']}:{suffix}"[:128])
                oid = new_op['operation_id']
                if new_op['status'] != 'pending':
                    if not (target == 'no' and clean_comment):
                        return new_op
                    self.store.db.execute("UPDATE operations SET status='pending', detail='Updating absence reason.' WHERE id=?", (oid,))
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:write')
            row = self.operation(p,oid,owner_only=True)
            if row['status'] not in ('pending', 'queued'):
                return self.result(row)
            preview = json.loads(row['preview'])
            if (target is not None and row['target'] != target) or clean_comment is not None:
                new_target = target or row['target']
                preview['target'] = new_target
                if clean_comment is not None:
                    preview['comment'] = clean_comment
                self.store.db.execute("UPDATE operations SET target=?, preview=? WHERE id=?", (new_target, json.dumps(preview), oid))
                row = self.operation(p, oid, owner_only=True)
                if preview.get('attendance') == new_target and not (new_target == 'no' and clean_comment):
                    return self._finish(oid, 'succeeded', 'Already in the requested state; no change made.')
            if not self.store.allowed(row['user'],row['client']):
                return self._finish(oid,'failed','The requesting client was revoked.')
            if self.clock() >= row['expires']:
                return self._finish(oid,'failed','Confirmation expired. Request a fresh preview.')
            connection = self.store.connection(p.user_id)
            if not connection or connection['version'] != row['connection_version']:
                return self._finish(oid,'failed','myClub connection changed. Request a fresh preview.')
            if self.store.db.execute("SELECT 1 FROM operations WHERE user=? AND status IN ('unknown','executing')",(p.user_id,)).fetchone():
                raise DomainError("Resolve the previous unknown operation first.")
            try:
                current = await self.adapter.event(p.user_id,row['member'],row['event'])
                self._identity(current,row['member'],row['event'])
            except Exception:
                return self._finish(oid,'failed','Could not verify the member and event before submission. Nothing submitted.')
            if current.fingerprint() != row['fingerprint']:
                return self._finish(oid,'failed','Event details or attendance changed. Request a fresh preview.')
            if not current.registration_open:
                return self._finish(oid,'failed','Registration is no longer open.')
            if self.clock() >= row['expires']:
                return self._finish(oid,'failed','Confirmation expired during validation. Nothing submitted.')
            # Compare-and-swap persists before any click; the partial unique index serializes writes.
            try:
                changed = self.store.db.execute("UPDATE operations SET status='executing' WHERE id=? AND status IN ('pending','queued')",(oid,)).rowcount
            except sqlite3.IntegrityError as exc:
                raise DomainError("Another operation is executing.") from exc
            if not changed:
                return self.result(self.operation(p,oid,owner_only=True))
            try:
                saved_comment = json.loads(row['preview']).get('comment')
                kwargs = {'comment': saved_comment} if saved_comment else {}
                await self.adapter.submit(p.user_id,row['member'],row['event'],row['target'],current,**kwargs)
                observed = await self.adapter.verify(p.user_id,row['member'],row['event'])
                self._identity(observed,row['member'],row['event'])
                stable_fields = ('name', 'starts_at', 'ends_at', 'location', 'deadline')
                if observed.attendance == row['target'] and all(getattr(observed, field) == getattr(current, field) for field in stable_fields):
                    return self._finish(oid,'succeeded','Completed and verified after reloading myClub.',observed)
                return self._finish(oid,'unknown','Submission returned, but the requested state was not verified. No automatic retry.',observed)
            except Exception:
                # A timeout may occur after upstream accepted the mutation. Do not label it failed.
                return self._finish(oid,'unknown','Submission may have reached myClub. Read-only reconciliation required; no automatic retry.')

    def _finish(self,oid,status,detail,observed: Event | None=None):
        self.store.db.execute("UPDATE operations SET status=?,detail=?,observed=? WHERE id=?",(status,detail,json.dumps(asdict(observed)) if observed else None,oid))
        return self.result(self.store.db.execute("SELECT * FROM operations WHERE id=?",(oid,)).fetchone())

    async def commit(self, p: Principal, member: str, event_id: str, target: str, request_key: str):
        """Local-dev only: prepare and immediately confirm, reusing confirm's safety checks."""
        result = await self.prepare(p, member, event_id, target, request_key)
        if result['status'] != 'pending':
            return result
        await self.confirm(p, result['operation_id'])
        self.store.db.execute("UPDATE operations SET detail=detail||' [auto-confirmed (local dev)]' WHERE id=?",
                              (result['operation_id'],))
        self.store.db.commit()
        return self.result(self.operation(p, result['operation_id'], owner_only=True))

    async def refresh(self, p: Principal, oid: str):
        """App-only: fetch live attendance from myClub for an existing operation."""
        self.authorize(p, 'myclub:read')
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            row = self.operation(p, oid, owner_only=True)
            event = await self.adapter.event(p.user_id, row['member'], row['event'])
            self._identity(event, row['member'], row['event'])
            res = self.result(row)
            res['observed'] = asdict(event)
            return res

    def card_state(self, p: Principal, oid: str):
        """App-only: return the latest persisted operation for this event from SQLite."""
        self.authorize(p, 'myclub:read')
        row = self.operation(p, oid, owner_only=True)
        latest = self.store.db.execute(
            "SELECT * FROM operations WHERE user=? AND member=? AND event=? ORDER BY created DESC LIMIT 1",
            (p.user_id, row['member'], row['event']),
        ).fetchone()
        return self.result(latest or row)

    async def enqueue_confirm(self, p: Principal, oid: str, *, target: str | None = None, comment: str | None = None):
        """Mark an operation queued and process it on the user's background worker."""
        p.require('myclub:write')
        self.authorize(p, 'myclub:write')
        if target is not None and target not in ('yes', 'no', 'unanswered'):
            raise DomainError("Target must be yes/no/unanswered.")
        clean_comment = comment.strip()[:500] if isinstance(comment, str) and comment.strip() else None
        row = self.operation(p, oid, owner_only=True)
        if row['status'] == 'succeeded' and (
            (target is not None and row['target'] != target)
            or ((target or row['target']) == 'no' and clean_comment)
        ):
            new_target = target or row['target']
            suffix = f"{new_target}:{secrets.token_hex(4)}" if row['target'] == new_target else new_target
            new_op = await self.prepare(p, row['member'], row['event'], new_target, f"{row['request_key']}:{suffix}"[:128])
            oid = new_op['operation_id']
            if new_op['status'] != 'pending':
                if not (new_target == 'no' and clean_comment):
                    return new_op
                self.store.db.execute("UPDATE operations SET status='pending', detail='Updating absence reason.' WHERE id=?", (oid,))
            row = self.operation(p, oid, owner_only=True)
        if row['status'] != 'pending':
            return self.result(row)
        if self.store.db.execute("SELECT 1 FROM operations WHERE user=? AND status='unknown'", (p.user_id,)).fetchone():
            raise AppError('UNKNOWN_RESULT', 'An earlier operation has an unknown result.', next='Call reconcile_operation before confirming another change.')
        if self.clock() >= row['expires']:
            return self._finish(oid, 'failed', 'Confirmation expired. Request a fresh preview.')
        if (target is not None and row['target'] != target) or clean_comment is not None:
            new_target = target or row['target']
            preview = json.loads(row['preview'])
            preview['target'] = new_target
            if clean_comment is not None:
                preview['comment'] = clean_comment
            self.store.db.execute("UPDATE operations SET target=?, preview=? WHERE id=?", (new_target, json.dumps(preview), oid))
            if preview.get('attendance') == new_target and not (new_target == 'no' and clean_comment):
                return self._finish(oid, 'succeeded', 'Already in the requested state; no change made.')
        self.store.db.execute("UPDATE operations SET status='queued', detail='Queued for myClub update…' WHERE id=? AND status='pending'", (oid,))
        queue = self.queues.setdefault(p.user_id, asyncio.Queue())
        await queue.put((p, oid))
        worker = self.workers.get(p.user_id)
        if worker is None or worker.done():
            self.workers[p.user_id] = asyncio.create_task(self._run_queue(p.user_id))
        return self.result(self.operation(p, oid, owner_only=True))

    async def _run_queue(self, user_id: str) -> None:
        queue = self.queues[user_id]
        while not queue.empty():
            p, oid = await queue.get()
            try:
                if self.store.db.execute("SELECT 1 FROM operations WHERE user=? AND status='unknown'", (user_id,)).fetchone():
                    row = self.operation(p, oid, owner_only=True)
                    if row['status'] == 'queued':
                        self._finish(oid, 'failed', 'Stopped queue because an earlier operation has an unknown result.')
                    continue
                await self.confirm(p, oid)
            except Exception as exc:
                try:
                    row = self.operation(p, oid, owner_only=True)
                    if row['status'] == 'queued':
                        self._finish(oid, 'failed', str(exc) or 'Background confirmation failed.')
                except Exception:
                    pass
            finally:
                queue.task_done()

    async def close(self) -> None:
        for task in list(self.workers.values()):
            if not task.done():
                task.cancel()
        for task in list(self.workers.values()):
            try:
                await task
            except BaseException:
                pass
        self.workers.clear()
        self.queues.clear()

    async def reconcile(self,p: Principal,oid: str):
        self.authorize(p,'myclub:read')
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            row=self.operation(p,oid)
            if row['status'] != 'unknown':
                return self.result(row)
            observed=await self.adapter.verify(p.user_id,row['member'],row['event'])
            self._identity(observed,row['member'],row['event'])
            if observed.attendance==row['target']:
                return self._finish(oid,'succeeded','Requested state is now verified; no additional submission made.',observed)
            # Conservative: an upstream delayed mutation cannot be disproved by one read.
            self.store.db.execute("UPDATE operations SET observed=? WHERE id=?",(json.dumps(asdict(observed)),oid))
            return self.result(self.operation(p,oid))

    async def disconnect(self,p: Principal):
        self.authorize(p,'myclub:read')
        async with self.lock(p.user_id):
            self.authorize(p, 'myclub:read')
            await self.adapter.disconnect(p.user_id)
            self.store.drop_state(p.user_id)
            return {'connected':False}
