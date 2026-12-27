"""tax_trades: German loss pots, allowance, fund exemption, Spain, drag, buy-and-hold."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import tax_trades as tx

R = 0.26375


def _t(rows):
    return pd.DataFrame(rows, columns=['sell_date', 'gain', 'fund'])


def test_one_year_stock_and_fund_with_allowance():
    y = tx.yearly(_t([('2025-03-01', 5000.0, False), ('2025-05-01', -2000.0, False),
                      ('2025-07-01', 1000.0, True)]))
    assert len(y) == 1
    # stocks 3000 + ETF 1000 * 70 % = 3700, minus 1000 allowance
    assert y['taxable'].iloc[0] == pytest.approx(3700)
    assert y['tax'].iloc[0] == pytest.approx(2700 * R)
    assert y['net'].iloc[0] == pytest.approx(4000 - 2700 * R)


def test_stock_losses_only_offset_stock_gains_and_carry():
    y = tx.yearly(_t([('2024-03-01', -3000.0, False), ('2024-06-01', 2000.0, True),
                      ('2025-02-01', 4000.0, False)]))
    a, b = y.iloc[0], y.iloc[1]
    assert a['taxable'] == pytest.approx(1400)          # the stock loss does not touch the ETF gain
    assert a['carry_stock'] == pytest.approx(-3000)
    assert a['tax'] == pytest.approx(400 * R)
    assert b['taxable'] == pytest.approx(1000)          # 4000 stock gain - 3000 carried
    assert b['tax'] == pytest.approx(0) and b['carry_stock'] == 0


def test_general_losses_offset_stock_gains():
    y = tx.yearly(_t([('2025-01-10', -1000.0, True), ('2025-02-10', 2000.0, False)]))
    assert y['taxable'].iloc[0] == pytest.approx(1300)  # 2000 - 1000 * 70 %
    y2 = tx.yearly(_t([('2025-01-10', -5000.0, True), ('2025-02-10', 2000.0, False)]))
    assert y2['tax'].iloc[0] == 0 and y2['carry_other'].iloc[0] == pytest.approx(-1500)


def test_spain_progressive_per_person_one_pot():
    y = tx.yearly(_t([('2025-03-01', 10000.0, False)]), regime='es')
    assert y['tax'].iloc[0] == pytest.approx(6000 * 0.19 + 4000 * 0.21)
    y2 = tx.yearly(_t([('2025-03-01', 10000.0, False)]), regime='es', persons=2)
    assert y2['tax'].iloc[0] == pytest.approx(2 * 5000 * 0.19)
    # one pot: a stock loss offsets a fund gain, no exemption
    y3 = tx.yearly(_t([('2025-03-01', -4000.0, False), ('2025-04-01', 5000.0, True)]), regime='es')
    assert y3['taxable'].iloc[0] == pytest.approx(1000)
    assert tx.yearly(_t([('2025-03-01', 5000.0, False)]), regime='off')['tax'].iloc[0] == 0


def test_drag_shrinks_later_years():
    trades = _t([('2024-06-01', 5000.0, False), ('2025-06-01', 5000.0, False)])
    s = tx.summary(trades, capital=10000.0)
    t1 = 4000 * R
    scale = 1 - t1 / 15000
    assert s['tax'] == pytest.approx(2 * t1)
    assert s['net'] == pytest.approx(10000 - 2 * t1)
    assert s['net_drag'] == pytest.approx((5000 - t1) * (1 + scale))
    assert s['net_drag'] < s['net']
    assert tx.summary(trades)['net_drag'] == pytest.approx(s['net'])   # no capital, no drag


def test_open_positions_taxed_with_carried_losses():
    trades = _t([('2025-06-01', -3000.0, False)])
    s = tx.summary(trades, open_gain=5000.0)
    # 5000 open stock gain - 3000 carried stock loss - 1000 allowance
    assert s['open_tax'] == pytest.approx(1000 * R)
    assert s['net_liquidated'] == pytest.approx(-3000 + 5000 - 1000 * R)


def test_hold_after_tax_etf_and_stock():
    assert tx.hold_after_tax(10000.0) == pytest.approx(10000 - 6000 * R)
    assert tx.hold_after_tax(10000.0, fund=False) == pytest.approx(10000 - 9000 * R)
    assert tx.hold_after_tax(-500.0) == -500.0


def test_backtest_trades_splits_open_and_marks_funds():
    df = pd.DataFrame({'ticker': ['AAA', 'FND', 'BBB'], 'gain': [100.0, 50.0, 30.0],
                       'sellDate': ['2025-01-02', '2025-02-03', '2025-03-04'],
                       'sellVolume': [1.0, 2.0, np.nan]})
    closed, open_gain = tx.backtest_trades(df, {'FND'})
    assert list(closed['fund']) == [False, True] and open_gain == pytest.approx(30)


def test_buy_hold_benchmark_has_after_tax_columns():
    from tradinglib import backtest_widgets as bw
    df = pd.DataFrame({'Strategy': ['S'] * 3, 'ticker': ['A', 'B', 'C'],
                       'buyDate': ['2024-01-02', '2024-06-03', '2025-01-02'],
                       'sellDate': ['2024-03-01', '2025-02-03', None],
                       'buyValueEUR': [1000.0] * 3, 'gain': [3000.0, -1000.0, 500.0],
                       'sellVolume': [1.0, 1.0, np.nan], 'stockIndex': ['^X'] * 3})
    prices = {'^X': {'after': 100.0, 'before': 120.0}}
    rows = bw.compute_buy_hold_benchmark(df, {'S': {'^X': 10000.0}},
                                         lambda i, d, m: prices[i][m], eval_date='2025-06-30')
    r = rows[0]
    assert r['bh_gain'] == pytest.approx(2000)
    assert r['bh_net'] == pytest.approx(2000 - 400 * R)
    s = tx.summary(tx.backtest_trades(df)[0], 500.0, capital=10000.0)
    assert r['net_pot'] == pytest.approx(round(s['net_liquidated'], 2))
    assert r['edge_net'] == pytest.approx(round(s['net_liquidated'] - r['bh_net'], 2), abs=0.02)


# ── household switches, Spanish two-month rule and four-year carry ─────────

def test_household_units_and_allowances():
    from tradinglib import withdrawal_simulation as ws
    assert ws.tax_units(2, shared=True, joint=False) == (2, 2)
    assert ws.tax_units(2, shared=False, joint=False) == (1, 1)
    assert ws.tax_units(2, shared=True, joint=True) == (1, 2)
    assert ws.tax_units(1, shared=True, joint=True) == (1, 1)
    u, a = ws.tax_units(np.array([2, 1, 0]), shared=True, joint=False)
    assert list(u) == [2, 1, 1] and list(a) == [2, 1, 0]


def test_spain_joint_assessment_one_scale():
    trades = _t([('2025-03-01', 20000.0, False)])
    single = tx.setup('es', 1)
    shared = tx.setup('es', 2, shared=True, joint=False)
    owner = tx.setup('es', 2, shared=False, joint=False)
    joint = tx.setup('es', 2, shared=True, joint=True)
    one = 6000 * 0.19 + 14000 * 0.21
    assert tx.yearly(trades, single)['tax'].iloc[0] == pytest.approx(one)
    assert tx.yearly(trades, owner)['tax'].iloc[0] == pytest.approx(one)
    assert tx.yearly(trades, joint)['tax'].iloc[0] == pytest.approx(one)
    assert tx.yearly(trades, shared)['tax'].iloc[0] == pytest.approx(2 * (6000 * 0.19 + 4000 * 0.21))
    assert tx.household_key(joint) == 'joint' and tx.household_key(owner) == 'owner'


def test_germany_joint_or_shared_doubles_the_allowance():
    trades = _t([('2025-03-01', 5000.0, False)])
    assert tx.yearly(trades, tx.setup('de', 2, joint=True))['tax'].iloc[0] == pytest.approx(3000 * R)
    assert tx.yearly(trades, tx.setup('de', 2, shared=True))['tax'].iloc[0] == pytest.approx(3000 * R)
    assert tx.yearly(trades, tx.setup('de', 2, shared=False))['tax'].iloc[0] == pytest.approx(4000 * R)


def _lots(rows):
    return pd.DataFrame(rows, columns=['ticker', 'buy_date', 'sell_date', 'gain', 'fund'])


def test_two_month_rule_moves_the_loss_to_the_repurchase():
    # loss sold 2025-12-10, same ticker bought back 2025-12-20 and sold with a gain in 2026
    trades = _lots([('AAA', '2025-06-01', '2025-12-10', -4000.0, False),
                    ('BBB', '2025-02-01', '2025-11-01', 5000.0, False),
                    ('AAA', '2025-12-20', '2026-03-01', 3000.0, False)])
    y = tx.yearly(trades, 'es')
    a, b = y.iloc[0], y.iloc[1]
    assert a['taxable'] == pytest.approx(5000) and a['wash_n'] == 1   # loss does not count in 2025
    assert b['taxable'] == pytest.approx(0) and b['carry_other'] == pytest.approx(-1000)
    # Germany has no such rule: the loss counts at once
    yd = tx.yearly(trades, 'de')
    assert yd['taxable'].iloc[0] == pytest.approx(1000)   # 5000 - 4000, before the allowance


def test_two_month_rule_only_inside_the_window_and_while_held():
    late = _lots([('AAA', '2025-01-02', '2025-03-01', -1000.0, False),
                  ('AAA', '2025-06-01', '2025-08-01', 500.0, False)])      # bought 3 months later
    assert tx.yearly(late, 'es')['wash_n'].sum() == 0
    sold_before = _lots([('AAA', '2025-02-01', '2025-02-20', 500.0, False),  # bought and sold before
                         ('AAA', '2025-01-02', '2025-03-01', -1000.0, False)])
    assert tx.yearly(sold_before, 'es')['wash_n'].sum() == 0
    held = _lots([('AAA', '2025-02-01', '2025-05-20', 500.0, False),         # bought before, still held
                  ('AAA', '2025-01-02', '2025-03-01', -1000.0, False)])
    assert tx.yearly(held, 'es')['wash_n'].sum() == 1


def test_two_month_rule_waits_on_open_position():
    df = pd.DataFrame({'ticker': ['AAA', 'AAA'], 'buyDate': ['2025-01-02', '2025-03-10'],
                       'sellDate': ['2025-03-01', None], 'gain': [-2000.0, 3000.0],
                       'sellVolume': [1.0, np.nan]})
    s = tx.backtest_summary(df, tx.setup('es'))
    assert s['deferred_open'] == pytest.approx(-2000)
    assert s['tax'] == 0
    # sold today: 3000 open gain - 2000 waiting loss
    assert s['open_tax'] == pytest.approx(1000 * 0.19)


def test_spain_losses_expire_after_four_years():
    trades = _t([('2020-05-01', -3000.0, False), ('2025-05-01', 3000.0, False)])
    y = tx.yearly(trades, 'es')
    assert y.set_index('year').loc[2025, 'taxable'] == pytest.approx(3000)
    y2 = tx.yearly(_t([('2021-05-01', -3000.0, False), ('2025-05-01', 3000.0, False)]), 'es')
    assert y2.set_index('year').loc[2025, 'taxable'] == pytest.approx(0)
    # Germany: no limit
    yd = tx.yearly(trades, 'de')
    assert yd.set_index('year').loc[2025, 'tax'] == pytest.approx(0)


def test_setup_of_reads_simulator_settings(monkeypatch):
    from tradinglib import system_config
    vals = {'wd_settings': {'tax': 'es', 'hh': 'couple'},
            'wd_tax': {'regime': 'de'},
            'wd_tax_brackets': {'es': [[10000.0, 20.0], [None, 25.0]]},
            tx.HOUSEHOLD_KEY: {'shared': True, 'joint': True}}

    class _SC:
        def __init__(self, username=None):
            pass

        def get_value(self, key, default=None):
            return vals.get(key, default)
    monkeypatch.setattr(system_config, 'SystemConfig', _SC)
    s = tx.setup_of('someone')
    assert s['regime'] == 'es' and s['persons'] == 2 and s['joint'] and s['shared']
    assert s['brackets'][0] == (10000.0, 0.20)
    vals.pop('wd_settings')
    assert tx.setup_of('someone')['regime'] == 'de'


def test_fund_tickers_accepts_arrays():
    # the callers pass df['ticker'].unique() -- a numpy array, whose truth value is ambiguous
    arr = pd.Series(['AAA', 'BBB', 'AAA']).unique()
    assert tx.fund_tickers(arr, db_path='no_such_dir') == set()
    assert tx.fund_tickers(None) == set()


def test_render_after_tax_shows_block_with_several_tickers():
    from streamlit.testing.v1 import AppTest

    def app():
        import pandas as pd
        from tradinglib import backtest_widgets as bw
        df = pd.DataFrame({'ticker': ['AAA', 'BBB', 'CCC'], 'gain': [500.0, -200.0, 300.0],
                           'buyDate': ['2025-01-02', '2025-02-03', '2025-03-04'],
                           'sellDate': ['2025-04-01', '2025-05-02', None],
                           'sellVolume': [1.0, 1.0, None]})
        bw.render_after_tax(df, system_currency='EUR', budget=10000.0)

    at = AppTest.from_function(app, default_timeout=60)
    at.run()
    assert not at.exception
    assert any('🧾' in m.value for m in at.markdown)
    assert len(at.metric) == 4
