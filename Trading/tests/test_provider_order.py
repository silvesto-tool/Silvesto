"""Data provider priority list: first usable provider serves everything."""
import pytest

import tradinglib.providers as prov


class _Fake:
    def __init__(self, name):
        self._n = name

    @property
    def name(self):
        return self._n

    @property
    def available(self):
        return True


@pytest.fixture
def setup(monkeypatch):
    cfg, usable = {}, set()
    monkeypatch.setattr(prov, '_read_app_config', lambda k, d=None: cfg.get(k, d))
    monkeypatch.setattr(prov, '_usable_provider',
                        lambda n, db_path='database': _Fake(n) if n in usable else None)
    monkeypatch.setattr(prov, '_WARNED', set())
    return cfg, usable


class _Backup:
    default_fallback = True         # follows the primary source when no order is stored


class _Own:
    pass


def test_unset_order_keeps_old_behaviour(setup, monkeypatch):
    cfg, usable = setup
    monkeypatch.setattr(prov, 'plugin_providers', lambda: {'backup': _Backup, 'own': _Own})
    assert prov.provider_order() == ['fmp', 'backup']
    cfg['data_provider'] = 'eodhd'
    assert prov.provider_order() == ['eodhd', 'backup']
    cfg['data_provider'] = 'backup'
    assert prov.provider_order() == ['backup']
    monkeypatch.setattr(prov, 'plugin_providers', lambda: {'own': _Own})
    cfg['data_provider'] = 'fmp'
    assert prov.provider_order() == ['fmp']           # nothing asks to follow


def test_stored_order_filters_unknown_and_duplicates(setup, monkeypatch):
    cfg, _ = setup
    monkeypatch.setattr(prov, 'plugin_providers', lambda: {'own': _Own})
    cfg['data_provider_order'] = ['own', 'bogus', 'fmp', 'own']
    assert prov.provider_order() == ['own', 'fmp']


def test_first_usable_wins(setup):
    cfg, usable = setup
    cfg['data_provider_order'] = ['eodhd', 'fmp', 'csv']
    usable.update({'fmp', 'csv'})          # no EODHD key
    assert prov.get_provider().name == 'fmp'
    assert prov.active_provider_name() == 'fmp'


def test_deselected_provider_is_never_used(setup):
    cfg, usable = setup
    cfg['data_provider_order'] = ['fmp']
    usable.add('csv')                         # usable, but not in the list
    p = prov.get_provider()
    assert p.name == 'none' and p.download('AAPL').empty
    assert prov.active_provider_name() is None


def test_explicit_name_override_unchanged(setup, monkeypatch):
    monkeypatch.setattr(prov, '_build_keyed_provider', lambda n, db_path='database': _Fake(n))
    assert prov.get_provider('eodhd').name == 'eodhd'


def test_order_is_read_from_the_tradingdb_folder(monkeypatch, tmp_path):
    """The stored order counts wherever TradingDB points, not only for ./database."""
    import sqlite3
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
        conn.execute("INSERT INTO config VALUES ('_app:data_provider_order', '[\"csv\"]')")
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert prov.provider_order() == ['csv']
