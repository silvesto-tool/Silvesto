"""Tax-free fund switch (Spanish *traspaso*) as bookings in the trades table.

In Spain a switch between two investment funds is not a sale: the gain stays
deferred, and the units of the target fund take over the acquisition cost and
the acquisition dates of the units that left the source fund (art. 94 LIRPF).
Which units leave is decided first-in-first-out by acquisition date.

A traspaso is booked as rows of the normal trades table, linked by
``traspaso_id``:

- one **sell** row of the source fund at the market value of the switch;
- one **buy** row of the target fund per source lot that moved, at the same
  market value split by shares. Each carries the lot's acquisition cost
  (``cost_basis``) and acquisition date (``acq_date``).

Prices and values stay market values, so performance views see what really
happened: fund A sold at its unit price, fund B bought at its unit price, net
cash flow zero. Views of the cost basis (purchase value of open positions,
unrealised gain) read ``cost_basis`` through :func:`tax_cost`, so the target
fund shows the carried acquisition cost, as the bank does.

Source and target fund may be priced on different days (redemption first,
subscription one to three business days later); the amount is the same.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import uuid

import pandas as pd

logger = logging.getLogger(__name__)

# Shares below this are rounding noise (fund units have up to 6 decimals).
EPS = 1e-6


class TraspasoError(ValueError):
    """Invalid input; ``code`` is the locale suffix (``traspaso.err_<code>``)."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


# ── reading ──────────────────────────────────────────────────────────────────

def load_trades(db_path: str = 'database', db_name: str = 'trades.db') -> pd.DataFrame:
    """All rows of the trades table, read-only (empty frame when there is none)."""
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name=db_name)
    if not os.path.exists(p):
        return pd.DataFrame()
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        return pd.read_sql_query('SELECT * FROM trades', con)
    except Exception:
        return pd.DataFrame()
    finally:
        con.close()


def tax_cost(df: pd.DataFrame, value_col: str = 'value') -> pd.Series:
    """Acquisition cost of each row: carried ``cost_basis`` where set, else ``|value|``."""
    value = pd.to_numeric(df[value_col], errors='coerce').abs() if value_col in df.columns \
        else pd.Series(0.0, index=df.index)
    if 'cost_basis' not in df.columns:
        return value.fillna(0.0)
    carried = pd.to_numeric(df['cost_basis'], errors='coerce')
    return carried.where(carried.notna(), value).fillna(0.0)


def _rows(trades: pd.DataFrame, ticker: str, until=None) -> pd.DataFrame:
    """Buy/sell rows of *ticker* up to *until* (inclusive) in booking order."""
    if trades is None or trades.empty or 'ticker' not in trades.columns:
        return pd.DataFrame()
    df = trades.copy()
    df['tk_'] = df['ticker'].astype(str).str.upper().str.strip()
    df['act_'] = df['action'].astype(str).str.lower().str.strip()
    df = df[(df['tk_'] == ticker.upper().strip()) & df['act_'].isin(['buy', 'sell'])].copy()
    df['ts_'] = pd.to_datetime(df['timestamp'], errors='coerce')
    if until is not None:
        df = df[df['ts_'] <= pd.Timestamp(until)]
    df['sh_'] = pd.to_numeric(df['shares'], errors='coerce').fillna(0.0).abs()
    df['cost_'] = tax_cost(df)
    acq = pd.to_datetime(df['acq_date'], errors='coerce') if 'acq_date' in df.columns \
        else pd.Series(pd.NaT, index=df.index)
    df['acq_'] = acq.where(acq.notna(), df['ts_'])
    # sells after buys of the same second; otherwise keep the stored order
    df['ord_'] = (df['act_'] == 'sell').astype(int)
    return df.reset_index(drop=True).reset_index().sort_values(['ts_', 'ord_', 'index'])


