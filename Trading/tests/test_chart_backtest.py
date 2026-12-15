"""Backtest of chart markers (tradinglib.chart_backtest)."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import chart_backtest as cb


def _frame(close, opn=None, position=None):
    idx = pd.date_range('2025-01-01', periods=len(close), freq='B')
    df = pd.DataFrame({'Close': np.asarray(close, dtype=float)}, index=idx)
    df['Open'] = np.asarray(opn if opn is not None else close, dtype=float)
    if position is not None:
        df['position'] = position
    return df


def test_signal_pairs_alternate_and_keep_open_position():
    assert cb.signal_pairs([0, 1, 0, -1, 0, 1, 0]) == [(1, 3), (5, None)]
    assert cb.signal_pairs([-1, 0, 1, 1, -1, -1]) == [(2, 4)]


def test_next_open_fills_on_the_following_bar():
    df = _frame([10, 11, 12, 13, 14], opn=[10, 10.5, 11.5, 12.5, 13.5],
                position=[1, 0, -1, 0, 0])
    tr = cb.trades(df, fill='next_open', fee_pct=0)
    assert len(tr) == 1
    row = tr.iloc[0]
    assert row.entry_price == 10.5 and row.exit_price == 12.5
    assert row.entry_date == df.index[1] and row.exit_date == df.index[3]
    assert row.bars == 2 and not row.open
    assert row.return_pct == pytest.approx((12.5 / 10.5 - 1) * 100)


def test_close_fill_uses_the_signal_bar():
    df = _frame([10, 11, 12, 13], position=[1, 0, -1, 0])
    tr = cb.trades(df, fill='close', fee_pct=0)
    assert tr.iloc[0].entry_price == 10 and tr.iloc[0].exit_price == 12


def test_fees_on_both_sides_but_not_on_an_open_position():
    df = _frame([10, 10, 12, 12, 12, 15], position=[1, 0, -1, 1, 0, 0])
    tr = cb.trades(df, fill='close', fee_pct=1.0)
    assert tr.iloc[0].return_pct == pytest.approx((12 * 0.99 / (10 * 1.01) - 1) * 100)
    assert bool(tr.iloc[1].open)
    assert tr.iloc[1].return_pct == pytest.approx((15 / (12 * 1.01) - 1) * 100)


def test_signals_on_the_last_bar():
    # Entry signal on the last bar: no following bar, no trade.
    df = _frame([10, 11, 12], position=[0, 0, 1])
    assert cb.trades(df, fill='next_open').empty
    # Exit signal on the last bar: not executed yet, position still open.
    df = _frame([10, 11, 12, 13], position=[1, 0, 0, -1])
    tr = cb.trades(df, fill='next_open', fee_pct=0)
    assert bool(tr.iloc[0].open) and tr.iloc[0].exit_price == 13


@pytest.mark.parametrize('fill', cb.FILLS)
def test_equity_ends_at_the_compounded_trade_returns(fill):
    rng = np.random.default_rng(1)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.01, 120))
    opn = close * (1 + rng.normal(0, 0.003, 120))
    pos = np.zeros(120)
    pos[[5, 30, 61, 90]] = 1
    pos[[20, 50, 80]] = -1                  # last trade stays open
    df = _frame(close, opn=opn, position=pos)
    res = cb.summary(df, fill=fill, fee_pct=0.1, runs=5)
    expected = (np.prod(1 + res['trades']['return_pct'] / 100) - 1) * 100
    assert res['total_return'] == pytest.approx(expected, rel=1e-9)
    assert res['n_trades'] == 4 and res['n_open'] == 1


def test_random_runs_keep_trades_and_holding_times():
    rng = np.random.default_rng(2)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.01, 200))
    pos = np.zeros(200)
    pos[[10, 60, 120]] = 1
    pos[[30, 100, 150]] = -1
    df = _frame(close, position=pos)
    tr = cb._trade_rows(df, cb.signal_pairs(pos), 'next_open', 0.1)
    a = cb.random_runs(df, tr, runs=20, seed=7)
    b = cb.random_runs(df, tr, runs=20, seed=7)
    assert len(a) == 20 and np.array_equal(a, b)
    holds = tr['bars'].to_numpy()
    for seed in range(30):
        pairs = cb.random_pairs(len(df), holds, 'next_open', np.random.default_rng(seed))
        assert sorted(x - e for e, x in pairs) == sorted(holds)
        assert all(x1 < e2 for (_, x1), (e2, _) in zip(pairs, pairs[1:]))
        assert pairs[0][0] >= 0 and pairs[-1][1] <= len(df) - 2   # exit still fills

def test_always_in_the_market_equals_every_random_run():
    close = np.linspace(100, 150, 50)
    pos = np.zeros(50)
    pos[0] = 1
    pos[-2] = -1
    df = _frame(close, position=pos)
    res = cb.summary(df, fill='next_open', fee_pct=0, runs=10)
    assert np.allclose(res['random'], res['total_return'])


def test_no_markers_gives_empty_result():
    df = _frame([10, 11, 12, 13], position=[0, 0, 0, 0])
    res = cb.summary(df)
    assert res['n_trades'] == 0 and res['total_return'] == 0
    assert np.isnan(res['win_rate']) and len(res['random']) == 0
    assert res['buy_hold_return'] == pytest.approx((13 / 10 / 1.001 - 1) * 100)


def test_markers_from_the_signal_engine():
    from tradinglib.indicator import indicator
    rng = np.random.default_rng(3)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.015, 150))
    df = _frame(close)
    df['High'], df['Low'] = df['Close'] * 1.01, df['Close'] * 0.99
    df['sma'] = df['Close'].rolling(10).mean()
    out = indicator.buy_sell(df, buy_query='Close > sma', sell_query='Close < sma')
    res = cb.summary(out, fill='close', fee_pct=0)
    assert res['n_trades'] == int((out['position'] == 1).sum())
    assert res['n_trades'] > 3
