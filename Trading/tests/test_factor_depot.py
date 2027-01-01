"""Factor depot: settings, drift, rebalancing proposal, replay, time-weighted return, factors.

All funds, tickers and amounts are made up.
"""
import json
import os
import re
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tradinglib import factor_data as fdata
from tradinglib import factor_depot as fd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _settings(**kw):
    base = {'sleeves': [
        {'name': 'North', 'target': 50, 'fund': 'FNA.F', 'proxy': 'PXA.DE'},
        {'name': 'South', 'target': 30, 'fund': 'FNB.F', 'proxy': 'PXB.DE'},
        {'name': 'Small', 'target': 20, 'fund': 'FNC.F', 'proxy': 'PXC.DE'},
    ], 'broker': 'TestBank', 'band_pp': 5, 'band_rel': 25, 'min_trade': 100}
    base.update(kw)
    return fd.normalize(base)


def _hold(values: dict) -> pd.DataFrame:
    sleeve = {'FNA.F': 'North', 'FNB.F': 'South', 'FNC.F': 'Small'}
    return pd.DataFrame([{'ticker': k, 'shares': v, 'price': 1.0, 'value': v, 'sleeve': sleeve.get(k, '')}
                         for k, v in values.items()])


# ── settings ─────────────────────────────────────────────────────────────────

def test_normalize_cleans_rows_and_defaults():
    s = fd.normalize({'sleeves': [{'name': ' A ', 'target': '40', 'fund': 'fna.f', 'proxy': None},
                                  {'name': '', 'target': 60}, {'name': 'nan'}],
                      'rebalance': 'weekly', 'band_pp': -3})
    assert s['sleeves'] == [{'name': 'A', 'target': 40.0, 'fund': 'FNA.F', 'proxy': ''}]
    assert s['rebalance'] == 'band' and s['band_pp'] == 0.0 and s['benchmark'] == fd.DEFAULT_BENCHMARK


def test_problems():
    assert fd.problems({}) == [('no_sleeves', {})]
    assert fd.problems(_settings()) == []
    bad = _settings(sleeves=[{'name': 'A', 'target': 60, 'fund': 'X.F'}, {'name': 'A', 'target': 30, 'fund': 'X.F'},
                             {'name': 'B', 'target': 5}])
    codes = [c for c, _ in fd.problems(bad)]
    assert codes == ['target_sum', 'dup_name', 'dup_fund', 'no_prices']


def test_band():
    assert not fd.outside_band(54.9, 50, 5, 25)
    assert fd.outside_band(55.1, 50, 5, 25)
    assert fd.outside_band(10.6, 8, 5, 25)          # 2.6 points = 32 % of the target
    assert not fd.outside_band(10.6, 8, 5, 0)       # relative band off
    assert not fd.outside_band(30, 0, 0, 25)        # no band at all


# ── drift and proposal ───────────────────────────────────────────────────────

def test_drift_ignores_unassigned_positions():
    dr = fd.drift(_settings(), _hold({'FNA.F': 5000, 'FNB.F': 3000, 'FNC.F': 2000, 'OTHER.F': 7000}))
    assert dr.attrs['total'] == 10000 and dr.attrs['unassigned'] == 7000
    assert dr['actual'].round(6).tolist() == [50, 30, 20] and not dr['outside'].any()


def test_no_switch_inside_band_but_new_money_goes_below_target():
    s = _settings()
    dr = fd.drift(s, _hold({'FNA.F': 5300, 'FNB.F': 2800, 'FNC.F': 1900}))
    p = fd.proposal(dr, s, new_cash=1000)
    assert not p['triggered'] and p['switches'] == []
    buys = {b['sleeve']: round(b['amount'], 2) for b in p['buys']}
    # grand total 11000 -> targets 5500 / 3300 / 2200; gaps 200 / 500 / 300 = exactly the new money
    assert buys == {'North': 200.0, 'South': 500.0, 'Small': 300.0}


def test_switches_close_all_gaps_when_a_band_is_left():
    s = _settings()
    dr = fd.drift(s, _hold({'FNA.F': 6200, 'FNB.F': 2400, 'FNC.F': 1400}))
    p = fd.proposal(dr, s)
    assert p['triggered'] and p['outside'] == ['North', 'South', 'Small']
    moves = [(m['src'], m['dst'], round(m['amount'], 2)) for m in p['switches']]
    assert moves == [('North', 'South', 600.0), ('North', 'Small', 600.0)]
    assert p['switches'][0]['src_fund'] == 'FNA.F' and p['switches'][0]['dst_fund'] == 'FNB.F'


def test_small_switches_are_dropped():
    s = _settings(min_trade=700)
    dr = fd.drift(s, _hold({'FNA.F': 6200, 'FNB.F': 2400, 'FNC.F': 1400}))
    assert fd.proposal(dr, s)['switches'] == []


