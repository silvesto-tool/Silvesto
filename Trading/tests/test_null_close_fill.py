"""Daily candle stored without close (session still running) is filled from h60 on save."""
import sqlite3

import numpy as np
import pandas as pd

from tradinglib import ohlc_repair
from tradinglib import ticker_tools as tt


def _db(path):
    conn = sqlite3.connect(path)
    for tb in ('day_data', 'h60_data'):
        conn.execute(f'CREATE TABLE {tb} (Date TEXT PRIMARY KEY, Open REAL, High REAL, Low REAL, Close REAL, Volume REAL)')
    return conn


def test_fill_only_null_and_only_with_same_day_hour(tmp_path):
    conn = _db(tmp_path / 'x.db')
    conn.executemany('INSERT INTO day_data VALUES (?,?,?,?,?,?)', [
        ('2026-12-10 00:00:00', 1, 2, 0.5, 1.5, 10),
        ('2026-12-11 00:00:00', 1, 2, 0.5, None, 0),      # session still running
        ('2026-12-12 00:00:00', 1, 2, 0.5, None, 0),      # no hourly bar that day
    ])
    conn.executemany('INSERT INTO h60_data VALUES (?,?,?,?,?,?)', [
        ('2026-12-10 16:30:00', 1, 2, 0.5, 9.9, 1),
        ('2026-12-11 15:30:00', 1, 2, 0.5, 1.7, 1),
        ('2026-12-11 16:30:00', 1, 2, 0.5, 1.8, 1),
    ])
    filled = ohlc_repair.fill_null_closes(conn)
    assert filled == [('2026-12-11 00:00:00', 1.8, '2026-12-11 16:30:00')]
    rows = dict(conn.execute('SELECT Date, Close FROM day_data').fetchall())
    assert rows['2026-12-10 00:00:00'] == 1.5       # a real close is never touched
    assert rows['2026-12-11 00:00:00'] == 1.8
    assert rows['2026-12-12 00:00:00'] is None


def test_save_all_intervals_fills_null_close(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr('tradinglib.ticker_tools.time.sleep', lambda s: None)
    s = tt.StockDataSaver('T')
    days = pd.DatetimeIndex(['2026-12-09', '2026-12-10', '2026-12-11'])
    day = pd.DataFrame({'Open': [1.0, 1, 1], 'High': [2.0, 2, 2], 'Low': [0.5, 0.5, 0.5],
                        'Close': [1.2, 1.3, np.nan], 'Volume': [5.0, 5, 0]}, index=days)
    hour = pd.DataFrame({'Open': [1.0], 'High': [2.0], 'Low': [0.5], 'Close': [1.45], 'Volume': [1.0]},
                        index=pd.DatetimeIndex(['2026-12-11 16:30']))
    # daily first, hourly after it: the fill must run at the end
    failed = s.save_all_intervals(intervals=['1d', '60m'], periods=['1mo', '2d'],
                                  prefetched={'1d': day, '60m': hour})
    assert failed == []
    close = s.conn.execute("SELECT Close FROM day_data WHERE Date LIKE '2026-12-11%'").fetchone()[0]
    assert close == 1.45
    s.close_connection()
