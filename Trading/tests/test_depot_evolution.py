"""Relative-dividends rule, dividends, costs and taxes (depot_evolution). Invented figures."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import depot_evolution as de
from tradinglib import depot_weighting as dw


def _payouts(**per_year):
    idx = pd.to_datetime([f'{y}-05-15' for y in range(2015, 2026)])
    return pd.DataFrame({k: float(v) for k, v in per_year.items()}, index=idx)


def _returns(cols=('A', 'B', 'C'), n=1500):
    rng = np.random.default_rng(3)
    return pd.DataFrame(rng.normal(0.0004, 0.012, (n, len(cols))), columns=list(cols),
                        index=pd.bdate_range('2018-01-01', periods=n))


def test_weights_follow_total_payouts():
    w = de.weights(_payouts(A=4, B=2, C=1, D=1), '2026-01-01', 'ABCD')
    assert w.tolist() == pytest.approx([0.5, 0.25, 0.125, 0.125])


def test_nonpayers_keep_their_share_or_get_nothing():
    p = _payouts(A=3, B=1)
    assert de.weights(p, '2026-01-01', 'ABCD').tolist() == pytest.approx([0.375, 0.125, 0.25, 0.25])
    assert de.weights(p, '2026-01-01', 'ABCD', nonpayers='zero').tolist() == pytest.approx([0.75, 0.25, 0, 0])


def test_no_payer_at_all_is_equal_weight():
    assert de.weights(pd.DataFrame(), '2026-01-01', 'AB').tolist() == [0.5, 0.5]


def test_only_payments_before_the_date_count():
    p = _payouts(A=1, B=1)
    before = de.weights(p, '2020-01-01', 'AB')
    p.loc[p.index >= '2020-01-01', 'B'] = 1000.0
    p.loc[pd.Timestamp('2020-01-01'), 'B'] = 1000.0
    pd.testing.assert_series_equal(before, de.weights(p.sort_index(), '2020-01-01', 'AB'))


def test_years_before_the_listing_do_not_count_against_a_title():
    p = _payouts(A=1, B=1)
    p.loc[p.index < '2024-01-01', 'B'] = np.nan
    assert de.weights(p, '2026-01-01', 'AB')['B'] < 0.35
    w = de.weights(p, '2026-01-01', 'AB', first={'A': pd.Timestamp('2010-01-01'),
                                                'B': pd.Timestamp('2023-06-01')})
    # A: mean(0.5, 0.5, 1, 1, 1) = 0.8; B: mean of its two full years = 0.5
    assert w.tolist() == pytest.approx([0.8 / 1.3, 0.5 / 1.3])


def test_dividend_yield_uses_previous_close_and_drops_errors():
    idx = pd.bdate_range('2026-01-05', periods=5)
    closes = {'A': pd.Series([100.0, 110, 120, 130, 140], index=idx)}
    d = pd.Series([2.2, 90.0], index=[idx[2], idx[4]])
    y = de.dividend_yields({'A': d}, closes, idx)
    assert y['A'].tolist() == pytest.approx([0, 0, 0.02, 0, 0])      # 90 of 130 = data error
    tr = de.total_return(closes['A'], d)
    assert tr.pct_change().iloc[2] == pytest.approx(120 / 110 - 1 + 0.02)
    assert tr.pct_change().iloc[3] == pytest.approx(130 / 120 - 1)
    pd.testing.assert_series_equal(de.total_return(closes['A'], pd.Series(dtype=float)), closes['A'])


def test_rebalance_charges_fee_and_tax_with_allowance_and_loss():
    h, b = pd.Series({'A': 80.0, 'B': 20.0}), pd.Series({'A': 40.0, 'B': 20.0})
    even = pd.Series({'A': 0.5, 'B': 0.5})
    free = de.rebalance(h, b, even)
    assert free['holdings'].tolist() == [50, 50] and free['basis'].tolist() == [25, 50]
    x = de.rebalance(h, b, even, fee=0.001, tax_rate=0.25, allowance=5.0)
    assert x['holdings'].sum() == pytest.approx(100 - x['fee'] - x['tax'])
    gain = (80 - x['holdings']['A']) / 2                             # half of every sale is gain
    assert x['tax'] == pytest.approx(0.25 * (gain - 5))
    y = de.rebalance(h, b, even, tax_rate=0.25, loss=40.0)
    assert y['tax'] == 0 and y['loss'] == pytest.approx(25)


def test_off_changes_nothing_and_options_only_add():
    r = _returns()
    tw = pd.Series([0.5, 0.3, 0.2], index=r.columns)
    plain = dw.run(r, tw, horizons=(2,), cap=0.0)
    evo = {'payouts': _payouts(A=3, B=1, C=1), 'first': None, 'nonpayers': 'equal'}
    full = dw.run(r, tw, horizons=(2,), cap=0.0, evo=evo)
    assert de.EVO not in plain[2]['paths'] and plain[2]['paid'] == {}
    assert set(full[2]['paths']) == set(plain[2]['paths']) | {de.EVO}
    for m, p in plain[2]['paths'].items():
        pd.testing.assert_series_equal(p, full[2]['paths'][m])
    assert full['now'][de.EVO].tolist() == pytest.approx([0.6, 0.2, 0.2])


def test_costs_lower_the_result_and_zero_costs_do_not():
    r = _returns()
    tw = pd.Series([0.5, 0.3, 0.2], index=r.columns)
    plain = dw.run(r, tw, horizons=(3,), cap=0.0)[3]
    zero = dw.run(r, tw, horizons=(3,), cap=0.0, costs={'fee': 0.0, 'tax': 0.0, 'allowance': 0.0})[3]
    cost = dw.run(r, tw, horizons=(3,), cap=0.0, costs={'fee': 0.01, 'tax': 0.25, 'allowance': 0.0})[3]
    for m in dw.METHODS:
        pd.testing.assert_series_equal(plain['paths'][m], zero['paths'][m])
        assert cost['paths'][m].iloc[-1] < plain['paths'][m].iloc[-1]
        assert cost['paid'][m]['fee'] > 0


def test_tax_on_dividends_leaves_the_inputs_alone():
    idx = pd.bdate_range('2026-01-05', periods=4)
    close, pay = pd.Series([10.0, 10, 10, 10], index=idx), pd.Series([0.5], index=[idx[1]])
    gross = de.total_return(close, pay).pct_change().iloc[1:]
    inputs = {'stocks': gross.to_frame('A'), 'closes': {'A': close, 'IDX': close},
              'dividends': {'A': pay, 'IDX': pay},
              'proxies': {'A': gross}, 'proxy_names': {'A': 'IDX'}}
    out = de.tax_dividends(inputs, 0.2)
    assert out['stocks']['A'].iloc[0] == out['proxies']['A'].iloc[0] == pytest.approx(0.04)
    assert inputs['stocks']['A'].iloc[0] == pytest.approx(0.05)


def test_bond_and_depot_prices_include_payments(monkeypatch):
    """The replay once used plain prices: payers and distributing bond funds looked too bad."""
    from tradinglib import bond_mix as bm
    from tradinglib import depot_whatif as wi
    idx = pd.bdate_range('2026-01-05', periods=30)
    flat = pd.DataFrame({'Close': 100.0}, index=idx)
    monkeypatch.setattr('tradinglib.market_data.download', lambda *a, **k: flat.copy())
    monkeypatch.setattr(de, 'load_dividends', lambda tks, workers=4: {
        tk: pd.Series([2.0], index=[idx[10]]) for tk in tks})
    assert bm._raw_close('FUND').iloc[-1] == 100
    assert bm._remote_close('FUND').iloc[-1] == pytest.approx(102)
    monkeypatch.setattr(bm, 'bond_returns', lambda *a, **k: (pd.DataFrame(), {}, {}))
    pos = pd.DataFrame({'ticker': ['AAA.DE'], 'longName': ['Example AG'],
                        'positionValue': [1000.0], 'currency': ['EUR']})
    inp = wi.load_inputs(pos, 'EUR', commodity='none')
    assert (1 + inp['stocks']['AAA.DE']).prod() == pytest.approx(1.02)
    assert inp['closes']['AAA.DE'].iloc[-1] == 100


def test_note_names_payers_the_source_did_not_deliver(tmp_path, monkeypatch):
    import sqlite3
    con = sqlite3.connect(tmp_path / 'asset_info.db')
    con.execute('CREATE TABLE asset_info (ticker TEXT, dividendRate TEXT)')
    con.executemany('INSERT INTO asset_info VALUES (?, ?)',
                    [('PAYS', '1.2'), ('LOST', '0.8'), ('NONE', None), ('ZERO', '0')])
    con.commit()
    con.close()
    div = {'PAYS': pd.Series([1.2], index=[pd.Timestamp('2025-05-15')]), 'LOST': pd.Series(dtype=float)}
    held = ['PAYS', 'LOST', 'NONE', 'ZERO', 'UNKNOWN']
    monkeypatch.setenv('TradingDB', str(tmp_path))
    assert de.missing_payments(div, held) == ['LOST']
    monkeypatch.setenv('TradingDB', str(tmp_path / 'empty'))
    assert de.missing_payments(div, held) == []
