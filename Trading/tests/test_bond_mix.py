"""Bond allocation (tradinglib/bond_mix.py): risk budget, duration rule, stress check."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import bond_mix as bm

DUR = {'short': 1.9, 'mid': 7.8, 'long': 16.0}


def _returns(n=800, corr_long=-0.4, seed=1, vols=(0.16, 0.02, 0.06, 0.11)):
    """Synthetic daily returns: depot + three bond sleeves with a chosen depot/long correlation."""
    rng = np.random.default_rng(seed)
    c = np.array([[1.0, 0.0, corr_long / 2, corr_long],
                  [0.0, 1.0, 0.6, 0.4],
                  [corr_long / 2, 0.6, 1.0, 0.85],
                  [corr_long, 0.4, 0.85, 1.0]])
    d = np.array(vols) / np.sqrt(252)
    z = rng.multivariate_normal(np.zeros(4), c * np.outer(d, d), size=n)
    idx = pd.bdate_range('2023-01-02', periods=n)
    return pd.DataFrame(z, index=idx, columns=['depot', 'short', 'mid', 'long'])


def test_splits_cover_the_simplex():
    s = bm.splits(0.5)
    assert set(s) == {(0, 0, 1), (0, 0.5, 0.5), (0, 1, 0), (0.5, 0, 0.5), (0.5, 0.5, 0), (1, 0, 0)}
    assert all(abs(sum(x) - 1) < 1e-9 for x in bm.splits())


def test_duration_band_follows_the_horizon():
    for h in (5, 7, 10):
        for s in bm.allowed_splits(h, DUR):
            d = bm.sleeve_duration(s, DUR)
            assert h / 2 - bm.DURATION_BAND[0] - 1e-9 <= d <= min(h / 2 + bm.DURATION_BAND[1], h) + 1e-9
    # a horizon too short for even the short ETF falls back to the closest split
    assert bm.allowed_splits(1, DUR) == [(1.0, 0.0, 0.0)]


def test_smallest_bond_share_that_meets_the_target():
    r = _returns()
    p = bm.propose(r, 0.08, 7, DUR)
    assert p.ok and p.reachable
    assert p.vol_mix <= 0.08 + 1e-9
    # one step less bonds with the same split would break the target
    vol, corr, _ = bm.covariance(r)
    less = bm.mix_vol(bm._weights(p.bond_share - bm.BOND_STEP, tuple(p.split.values())),
                      vol.to_numpy(), corr.to_numpy())
    assert less > 0.08 - 0.01          # (another split may do slightly better, never far)
    assert p.vol_now > p.vol_mix


def test_more_risk_less_bonds():
    r = _returns()
    shares = [bm.propose(r, tv, 7, DUR).bond_share for tv in (0.06, 0.08, 0.10, 0.12)]
    assert shares == sorted(shares, reverse=True)
    assert shares[0] > shares[-1]


def test_long_bonds_only_while_they_hedge():
    hedge = bm.propose(_returns(corr_long=-0.6, seed=3), 0.08, 10, DUR)
    no_hedge = bm.propose(_returns(corr_long=0.5, seed=3), 0.08, 10, DUR)
    assert hedge.split['long'] > no_hedge.split['long'] or hedge.split['mid'] > no_hedge.split['mid']
    assert hedge.bond_share <= no_hedge.bond_share


def test_correlation_read_conservatively():
    r = _returns(corr_long=-0.5, n=900, seed=5)
    # last year: the hedge disappears -> the higher (positive) correlation must be used
    r.iloc[-252:, 3] = r.iloc[-252:, 0] * 0.5 + r.iloc[-252:, 3] * 0.5
    vol, corr, raw = bm.covariance(r)
    hi, lo = raw[252].at['depot', 'long'], raw[756].at['depot', 'long']
    assert hi > lo
    # the PSD repair may pull the mixed matrix back a little, but it stays near the higher value
    assert corr.at['depot', 'long'] >= lo + 0.75 * (hi - lo)
    assert np.all(np.linalg.eigvalsh(corr.to_numpy()) > -1e-9)


def test_unreachable_target_gives_the_calmest_mix():
    p = bm.propose(_returns(), 0.005, 7, DUR)
    assert p.ok and not p.reachable
    assert p.bond_share > 0.5


def test_existing_bonds_are_never_sold():
    p = bm.propose(_returns(), 0.14, 7, DUR, existing_bonds=0.30)
    assert p.bond_share >= 0.30


def test_too_short_history():
    p = bm.propose(_returns(n=60), 0.08, 7, DUR)
    assert not p.ok and p.reason == 'history'


def test_stress_scenarios_use_the_mix():
    r = _returns(n=900)
    frames = {'x': r.iloc[100:160]}
    p = bm.propose(r, 0.08, 7, DUR, scenario_returns=frames, coverage={'x': 1.0})
    row = p.scenarios.iloc[0]
    assert row['scenario'] == 'x'
    w = bm._weights(p.bond_share, tuple(p.split.values()))
    exp = bm.drawdown(pd.Series(frames['x'].to_numpy() @ w))[1]
    assert row['mix_dd'] == pytest.approx(exp)
    low = bm.propose(r, 0.08, 7, DUR, scenario_returns=frames, coverage={'x': 0.3})
    assert np.isnan(low.scenarios.iloc[0]['mix_dd'])


def test_drawdown():
    tot, dd = bm.drawdown(pd.Series([0.1, -0.5, 0.2]))
    assert tot == pytest.approx(1.1 * 0.5 * 1.2 - 1)
    assert dd == pytest.approx(-0.5)


def test_bond_funds_in_the_depot_count_as_bonds():
    assert bm.is_bond_fund('iShares € Govt Bond 1-3yr UCITS ETF')
    assert bm.is_bond_fund('Xtrackers II Germany Government Bond')
    assert not bm.is_bond_fund('Siemens Energy')
    assert not bm.is_bond_fund('Bondora Group')          # word boundary
    idx = pd.bdate_range('2024-01-01', periods=300)
    rng = np.random.default_rng(0)
    prices = {tk: pd.DataFrame({'Close': 100 * np.cumprod(1 + rng.normal(0, 0.01, 300))}, index=idx)
              for tk in ('A', 'B', 'BND')}
    pos = pd.DataFrame({'ticker': ['A', 'B', 'BND'], 'longName': ['Alpha AG', 'Beta SE', 'Euro Govt Bond ETF'],
                        'currency': ['EUR'] * 3, 'positionValue': [600.0, 200.0, 200.0]})
    dep, existing, per = bm.depot_returns(pos, prices, 'EUR')
    assert existing == pytest.approx(0.2)
    assert list(per.columns) == ['A', 'B']
    r = prices['A']['Close'].pct_change().iloc[1:] * 0.75 + prices['B']['Close'].pct_change().iloc[1:] * 0.25
    pd.testing.assert_series_equal(dep, r.loc[dep.index], check_names=False)


def test_evaluate_and_hint_rules():
    r = _returns(n=800)
    idx = r.index
    prices = {'A': pd.DataFrame({'Close': 100 * np.cumprod(1 + r['depot'].to_numpy())}, index=idx)}
    pos = pd.DataFrame({'ticker': ['A'], 'longName': ['Alpha AG'], 'currency': ['EUR'],
                        'positionValue': [10_000.0]})
    loader = lambda region, cur, db: (r[['short', 'mid', 'long']], DUR,
                                      {m: [('T' + m, 'ETF ' + m)] for m in bm.MATURITIES})
    res = bm.evaluate(pos, prices, {'region': 'eu', 'horizon': 7, 'target_vol': 0.08}, 'EUR',
                      bond_loader=loader)
    assert res['ok'] and res['existing'] == 0
    assert res['amount_switch'] == pytest.approx(res['bond_share'] * 10_000)
    b = res['bond_share']
    assert res['amount_new'] == pytest.approx(b * 10_000 / (1 - b))
    assert bm.needs_hint(res)
    assert bm.changed(res, None)
    assert not bm.changed(res, dict(res))
    moved = dict(res, bond_share=res['bond_share'] + 0.15, gap=res['gap'] + 0.15)
    assert bm.changed(moved, res)
    assert not bm.needs_hint(dict(res, gap=0.05))


def test_review_section_renders(tmp_path, monkeypatch):
    """The depot review section with a stubbed bond loader (no network)."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(bm, 'bond_returns', bm.bond_returns)     # undo the script's stub
    script = tmp_path / 'app.py'
    script.write_text(
        'import numpy as np, pandas as pd\n'
        'from tradinglib import i18n, bond_mix as bm, portfolio_review_page as prp\n'
        'from tests.test_bond_mix import _returns, DUR\n'
        'i18n.load_language("de")\n'
        'r = _returns(n=800)\n'
        'bm.bond_returns = lambda reg, cur, db: (r[["short", "mid", "long"]], DUR,\n'
        '    {m: [("T" + m, "ETF " + m)] for m in bm.MATURITIES})\n'
        'prices = {"A": pd.DataFrame({"Close": 100 * np.cumprod(1 + r["depot"].to_numpy())}, index=r.index)}\n'
        'pos = pd.DataFrame({"ticker": ["A"], "longName": ["Alpha AG"], "currency": ["EUR"],\n'
        '                    "positionValue": [10000.0]})\n'
        'prp._bond_mix(pos, prices, {"name": "balanced", "label": "Ausgewogen"}, "u", "database", "EUR")\n',
        encoding='utf-8')
    root = str(__import__('pathlib').Path(__file__).resolve().parent.parent)
    monkeypatch.syspath_prepend(root)
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, at.exception
    assert any('Ausgewogen' in i.value and 'Staatsanleihen' in i.value for i in at.info)
    assert len(at.metric) == 4 and len(at.dataframe) == 1


