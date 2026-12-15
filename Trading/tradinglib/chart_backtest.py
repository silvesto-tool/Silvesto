"""Backtest of the buy/sell markers of one chart (no Streamlit).

Reads the ``position`` column that ``indicator.buy_sell`` writes (1 = entry,
-1 = exit, 0 = nothing) — the markers drawn in the chart — and turns them into
trades, an equity curve, key figures and a comparison with random entries.

One position at a time, long only, the whole capital in the position. The
period is the chart's own (as of date and range slider included).

Fill: ``next_open`` (default) executes a signal at the open of the following
bar — a signal is only known after the close. ``close`` executes on the close
of the signal bar, which is how the chart draws the markers; slightly
flattering. A signal on the last bar has no following bar yet: an entry there
is not taken, an exit there leaves the position open (valued at the last
close).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FILLS = ('next_open', 'close')
RANDOM_RUNS = 50


def _prices(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    close = pd.to_numeric(df['Close'], errors='coerce').to_numpy(dtype=float)
    if 'Open' in df.columns:
        opn = pd.to_numeric(df['Open'], errors='coerce').to_numpy(dtype=float)
        opn = np.where(np.isfinite(opn) & (opn > 0), opn, close)
    else:
        opn = close.copy()
    return opn, close


def _fill_bar(signal_bar: int, fill: str) -> int:
    return signal_bar + 1 if fill == 'next_open' else signal_bar


def _fill_price(opn, close, bar: int, fill: str) -> float:
    return float(opn[bar] if fill == 'next_open' else close[bar])


def signal_pairs(position) -> list[tuple[int, int | None]]:
    """(entry signal bar, exit signal bar or None) from a position column."""
    pos = np.asarray(position, dtype=float)
    pairs, entry = [], None
    for i, p in enumerate(pos):
        if p == 1 and entry is None:
            entry = i
        elif p == -1 and entry is not None:
            pairs.append((entry, i))
            entry = None
    if entry is not None:
        pairs.append((entry, None))
    return pairs


def _trade_rows(df, pairs, fill, fee_pct):
    """Trade table for signal-bar pairs; entries without a fill bar are dropped."""
    opn, close = _prices(df)
    n = len(close)
    fee = fee_pct / 100.0
    idx = df.index
    rows = []
    for e_sig, x_sig in pairs:
        e_bar = _fill_bar(e_sig, fill)
        if e_bar >= n:
            continue                              # entry signal on the last bar
        entry = _fill_price(opn, close, e_bar, fill)
        x_bar = None if x_sig is None else _fill_bar(x_sig, fill)
        is_open = x_bar is None or x_bar >= n
        if is_open:
            x_bar, exit_ = n - 1, float(close[-1])
        else:
            exit_ = _fill_price(opn, close, x_bar, fill)
        if not (np.isfinite(entry) and np.isfinite(exit_) and entry > 0):
            continue
        # An open position pays no exit fee: it has not been sold.
        ret = (exit_ * (1 if is_open else 1 - fee)) / (entry * (1 + fee)) - 1.0
        rows.append({'entry_date': idx[e_bar], 'entry_price': entry,
                     'exit_date': idx[x_bar], 'exit_price': exit_,
                     'bars': int(x_bar - e_bar), 'return_pct': ret * 100.0,
                     'open': bool(is_open), '_e': e_bar, '_x': x_bar})
    cols = ['entry_date', 'entry_price', 'exit_date', 'exit_price', 'bars',
            'return_pct', 'open', '_e', '_x']
    return pd.DataFrame(rows, columns=cols)


def trades(df: pd.DataFrame, fill: str = 'next_open', fee_pct: float = 0.1) -> pd.DataFrame:
    """Trades from the ``position`` markers of a chart frame.

    Columns: entry_date, entry_price, exit_date, exit_price, bars (in the
    market), return_pct (after fees on both sides), open (still held at the
    end, valued at the last close).
    """
    if fill not in FILLS:
        raise ValueError(f'fill must be one of {FILLS}')
    if df is None or df.empty or 'position' not in df.columns:
        return _trade_rows(pd.DataFrame({'Close': []}), [], fill, fee_pct).drop(columns=['_e', '_x'])
    t = _trade_rows(df, signal_pairs(df['position'].fillna(0)), fill, fee_pct)
    return t


def equity(df: pd.DataFrame, tr: pd.DataFrame, fill: str = 'next_open',
           fee_pct: float = 0.1) -> pd.Series:
    """Equity per bar (start 1.0) for the trades of ``trades`` (with _e/_x)."""
    opn, close = _prices(df)
    n = len(close)
    fee = fee_pct / 100.0
    growth = np.ones(n)
    with np.errstate(divide='ignore', invalid='ignore'):
        cc = np.r_[1.0, close[1:] / close[:-1]]
    for e, x, is_open in zip(tr['_e'], tr['_x'], tr['open']):
        e, x = int(e), int(x)
        if fill == 'next_open':
            growth[e] *= close[e] / opn[e] / (1 + fee)
            if x > e:
                growth[e + 1:x] *= cc[e + 1:x]
                if is_open:
                    growth[x] *= cc[x]
                else:
                    growth[x] *= opn[x] / close[x - 1] * (1 - fee)
        else:
            growth[e] /= (1 + fee)
            growth[e + 1:x + 1] *= cc[e + 1:x + 1]
            if not is_open:
                growth[x] *= (1 - fee)
    growth = np.where(np.isfinite(growth), growth, 1.0)
    return pd.Series(np.cumprod(growth), index=df.index, name='equity')


def buy_and_hold(df: pd.DataFrame, fee_pct: float = 0.1) -> pd.Series:
    """Bought on the first close, held to the end (one entry fee)."""
    _, close = _prices(df)
    if not len(close) or not np.isfinite(close[0]) or close[0] <= 0:
        return pd.Series(1.0, index=df.index, name='buy_hold')
    s = pd.Series(close / close[0] / (1 + fee_pct / 100.0), index=df.index).ffill().fillna(1.0)
    return s.rename('buy_hold')


def max_drawdown(curve: pd.Series) -> float:
    """Largest fall from a running high, in percent (<= 0)."""
    if curve is None or curve.empty:
        return 0.0
    return float(((curve / curve.cummax()) - 1.0).min() * 100.0)


def _total(tr: pd.DataFrame) -> float:
    if tr.empty:
        return 0.0
    return float((np.prod(1 + tr['return_pct'].to_numpy() / 100.0) - 1.0) * 100.0)


def random_runs(df: pd.DataFrame, tr: pd.DataFrame, fill: str = 'next_open',
                fee_pct: float = 0.1, runs: int = RANDOM_RUNS, seed: int = 0) -> np.ndarray:
    """Total return (%) of ``runs`` random trade sets with the same trades.

    Each run keeps the number of trades and their holding times (in random
    order) and places them at random, non-overlapping entry bars in the same
    period. Answers: how much of the result would any entry with this
    exposure have delivered?
    """
    n = len(df)
    if tr.empty or n < 3:
        return np.array([])
    rng = np.random.default_rng(seed)
    holds = tr['bars'].to_numpy(dtype=int)
    out = []
    for _ in range(runs):
        pairs = random_pairs(n, holds, fill, rng)
        if pairs is None:
            return np.array([])
        out.append(_total(_trade_rows(df, pairs, fill, fee_pct)))
    return np.asarray(out)


def random_pairs(n: int, holds, fill: str, rng) -> list[tuple[int, int]] | None:
    """Random, non-overlapping (entry signal, exit signal) bars for ``holds``.

    Each trade occupies its signal bar plus its holding bars; the free bars are
    spread over the k+1 gaps at random. None if the trades do not fit.
    """
    holds = np.asarray(holds, dtype=int)
    k = len(holds)
    span = n - 1 if fill == 'next_open' else n    # signal bars that can still fill
    free = span - int(holds.sum()) - k
    if free < 0 or k == 0:
        return None
    order = rng.permutation(holds)
    cuts = np.sort(rng.integers(0, free + 1, size=k))
    gaps = np.diff(np.r_[0, cuts])
    pairs, bar = [], 0
    for g, h in zip(gaps, order):
        e_sig = bar + int(g)
        pairs.append((e_sig, e_sig + int(h)))
        bar = e_sig + int(h) + 1
    return pairs


def summary(df: pd.DataFrame, fill: str = 'next_open', fee_pct: float = 0.1,
            runs: int = RANDOM_RUNS, seed: int = 0) -> dict:
    """Key figures, trades and curves for the markers in ``df``."""
    tr = trades(df, fill=fill, fee_pct=fee_pct)
    eq = equity(df, tr, fill=fill, fee_pct=fee_pct) if len(df) else pd.Series(dtype=float)
    bh = buy_and_hold(df, fee_pct=fee_pct)
    rets = tr['return_pct'] if not tr.empty else pd.Series(dtype=float)
    gains, losses = rets[rets > 0].sum(), -rets[rets < 0].sum()
    in_market = 0
    for e, x, is_open in zip(tr['_e'], tr['_x'], tr['open']):
        in_market += int(x) - int(e) + (1 if is_open or fill == 'close' else 0)
    rnd = random_runs(df, tr, fill=fill, fee_pct=fee_pct, runs=runs, seed=seed)
    total = float((eq.iloc[-1] - 1.0) * 100.0) if len(eq) else 0.0
    return {
        'trades': tr.drop(columns=['_e', '_x']),
        'equity': eq,
        'buy_hold': bh,
        'n_trades': int(len(tr)),
        'n_open': int(tr['open'].sum()) if not tr.empty else 0,
        'win_rate': float((rets > 0).mean() * 100.0) if len(rets) else float('nan'),
        'profit_factor': float(gains / losses) if losses > 0 else (float('inf') if gains > 0 else float('nan')),
        'avg_trade': float(rets.mean()) if len(rets) else float('nan'),
        'avg_bars': float(tr['bars'].mean()) if not tr.empty else float('nan'),
        'total_return': total,
        'buy_hold_return': float((bh.iloc[-1] - 1.0) * 100.0) if len(bh) else 0.0,
        'max_drawdown': max_drawdown(eq),
        'buy_hold_drawdown': max_drawdown(bh),
        'exposure': float(in_market / len(df) * 100.0) if len(df) else 0.0,
        'random': rnd,
        'random_median': float(np.median(rnd)) if len(rnd) else float('nan'),
        'beats_random': float((rnd < total).mean() * 100.0) if len(rnd) else float('nan'),
        'bars': int(len(df)),
        'start': df.index[0] if len(df) else None,
        'end': df.index[-1] if len(df) else None,
    }
