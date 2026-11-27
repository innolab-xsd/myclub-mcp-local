from cryptography.fernet import Fernet
from myclub_mcp.runtime import RuntimeConfig
from myclub_mcp.store import Store


def test_seeds_defaults_once_and_persists(tmp_path):
    key = Fernet.generate_key().decode()
    path = tmp_path / 'rt.sqlite'
    store = Store(path, key)
    first = RuntimeConfig(store, live_writes=False, preview_ttl_seconds=1800)
    assert (first.live_writes, first.preview_ttl_seconds) == (False, 1800)
    first.live_writes = True
    first.preview_ttl_seconds = 900
    store.close()

    reopened = Store(path, key)
    again = RuntimeConfig(reopened, live_writes=False, preview_ttl_seconds=600)
    assert (again.live_writes, again.preview_ttl_seconds) == (True, 900)
    reopened.close()


def test_auto_confirm_is_not_persisted(tmp_path):
    key = Fernet.generate_key().decode()
    path = tmp_path / 'rt2.sqlite'
    store = Store(path, key)
    assert RuntimeConfig(store, auto_confirm=True).auto_confirm is True
    store.close()
    reopened = Store(path, key)
    assert RuntimeConfig(reopened).auto_confirm is False
    reopened.close()
