"""Credential store: key in secret.key or in the OS keyring."""
import sys
import types

import pytest

from tradinglib import ksplib


@pytest.fixture
def ring(monkeypatch, tmp_path):
    """Empty data folder plus an in-memory keyring; the real one is never touched."""
    monkeypatch.setenv('TradingDB', str(tmp_path))
    store = {}
    fake = types.ModuleType('keyring')
    fake.set_password = lambda service, user, pw: store.__setitem__((service, user), pw)
    fake.get_password = lambda service, user: store.get((service, user))
    fake.delete_password = lambda service, user: store.pop((service, user))
    monkeypatch.setitem(sys.modules, 'keyring', fake)
    return store


def test_keyring_round_trip(ring, tmp_path):
    ksplib.Ksp().add_ksp('fmp', 'dummy', '', '')
    key = (tmp_path / 'secret.key').read_bytes()

    assert ksplib.main(['/to_keyring']) == 0
    assert (tmp_path / 'secret.key').read_bytes() == ksplib.KEYRING_MARKER
    assert ksplib.Ksp().get_ksp('fmp')['user'] == 'dummy'

    assert ksplib.main(['/to_file']) == 0
    assert (tmp_path / 'secret.key').read_bytes() == key and not ring
    assert ksplib.Ksp().get_ksp('fmp')['user'] == 'dummy'


def test_secret_key_stays_when_the_keyring_loses_the_key(ring, tmp_path, monkeypatch):
    ksplib.Ksp().add_ksp('fmp', 'dummy', '', '')
    key = (tmp_path / 'secret.key').read_bytes()
    monkeypatch.setattr(sys.modules['keyring'], 'get_password', lambda service, user: None)
    with pytest.raises(RuntimeError):
        ksplib.Ksp().key_to_keyring()
    assert (tmp_path / 'secret.key').read_bytes() == key


def test_missing_key_is_reported_and_not_replaced(ring, tmp_path):
    ksplib.Ksp().add_ksp('fmp', 'dummy', '', '')
    (tmp_path / 'secret.key').unlink()
    with pytest.raises(RuntimeError, match='secret.key'):
        ksplib.Ksp()
    assert not (tmp_path / 'secret.key').exists()
