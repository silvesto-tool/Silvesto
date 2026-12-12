"""A fresh installation has no prices, master data or simulation yet.

Pages must show what to load instead of failing, and a source that delivers only
a few master-data columns (CSV files) must not break the pages joining them.
"""
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from tradinglib import data_ready, install_check, make_query
from tradinglib.utils import DataUtils

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def db_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    return tmp_path


def _table(path, table, rows=1):
    con = sqlite3.connect(path)
    con.execute(f'CREATE TABLE {table} (ticker TEXT)')
    con.executemany(f'INSERT INTO {table} VALUES (?)', [(f'T{i}',) for i in range(rows)])
    con.commit()
    con.close()


def test_missing_lists_all_steps_in_loading_order(db_dir):
    (db_dir / 'yf_tickers.db').touch()          # the ticker list is not a price file
    assert data_ready.missing(('sim', 'info', 'prices')) == ['prices', 'info', 'sim']


def test_empty_file_and_empty_table_count_as_missing(db_dir):
    (db_dir / 'asset_info.db').touch()
    _table(db_dir / 'asset_simulation_.db', 'asset_simulation', rows=0)
    assert data_ready.missing() == ['info', 'sim']


def test_checking_creates_no_file(db_dir):
    data_ready.missing(('prices', 'info', 'sim'))
    assert list(db_dir.iterdir()) == []


def test_filled_databases_are_ready(db_dir):
    _table(db_dir / 'asset_info.db', 'asset_info')
    _table(db_dir / 'asset_simulation_.db', 'asset_simulation')
    _table(db_dir / 'yf_AAPL.db', 'day_data')
    assert data_ready.missing(('prices', 'info', 'sim')) == []


def test_locked_database_is_not_reported_as_empty(db_dir, monkeypatch):
    _table(db_dir / 'asset_info.db', 'asset_info')

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError('database is locked')
    monkeypatch.setattr(data_ready.sqlite3, 'connect', locked)
    assert data_ready.has_rows('asset_info.db', 'asset_info')


@pytest.mark.parametrize('state', ['missing', 'without table'])
def test_fetch_data_without_master_data(db_dir, monkeypatch, state):
    from tradinglib import fetch_data as fd
    if state == 'without table':
        (db_dir / 'asset_info.db').touch()
    monkeypatch.setattr(fd.md, 'ticker_info', lambda symbol: {})
    monkeypatch.setattr(fd.FetchData, 'fetch_yahoo_ticker_data',
                        lambda self, **kwargs: (pd.DataFrame(), {}))
    df, info = fd.FetchData(indicators=['rsi']).fetch_data('AAPL', '1y', '1d')
    assert df.empty and isinstance(info, pd.DataFrame)
    assert not (db_dir / 'asset_simulation_.db').exists()


def test_csv_master_data_supports_the_joined_query(tmp_path):
    info = sqlite3.connect(tmp_path / 'asset_info.db')
    DataUtils.bulk_upsert_dicts(info, 'asset_info', [{'ticker': 'AAPL', 'longName': 'Apple Inc.'}])
    info.commit()
    info.close()
    con = sqlite3.connect(':memory:')
    con.executescript('''
        CREATE TABLE stocks (id INTEGER, Ticker TEXT, ISIN TEXT);
        CREATE TABLE indices (id INTEGER, name TEXT);
        CREATE TABLE stock_indices (stock_id INTEGER, index_id INTEGER);
        INSERT INTO stocks VALUES (1, 'AAPL', NULL);
        INSERT INTO indices VALUES (1, '^SPX');
        INSERT INTO stock_indices VALUES (1, 1);
        ATTACH ':memory:' AS performance_db;
        CREATE TABLE performance_db.asset_simulation (ticker TEXT, Date TEXT, close REAL);
        INSERT INTO performance_db.asset_simulation VALUES ('AAPL', '2026-01-02', 100.0);
    ''')
    con.execute('ATTACH ? AS info_db', (str(tmp_path / 'asset_info.db'),))
    df = pd.read_sql_query(make_query.make_query('asset_simulation', index='^SPX', q=2, conn=con), con)
    assert list(df['longName']) == ['Apple Inc.']


def test_extra_columns_only_for_asset_info():
    con = sqlite3.connect(':memory:')
    DataUtils.bulk_upsert_dicts(con, 'other', [{'ticker': 'AAPL', 'x': 1}])
    assert {r[1] for r in con.execute('PRAGMA table_info(other)')} == {'timestamp', 'ticker', 'x'}


def test_install_check_is_never_silent(tmp_path, capsys):
    install_check.main([str(tmp_path)])
    assert '|' in capsys.readouterr().out       # empty output = "check failed" in the installers


@pytest.mark.parametrize('lang', ['de', 'en'])
def test_notice_texts_exist(lang):
    texts = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
    for key in ['data.not_loaded', 'data.steps_hint', 'main.no_data',
                *(label for label, _ in data_ready.STEPS.values())]:
        assert texts.get(key)
