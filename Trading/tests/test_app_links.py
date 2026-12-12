"""App address for push links: Asset Viewer URL, validation, app-wide storage."""
import sqlite3

import pytest

from tradinglib import app_links as sn


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    return tmp_path


def test_url_built_from_base():
    url = sn.asset_viewer_url('https://trading.example.com/', 'SAP.DE')
    assert url == 'https://trading.example.com/asset?symbol=SAP.DE&details=true'
    # query/fragment of a copied address are dropped, symbols are encoded
    assert sn.asset_viewer_url('https://x.org/?dashboard=true#a', '^GDAXI') == \
        'https://x.org/asset?symbol=%5EGDAXI&details=true'
    assert sn.asset_viewer_url('http://pi:8080', 'SI=F').endswith('symbol=SI%3DF&details=true')


def test_template_and_off():
    assert sn.asset_viewer_url('https://x.org/a?s={ticker}', 'BRK-B') == 'https://x.org/a?s=BRK-B'
    assert sn.asset_viewer_url('', 'AAPL') == ''
    assert sn.asset_viewer_url('https://x.org', '') == ''
    assert sn.asset_viewer_url('ftp://x.org', 'AAPL') == ''


def test_valid_base_url():
    assert sn.valid_base_url('') and sn.valid_base_url('  https://a.b ')
    assert sn.valid_base_url('HTTP://a.b')
    assert not sn.valid_base_url('trading.example.com')


def test_save_and_read_app_wide(dbdir):
    assert sn.asset_viewer_base() == ''
    sn.save_asset_viewer_base(' https://trading.example.com ')
    assert sn.asset_viewer_base() == 'https://trading.example.com'
    with sqlite3.connect(dbdir / 'config.db') as conn:
        keys = [r[0] for r in conn.execute('SELECT key FROM config')]
    assert keys == [sn.ASSET_LINK_KEY]                 # not stored per user
    sn.save_asset_viewer_base('')
    assert sn.asset_viewer_base() == ''
