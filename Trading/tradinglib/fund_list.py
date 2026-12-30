"""Investment funds the user follows or holds, e.g. the index funds of a bank depot.

A fund is found by its ISIN through the search of the data provider (Yahoo lists
most European mutual funds under a Morningstar id such as ``0P00000PAL.F``). The
search often returns several listings and the first one may carry no prices, so
``find`` takes the first listing that delivers a price history.

Two places hold a fund:

- ``funds.db`` (table ``funds``) keeps what the price feed does not know: TER,
  tracked index, whether a tax-free fund switch (Spanish *traspaso*) is
  possible, a note. These fields are maintained by the user.
- ``yf_tickers.db`` gets the fund as a member of the group ``FUNDS``, so
  ``get_asset_data.py /group:FUNDS 1d:max`` loads its prices like any other
  group. Removing a fund only drops it from the group; its price file stays.

Funds publish one price per day (net asset value), usually one to five days
late on Yahoo, without high, low or volume. Indicators built on those (ATR,
relative volume) carry no information for them.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import sqlite3
from typing import Callable, Iterable

import pandas as pd

logger = logging.getLogger(__name__)

GROUP = 'FUNDS'
DB_NAME = 'funds.db'
TICKERS_DB = 'yf_tickers.db'

ISIN_RE = re.compile(r'^[A-Z]{2}[A-Z0-9]{9}[0-9]$')

COLUMNS = ['isin', 'ticker', 'name', 'currency', 'ter', 'benchmark', 'traspaso', 'note', 'added']
# Fields the user maintains on the page; the others come from the search.
EDITABLE = ('name', 'ter', 'benchmark', 'traspaso', 'note')

# Listings of this type are preferred when the search returns several.
_FUND_TYPES = ('MUTUALFUND', 'ETF')


# ── ISIN input ───────────────────────────────────────────────────────────────

def isin_valid(isin: str) -> bool:
    """Format and check digit (Luhn over the letter-expanded ISIN)."""
    isin = (isin or '').strip().upper()
    if not ISIN_RE.match(isin):
        return False
    digits = ''.join(str(int(ch, 36)) for ch in isin)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def parse_isins(text: str) -> tuple[list[str], list[str]]:
    """Split free text (lines, commas, spaces) into ``(valid ISINs, rejected tokens)``.

    Order is kept and repeats are dropped, so a pasted list is processed once.
    """
    valid, rejected, seen = [], [], set()
    for tok in re.split(r'[\s,;]+', text or ''):
        tok = tok.strip().upper()
        if not tok or tok in seen:
            continue
        seen.add(tok)
        (valid if isin_valid(tok) else rejected).append(tok)
    return valid, rejected


# ── Finding the Yahoo listing ────────────────────────────────────────────────

def _search(isin: str) -> list:
    from tradinglib.providers import lookup
    return lookup('search', isin, default=[]) or []


def _history(symbol: str) -> pd.DataFrame | None:
    from tradinglib import market_data as md
    return md.ticker_history(symbol, period='1mo', interval='1d')


def _info(symbol: str) -> dict:
    from tradinglib import market_data as md
    return md.ticker_info(symbol) or {}


def _has_prices(df) -> bool:
    return isinstance(df, pd.DataFrame) and not df.empty and 'Close' in df.columns \
        and df['Close'].notna().any()


def find(isin: str, search: Callable | None = None, history: Callable | None = None,
         info: Callable | None = None) -> dict | None:
    """Listing of *isin* with prices: ``{isin, ticker, name, currency}`` or None.

    Fund listings come first, then the rest in the order of the search. The
    callables are injectable for tests; by default they go through the
    configured data provider.
    """
    isin = (isin or '').strip().upper()
    search, history, info = search or _search, history or _history, info or _info
    try:
        quotes = [q for q in (search(isin) or []) if isinstance(q, dict) and q.get('symbol')]
    except Exception as e:
        logger.warning('fund search failed for %s: %s', isin, e)
        return None
    quotes.sort(key=lambda q: 0 if str(q.get('quoteType', '')).upper() in _FUND_TYPES else 1)
    for q in quotes:
        symbol = str(q['symbol']).strip().upper()
        try:
            if not _has_prices(history(symbol)):
                continue
        except Exception:
            continue
        name = q.get('longname') or q.get('shortname') or ''
        currency = q.get('currency') or ''
        if not name or not currency:
            try:
                meta = info(symbol) or {}
            except Exception:
                meta = {}
            name = name or meta.get('longName') or meta.get('shortName') or ''
            currency = currency or meta.get('currency') or ''
        return {'isin': isin, 'ticker': symbol, 'name': str(name).strip(),
                'currency': str(currency).strip().upper() or 'EUR'}
    return None


# ── Storage ──────────────────────────────────────────────────────────────────

def _path(db_path: str, name: str) -> str:
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=name)


def _ensure(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS funds (
            isin      TEXT PRIMARY KEY,
            ticker    TEXT NOT NULL,
            name      TEXT,
            currency  TEXT,
            ter       REAL,
            benchmark TEXT,
            traspaso  INTEGER,
            note      TEXT,
            added     TEXT
        )
    """)


