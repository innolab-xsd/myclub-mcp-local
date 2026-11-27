from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.provider import AccessToken

from .domain import DomainError, Principal


@dataclass(frozen=True)
class Settings:
    public_url: str
    issuer: str
    jwks_url: str
    web_client_id: str
    web_client_secret: str
    encryption_key: str
    session_secret: str
    db_path: Path = Path('data/myclub.sqlite')
    mode: str = 'live'
    live_writes: bool = False
    demo_token: str = ''
    invite_subjects: frozenset[str] = frozenset()
    local_token: str = ''
    local_headed_login: bool = True
    auto_confirm: bool = False

    @property
    def resource(self): return self.public_url.rstrip('/')+'/mcp'

    @classmethod
    def from_env(cls):
        return cls(public_url=os.environ.get('PUBLIC_URL','http://127.0.0.1:8000'),
            issuer=os.environ.get('OAUTH_ISSUER',''),jwks_url=os.environ.get('OAUTH_JWKS_URL',''),
            web_client_id=os.environ.get('OIDC_WEB_CLIENT_ID',''),web_client_secret=os.environ.get('OIDC_WEB_CLIENT_SECRET',''),
            encryption_key=os.environ.get('STATE_ENCRYPTION_KEY',''),session_secret=os.environ.get('SESSION_SECRET',''),
            db_path=Path(os.environ.get('DB_PATH','data/myclub.sqlite')),mode=os.environ.get('APP_MODE','live'),
            live_writes=os.environ.get('LIVE_WRITES_ENABLED','false').lower()=='true',demo_token=os.environ.get('DEMO_TOKEN',''),
            invite_subjects=frozenset(s.strip() for s in os.environ.get('INVITE_SUBJECTS','').split(',') if s.strip()),
            local_token=os.environ.get('MYCLUB_MCP_TOKEN',''),
            local_headed_login=os.environ.get('LOCAL_HEADED_LOGIN','true').lower()=='true',
            auto_confirm=os.environ.get('LOCAL_AUTO_CONFIRM','false').lower()=='true')

    def validate(self):
        if self.mode not in {'live','demo','local'}: raise ValueError('APP_MODE must be live, demo or local')
        parsed=urlsplit(self.public_url)
        if parsed.path not in ('','/') or parsed.query or parsed.fragment: raise ValueError('PUBLIC_URL must be an origin')
        if len(self.session_secret)<32: raise ValueError('SESSION_SECRET must contain at least 32 random characters')
        if not self.encryption_key: raise ValueError('STATE_ENCRYPTION_KEY is required')
        if self.mode=='local':
            if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or parsed.username or parsed.password or not parsed.port:
                raise ValueError('Local mode requires PUBLIC_URL=http://127.0.0.1:PORT')
            if len(self.local_token)<32:
                raise ValueError('Local mode requires a random MYCLUB_MCP_TOKEN of at least 32 characters')
        elif self.mode=='demo':
            if parsed.hostname not in {'127.0.0.1','localhost','::1'} or len(self.demo_token)<32:
                raise ValueError('Demo requires a loopback PUBLIC_URL and random DEMO_TOKEN of at least 32 characters')
            if self.live_writes: raise ValueError('Demo cannot enable live writes')
        else:
            for value in (self.public_url,self.issuer,self.jwks_url):
                if urlsplit(value).scheme!='https': raise ValueError('Live URLs must use HTTPS')
            if not self.web_client_id or not self.web_client_secret or not self.invite_subjects:
                raise ValueError('Live mode requires an OIDC web client and explicit INVITE_SUBJECTS')
        if self.auto_confirm and (self.mode != 'local' or not self.live_writes):
            raise ValueError('LOCAL_AUTO_CONFIRM requires local mode with LIVE_WRITES_ENABLED=true')


def identity(issuer: str,subject: str) -> str:
    return hashlib.sha256((issuer+'\0'+subject).encode()).hexdigest()


class Verifier:
    def __init__(self,settings: Settings,store,*,runtime=None):
        self.settings,self.store,self.runtime=settings,store,runtime
        self.jwks=jwt.PyJWKClient(settings.jwks_url,cache_keys=True,timeout=5) if settings.mode=='live' else None

    async def verify_token(self,token: str) -> AccessToken | None:
        s=self.settings
        if s.mode=='local':
            if not secrets.compare_digest(token,s.local_token): return None
            user=identity('local','local-owner')
            if not self.store.allowed(user,'opencode-local'): return None
            writes = self.runtime.live_writes if self.runtime is not None else s.live_writes
            scopes=['myclub:read']+(['myclub:write'] if writes else [])
            return AccessToken(token=token,client_id='opencode-local',subject=user,scopes=scopes,resource=s.resource)
        if s.mode=='demo':
            if not secrets.compare_digest(token,s.demo_token): return None
            user=identity('demo','demo-user')
            if not self.store.allowed(user,'demo-client'): return None
            return AccessToken(token=token,client_id='demo-client',subject=user,scopes=['myclub:read','myclub:write'],resource=s.resource)
        try:
            key=await asyncio.to_thread(self.jwks.get_signing_key_from_jwt,token)
            claims=jwt.decode(token,key.key,algorithms=['RS256'],audience=s.resource,issuer=s.issuer,
                options={'require':['exp','iat','iss','aud','sub']},leeway=15)
            subject=claims['sub']
            client=claims.get('client_id') or claims.get('azp')
            if not isinstance(subject,str) or subject not in s.invite_subjects or not isinstance(client,str) or not client:
                return None
            scope=claims.get('scope','')
            if not isinstance(scope,str): return None
            user=identity(s.issuer,subject)
            if not self.store.allowed(user,client): return None
            return AccessToken(token=token,client_id=client,subject=user,scopes=scope.split(),expires_at=int(claims['exp']),resource=s.resource)
        except (jwt.PyJWTError,ValueError,TypeError,KeyError):
            return None


def principal(token: AccessToken | None) -> Principal:
    if token is None or not token.subject: raise DomainError('Authentication required.')
    return Principal(token.subject,token.client_id,frozenset(token.scopes))
