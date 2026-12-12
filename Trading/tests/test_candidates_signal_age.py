"""Pins the "entry within the last N trading days" filter of the candidates funnel.

Two parts: the live signal reports the age of its last buy/sell marker in trading
days (dates of the fetched bars, so intraday timeframes count days, not bars), and
the funnel keeps only names whose last marker is an entry no older than N days.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd
import pytest

from tradinglib import candidates as cand
from tradinglib import portfolio_analysis as pa


# ── age of a marker ───────────────────────────────────────────────────────────

def _signal_for(frame, monkeypatch):
    class _FD:
        def __init__(self, **kw):
            pass

        def fetch_data(self, *a, **kw):
            return frame, None

    import tradinglib.fetch_data as fd
    import tradinglib.system_config as sc
    monkeypatch.setattr(fd, 'FetchData', _FD)
    monkeypatch.setattr(sc, 'SystemConfig', lambda username='': None)
    return pa._live_signal_for_ticker('X', 'b', 's', (), 'database', 'u')


def _bars(dates, buys=(), sells=()):
    idx = pd.to_datetime(dates)
    buy = [100.0 if i in buys else np.nan for i in range(len(idx))]
    sell = [100.0 if i in sells else np.nan for i in range(len(idx))]
    return pd.DataFrame({'Date': idx, 'buy_close': buy, 'sell_close': sell})


def test_age_counts_trading_days_on_daily_bars(monkeypatch):
    days = pd.bdate_range('2026-11-23', periods=10)
    res = _signal_for(_bars(days, buys=(6,), sells=(2,)), monkeypatch)
    assert res['last_type'] == 'add'
    assert res['buy_age'] == 3            # bars 7, 8, 9 came after
    assert res['sell_age'] == 7


def test_age_counts_dates_not_bars_on_intraday(monkeypatch):
    # three 4h bars per day over four days; buy on the second bar of day 2
    stamps = [d + pd.Timedelta(hours=h)
              for d in pd.bdate_range('2026-12-01', periods=4) for h in (9, 13, 17)]
    res = _signal_for(_bars(stamps, buys=(4,)), monkeypatch)
    assert res['buy_age'] == 2            # days 3 and 4
    assert res['sell_age'] is None


def test_buy_on_latest_bar_is_age_zero(monkeypatch):
    days = pd.bdate_range('2026-11-23', periods=5)
    res = _signal_for(_bars(days, buys=(4,)), monkeypatch)
    assert res['buy_age'] == 0


# ── funnel filter ─────────────────────────────────────────────────────────────

_SIGNALS = {
    'FRESH': {'action': 'add', 'last_type': 'add', 'last_date': '2026-12-07',
              'buy_age': 0, 'sell_age': 30},
    'RECENT': {'action': 'hold', 'last_type': 'add', 'last_date': '2026-12-02',
               'buy_age': 4, 'sell_age': 40},
    'OLD': {'action': 'hold', 'last_type': 'add', 'last_date': '2026-10-01',
            'buy_age': 47, 'sell_age': 60},
    'EXITED': {'action': 'reduce', 'last_type': 'reduce', 'last_date': '2026-12-04',
               'buy_age': 3, 'sell_age': 1},
}


def _rows():
    names = list(_SIGNALS)
    return pd.DataFrame({
        'ticker': names, 'Date': '2026-12-07 00:00:00', 'close': 100.0,
        'atr': 2.0, 'logVola': 0.1, 'trendScore': 80.0, 'riskScore': 50.0,
        'sector': 'Technology', 'currency': 'USD', 'isin': 'US0000000001',
        'longName': 'Test', 'sup_support': 90.0, 'sup_resistance': 110.0,
        'relvol_ratio': 1.0, 'sortino': [4.0, 3.0, 2.0, 1.0],
    })


@pytest.fixture(autouse=True)
def stubbed(monkeypatch):
    monkeypatch.setattr(cand, 'settings', lambda username: {})
    monkeypatch.setattr(cand, '_universe_tickers', lambda groups, db_path='database': None)
    monkeypatch.setattr(cand, '_latest_rows',
                        lambda prefilter, db_path='database', lookback_days=10:
                        (_rows(), ('source', {'db': 'test.db', 'date': '2026-12-07'}), 4))

    class _Cfg:
        def __init__(self, username=''):
            pass

        def get_value(self, key, default=None):
            return {'buy_query': 'b', 'sell_query': 's'}.get(key, default)

    import tradinglib.system_config as sc
    monkeypatch.setattr(sc, 'SystemConfig', _Cfg)
    monkeypatch.setattr(pa, 'signal_timeframe', lambda username='': '1d')
    monkeypatch.setattr(pa, '_compute_position_signals',
                        lambda tickers, *a, **kw: ({t: _SIGNALS[t] for t in tickers}, []))


def _find(**kw):
    options = dict(prefilter='', trend_mode='off', retest=False, use_rotation=False,
                   use_rsc=False, with_signal=True, max_per_sector=0, top_n=50)
    options.update(kw)
    frame, steps = cand.find('tester', **options)
    return frame, {s['key']: s for s in steps}


def test_without_filters_all_names_stay():
    frame, steps = _find()
    assert len(frame) == 4
    assert steps['signal']['note_key'] == 'note_signal'


def test_only_add_keeps_any_age():
    frame, _ = _find(only_add=True)
    assert sorted(frame['ticker']) == ['FRESH', 'OLD', 'RECENT']


def test_five_days_keeps_recent_entries_only():
    frame, steps = _find(signal_days=5, only_add=True)
    assert sorted(frame['ticker']) == ['FRESH', 'RECENT']
    s = steps['signal']
    assert (s['before'], s['after']) == (4, 2)
    assert s['note_key'] == 'note_signal_days'
    assert s['note_args']['days'] == 5


def test_one_day_means_today_only():
    frame, _ = _find(signal_days=1, only_add=True)
    assert list(frame['ticker']) == ['FRESH']


def test_an_entry_followed_by_an_exit_does_not_count():
    frame, _ = _find(signal_days=10, only_add=True)
    assert 'EXITED' not in set(frame['ticker'])


def test_own_timeframe_is_used_and_shown(monkeypatch):
    seen = {}

    def _sig(tickers, buy, sell, db, user, iv, pe):
        seen['iv'] = iv
        return {t: _SIGNALS[t] for t in tickers}, []

    monkeypatch.setattr(pa, '_compute_position_signals', _sig)
    _, steps = _find(signal_tf='60m')
    assert seen['iv'] == '60m'
    assert steps['signal']['note_args']['tf'] == '60m'


def test_unknown_timeframe_falls_back_to_the_portfolio_setting():
    _, steps = _find(signal_tf='bogus')
    assert steps['signal']['note_args']['tf'] == '1d'   # stubbed signal_timeframe


def test_days_without_the_checkbox_do_not_filter():
    frame, steps = _find(signal_days=5, only_add=False)
    assert len(frame) == 4
    assert steps['signal']['note_key'] == 'note_signal'


def test_missing_age_skips_the_limit_instead_of_emptying_the_list(monkeypatch):
    no_age = {t: {k: v for k, v in s.items() if k not in ('buy_age', 'sell_age')}
              for t, s in _SIGNALS.items()}
    monkeypatch.setattr(pa, '_compute_position_signals',
                        lambda tickers, *a, **kw: ({t: no_age[t] for t in tickers}, []))
    frame, steps = _find(signal_days=5, only_add=True)
    assert sorted(frame['ticker']) == ['FRESH', 'OLD', 'RECENT']
    assert steps['signal']['note_key'] == 'note_signal_no_age'