def test_deposits_count_as_bonds_already_held():
    r = _returns(n=800)
    prices = {'A': pd.DataFrame({'Close': 100 * np.cumprod(1 + r['depot'].to_numpy())}, index=r.index)}
    pos = pd.DataFrame({'ticker': ['A'], 'longName': ['Alpha AG'], 'currency': ['EUR'],
                        'positionValue': [10_000.0]})
    loader = lambda region, cur, db: (r[['short', 'mid', 'long']], DUR,
                                      {m: [('T' + m, 'ETF ' + m)] for m in bm.MATURITIES})
    opts = {'region': 'eu', 'horizon': 7, 'target_vol': 0.08}
    plain = bm.evaluate(pos, prices, opts, 'EUR', bond_loader=loader)
    res = bm.evaluate(pos, prices, opts, 'EUR', bond_loader=loader, deposits=30_000)
    assert res['deposits'] == 30_000 and res['total'] == 40_000
    assert res['existing'] == pytest.approx(0.75)          # 30k of 40k are deposits
    assert res['bond_share'] >= res['existing'] - 1e-9     # never proposes selling them
    assert res['vol_now'] < plain['vol_now']
    assert not bm.needs_hint(res)                          # already far above the 8 % target's need
    assert bm.evaluate(pos, prices, opts, 'EUR', bond_loader=loader, deposits=None)['existing'] == 0


def test_existing_above_the_grid_is_the_proposal():
    p = bm.propose(_returns(), 0.14, 7, DUR, existing_bonds=0.95)
    assert p.ok and p.bond_share == pytest.approx(0.95)
