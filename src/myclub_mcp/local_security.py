"""Loopback-only access and one-time browser bootstrap for local validation.

This is not OAuth and must never be used as a hosted authentication substitute.
"""
from __future__ import annotations
import hashlib
import ipaddress
import secrets
import time
from urllib.parse import urlsplit
from starlette.responses import PlainTextResponse


class LocalBoundary:
    def __init__(self,app,origin: str):
        self.app,self.origin=app,origin.rstrip('/')
        self.host=urlsplit(origin).netloc

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        headers=dict(scope.get('headers',[]))
        peer=(scope.get('client') or ('',0))[0]
        try: local=ipaddress.ip_address(peer).is_loopback
        except ValueError: local=False
        host=headers.get(b'host',b'').decode('latin1')
        origin=headers.get(b'origin')
        forwarded=any(k in headers for k in (b'forwarded',b'x-forwarded-for',b'x-forwarded-host',b'x-forwarded-proto'))
        cross_site=headers.get(b'sec-fetch-site')==b'cross-site'
        if not local or host!=self.host or forwarded or cross_site or (origin is not None and origin.decode('latin1')!=self.origin):
            return await PlainTextResponse('Local access only. Use the configured loopback address directly.',status_code=403)(scope,receive,send)
        return await self.app(scope,receive,send)


class Bootstrap:
    def __init__(self,ttl: int=600):
        self.token=secrets.token_urlsafe(48)
        self.digest=hashlib.sha256(self.token.encode()).digest()
        self.expires=time.time()+ttl
        self.consumed=False

    def consume(self,value: str) -> bool:
        if self.consumed or time.time()>=self.expires:
            return False
        if not secrets.compare_digest(hashlib.sha256(value.encode()).digest(),self.digest):
            return False
        self.consumed=True
        self.token=''
        return True
