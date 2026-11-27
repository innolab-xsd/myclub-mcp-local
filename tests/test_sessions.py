from cryptography.fernet import Fernet
from myclub_mcp.sessions import SessionStore
from myclub_mcp.store import Store


def make(tmp_path, clock):
    store = Store(tmp_path / 's.sqlite', Fernet.generate_key().decode())
    return store, SessionStore(store.db, clock=clock, sliding_ttl=100)


def test_create_get_and_csrf_are_server_side(tmp_path):
    now = [1000.0]
    store, sessions = make(tmp_path, lambda: now[0])
    sess = sessions.create('user-1', 'portal', ['myclub:read'], ttl=60)
    assert sess.user == 'user-1'
    assert sess.csrf and sess.id != sess.csrf
    loaded = sessions.get(sess.id)
    assert loaded is not None and loaded.csrf == sess.csrf
    assert sessions.get('nope') is None
    store.close()


def test_expiry_and_local_sliding(tmp_path):
    now = [1000.0]
    store, sessions = make(tmp_path, lambda: now[0])
    sess = sessions.create('u', 'p', [], ttl=100)
    now[0] = 1060.0
    slid = sessions.get(sess.id)
    assert slid is not None
    assert slid.expires > 1060.0 + 99
    now[0] = 1200.0
    assert sessions.get(sess.id) is None
    store.close()


def test_delete_and_user_sessions(tmp_path):
    store, sessions = make(tmp_path, lambda: 1000.0)
    a = sessions.create('u', 'a', [], ttl=100)
    b = sessions.create('u', 'b', [], ttl=100)
    assert sessions.get(a.id) is not None
    sessions.delete(a.id)
    assert sessions.get(a.id) is None
    store.close()
