import secrets
import pytest
from cryptography.fernet import Fernet
from myclub_mcp.adapters import DemoAdapter
from myclub_mcp.domain import Principal
from myclub_mcp.service import Service
from myclub_mcp.store import Store

@pytest.fixture
def rig(tmp_path):
    store=Store(tmp_path/'test.sqlite',Fernet.generate_key().decode())
    adapter=DemoAdapter(store)
    service=Service(store,adapter,'https://assistant.example')
    p=Principal('alice','claude',frozenset({'myclub:read','myclub:write'}))
    store.save_state('alice',{'demo':True})
    yield service,adapter,p
    store.close()