def load(db_path: str = 'database') -> pd.DataFrame:
    """The fund list, sorted by name (empty frame when there is none)."""
    p = _path(db_path, DB_NAME)
    if not os.path.exists(p):
        return pd.DataFrame(columns=COLUMNS)
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        df = pd.read_sql_query('SELECT * FROM funds', con)
    except Exception:
        df = pd.DataFrame(columns=COLUMNS)
    finally:
        con.close()
    return df.sort_values(['name', 'isin'], key=lambda s: s.fillna('').str.lower()) \
             .reset_index(drop=True)


def _join_group(ticker: str, isin: str, db_path: str) -> None:
    """Member of the group FUNDS in yf_tickers.db (tables are created when missing)."""
    with sqlite3.connect(_path(db_path, TICKERS_DB)) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS stocks (
                           id INTEGER PRIMARY KEY AUTOINCREMENT, Ticker TEXT, Date TEXT,
                           INVESTED REAL, ISIN TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS indices (
                           id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)""")
        con.execute("""CREATE TABLE IF NOT EXISTS stock_indices (
                           stock_id INTEGER, index_id INTEGER,
                           FOREIGN KEY(stock_id) REFERENCES stocks(id),
                           FOREIGN KEY(index_id) REFERENCES indices(id))""")
        row = con.execute('SELECT id FROM stocks WHERE Ticker = ? LIMIT 1', (ticker,)).fetchone()
        if row:
            stock_id = row[0]
            con.execute("UPDATE stocks SET ISIN = ? WHERE id = ? AND "
                        "(ISIN IS NULL OR TRIM(ISIN) IN ('', 'None', 'nan'))", (isin, stock_id))
        else:
            stock_id = con.execute('INSERT INTO stocks (Ticker, Date, ISIN) VALUES (?, ?, ?)',
                                   (ticker, dt.date.today().isoformat(), isin)).lastrowid
        con.execute('INSERT OR IGNORE INTO indices (name) VALUES (?)', (GROUP,))
        idx = con.execute('SELECT id FROM indices WHERE name = ?', (GROUP,)).fetchone()[0]
        con.execute('INSERT INTO stock_indices (stock_id, index_id) SELECT ?, ? WHERE NOT EXISTS '
                    '(SELECT 1 FROM stock_indices WHERE stock_id = ? AND index_id = ?)',
                    (stock_id, idx, stock_id, idx))


def _leave_group(ticker: str, db_path: str) -> None:
    p = _path(db_path, TICKERS_DB)
    if not os.path.exists(p):
        return
    with sqlite3.connect(p) as con:
        try:
            con.execute("""DELETE FROM stock_indices
                           WHERE stock_id IN (SELECT id FROM stocks WHERE Ticker = ?)
                             AND index_id = (SELECT id FROM indices WHERE name = ?)""",
                        (ticker, GROUP))
        except sqlite3.OperationalError:
            pass


def add(rec: dict, db_path: str = 'database') -> None:
    """Add or refresh a fund found by ``find``; the user's fields are kept."""
    isin, ticker = rec['isin'].strip().upper(), rec['ticker'].strip().upper()
    with sqlite3.connect(_path(db_path, DB_NAME)) as con:
        _ensure(con)
        old = con.execute('SELECT ticker FROM funds WHERE isin = ?', (isin,)).fetchone()
        if old:
            con.execute('UPDATE funds SET ticker = ?, currency = ?, '
                        "name = CASE WHEN name IS NULL OR name = '' THEN ? ELSE name END "
                        'WHERE isin = ?',
                        (ticker, rec.get('currency') or 'EUR', rec.get('name') or '', isin))
        else:
            con.execute('INSERT INTO funds (isin, ticker, name, currency, added) VALUES (?, ?, ?, ?, ?)',
                        (isin, ticker, rec.get('name') or '', rec.get('currency') or 'EUR',
                         dt.date.today().isoformat()))
    if old and old[0] != ticker:
        _leave_group(old[0], db_path)
    _join_group(ticker, isin, db_path)


def _clean(field: str, value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if field == 'ter':
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if field == 'traspaso':
        return 1 if bool(value) else 0
    value = str(value).strip()
    return value or None


def update(rows: Iterable[dict], db_path: str = 'database') -> int:
    """Write the editable fields of *rows* (matched by ISIN); returns the rows changed."""
    n = 0
    with sqlite3.connect(_path(db_path, DB_NAME)) as con:
        _ensure(con)
        for r in rows:
            vals = [_clean(f, r.get(f)) for f in EDITABLE]
            cur = con.execute(f"UPDATE funds SET {', '.join(f + ' = ?' for f in EDITABLE)} "
                              'WHERE isin = ?', (*vals, str(r.get('isin', '')).upper()))
            n += cur.rowcount or 0
    return n


def remove(isins: Iterable[str], db_path: str = 'database') -> int:
    """Drop funds from the list and from the group FUNDS; prices and trades stay."""
    isins = [i.strip().upper() for i in isins if i]
    if not isins or not os.path.exists(_path(db_path, DB_NAME)):
        return 0
    n = 0
    with sqlite3.connect(_path(db_path, DB_NAME)) as con:
        _ensure(con)
        for isin in isins:
            row = con.execute('SELECT ticker FROM funds WHERE isin = ?', (isin,)).fetchone()
            if not row:
                continue
            con.execute('DELETE FROM funds WHERE isin = ?', (isin,))
            _leave_group(row[0], db_path)
            n += 1
    return n


def by_isin(isin: str, db_path: str = 'database') -> dict | None:
    """The stored fund for *isin* as a dict, or None."""
    isin = (isin or '').strip().upper()
    df = load(db_path)
    hit = df[df['isin'].astype(str).str.upper() == isin] if not df.empty else df
    return None if hit.empty else hit.iloc[0].to_dict()


def _load_daily(ticker: str, db_path: str = 'database') -> bool:
    """Full daily history of one fund into yf_<ticker>.db (funds have no intraday data)."""
    from tradinglib import ticker_tools as tt
    saver = tt.StockDataSaver(ticker, db_path=db_path)
    try:
        return '1d' not in saver.save_all_intervals(intervals=['1d'], periods=['max'],
                                                     force_remote=True)
    except Exception as e:
        logger.warning('daily price load failed for %s: %s', ticker, e)
        return False
    finally:
        try:
            saver.close_connection()
        except Exception:
            pass


def fetch_details(tickers, db_path: str = 'database', info=None, prices=None) -> dict:
    """Master data and daily prices of newly listed funds, like adding a ticker in Admin.

    Only what is missing is loaded: asset_info rows (with the search index rebuilt,
    so the fund is found by name) and the price file. *info* / *prices* replace the
    loaders in tests.
    """
    from tradinglib import on_demand_loader as odl
    tickers = [t for t in dict.fromkeys(tickers or []) if t]
    need = [t for t in tickers if not odl._info_present(t, db_path)]
    try:
        got = (info or odl._load_info)(need, db_path) if need else 0
    except Exception as e:
        logger.warning('master data load failed: %s', e)
        got = 0
    loaded = 0
    for t in tickers:
        if not odl._ohlc_present(t, db_path) and (prices or _load_daily)(t, db_path):
            loaded += 1
    return {'info': got, 'info_failed': len(need) - got, 'prices': loaded}


def names(db_path: str = 'database') -> dict:
    """{ticker: name} of the listed funds (for lists that have no master data)."""
    df = load(db_path)
    if df.empty:
        return {}
    return {str(t): str(n) for t, n in zip(df['ticker'], df['name']) if t and n and str(n) != 'nan'}


def by_ticker(ticker: str, db_path: str = 'database') -> dict | None:
    ticker = (ticker or '').strip().upper()
    df = load(db_path)
    hit = df[df['ticker'].astype(str).str.upper() == ticker] if not df.empty else df
    return None if hit.empty else hit.iloc[0].to_dict()


# ── Key figures from the local price file ────────────────────────────────────

def _close(ticker: str, db_path: str) -> pd.Series:
    """Daily closes from the local yf_<ticker>.db, read-only (empty when missing)."""
    p = _path(db_path, f'yf_{ticker}.db')
    if not os.path.exists(p):
        return pd.Series(dtype=float)
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        df = pd.read_sql_query('SELECT Date, Close FROM day_data', con)
    except Exception:
        return pd.Series(dtype=float)
    finally:
        con.close()
    s = pd.Series(pd.to_numeric(df['Close'], errors='coerce').values,
                  index=pd.to_datetime(df['Date'], errors='coerce'))
    s = s[s.index.notna()].dropna()
    s = s[s > 0]
    return s[~s.index.duplicated(keep='last')].sort_index()


def _back(s: pd.Series, years: int) -> float | None:
    """Close on or before the date *years* back from the last one (None if not covered)."""
    target = s.index[-1] - pd.DateOffset(years=years)
    if s.index[0] > target:
        return None
    return float(s[s.index <= target].iloc[-1])


# Fewer daily prices than this: the source has no history for the listing (e.g. an
# exchange quote for which Yahoo returns only the latest day).
SHORT_HISTORY_DAYS = 30


def short_history(tickers, db_path: str = 'database') -> list[str]:
    """The tickers with fewer than SHORT_HISTORY_DAYS local daily prices."""
    return [t for t in tickers if t and len(_close(t, db_path)) < SHORT_HISTORY_DAYS]


def stats(ticker: str, db_path: str = 'database', close: pd.Series | None = None) -> dict:
    """Last price, its date, start of the history, 1-year return, 3-year return p. a. (%)."""
    s = _close(ticker, db_path) if close is None else close
    out = {'price': None, 'price_date': None, 'since': None, 'ret_1y': None, 'ret_3y_pa': None,
           'days': 0}
    if s is None or s.empty:
        return out
    last = float(s.iloc[-1])
    out.update(price=last, price_date=s.index[-1].date(), since=s.index[0].date(), days=len(s))
    p1 = _back(s, 1)
    if p1:
        out['ret_1y'] = (last / p1 - 1) * 100
    p3 = _back(s, 3)
    if p3:
        out['ret_3y_pa'] = ((last / p3) ** (1 / 3) - 1) * 100
    return out