def test_new_money_beyond_the_gaps_follows_the_targets():
    s = _settings()
    dr = fd.drift(s, _hold({'FNA.F': 5000, 'FNB.F': 3000, 'FNC.F': 2000}))
    buys = {b['sleeve']: round(b['amount'], 2) for b in fd.proposal(dr, s, new_cash=1000)['buys']}
    assert buys == {'North': 500.0, 'South': 300.0, 'Small': 200.0}


def test_holdings_by_depot_and_traspaso():
    trades = pd.DataFrame([
        {'timestamp': '2026-01-05 12:00:00', 'action': 'buy', 'ticker': 'FNA.F', 'shares': 10, 'value': 1000,
         'broker': 'TestBank'},
        {'timestamp': '2026-01-05 12:00:00', 'action': 'buy', 'ticker': 'FNB.F', 'shares': 5, 'value': 500,
         'broker': 'OtherBank'},
        {'timestamp': '2026-02-02 12:00:00', 'action': 'sell', 'ticker': 'FNA.F', 'shares': 4, 'value': 440,
         'broker': 'TestBank', 'traspaso_id': 'x1'},
        {'timestamp': '2026-02-04 12:00:00', 'action': 'buy', 'ticker': 'FNC.F', 'shares': 22, 'value': 440,
         'broker': 'TestBank', 'traspaso_id': 'x1'},
    ])
    h = fd.holdings(trades, _settings(), {'FNA.F': 111.0, 'FNC.F': 20.0})
    assert h.set_index('ticker')['shares'].to_dict() == {'FNA.F': 6.0, 'FNC.F': 22.0}
    assert h.set_index('ticker')['value'].to_dict() == {'FNA.F': 666.0, 'FNC.F': 440.0}
    assert len(fd.holdings(trades, _settings(broker=''), {})) == 3


# ── replay ───────────────────────────────────────────────────────────────────

def _days(n, start='2020-01-01'):
    return pd.bdate_range(start, periods=n)


def test_sleeve_returns_splice_the_stand_in_before_the_fund():
    d = _days(10)
    px = pd.Series(0.01, index=d)
    own = pd.Series(0.02, index=d[5:])
    df, first = fd.sleeve_returns({'FNA.F': own}, {'PXA.DE': px},
                                  {'sleeves': [{'name': 'North', 'target': 100, 'fund': 'FNA.F', 'proxy': 'PXA.DE'}]})
    assert df['North'].tolist() == [0.01] * 5 + [0.02] * 5 and first['North'] == d[5]


def test_simulate_modes():
    d = _days(300)
    r = pd.DataFrame({'a': 0.002, 'b': 0.0}, index=d)
    w = pd.Series({'a': 0.5, 'b': 0.5})
    none, n0 = fd.simulate(r, w, 'none')
    assert n0 == 0 and none.iloc[-1] == pytest.approx(0.5 * 1.002 ** 300 + 0.5)
    band, nb = fd.simulate(r, w, 'band', band_pp=5, band_rel=0)
    assert nb >= 1 and band.iloc[-1] < none.iloc[-1]       # rebalancing sells the winner
    yearly, ny = fd.simulate(r, w, 'yearly')
    assert ny == 1                                         # 2020 and 2021 -> one reset


def test_longest_wait_yearly():
    idx = pd.to_datetime(['2014-12-31', '2015-12-31', '2016-12-30', '2017-12-29', '2018-12-31',
                          '2019-12-31'])
    path = pd.Series([1.0, 0.8, 0.9, 1.05, 0.95, 1.2], index=idx)
    w = fd.longest_wait(path)
    # entry end of 2014 at 1.0: 2017 is above, 2018 below again -> lasting only from 2019
    assert w == {'years': 5, 'start': '01.2015', 'until': 2019, 'open': False}
    still = pd.Series([1.0, 1.2, 0.9, 0.95], index=idx[:4])
    assert fd.longest_wait(still)['open'] is True


def test_annualized_needs_the_full_window():
    d = pd.bdate_range('2021-01-01', '2026-01-01')
    path = pd.Series(np.linspace(1, 2, len(d)), index=d)
    assert fd.annualized(path, 10) is None
    assert fd.annualized(path, 5) == pytest.approx(2 ** (1 / 5) - 1, rel=1e-2)


# ── success of the booked depot ──────────────────────────────────────────────

