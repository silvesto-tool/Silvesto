"""Generate the trades of the sample depot (tradinglib/depot_sample_trades.py).

The sample depot of non-admin users follows a fixed, documented rule instead of
hand-picked dates, so it shows what the app's signals would have done rather
than what is known in hindsight:

* Core: 20,000 EUR iShares Core MSCI World (EUNL.DE) on the first trading day
  of START, then a 500 EUR savings plan on the first trading day of each month.
* Satellite: the DAX members, traded with the app's default buy/sell formula
  (``system_config`` defaults) on the daily simulation rows. The signals are
  checked once a month, on the last trading day; trades fill at the close of
  the next trading day. At most SLOTS positions of SLOT_EUR each; when there
  are more buy signals than free slots, the highest sortino ratio wins (the
  app's default sort order).
* Dividends: real per-share payments from Yahoo for the EUR-listed stocks,
  booked on the ex-date for the shares held then (skipped when Yahoo is not
  reachable).

Limitations: the universe is today's DAX list (survivorship bias); the result
is one path of one rule, not evidence of an edge.

Reads the simulation, price and asset_info databases read-only and writes only
tradinglib/depot_sample_trades.py. Run it with the project venv, e.g.
``.venv/Scripts/python.exe make_sample_depot.py``; TradingDB names the data
directory (default ``database``).
"""
import datetime as dt
import math
import os
import pprint
import sqlite3
import sys

import pandas as pd

from tradinglib import index_history

START = '2025-01-02'
INDEX = '^GDAXI'
CORE = 'EUNL.DE'
CORE_FIRST_EUR, CORE_MONTHLY_EUR = 20000, 500
SLOTS, SLOT_EUR = 8, 2500
BUY = ('(ha_close > ha_open) & (Close > ha_ema_high) & (macd > macd_signal) '
       '& (rsi > 50) & (markov_regime < 2)')
SELL = '(ha_close < ha_open) & (Close < ha_ema_low)'
SIM_DBS = ('asset_simulation_2025.db', 'asset_simulation_.db')
SIM_COLS = ('ticker, Date, close, ha_close, ha_open, ha_ema_high, ha_ema_low, macd, '
            'macd_signal, rsi, markov_regime, sortino')
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tradinglib',
                   'depot_sample_trades.py')


def _ro(db_dir: str, name: str) -> sqlite3.Connection:
    path = os.path.join(db_dir, name).replace('\\', '/')
    return sqlite3.connect(f'file:{path}?mode=ro', uri=True)


def _signals(db_dir: str, members: list[str]) -> pd.DataFrame:
    """Daily simulation rows of *members* with boolean buy/sell columns."""
    frames = []
    for name in SIM_DBS:
        if not os.path.exists(os.path.join(db_dir, name)):
            continue
        with _ro(db_dir, name) as con:
            q = (f"SELECT {SIM_COLS} FROM asset_simulation "
                 f"WHERE ticker IN ({','.join('?' * len(members))})")
            frames.append(pd.read_sql_query(q, con, params=members))
    sim = pd.concat(frames, ignore_index=True)
    sim['Date'] = pd.to_datetime(sim['Date'], errors='coerce').dt.normalize()
    for col in sim.columns[2:]:
        sim[col] = pd.to_numeric(sim[col], errors='coerce')
    sim = (sim.dropna(subset=['Date'])
           .drop_duplicates(['ticker', 'Date'], keep='last')
           .sort_values(['ticker', 'Date']))
    sim = sim[sim['Date'] >= START]
    env = {c: sim[c] for c in sim.columns}
    env['Close'] = sim['close']
    sim['buy'] = pd.eval(BUY, local_dict=env).fillna(False).astype(bool)
    sim['sell'] = pd.eval(SELL, local_dict=env).fillna(False).astype(bool)
    return sim


def _closes(db_dir: str, ticker: str) -> pd.Series:
    path = os.path.join(db_dir, f'yf_{ticker}.db')
    if not os.path.exists(path):
        return pd.Series(dtype=float)
    with _ro(db_dir, f'yf_{ticker}.db') as con:
        df = pd.read_sql_query('SELECT Date, Close FROM day_data WHERE Close IS NOT NULL', con)
    s = pd.to_numeric(df['Close'], errors='coerce')
    s.index = pd.to_datetime(df['Date'], errors='coerce').dt.normalize()
    s = s[s > 0].dropna()
    return s[~s.index.duplicated(keep='last')].sort_index()


def _provider_meta(ticker: str) -> tuple:
    """(name, currency) from the data providers; (None, None) when unavailable."""
    try:
        from tradinglib import market_data as md
        info = md.ticker_info(ticker) or {}
    except Exception:
        return None, None
    return info.get('longName') or info.get('shortName'), info.get('currency')


def _asset_meta(db_dir: str, tickers: list[str]) -> dict:
    """ticker -> (name, ISIN, currency): asset_info, ISIN from yf_tickers.stocks,
    the data providers for names asset_info lacks."""
    marks = ','.join('?' * len(tickers))
    with _ro(db_dir, 'asset_info.db') as con:
        info = {t: (n, c) for t, n, c in con.execute(
            f'SELECT ticker, COALESCE(longName, shortName), currency FROM asset_info '
            f'WHERE ticker IN ({marks})', tickers)}
    with _ro(db_dir, 'yf_tickers.db') as con:
        isins = {t: i for t, i in con.execute(
            f'SELECT Ticker, ISIN FROM stocks WHERE Ticker IN ({marks})', tickers)}
    meta = {}
    for t in tickers:
        name, cur = info.get(t, (None, None))
        if not name or not cur:
            y_name, y_cur = _provider_meta(t)
            name, cur = name or y_name, cur or y_cur
        meta[t] = (name or t, isins.get(t) or '', cur or 'EUR')
    return meta


