"""Daily downloads: weekend bars of non-crypto symbols are not stored.

Futures/FX reopen on Sunday evening (New York); a daily download during that
session got the running Monday bar stamped with Sunday's date, and the row
stayed forever (gaps in the charts from 11/2026 on).
"""
import sqlite3

import pandas as pd
import pytest

from tradinglib.ticker_tools import StockDataSaver


def _asset_info(tmp_path, ticker, tz, quote_type):
    con = sqlite3.connect(tmp_path / "asset_info.db")
    con.execute("CREATE TABLE IF NOT EXISTS asset_info (ticker TEXT, exchangeTimezoneName TEXT, quoteType TEXT)")
    con.execute("INSERT INTO asset_info VALUES (?,?,?)", (ticker, tz, quote_type))
    con.commit()
    con.close()


def _daily(days, tz=None):
    idx = pd.DatetimeIndex(pd.to_datetime(days))
    if tz:
        idx = idx.tz_localize(tz)
    n = len(idx)
    return pd.DataFrame({"Open": [100.0 + i for i in range(n)], "High": 110.0, "Low": 90.0,
                         "Close": [101.0 + i for i in range(n)], "Volume": 1000}, index=idx)


@pytest.fixture
def saver(tmp_path, monkeypatch):
    monkeypatch.setenv("TradingDB", str(tmp_path))

    def make(ticker, tz, quote_type):
        _asset_info(tmp_path, ticker, tz, quote_type)
        return StockDataSaver(ticker)
    yield make


def _days(s):
    return [d[:10] for (d,) in s.cursor.execute("SELECT Date FROM day_data ORDER BY Date")]


# Fri 2026-11-27, Sun 2026-11-29 (live Monday bar), Mon 2026-11-30
DAYS = ["2026-11-27", "2026-11-29", "2026-11-30"]


def test_sunday_bar_of_futures_is_dropped(saver):
    s = saver("ZN=F", "America/New_York", "FUTURE")
    assert s.save_all_intervals(intervals=["1d"], periods=["1mo"], prefetched={"1d": _daily(DAYS)}) == []
    assert _days(s) == ["2026-11-27", "2026-11-30"]


def test_sunday_bar_dropped_with_tz_aware_index(saver):
    s = saver("DX-Y.NYB", "America/New_York", "INDEX")
    s.save_all_intervals(intervals=["1d"], periods=["1mo"], prefetched={"1d": _daily(DAYS, "America/New_York")})
    assert _days(s) == ["2026-11-27", "2026-11-30"]


def test_crypto_keeps_weekend_bars(saver):
    s = saver("BTC-EUR", "UTC", "CRYPTOCURRENCY")
    s.save_all_intervals(intervals=["1d"], periods=["1mo"], prefetched={"1d": _daily(DAYS)})
    assert _days(s) == DAYS


def test_weekday_only_frame_is_unchanged(saver):
    s = saver("SAP.DE", "Europe/Berlin", "EQUITY")
    frame = _daily(["2026-11-26", "2026-11-27", "2026-11-30"])
    assert s._drop_weekend_days(frame) is frame


def test_hourly_sunday_bars_are_kept(saver):
    s = saver("GC=F", "America/New_York", "FUTURE")
    idx = pd.to_datetime(["2026-11-29 23:00:00", "2026-11-30 14:00:00"])
    frame = pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1}, index=idx)
    s.save_all_intervals(intervals=["1h"], periods=["2d"], prefetched={"1h": frame})
    n = s.cursor.execute("SELECT COUNT(*) FROM h60_data").fetchone()[0]
    assert n == 2
