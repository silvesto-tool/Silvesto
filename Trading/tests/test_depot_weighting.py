"""Weighting rules for the depot replay (depot_weighting)."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import depot_weighting as dw
from tradinglib import depot_whatif as wi


def _returns(n_days=1500, vols=(0.005, 0.01, 0.02, 0.03), seed=1, corr_pair=False):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range('2018-01-01', periods=n_days)
    data = {f'A{i}': rng.normal(0.0003, v, n_days) for i, v in enumerate(vols)}
    if corr_pair:   # A3 almost a copy of A2
        data['A3'] = data['A2'] + rng.normal(0, 0.002, n_days)
    return pd.DataFrame(data, index=idx)


def _today_w(cols):
    return pd.Series(np.arange(1, len(cols) + 1, dtype=float), index=cols) / sum(range(1, len(cols) + 1))


def test_cap_weights_redistributes_and_respects_floor():
    w = dw.cap_weights(pd.Series([0.7, 0.2, 0.1], index=list('abc')), 0.4)
    assert w.sum() == pytest.approx(1)
    assert w.max() <= 0.4 + 1e-9
    assert w['b'] / w['c'] == pytest.approx(2.0)          # excess shared in proportion
    # 3 positions cannot reach 100 % at 20 % each -> cap raised to 1/3
    w2 = dw.cap_weights(pd.Series([0.7, 0.2, 0.1], index=list('abc')), 0.2)
    assert w2.to_numpy() == pytest.approx([1 / 3] * 3)


def test_ledoit_wolf_matches_sklearn():
    sk = pytest.importorskip('sklearn.covariance')
    x = _returns(n_days=300, corr_pair=True).to_numpy()
    assert dw.ledoit_wolf(x) == pytest.approx(sk.LedoitWolf().fit(x).covariance_, rel=1e-9)


def test_invvol_inverse_to_volatility():
    r = _returns()
    w = dw.weights_for('invvol', r, _today_w(r.columns))
    sd = r.tail(dw.LOOKBACK).std()
    assert (w * sd).to_numpy() == pytest.approx(np.full(4, (w * sd).mean()), rel=1e-9)


def test_erc_equal_risk_contributions():
    r = _returns(corr_pair=True)
    w = dw.weights_for('erc', r, _today_w(r.columns))
    cov = dw._cov(r.tail(dw.LOOKBACK))
    rc = w * (cov @ w)
    assert (rc / rc.sum()).to_numpy() == pytest.approx(np.full(4, 0.25), abs=1e-3)


def test_minvar_beats_equal_and_keeps_cap():
    r = _returns()
    cov = dw._cov(r.tail(dw.LOOKBACK))
    w = dw.weights_for('minvar', r, _today_w(r.columns), cap=0.4)
    eq = pd.Series(0.25, index=r.columns)
    assert w.max() <= 0.4 + 1e-6 and w.sum() == pytest.approx(1)
    assert float(w @ cov @ w) < float(eq @ cov @ eq)


def test_hrp_sums_to_one_and_favours_quiet():
    r = _returns(corr_pair=True)
    w = dw.weights_for('hrp', r, _today_w(r.columns))
    assert w.sum() == pytest.approx(1) and (w > 0).all()
    assert w['A0'] > w['A2']


def test_depot_rule_equals_whatif_depot_row():
    r = _returns()
    tw = _today_w(r.columns)
    window = r.loc['2020-01-01':]
    p, _ = dw.simulate(window, r, 'depot', tw, 'yearly')
    ref = wi.simulate(window, tw, 'yearly')
    pd.testing.assert_series_equal(p, ref, check_names=False)


@pytest.mark.parametrize('method', ['invvol', 'erc', 'minvar', 'hrp'])
def test_causal_future_does_not_change_past(method):
    r = _returns()
    tw = _today_w(r.columns)
    window = r.loc['2020-01-01':]
    p_full, _ = dw.simulate(window, r, method, tw, 'yearly', cap=0.5)
    cut = '2021-06-30'
    r_cut = r.loc[:cut]
    p_cut, _ = dw.simulate(r_cut.loc['2020-01-01':], r_cut, method, tw, 'yearly', cap=0.5)
    pd.testing.assert_series_equal(p_full.loc[:cut], p_cut, check_names=False)


def test_market_benchmark_matches_whatif_market_row():
    from tests.test_depot_whatif import _inputs
    inp = _inputs()
    rets, w = dw.market_mix(inp)
    assert list(w.index) == ['^GDAXI'] and w.sum() == pytest.approx(1)
    out = dw.run(dw.position_returns(inp), inp['weights'], horizons=(5,),
                 benchmark=(rets, w), today=pd.Timestamp('2026-12-08'))
    res = out[5]
    p = res['paths'][wi.MARKET]
    ref = wi.simulate(rets.reindex(p.index[1:]).fillna(0.0), w, 'yearly')
    pd.testing.assert_series_equal(p, ref, check_names=False)
    assert np.isnan(res['turnover'][wi.MARKET])


def test_cost_weights_take_out_the_gain():
    pos = pd.DataFrame({'ticker': ['WIN', 'FLAT', 'LOSS', 'NOGAIN'],
                        'positionValue': [3000.0, 1000.0, 500.0, 1000.0],
                        'gainPct': [200.0, 0.0, -50.0, np.nan]})
    w = dw.cost_weights(pos, ['WIN', 'FLAT', 'LOSS', 'NOGAIN', 'MISSING'])
    # cost: 1000 / 1000 / 1000 / 1000 (no gain = today's value) / 0
    assert w.to_numpy() == pytest.approx([0.25, 0.25, 0.25, 0.25, 0.0])


def test_cost_rule_in_run():
    r = _returns()
    tw = _today_w(r.columns)
    cw = pd.Series(0.25, index=r.columns)
    out = dw.run(r, tw, horizons=(2,), cost_w=cw)
    res = out[2]
    assert list(res['metrics'])[:2] == ['depot', dw.COST]
    # fixed weights, reset yearly: same path as 'depot' with the cost weights
    window = r.loc[r.index > res['start'] - pd.Timedelta(days=1)]
    ref, _ = dw.simulate(window, r, 'depot', cw, 'yearly')
    pd.testing.assert_series_equal(res['paths'][dw.COST], ref, check_names=False)
    assert out['now'][dw.COST].to_numpy() == pytest.approx(np.full(4, 0.25))


def test_run_reports_turnover_and_today_weights():
    r = _returns()
    out = dw.run(r, _today_w(r.columns), horizons=(2, 10), rebalance='yearly', cap=0.0)
    # 10 years asked, ~6 years of data: start moves past the first look-back window
    assert out[10]['start'] > r.index[dw.LOOKBACK - 1]
    res = out[2]
    assert set(res['metrics']) == set(dw.METHODS)
    assert res['turnover']['equal'] > 0                 # drift back to 1/N every year
    for m, w in out['now'].items():
        assert w.sum() == pytest.approx(1), m
    none = dw.run(r, _today_w(r.columns), horizons=(2,), rebalance='none')
    assert np.isnan(none[2]['turnover']['equal'])
