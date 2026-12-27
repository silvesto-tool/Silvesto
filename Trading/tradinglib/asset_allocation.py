"""Asset allocation: fixed or variable target for stocks, bonds and commodities.

Not to be confused with ``allocation``, the budget split between strategies.
Two parts, both without Streamlit:

**Risk barometer.** Five warning signs, read once a week by ``log_risk_barometer.py`` and
stored in ``<TradingDB>/macro.db``:

========== ============================================================ ====================
loans      US banks tightening business loans (FRED ``DRTSCILM``)        above 10 %
spread     Baa bonds over 10-year Treasuries (FRED ``BAA10Y``)           +0.20 pp in 3 months
financial  Chicago Fed financial conditions (FRED ``NFCI``)              above 0
inflation  US consumer prices over 12 months (FRED ``CPIAUCSL``)         above 3 % and +0.5 pp in 6 months
trend      S&P 500 against its average of ten month-ends                 below
========== ============================================================ ====================

Every series counts only from the day it was published (``LAG``). ``monthly`` recomputes
the past from today's data; ``risk_signals`` keeps what was read on the day itself, since
FRED revises some series (NFCI most of all).

**Target.** Fixed: the weights of the user. Variable: from ``ALERT_AT`` warnings at the end
of a month, ``shift`` points move from stocks to bonds until fewer are left. Trades are due
only when a class is further than ``band`` points from its target.

Measured 2026-12 (US data, monthly, against a fixed mix with the same average stock
share): 1991-2026 +0.05 % a year (t 0.3), 2000-2026 with gold +0.13 % (t 0.6), the second
half of both periods negative. No single sign did better, buying into the warnings did
worse (-0.3 %). So the variable target is a matter of taste, not a proven gain, and the
switch is off by default.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import sqlite3
from contextlib import closing

import numpy as np
import pandas as pd

import tradinglib.credit_data as credit

logger = logging.getLogger(__name__)

CLASSES = ('stocks', 'bonds', 'commodities')
OTHER = 'other'                  # crypto, currencies: shown, but not part of the split
CONFIG_KEY = 'asset_allocation'
DEFAULTS = {'mode': 'fixed', 'stocks': 50, 'bonds': 40, 'commodities': 10, 'band': 5, 'shift': 10}
MODES = ('fixed', 'variable')
MAX_CLASS = 90                   # no class above this share (90/0/10 = stocks plus gold only)
ALERT_AT = 3                     # warnings that trigger the shift
MIN_SIGNALS = 4                  # fewer readable signs: no verdict, the fixed target counts

SIGNALS = ('loans', 'spread', 'financial', 'inflation', 'trend')
FRED = {'loans': 'DRTSCILM', 'spread': 'BAA10Y', 'financial': 'NFCI', 'inflation': 'CPIAUCSL'}
INDEX = '^SPX'
# days between the date FRED gives a value and the day it was published
LAG = {'loans': 40, 'spread': 1, 'financial': 7, 'inflation': 45, 'trend': 0}
# a reading older than this many days (publication date) says nothing about today
MAX_AGE = {'loans': 130, 'spread': 15, 'financial': 21, 'inflation': 75, 'trend': 15}

_LOG = """
CREATE TABLE IF NOT EXISTS risk_signals (
    day TEXT NOT NULL, signal TEXT NOT NULL, value REAL, change REAL, warn INTEGER,
    observed TEXT, PRIMARY KEY (day, signal)
);
"""

# Yahoo files ETCs as EQUITY and knows no asset class for funds, so the name decides.
_BOND = re.compile(
    r'\b(bonds?|aggregate ?bond|anleihen?|treasur(y|ies)|govt|government|gilts?|bunds?|aggregate|'
    r'corp|corporates?|pfandbriefe?|credits?|high yield|t-bills?|floating rate|ibonds|ibds|tips|'
    r'overnight|overnig\w*|money mark\w*|geldmarkt|rentenfonds)\b', re.I)
_CRYPTO = re.compile(r'bitcoin|ethereum|crypto|digital assets?\b.*\bet[cp]|solana', re.I)
_EQUITY_THEME = re.compile(r'miner|mining|producer|equit|stock|property yield|dividend', re.I)


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def clean(values: dict | None) -> dict:
    """Complete, valid settings; anything unusable falls back to the defaults."""
    out = dict(DEFAULTS)
    values = values if isinstance(values, dict) else {}
    if values.get('mode') in MODES:
        out['mode'] = values['mode']
    try:
        w = {c: float(values[c]) for c in CLASSES}
        if abs(sum(w.values()) - 100) < 0.01 and min(w.values()) >= 0 and max(w.values()) <= MAX_CLASS:
            out.update(w)
    except (KeyError, TypeError, ValueError):
        pass
    for key, lo, hi in (('band', 1, 20), ('shift', 0, 20)):
        try:
            out[key] = min(max(float(values[key]), lo), hi)
        except (KeyError, TypeError, ValueError):
            pass
    return out


def problem(values: dict) -> str:
    """Why the entered weights cannot be stored: 'sum', 'max' or ''."""
    w = [float(values[c]) for c in CLASSES]
    if abs(sum(w) - 100) >= 0.01:
        return 'sum'
    return 'max' if max(w) > MAX_CLASS else ''


def settings(username: str) -> dict:
    try:
        from tradinglib.system_config import SystemConfig
        return clean(SystemConfig(username=username).get_value(CONFIG_KEY, None))
    except Exception:
        logger.debug('asset_allocation: no stored settings', exc_info=True)
        return dict(DEFAULTS)


def save_settings(username: str, values: dict) -> None:
    from tradinglib.system_config import SystemConfig
    SystemConfig(username=username).set_value(CONFIG_KEY, clean(values))


# ---------------------------------------------------------------------------
# risk barometer (pure)
# ---------------------------------------------------------------------------

def known(series: dict[str, pd.Series], day) -> dict[str, pd.Series]:
    """The series as they were published up to *day*, indexed by publication date."""
    out = {}
    for name in SIGNALS:
        s = series.get(name)
        s = pd.Series(dtype=float) if s is None else s.dropna().astype(float)
        s = pd.Series(s.to_numpy(), index=pd.DatetimeIndex(s.index) + pd.Timedelta(days=LAG[name]))
        out[name] = s.sort_index()[:pd.Timestamp(day)]
    return out


def _columns(name: str, s: pd.Series, ends: pd.DatetimeIndex) -> pd.DataFrame:
    """value, change, warn of one sign at the month-ends *ends*."""
    def at(x: pd.Series) -> pd.Series:
        """Last published value per month-end; nothing when it is out of date."""
        if x.empty:
            return pd.Series(np.nan, index=ends)
        pos = x.index.searchsorted(ends, side='right') - 1
        age = (ends - x.index[pos.clip(0)]).days
        return pd.Series(np.where((pos >= 0) & (age <= MAX_AGE[name]), x.to_numpy()[pos.clip(0)], np.nan), ends)

    if name == 'inflation':
        # by calendar month, not by row: months without a survey are missing in the series
        month = (s.index - pd.Timedelta(days=LAG[name])).to_period('M')
        prev = pd.Series(s.to_numpy(), index=month).reindex(month - 12).to_numpy()
        s = ((s / prev - 1) * 100).dropna()
    v = at(s)
    change = {'spread': lambda: v - v.shift(3), 'inflation': lambda: v - v.shift(6),
              'trend': lambda: (v / v.rolling(10).mean() - 1) * 100}.get(name, lambda: v * np.nan)()
    ok, warn = {
        'loans': lambda: (v.notna(), v > 10),
        'spread': lambda: (change.notna(), change > 0.2),
        'financial': lambda: (v.notna(), v > 0),
        'inflation': lambda: (change.notna(), (v > 3) & (change > 0.5)),
        'trend': lambda: (change.notna(), change < 0),
    }[name]()
    return pd.DataFrame({'value': v, 'change': change, 'warn': warn.astype(float).where(ok)})


def monthly(series: dict[str, pd.Series], day=None, start: str = '1990-01-31') -> pd.DataFrame:
    """Month-end table, columns (signal, value|change|warn); the last row is *day* itself."""
    day = pd.Timestamp(day or dt.date.today()).normalize()
    ends = pd.date_range(start, day, freq='ME')
    if not len(ends) or ends[-1] != day:
        ends = ends.append(pd.DatetimeIndex([day]))
    pub = known(series, day)
    return pd.concat({n: _columns(n, pub[n], ends) for n in SIGNALS}, axis=1)


def counts(table: pd.DataFrame) -> pd.DataFrame:
    """Per row: ``warnings``, ``readable`` and ``alert`` (NaN without a verdict)."""
    w = table.xs('warn', axis=1, level=1)
    out = pd.DataFrame({'warnings': w.sum(axis=1), 'readable': w.notna().sum(axis=1)})
    out['alert'] = (out['warnings'] >= ALERT_AT).astype(float).where(out['readable'] >= MIN_SIGNALS)
    return out


def is_month_end(day) -> bool:
    return pd.Timestamp(day).is_month_end


def decision(table: pd.DataFrame) -> dict:
    """The verdict in force: that of the last finished month, as in the measurement.

    Today's row is only a preview, otherwise the target could flip every week.
    """
    c = counts(table)
    if not is_month_end(c.index[-1]):
        c = c.iloc[:-1]
    if c.empty:
        return {'day': None, 'warnings': 0, 'readable': 0, 'alert': None}
    last = c.iloc[-1]
    return {'day': c.index[-1].date(), 'warnings': int(last['warnings']), 'readable': int(last['readable']),
            'alert': None if pd.isna(last['alert']) else bool(last['alert'])}


# ---------------------------------------------------------------------------
# target and comparison (pure)
# ---------------------------------------------------------------------------

def target(opt: dict, alert: bool | None) -> dict[str, float]:
    """Target in percent per class."""
    out = {c: float(opt[c]) for c in CLASSES}
    if opt['mode'] == 'variable' and alert:
        move = max(min(float(opt['shift']), out['stocks'], MAX_CLASS - out['bonds']), 0.0)
        out['stocks'] -= move
        out['bonds'] += move
    return out


def asset_class(ticker: str, quote_type: str = '', name: str = '') -> str:
    """'stocks', 'bonds', 'commodities' or 'other' (crypto, currencies)."""
    from tradinglib.withdrawal_simulation import asset_class as fund_class
    qt, name = str(quote_type or '').upper(), str(name or '')
    if qt in ('CRYPTOCURRENCY', 'CURRENCY') or ticker.endswith('=X') or (
            _CRYPTO.search(name) and re.search(r'\bET[CP]\b', name)):
        return OTHER
    theme = _EQUITY_THEME.search(re.sub(r'ex-\S+( & \w+)*', '', name))
    if fund_class(ticker, qt, name) == 'commodity' and not (theme and qt in ('ETF', 'MUTUALFUND')):
        return 'commodities'
    if _BOND.search(name) and not theme and (qt in ('ETF', 'MUTUALFUND') or re.search(r'\bETP\b|bond (trust|fund)', name, re.I)):
        return 'bonds'
    return 'stocks'


def plan(values: pd.DataFrame, want: dict[str, float], band: float) -> tuple[pd.DataFrame, bool]:
    """(one row per class, rebalancing due?) for positions with columns ``cls``, ``value``.

    ``move`` is the amount to buy (+) or sell (-) to reach the target; it is zero for all
    classes as long as none is outside the band.
    """
    have = values.groupby('cls')['value'].sum().reindex(CLASSES).fillna(0.0)
    total = float(have.sum())
    out = pd.DataFrame({'value': have, 'target': pd.Series(want)})
    out['share'] = have / total * 100 if total > 0 else np.nan
    out['gap'] = out['share'] - out['target']
    due = bool((out['gap'].abs() > band + 1e-9).any())
    out['move'] = total * out['target'] / 100 - out['value'] if due else 0.0
    return out, due


def with_deposits(pos: pd.DataFrame, amount: float, name: str = '') -> pd.DataFrame:
    """*pos* plus the fixed deposits and call money as one row of the bond class.

    Deposits are the safe part of the wealth, like the money market funds that already
    count as bonds; leaving them out would call a depot of a few stocks next to a large
    deposit "too much in stocks". The amount comes from the withdrawal simulator
    (``depot_risk.cash_total``).
    """
    try:
        amount = float(amount or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if amount <= 0:
        return pos
    row = pd.DataFrame([{'ticker': '', 'name': name, 'value': amount, 'cls': 'bonds'}])
    return pd.concat([pos, row], ignore_index=True) if not pos.empty else row


def positions(username: str = '', db_path: str = 'database', currency: str = 'EUR') -> pd.DataFrame:
    """Own positions with ``ticker, name, value, cls`` (value in *currency*)."""
    from tradinglib import portfolio_map as pm
    df = pm.by_ticker(pm.load('own', username, db_path, currency))
    if df.empty:
        return pd.DataFrame(columns=['ticker', 'name', 'value', 'cls'])
    kind = quote_types(df['ticker'].tolist(), db_path)
    out = pd.DataFrame({'ticker': df['ticker'], 'name': df['longName'].fillna('').astype(str),
                        'value': pd.to_numeric(df['positionValue'], errors='coerce').fillna(0.0)})
    names = [kind.get(tk, ('', ''))[1] or nm for tk, nm in zip(out['ticker'], out['name'])]
    out['cls'] = [asset_class(tk, kind.get(tk, ('', ''))[0], nm) for tk, nm in zip(out['ticker'], names)]
    out['name'] = np.where(out['name'] == '', names, out['name'])
    return out.sort_values('value', ascending=False).reset_index(drop=True)


def quote_types(tickers, db_path: str = 'database') -> dict[str, tuple[str, str]]:
    """{ticker: (quoteType, name)} from the master data."""
    from tradinglib.sector_compare import _chunked
    df = _chunked('asset_info.db', db_path,
                  'SELECT ticker, quoteType, COALESCE(longName, shortName) AS name FROM asset_info '
                  'WHERE ticker IN ({ph})', sorted(set(tickers)))
    return {r.ticker: (r.quoteType or '', r.name or '') for r in df.itertuples(index=False)}


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------

def load_series(db_path: str = 'database') -> dict[str, pd.Series]:
    """Stored FRED series and the local index closes, no network."""
    from tradinglib import sector_compare as sc
    out = {name: credit.load(sid) for name, sid in FRED.items()}
    df = sc._read(f'yf_{INDEX}.db', db_path,
                  'SELECT substr(Date, 1, 10) AS d, Close FROM day_data WHERE Close IS NOT NULL ORDER BY Date')
    out['trend'] = (pd.Series(df['Close'].astype(float).to_numpy(), index=pd.to_datetime(df['d']))
                    if not df.empty else pd.Series(dtype=float))
    return out


def fetch() -> dict[str, str]:
    """Load the FRED series into ``macro.db``; status per sign."""
    status = {}
    with closing(credit._connect()) as con:
        for name, sid in FRED.items():
            try:
                s = credit.fetch_series(sid)
                con.executemany('INSERT OR REPLACE INTO credit_daily (series, date, value) VALUES (?,?,?)',
                                [(sid, d.date().isoformat(), float(v)) for d, v in s.items()])
                con.commit()
                status[name] = f'ok {len(s)}'
            except Exception as e:
                logger.warning('asset_allocation: %s failed: %s', sid, e)
                status[name] = f'error {e}'
    return status


def store(table: pd.DataFrame) -> int:
    """Keep today's reading; a second run on the same day replaces the first."""
    day = table.index[-1].date().isoformat()
    rows = []
    for n in SIGNALS:
        r = table[n].iloc[-1]
        num = [None if pd.isna(r[c]) else float(r[c]) for c in ('value', 'change', 'warn')]
        rows.append((day, n, *num, dt.datetime.now().isoformat(timespec='seconds')))
    with closing(credit._connect()) as con:
        con.executescript(_LOG)
        con.executemany('INSERT OR REPLACE INTO risk_signals VALUES (?,?,?,?,?,?)', rows)
        con.commit()
    return len(rows)


def measure(db_path: str = 'database', day=None) -> dict:
    """The weekly run: load, evaluate, store."""
    status = fetch()
    table = monthly(load_series(db_path), day)
    store(table)
    now = counts(table).iloc[-1]
    return {'status': status, 'failed': [k for k, v in status.items() if not v.startswith('ok')],
            'warnings': int(now['warnings']), 'readable': int(now['readable']),
            'day': table.index[-1].date(), 'decision': decision(table)}


def log(limit: int = 26) -> pd.DataFrame:
    """Stored readings, newest first: one row per day, one column per sign (warn 0/1)."""
    path = credit.db_path()
    if not os.path.exists(path):
        return pd.DataFrame()
    try:
        with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as con:
            df = pd.read_sql_query('SELECT day, signal, warn FROM risk_signals', con)
    except Exception:
        return pd.DataFrame()                     # never measured
    if df.empty:
        return df
    return (df.pivot(index='day', columns='signal', values='warn').reindex(columns=SIGNALS)
            .astype(float).sort_index(ascending=False).head(limit))