def open_lots(trades: pd.DataFrame, ticker: str, until=None) -> list[dict]:
    """Lots of *ticker* still held at *until*: ``[{acq_date, shares, cost}]``, oldest first.

    Sells use up the oldest acquisitions first (FIFO by acquisition date, which
    for carried lots is the date of the original purchase).
    """
    lots: list[dict] = []
    for r in _rows(trades, ticker, until).itertuples():
        if r.sh_ <= EPS:
            continue
        if r.act_ == 'buy':
            lots.append({'acq_date': r.acq_, 'shares': float(r.sh_), 'cost': float(r.cost_)})
            lots.sort(key=lambda lot: (pd.Timestamp(lot['acq_date']) if pd.notna(lot['acq_date'])
                                       else pd.Timestamp.max))
            continue
        left = float(r.sh_)
        while left > EPS and lots:
            lot = lots[0]
            take = min(left, lot['shares'])
            share = take / lot['shares']
            lot['cost'] -= lot['cost'] * share
            lot['shares'] -= take
            left -= take
            if lot['shares'] <= EPS:
                lots.pop(0)
    return [lot for lot in lots if lot['shares'] > EPS]


def held(trades: pd.DataFrame, ticker: str, until=None) -> float:
    return sum(lot['shares'] for lot in open_lots(trades, ticker, until))


def _take(lots: list[dict], shares: float) -> list[dict]:
    """The pieces of *lots* that *shares* use up, oldest first (cost split pro rata)."""
    out, left = [], shares
    for lot in lots:
        if left <= EPS:
            break
        take = min(left, lot['shares'])
        out.append({'acq_date': lot['acq_date'], 'shares': take,
                    'cost': lot['cost'] * take / lot['shares']})
        left -= take
    return out


# ── booking ──────────────────────────────────────────────────────────────────

def _ts(day) -> str:
    return f'{pd.Timestamp(day).strftime("%Y-%m-%d")} 12:00:00'


def plan(trades: pd.DataFrame, *, src: str, dst: str, shares_out: float, shares_in: float,
         amount: float, date_out, date_in=None, broker: str | None = None,
         src_meta: dict | None = None, dst_meta: dict | None = None,
         currency: str = 'EUR', traspaso_id: str | None = None) -> list[dict]:
    """Rows of one traspaso: the sell of *src*, then one buy of *dst* per moved lot.

    Raises :class:`TraspasoError` on invalid input. Holdings are taken at the
    redemption date *date_out*.
    """
    src, dst = (src or '').strip().upper(), (dst or '').strip().upper()
    date_in = date_in or date_out
    if not src or not dst or src == dst:
        raise TraspasoError('same_fund')
    if pd.Timestamp(date_in) < pd.Timestamp(date_out):
        raise TraspasoError('date_order')
    shares_out, shares_in, amount = float(shares_out or 0), float(shares_in or 0), float(amount or 0)
    if shares_out <= EPS or shares_in <= EPS:
        raise TraspasoError('shares')
    if amount <= 0:
        raise TraspasoError('amount')
    lots = open_lots(trades, src, until=pd.Timestamp(date_out) + pd.Timedelta(hours=23, minutes=59))
    have = sum(lot['shares'] for lot in lots)
    if have <= EPS:
        raise TraspasoError('not_held', ticker=src)
    if shares_out > have + EPS:
        raise TraspasoError('too_many', shares=round(have, 6))
    shares_out = min(shares_out, have)
    pieces = _take(lots, shares_out)
    tid = traspaso_id or uuid.uuid4().hex
    src_meta, dst_meta = src_meta or {}, dst_meta or {}
    common = {'broker': broker or None, 'currency': currency or 'EUR', 'fee': 0.0, 'tax': 0.0,
              'traspaso_id': tid}
    rows = [{**common, 'uuid': uuid.uuid4().hex, 'timestamp': _ts(date_out), 'action': 'sell',
             'ticker': src, 'isin': src_meta.get('isin') or None,
             'longName': src_meta.get('name') or None, 'shares': round(shares_out, 6),
             'price': amount / shares_out, 'value': round(amount, 2),
             'cost_basis': round(sum(p['cost'] for p in pieces), 2), 'acq_date': None}]
    price_in = amount / shares_in
    for p in pieces:
        part = p['shares'] / shares_out
        rows.append({**common, 'uuid': uuid.uuid4().hex, 'timestamp': _ts(date_in), 'action': 'buy',
                     'ticker': dst, 'isin': dst_meta.get('isin') or None,
                     'longName': dst_meta.get('name') or None,
                     'shares': round(shares_in * part, 6), 'price': price_in,
                     'value': round(amount * part, 2), 'cost_basis': round(p['cost'], 2),
                     'acq_date': pd.Timestamp(p['acq_date']).strftime('%Y-%m-%d %H:%M:%S')})
    return rows


