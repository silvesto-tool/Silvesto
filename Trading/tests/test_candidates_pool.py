"""Pins the preselection ("Vorauswahl nach Staerke") of the candidates funnel.

The pool is spread over sectors by quota, but it may only cut when there are more
names than places, and 0 switches it off.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import candidates as cand


def _rows():
    # 13 Technology names plus one name in each of 9 other sectors = 22 names
    sectors = ['Technology'] * 13 + [f'S{i}' for i in range(9)]
    n = len(sectors)
    return pd.DataFrame({
        'ticker': [f'T{i:02d}' for i in range(n)], 'Date': '2026-12-07 00:00:00',
        'close': 100.0, 'atr': 2.0, 'logVola': 0.1, 'trendScore': 80.0,
        'riskScore': 50.0, 'sector': sectors, 'currency': 'USD',
        'isin': 'US0000000001', 'longName': 'Test', 'sup_support': 90.0,
        'sup_resistance': 110.0, 'relvol_ratio': 1.0,
        'sortino': [float(n - i) for i in range(n)],
    })


@pytest.fixture(autouse=True)
def stubbed(monkeypatch):
    monkeypatch.setattr(cand, 'settings', lambda username: {})
    monkeypatch.setattr(cand, '_universe_tickers', lambda groups, db_path='database': None)
    monkeypatch.setattr(cand, '_latest_rows',
                        lambda prefilter, db_path='database', lookback_days=10:
                        (_rows(), ('source', {'db': 'test.db', 'date': '2026-12-07'}), 22))


def _find(**kw):
    options = dict(prefilter='', trend_mode='off', retest=False, use_rotation=False,
                   use_rsc=False, with_signal=False, max_per_sector=0, top_n=100)
    options.update(kw)
    frame, steps = cand.find('tester', **options)
    return frame, {s['key']: s for s in steps}


def test_fewer_names_than_places_are_not_cut():
    # 10 sectors, pool 50 -> quota 5; Technology has 13 but nothing may go
    frame, steps = _find(pool_n=50)
    assert len(frame) == 22
    assert (steps['pool']['before'], steps['pool']['after']) == (22, 22)


def test_more_names_than_places_are_cut_by_sector_quota():
    frame, steps = _find(pool_n=20)          # quota 2 per sector
    assert steps['pool']['after'] == 11      # 2 Technology + 9 single names
    assert (frame['sector'] == 'Technology').sum() == 2


def test_zero_switches_the_preselection_off():
    frame, steps = _find(pool_n=0)
    assert len(frame) == 22
    assert steps['pool']['note_key'] == 'note_off'
