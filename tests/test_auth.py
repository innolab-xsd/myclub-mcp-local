from dataclasses import replace
from types import SimpleNamespace
import secrets
import time
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from myclub_mcp.auth import Settings,Verifier,identity
from myclub_mcp.store import Store

@pytest.fixture
def auth_rig(tmp_path):
    s=Settings('https://assistant.example','https://issuer.example','https://issuer.example/jwks','portal','secret',Fernet.generate_key().decode(),secrets.token_urlsafe(48),tmp_path/'auth.sqlite',invite_subjects=frozenset({'alice'}))
    store=Store(s.db_path,s.encryption_key)
    verifier=Verifier(s,store)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    verifier.jwks=SimpleNamespace(get_signing_key_from_jwt=lambda t:SimpleNamespace(key=key.public_key()))
    claims={'sub':'alice','iss':s.issuer,'aud':s.resource,'iat':int(time.time()),'exp':int(time.time())+300,'client_id':'claude','scope':'myclub:read myclub:write'}
    yield s,store,verifier,key,claims
    store.close()

async def test_valid_jwt_and_revocation(auth_rig):
    s,store,v,key,claims=auth_rig
    token=jwt.encode(claims,key,algorithm='RS256')
    verified=await v.verify_token(token)
    assert verified.subject==identity(s.issuer,'alice')
    assert verified.scopes==['myclub:read','myclub:write']
    store.revoke(verified.subject,'claude')
    assert await v.verify_token(token) is None

@pytest.mark.parametrize('patch',[{'aud':'https://other.example/mcp'},{'iss':'https://evil.example'},{'exp':int(time.time())-60},{'sub':'uninvited'},{'client_id':''},{'scope':['myclub:read']}])
async def test_bad_claims(auth_rig,patch):
    s,store,v,key,claims=auth_rig
    claims.update(patch)
    assert await v.verify_token(jwt.encode(claims,key,algorithm='RS256')) is None

async def test_missing_sub_and_wrong_signature(auth_rig):
    s,store,v,key,claims=auth_rig
    bad=dict(claims);bad.pop('sub')
    assert await v.verify_token(jwt.encode(bad,key,algorithm='RS256')) is None
    other=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    assert await v.verify_token(jwt.encode(claims,other,algorithm='RS256')) is None
