"""Fama-French factors of the developed markets and a factor regression.

Source: the data library of Kenneth R. French (Tuck School, Dartmouth), file
``Developed_5_Factors`` -- monthly returns in USD of the market over the
risk-free rate (Mkt-RF), small minus big (SMB), value minus growth (HML),
robust minus weak profitability (RMW), conservative minus aggressive
investment (CMA) and the risk-free rate (RF), in percent. Free, no key, about
7 KB; stored in ``<TradingDB>/factors.db`` and refreshed at most once a week
on request (never while a page loads on its own).

The regression answers *does this depot really lean towards small caps and
value, or does it only say so*: monthly excess returns in USD against the five
factors. A loading near 0 means no tilt, positive SMB = small caps, positive
HML = value. The intercept (alpha) is what the factors do not explain; with a
few years of data its error is large -- the page shows the t-values.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import os
import re
import sqlite3
import zipfile

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

URL = ('https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/'
       'Developed_5_Factors_CSV.zip')
DB_NAME = 'factors.db'
REGION = 'developed'
FACTORS = ('mkt_rf', 'smb', 'hml', 'rmw', 'cma')
REFRESH_DAYS = 7
MIN_MONTHS = 36

_ROW = re.compile(r'^\s*(\d{6})\s*,')


def parse(text: str) -> pd.DataFrame:
    """Monthly block of a French CSV: index month (period end), columns FACTORS + rf, as fractions.

    The file has a text header, the monthly table, then an annual table; only
    rows with a six-digit month (YYYYMM) are read. -99.99 marks a missing value.
    """
    rows = []
    for line in (text or '').splitlines():
        if not _ROW.match(line):
            if rows and 'annual' in line.lower():
                break
            continue
        parts = [p.strip() for p in line.split(',')]
        if len(parts) < 7:
            continue
        try:
            vals = [float(p) for p in parts[1:7]]
        except ValueError:
            continue
        rows.append([parts[0], *vals])
    if not rows:
        return pd.DataFrame(columns=[*FACTORS, 'rf'])
    df = pd.DataFrame(rows, columns=['ym', *FACTORS, 'rf'])
    df.index = pd.to_datetime(df.pop('ym'), format='%Y%m') + pd.offsets.MonthEnd(0)
    df = df.replace(-99.99, np.nan) / 100.0
    return df[~df.index.duplicated(keep='last')].sort_index()


def _path(db_path: str) -> str:
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=DB_NAME)


def load(db_path: str = 'database') -> pd.DataFrame:
    """Stored monthly factors (empty frame when never loaded)."""
    p = _path(db_path)
    if not os.path.exists(p):
        return pd.DataFrame(columns=[*FACTORS, 'rf'])
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        df = pd.read_sql_query('SELECT * FROM ff_monthly WHERE region = ? ORDER BY month', con,
                               params=(REGION,))
    except Exception:
        return pd.DataFrame(columns=[*FACTORS, 'rf'])
    finally:
        con.close()
    df.index = pd.to_datetime(df.pop('month'))
    return df[[*FACTORS, 'rf']]


def meta(db_path: str = 'database') -> dict:
    p = _path(db_path)
    if not os.path.exists(p):
        return {}
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        return dict(con.execute('SELECT key, value FROM ff_meta'))
    except Exception:
        return {}
    finally:
        con.close()


def store(df: pd.DataFrame, db_path: str = 'database') -> int:
    with sqlite3.connect(_path(db_path)) as con:
        con.execute('CREATE TABLE IF NOT EXISTS ff_monthly (region TEXT, month TEXT, '
                    + ', '.join(f'{c} REAL' for c in (*FACTORS, 'rf'))
                    + ', PRIMARY KEY (region, month))')
        con.execute('CREATE TABLE IF NOT EXISTS ff_meta (key TEXT PRIMARY KEY, value TEXT)')
        con.executemany(
            f"INSERT OR REPLACE INTO ff_monthly VALUES (?, ?, {', '.join('?' * 6)})",
            [(REGION, d.strftime('%Y-%m-%d'), *[None if pd.isna(v) else float(v) for v in r])
             for d, r in zip(df.index, df[[*FACTORS, 'rf']].to_numpy())])
        con.execute("INSERT OR REPLACE INTO ff_meta VALUES ('fetched', ?)", (dt.date.today().isoformat(),))
        if len(df):
            con.execute("INSERT OR REPLACE INTO ff_meta VALUES ('last_month', ?)",
                        (df.index[-1].strftime('%Y-%m'),))
    return len(df)


def download(timeout: int = 30) -> pd.DataFrame:
    import requests
    r = requests.get(URL, timeout=timeout, headers={'User-Agent': 'Mozilla/5.0'})
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    name = next(n for n in z.namelist() if n.lower().endswith('.csv'))
    return parse(z.read(name).decode('latin-1'))


def ensure_fresh(db_path: str = 'database', force: bool = False) -> tuple[bool, str]:
    """Load the factors when missing or older than REFRESH_DAYS. Returns (ok, message code)."""
    m = meta(db_path)
    if not force and m.get('fetched'):
        try:
            age = (dt.date.today() - dt.date.fromisoformat(m['fetched'])).days
        except ValueError:
            age = REFRESH_DAYS
        if age < REFRESH_DAYS:
            return True, 'fresh'
    try:
        df = download()
    except Exception as e:
        logger.warning('factor download failed: %s', e)
        return not load(db_path).empty, 'failed'
    if df.empty:
        return not load(db_path).empty, 'failed'
    store(df, db_path)
    return True, 'loaded'


# ── regression ───────────────────────────────────────────────────────────────

def monthly(daily_returns: pd.Series) -> pd.Series:
    """Compounded calendar-month returns, indexed by month end; incomplete last month dropped."""
    r = daily_returns.dropna()
    if r.empty:
        return pd.Series(dtype=float)
    m = (1 + r).groupby(r.index.to_period('M')).prod() - 1
    m.index = m.index.to_timestamp(how='end').normalize()
    last = r.index[-1]
    if last < (last + pd.offsets.BMonthEnd(0)).normalize():
        m = m.iloc[:-1]
    return m


def regress(monthly_usd: pd.Series, factors: pd.DataFrame, min_months: int = MIN_MONTHS) -> dict | None:
    """OLS of the monthly excess return (USD) on the five factors.

    Returns {'months', 'start', 'end', 'alpha_pa', 'alpha_t', 'r2',
    'coef': {factor: value}, 't': {factor: value}} or None with fewer than
    *min_months* common months.
    """
    if monthly_usd is None or factors is None or factors.empty:
        return None
    y = monthly_usd.copy()
    y.index = pd.to_datetime(y.index) + pd.offsets.MonthEnd(0)
    j = pd.concat([y.rename('y'), factors], axis=1, join='inner').dropna()
    if len(j) < min_months:
        return None
    Y = (j['y'] - j['rf']).to_numpy()
    X = np.column_stack([np.ones(len(j)), j[list(FACTORS)].to_numpy()])
    beta, *_ = np.linalg.lstsq(X, Y, rcond=None)
    resid = Y - X @ beta
    dof = len(Y) - X.shape[1]
    sigma2 = float(resid @ resid) / dof if dof > 0 else np.nan
    try:
        cov = sigma2 * np.linalg.inv(X.T @ X)
        se = np.sqrt(np.diag(cov))
    except np.linalg.LinAlgError:
        se = np.full(X.shape[1], np.nan)
    tvals = beta / se
    ss_tot = float(((Y - Y.mean()) ** 2).sum())
    r2 = 1 - float(resid @ resid) / ss_tot if ss_tot > 0 else np.nan
    return {'months': len(j), 'start': j.index[0], 'end': j.index[-1],
            'alpha_pa': float((1 + beta[0]) ** 12 - 1), 'alpha_t': float(tvals[0]), 'r2': r2,
            'coef': {f: float(b) for f, b in zip(FACTORS, beta[1:])},
            't': {f: float(x) for f, x in zip(FACTORS, tvals[1:])}}