def test_time_weighted_return_ignores_deposits_and_traspasos():
    d = _days(6, '2026-03-02')
    closes = {'FNA.F': pd.Series([10, 11, 11, 11, 12.1, 12.1], index=d, dtype=float),
              'FNC.F': pd.Series([5.0] * 6, index=d)}
    trades = pd.DataFrame([
        {'timestamp': f'{d[0]:%Y-%m-%d} 12:00:00', 'action': 'buy', 'ticker': 'FNA.F', 'shares': 100,
         'value': 1000, 'broker': 'TestBank'},
        # second deposit at the new price: no return of its own
        {'timestamp': f'{d[2]:%Y-%m-%d} 12:00:00', 'action': 'buy', 'ticker': 'FNA.F', 'shares': 100,
         'value': 1100, 'broker': 'TestBank'},
        # internal switch of half of FNA into FNC on the last day
        {'timestamp': f'{d[5]:%Y-%m-%d} 12:00:00', 'action': 'sell', 'ticker': 'FNA.F', 'shares': 100,
         'value': 1210, 'broker': 'TestBank', 'traspaso_id': 't'},
        {'timestamp': f'{d[5]:%Y-%m-%d} 12:00:00', 'action': 'buy', 'ticker': 'FNC.F', 'shares': 242,
         'value': 1210, 'broker': 'TestBank', 'traspaso_id': 't'},
    ])
    path, value = fd.depot_path(trades, _settings(), closes)
    assert path.iloc[-1] == pytest.approx(1.21)             # 10 -> 12.1, whatever the flows
    assert value.iloc[-1] == pytest.approx(100 * 12.1 + 242 * 5)


def test_compare_since():
    d = _days(3)
    out = fd.compare_since({'a': pd.Series([1.0, 1.1, 1.2], index=d)}, d[0])
    assert out['total'].iloc[0] == pytest.approx(0.2) and out['pa'].iloc[0] is None


# ── factors ──────────────────────────────────────────────────────────────────

_CSV = """This file was created using the 202610 Bloomberg database.

Missing data are indicated by -99.99.

,Mkt-RF,SMB,HML,RMW,CMA,RF
202401    ,1.00    ,0.50   ,-0.20    ,0.10    ,0.30    ,0.40
202402    ,-2.00   ,-99.99 ,0.40     ,0.00    ,0.10    ,0.41

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RMW,CMA,RF
2024   ,11.63  ,-13.88   ,-1.55    ,0.36   ,-1.62    ,5.26
"""


def test_parse_french_csv():
    df = fdata.parse(_CSV)
    assert list(df.index.strftime('%Y-%m-%d')) == ['2024-01-31', '2024-02-29']
    assert df.loc['2024-01-31', 'mkt_rf'] == pytest.approx(0.01) and np.isnan(df.loc['2024-02-29', 'smb'])


def test_store_and_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    fdata.store(fdata.parse(_CSV), str(tmp_path))
    back = fdata.load(str(tmp_path))
    assert len(back) == 2 and fdata.meta(str(tmp_path))['last_month'] == '2024-02'


def test_regression_recovers_known_loadings():
    rng = np.random.default_rng(7)
    idx = pd.date_range('2015-01-31', periods=120, freq='ME')
    f = pd.DataFrame(rng.normal(0, 0.03, (120, 5)), index=idx, columns=list(fdata.FACTORS))
    f['rf'] = 0.001
    y = f['rf'] + 1.0 * f['mkt_rf'] + 0.4 * f['smb'] + 0.3 * f['hml'] + rng.normal(0, 0.002, 120)
    r = fdata.regress(y, f)
    assert r['months'] == 120 and r['coef']['smb'] == pytest.approx(0.4, abs=0.03)
    assert r['coef']['hml'] == pytest.approx(0.3, abs=0.03) and abs(r['coef']['rmw']) < 0.03
    assert r['t']['smb'] > 10 and r['r2'] > 0.95
    assert fdata.regress(y.iloc[:20], f) is None


def test_monthly_drops_the_incomplete_last_month():
    d = pd.bdate_range('2024-01-01', '2024-03-14')
    m = fdata.monthly(pd.Series(0.001, index=d))
    assert list(m.index.strftime('%Y-%m')) == ['2024-01', '2024-02']


# ── locale keys ──────────────────────────────────────────────────────────────

def test_every_key_of_the_page_exists_in_both_languages():
    src = open(os.path.join(ROOT, 'tradinglib', 'factor_depot_page.py'), encoding='utf-8').read()
    used = set(re.findall(r"'(fd\.[a-z0-9_]+)'", src))
    used |= {f'fd.reb_{m}' for m in fd.REBALANCE_MODES}
    used |= {f'fd.err_{c}' for c in ('no_sleeves', 'target_sum', 'dup_name', 'dup_fund', 'no_prices')}
    used |= {f'fd.factor_{c}' for c in ('fresh', 'loaded', 'failed')}
    used |= {f'fd.tilt_{f}_{d}' for f in ('smb', 'hml', 'rmw', 'cma') for d in ('pos', 'neg')}
    used.add('own_trades.tab_factor')
    for lang in ('de', 'en'):
        keys = json.load(open(os.path.join(ROOT, 'locales', f'{lang}.json'), encoding='utf-8'))
        missing = sorted(k for k in used if not keys.get(k))
        assert not missing, (lang, missing)