def _dividends(ticker: str) -> pd.Series:
    """Per-share dividends by ex-date from the data providers; empty when unavailable."""
    try:
        from tradinglib.providers import lookup
        s = lookup('dividends', ticker)
    except Exception as exc:  # network or provider error: the depot works without
        print(f'  dividends {ticker}: {exc}')
        return pd.Series(dtype=float)
    if s is None or s.empty:
        return pd.Series(dtype=float)
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s[s.index >= START]


def build(db_dir: str):
    """(assets, trades, summary) following the rule in the module docstring."""
    with _ro(db_dir, 'yf_tickers.db') as con:
        members, _complete = index_history.members_asof(con, INDEX, START)
    members = sorted(members)
    sim = _signals(db_dir, members)
    end = sim['Date'].max()
    px = {t: _closes(db_dir, t) for t in members + [CORE]}
    days = px[CORE][(px[CORE].index >= START) & (px[CORE].index <= end)].index
    by_day = {d: g for d, g in sim.groupby('Date')}

    trades: list[tuple] = []        # (date, action, ticker, amount)
    held: dict[str, float] = {}     # ticker -> shares (as depot_sample computes them)
    pending: list[tuple] = []       # (action, ticker) waiting for the next close
    months = set()
    for i, d in enumerate(days):
        keep = []
        for action, tk in pending:
            if d not in px[tk].index:
                keep.append((action, tk))           # no close today: try tomorrow
                continue
            if action == 'sell' and tk in held:
                trades.append((d, 'sell', tk, 1.0))
                held.pop(tk)
            elif action == 'buy' and tk not in held and len(held) < SLOTS:
                price = round(float(px[tk][d]), 2)
                held[tk] = float(max(1, math.floor(SLOT_EUR / price)))
                trades.append((d, 'buy', tk, SLOT_EUR))
        pending = keep
        if (d.year, d.month) not in months:
            trades.append((d, 'buy', CORE, CORE_MONTHLY_EUR if months else CORE_FIRST_EUR))
            months.add((d.year, d.month))
        last_of_month = i + 1 == len(days) or days[i + 1].month != d.month
        g = by_day.get(d)
        if g is None or not last_of_month:
            continue
        sells = [tk for tk in g.loc[g['sell'], 'ticker'] if tk in held]
        pending += [('sell', tk) for tk in sells]
        free = SLOTS - len(held) + len(sells)
        cand = g[g['buy'] & ~g['ticker'].isin(held)].sort_values('sortino', ascending=False)
        pending += [('buy', tk) for tk in cand['ticker'].head(max(0, free))]

    traded = sorted({t for _d, _a, t, _x in trades})
    assets = _asset_meta(db_dir, traded)

    # Dividends of the EUR-listed stocks for the shares held on the ex-date.
    # Holdings are replayed in the order depot_sample books them (dividend
    # 02:00 before the trades of that day).
    divs = []
    for tk in traded:
        if tk == CORE or assets[tk][2] != 'EUR':
            continue
        for ex, amount in _dividends(tk).items():
            if ex > end:
                continue
            shares = 0.0
            for d, a, t, _x in trades:
                if t != tk or d >= ex:
                    continue
                shares = 0.0 if a == 'sell' else shares + max(
                    1, math.floor(SLOT_EUR / round(float(px[tk][d]), 2)))
            if shares > 0:
                divs.append((ex, 'dividend', tk, round(float(amount), 4)))
    order = {'dividend': 0, 'sell': 1, 'buy': 2}
    rows = sorted(trades + divs, key=lambda r: (r[0], order[r[1]], r[2]))
    rows = [(f'{d:%Y-%m-%d}', a, t, x) for d, a, t, x in rows]
    summary = {
        'end': f'{end:%Y-%m-%d}',
        'satellite_buys': sum(1 for _d, a, t, _x in rows if a == 'buy' and t != CORE),
        'sells': sum(1 for r in rows if r[1] == 'sell'),
        'dividends': sum(1 for r in rows if r[1] == 'dividend'),
        'open': sorted(held),
    }
    return assets, rows, summary


def render(assets: dict, rows: list[tuple], summary: dict) -> str:
    """Python source of tradinglib/depot_sample_trades.py."""
    lines = [
        '"""Trades of the sample depot -- GENERATED by make_sample_depot.py, do not edit.',
        '',
        f'Generated on {dt.date.today():%Y-%m-%d} from the data up to {summary["end"]}.',
        'Rule and limitations: see the docstring of make_sample_depot.py.',
        '"""',
        '',
        '# ticker -> (name, ISIN, listing currency)',
        'ASSETS = ' + pprint.pformat(assets, width=100, sort_dicts=True),
        '',
        '# (date, action, ticker, amount): buy = EUR to invest, sell = share of the',
        '# position (1.0 = all), dividend = EUR per share on the ex-date.',
        'TRADES = [',
    ]
    lines += [f'    {r!r},' for r in rows]
    lines += [']', '']
    return '\n'.join(lines)


def main() -> int:
    db_dir = os.environ.get('TradingDB', 'database')
    assets, rows, summary = build(db_dir)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(render(assets, rows, summary))
    print(f'{OUT}: {len(rows)} rows, {len(assets)} assets, {summary}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
