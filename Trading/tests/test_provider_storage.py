"""Prices of every provider must reach the local database, whatever column shape they come in."""
import sqlite3

import pandas as pd
import pytest

from tradinglib import market_data as md
from tradinglib import ticker_tools as tt
from tradinglib.providers.base import resample_daily

DAYS = pd.date_range('2026-11-02', '2026-12-11', freq='B', name='date')


def _daily():
    n = range(len(DAYS))
    return pd.DataFrame({'Open': [10.0 + i for i in n], 'High': [12.0 + i for i in n],
                         'Low': [9.0 + i for i in n], 'Close': [11.0 + i for i in n],
                         'Volume': [100] * len(DAYS), 'Adj Close': [11.0 + i for i in n]}, index=DAYS)


def _multi(names):
    df = _daily()
    df.columns = pd.MultiIndex.from_product([df.columns, ['AAPL']], names=names)
    return df


@pytest.mark.parametrize('frame', [_daily(), _multi([None, None]), _multi(['Price', 'Ticker'])],
                         ids=['flat', 'unnamed-levels', 'named-levels'])
def test_shape_download_accepts_every_provider_shape(frame):
    out = tt.StockDataSaver.shape_download(frame, 'AAPL')
    assert list(out.columns) == ['Open', 'High', 'Low', 'Close', 'Volume'] and len(out) == len(DAYS)
    assert tt.StockDataSaver.shape_download(pd.DataFrame(), 'AAPL').empty


def test_flat_provider_answer_is_stored(monkeypatch, tmp_path):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(md, 'download', lambda **kw: _daily())
    monkeypatch.setattr(tt.time, 'sleep', lambda s: None)
    saver = tt.StockDataSaver('AAPL')
    assert saver.save_all_intervals(['1d'], ['max'], force_remote=True) == []
    saver.close_connection()
    with sqlite3.connect(tmp_path / 'yf_AAPL.db') as conn:
        n, last = conn.execute('SELECT COUNT(*), MAX(Date) FROM day_data').fetchone()
    assert n == len(DAYS) and last.startswith('2026-12-11')


def test_resample_daily_dates_bars_like_the_tables():
    wk, mo = resample_daily(_daily(), '1wk'), resample_daily(_daily(), '1mo')
    assert list(wk.index[:2]) == [pd.Timestamp('2026-11-02'), pd.Timestamp('2026-11-09')]
    assert wk['Open'].iloc[0] == 10.0 and wk['Close'].iloc[0] == 15.0 and wk['Volume'].iloc[0] == 500
    assert list(mo.index) == [pd.Timestamp('2026-11-01'), pd.Timestamp('2026-12-01')]
    assert mo['High'].iloc[0] == _daily().loc['2026-11', 'High'].max()
    assert resample_daily(_daily(), '1d').equals(_daily())


def test_csv_files_serve_weekly_and_monthly_bars(monkeypatch, tmp_path):
    from tradinglib.providers.plugins.csv_provider import CsvProvider
    monkeypatch.setenv('TradingDB', str(tmp_path))
    (tmp_path / 'csv').mkdir()
    _daily().drop(columns='Adj Close').rename_axis('Date').to_csv(tmp_path / 'csv' / 'SAP.DE.csv')
    p = CsvProvider()
    assert len(p.download('SAP.DE', interval='1mo')) == 2
    assert p.download('SAP.DE', interval='1h').empty


class _Main:
    """Primary source that answers every ticker, so a wrong routing shows."""
    available = True

    def covers(self, ticker):
        return False

    def download(self, tickers, **kw):
        if isinstance(tickers, str):
            return _daily()
        return pd.concat({tk: _daily() for tk in tickers}, axis=1).swaplevel(axis=1)


@pytest.fixture
def mixed(monkeypatch, tmp_path):
    from tradinglib import providers
    from tradinglib.providers.plugins.csv_provider import CsvProvider
    monkeypatch.setenv('TradingDB', str(tmp_path))
    (tmp_path / 'csv').mkdir()
    (_daily().drop(columns='Adj Close') * 5).rename_axis('Date').to_csv(tmp_path / 'csv' / 'SAP.DE.csv')
    main = _Main()
    monkeypatch.setattr(providers, '_provider_chain', lambda db_path='database': [('fmp', main), ('csv', CsvProvider())])
    monkeypatch.setattr(providers, 'get_provider', lambda *a, **k: main)
    return tmp_path


def test_a_csv_file_wins_for_its_ticker_only(mixed):
    one = md.download('SAP.DE', interval='1d', force_remote=True)
    assert one['Close'].iloc[0] == 55.0
    assert md.download('AAPL', interval='1d', force_remote=True)['Close'].iloc[0] == 11.0
    both = md.download(['AAPL', 'SAP.DE'], interval='1d', force_remote=True)
    assert both[('Close', 'SAP.DE')].iloc[0] == 55.0 and both[('Close', 'AAPL')].iloc[0] == 11.0


def test_csv_info_names_the_ticker(mixed):
    from tradinglib.providers.plugins.csv_provider import CsvProvider
    p = CsvProvider()
    assert p.info('SAP.DE')['longName'] == 'SAP.DE' and p.info('AAPL') == {}
    (mixed / 'csv' / 'info.csv').write_text('ticker,longName,sector\nSAP.DE,SAP SE,Technology\n', encoding='utf-8')
    assert p.info('SAP.DE')['longName'] == 'SAP SE' and p.info('SAP.DE')['sector'] == 'Technology'
