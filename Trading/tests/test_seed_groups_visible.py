"""Groups of the seed are selectable before any master data are loaded.

The selection used to show a single entry "None - " on a fresh installation:
the members were joined to asset_info.db and lost their ticker there.
"""
import sqlite3

import pandas as pd
import pytest

import seed_db
from tradinglib.instrument_names import NAMES
from tradinglib.search import MarketSearch
from tradinglib.utils import DataUtils

NAMED_GROUPS = ('INDEX', 'COMMODITIES', 'METALS', 'CURRENCIES', 'CRYPTO', 'ETP')


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    con = sqlite3.connect(tmp_path / 'yf_tickers.db')
    seed_db.seed(con)
    con.close()
    return tmp_path


def _group(name):
    mkt = MarketSearch()
    mkt.get_df(name, q=7)
    return mkt.df


def _info(folder, rows):
    con = sqlite3.connect(folder / 'asset_info.db')
    if rows:
        DataUtils.bulk_upsert_dicts(con, 'asset_info', rows)
    con.close()


def test_every_seeded_instrument_has_a_name():
    for group in NAMED_GROUPS:
        assert [tk for tk in seed_db.ALL_GROUPS[group] if not NAMES.get(tk)] == [], group


@pytest.mark.parametrize('info', [None, [], [{'ticker': 'AAA', 'longName': 'Alpha', 'shortName': 'A'}]],
                         ids=['no file', 'no table', 'other title'])
def test_index_group_is_filled_after_the_seed(seeded, info):
    if info is not None:
        _info(seeded, info)
    df = _group('INDEX')
    assert sorted(df['ticker']) == sorted(seed_db.INDEX)
    assert dict(zip(df['ticker'], df['longName']))['^GDAXI'] == 'DAX'


def test_master_data_win_over_the_built_in_name(seeded):
    _info(seeded, [{'ticker': '^GDAXI', 'longName': 'DAX P', 'shortName': 'DAX'}])
    names = dict(zip(*[_group('INDEX')[c] for c in ('ticker', 'longName')]))
    assert names['^GDAXI'] == 'DAX P' and names['^SPX'] == 'S&P 500'


def test_group_with_simulation_lists_all_members(seeded):
    _info(seeded, [{'ticker': 'SAP.DE', 'longName': 'SAP SE', 'shortName': 'SAP'}])
    con = sqlite3.connect(seeded / 'asset_simulation_.db')
    pd.DataFrame({'ticker': ['SAP.DE'], 'Date': ['2026-01-02'], 'close': [1.0]}).to_sql(
        'asset_simulation', con, index=False)
    con.close()
    df = _group('^GDAXI')
    assert len(df) == 40 and df['ticker'].notna().all()


def test_selection_starts_with_the_dax(seeded):
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st
        from tradinglib.search import MarketSearch
        mkt = MarketSearch()
        mkt.render(compact=True)
        st.text(mkt.ticker_selected)

    at = AppTest.from_function(page, default_timeout=60).run()
    assert not at.exception
    assert at.selectbox[1].value == '^GDAXI - DAX' and at.text[0].value == '^GDAXI'
    assert not any(o.startswith('None') for o in at.selectbox[1].options)
