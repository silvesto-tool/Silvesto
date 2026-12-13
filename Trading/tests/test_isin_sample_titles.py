"""ISINs of the sample titles resolve without any data source."""
import sqlite3

import pytest

import seed_db
from tradinglib import market_data, providers, scalable_import
from tradinglib.depot_sample_trades import ASSETS


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    con = sqlite3.connect(tmp_path / 'yf_tickers.db')
    seed_db.seed(con)
    con.close()
    asked = []
    monkeypatch.setattr(providers, 'get_isin_resolver', lambda *a, **k: None)
    monkeypatch.setattr(market_data, 'ticker_info', lambda isin, *a, **k: asked.append(isin) or {})
    return tmp_path, asked


def test_sample_titles_need_no_search(fresh):
    folder, asked = fresh
    for ticker, (_name, isin, currency) in ASSETS.items():
        if currency == 'EUR':
            assert scalable_import._resolve_isin_to_ticker(isin) == ticker
    assert asked == []
    con = sqlite3.connect(folder / 'yf_tickers.db')
    assert con.execute("SELECT COUNT(*) FROM stocks WHERE Ticker='SAP.DE'").fetchone()[0] == 1
    con.close()


def test_stored_ticker_wins_over_the_sample_titles(fresh):
    folder, _ = fresh
    isin = ASSETS['SAP.DE'][1]
    con = sqlite3.connect(folder / 'yf_tickers.db')
    con.execute("INSERT INTO stocks (Ticker, ISIN) VALUES ('SAP.F', ?)", (isin,))
    con.commit()
    con.close()
    assert scalable_import._resolve_isin_to_ticker(isin) == 'SAP.F'


def test_unknown_isin_stays_as_it_is(fresh):
    _, asked = fresh
    assert scalable_import._resolve_isin_to_ticker('XX0000000000') == 'XX0000000000'
    assert asked == ['XX0000000000']