def book(rows: list[dict], db_path: str = 'database', db_name: str = 'trades.db') -> int:
    """Insert the rows of :func:`plan` in one transaction; returns the row count."""
    if not rows:
        return 0
    from tradinglib import tools
    from tradinglib.scalable_import import _migrate_trades_pk
    keys = list(dict.fromkeys(k for r in rows for k in r))
    # column types from the first non-empty value (a None would make acq_date REAL)
    typed = {k: next((r[k] for r in rows if r.get(k) is not None), None) for k in keys}
    dbt = tools.Db_tools(db_path=db_path, database_name=db_name)
    try:
        if dbt.cursor.execute("PRAGMA table_info('trades')").fetchall():
            _migrate_trades_pk(dbt)   # rows of one traspaso can share a timestamp
        dbt.ensure_table_and_columns(keys=keys, row_dict=typed, database_name='trades',
                                     primary_key=False)
        for r in rows:
            dbt.insert_data(keys=keys, row_dict={k: r.get(k) for k in keys},
                            database_name='trades', replace=False)
        dbt.conn.commit()
    finally:
        try:
            dbt.close()
        except Exception:
            pass
    return len(rows)


def bookings(trades: pd.DataFrame) -> pd.DataFrame:
    """One row per booked traspaso, newest first."""
    cols = ['traspaso_id', 'date_out', 'date_in', 'src', 'dst', 'shares_out', 'shares_in',
            'amount', 'cost_basis', 'lots', 'broker']
    if trades is None or trades.empty or 'traspaso_id' not in trades.columns:
        return pd.DataFrame(columns=cols)
    df = trades[trades['traspaso_id'].notna() & (trades['traspaso_id'].astype(str) != '')].copy()
    if df.empty:
        return pd.DataFrame(columns=cols)
    df['action'] = df['action'].astype(str).str.lower()
    out = []
    for tid, g in df.groupby('traspaso_id', sort=False):
        s, b = g[g['action'] == 'sell'], g[g['action'] == 'buy']
        if s.empty or b.empty:
            continue
        out.append({'traspaso_id': tid,
                    'date_out': pd.to_datetime(s['timestamp'].iloc[0], errors='coerce'),
                    'date_in': pd.to_datetime(b['timestamp'].iloc[0], errors='coerce'),
                    'src': s['ticker'].iloc[0], 'dst': b['ticker'].iloc[0],
                    'shares_out': float(pd.to_numeric(s['shares'], errors='coerce').sum()),
                    'shares_in': float(pd.to_numeric(b['shares'], errors='coerce').sum()),
                    'amount': float(pd.to_numeric(s['value'], errors='coerce').sum()),
                    'cost_basis': float(pd.to_numeric(b['cost_basis'], errors='coerce').sum()),
                    'lots': len(b), 'broker': s['broker'].iloc[0] if 'broker' in s.columns else None})
    res = pd.DataFrame(out, columns=cols)
    return res.sort_values('date_out', ascending=False).reset_index(drop=True)


def delete(traspaso_id: str, db_path: str = 'database', db_name: str = 'trades.db') -> int:
    """Remove all rows of one traspaso; returns the number of rows deleted."""
    if not traspaso_id:
        return 0
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name=db_name)
    if not os.path.exists(p):
        return 0
    with sqlite3.connect(p) as con:
        try:
            return con.execute('DELETE FROM trades WHERE traspaso_id = ?', (traspaso_id,)).rowcount or 0
        except sqlite3.OperationalError:
            return 0
