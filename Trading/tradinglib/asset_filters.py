"""Named filters for the pages "All assets" and "ETP assets" (``all_assets.py``).

A filter is a formula over the stored indicator columns of ``asset_simulation`` plus the
fundamentals in ``FUNDAMENTALS``. ``BUILTIN`` are suggestions; users store their own with a
name and a comment (config key ``asset_filters``). No streamlit in here.

``snapshot`` reads the newest row of every ticker once; ``Matcher`` keeps it in an in-memory
SQLite, so that every further filter (and the hit counts in the selector) costs milliseconds
and behaves exactly like the former query on the file.

Traps: some figures are stored as 0 when they are missing (``riskScore``, ``mtt_high52``), and
asset_info holds a few "Infinity" texts, which SQLite sorts above every number.
``riskScore`` 100 is the calmest, not the riskiest.
"""
import logging
import re
import sqlite3
import threading

import numpy as np
import pandas as pd

from tradinglib import candidates as cand, fx_history
from tradinglib.tools import Tools, attach_db, formula_names, open_db, split_conditions
from tradinglib.utils import DataUtils, display_name_sql

logger = logging.getLogger(__name__)

KEY = 'asset_filters'
MAX_NAME, MAX_NOTE, MAX_FILTERS = 60, 300, 100
LOOKBACK_DAYS = cand.LOOKBACK_DAYS
LIMIT = 7000                            # rows with all days

STOCKS, ETP = 'stocks', 'etp'
# id -> (views, formula); name and comment are the texts af.<id> and af.<id>_note
BUILTIN = {
    'hot': ((STOCKS,), '(close > sma200*1.5)\n(mtt_rs >= 95)\n(cap_bn >= 1)'),
    'hot_rich': ((STOCKS,), '(close > sma200*1.3)\n(mtt_rs >= 90)\n((forwardPE > 40) | (forwardPE < 0))\n(cap_bn >= 1)'),
    'crack': ((STOCKS,), '(mtt_high52 > mtt_low52*2.5)\n(close > mtt_low52*1.5)\n(close < sma50)\n(cap_bn >= 1)'),
    'halved': ((STOCKS,), '(close < mtt_high52*0.5)\n(close > 0)\n(cap_bn >= 1)'),
    'leaders': ((STOCKS,), '(mtt_pass = 1)\n(mtt_rs >= 90)\n(cap_bn >= 1)'),
    'calm_high': ((STOCKS, ETP), '(close >= mtt_high52*0.98)\n(close > sma200*1.03)\n(riskScore >= 70)'),
    'dip': ((STOCKS, ETP), '(close > sma200)\n(sma50 > sma200)\n(mtt_slope200 > 0)\n(rsi BETWEEN 1 AND 30)'),
    'channel': ((STOCKS,), '(sdc_pos <= -2)\n(sdc_r >= 0.9)'),
    'rush': ((STOCKS,), '(relvol_ratio >= 3)\n(close > Open*1.03)\n(cap_bn >= 0.3)'),
    'surprise': ((STOCKS,), '(eps_surprise >= 10)\n(eps_days BETWEEN 1 AND 10)\n(close > sma50)'),
    'value_div': ((STOCKS,), '(forwardPE BETWEEN 3 AND 12)\n(dividendYield BETWEEN 3 AND 8)\n'
                             '(payoutRatio BETWEEN 0.01 AND 0.7)\n(close > sma200)\n(cap_bn >= 1)'),
    'growth': ((STOCKS,), '(returnOnEquity >= 0.2)\n(revenueGrowth >= 0.1)\n(forwardPE BETWEEN 5 AND 25)\n'
                          '(close > sma200)\n(cap_bn >= 1)'),
    'cheap_fund': ((ETP,), '(netExpenseRatio BETWEEN 0.01 AND 0.15)\n(close > sma200*1.03)'),
}

_TEXT = ('sector', 'industry', 'country', 'quoteType', 'category')
_NUMBERS = ('marketCap', 'enterpriseToEbitda', 'trailingPE', 'forwardPE', 'trailingPegRatio', 'priceToBook',
            'priceToSalesTrailing12Months', 'dividendYield', 'fiveYearAvgDividendYield', 'payoutRatio',
            'revenueGrowth', 'earningsGrowth', 'grossMargins', 'operatingMargins', 'profitMargins',
            'returnOnEquity', 'returnOnAssets', 'debtToEquity', 'currentRatio', 'freeCashflow', 'beta',
            'targetMeanPrice', 'numberOfAnalystOpinions', 'recommendationMean', 'shortPercentOfFloat',
            'heldPercentInsiders', 'averageVolume', 'netExpenseRatio', 'totalAssets')
_QUALITY = ('quality_score', 'quality_flags')
DERIVED = ('cap_bn', 'over_sma200', 'from_high')
FUNDAMENTALS = _TEXT + _NUMBERS + _QUALITY

# short table: (column, factor, number format); a column without any value is left out
SHORT = (('ticker', None, None), ('longName', None, None), ('sector', None, None), ('close', 1, '%.2f'),
         ('currency', None, None), ('over_sma200', 1, '%.0f'), ('from_high', 1, '%.0f'), ('mtt_rs', 1, '%.0f'),
         ('rsi', 1, '%.0f'), ('cap_bn', 1, '%.1f'), ('forwardPE', 1, '%.1f'),
         ('priceToSalesTrailing12Months', 1, '%.1f'), ('dividendYield', 1, '%.1f'), ('revenueGrowth', 100, '%.0f'),
         ('returnOnEquity', 100, '%.0f'), ('quality_score', 1, '%.0f'), ('netExpenseRatio', 1, '%.2f'))


# ---------------------------------------------------------------------------
# the user's own filters
# ---------------------------------------------------------------------------

def clean(items) -> list[dict]:
    """Stored filters with name, comment and formula; broken or double entries are dropped."""
    out, seen = [], set()
    for x in items if isinstance(items, list) else ():
        if not isinstance(x, dict):
            continue
        name = ' '.join(str(x.get('name') or '').split())[:MAX_NAME]
        formula = str(x.get('formula') or '').strip()
        if name and formula and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append({'name': name, 'note': ' '.join(str(x.get('note') or '').split())[:MAX_NOTE],
                        'formula': formula})
    return sorted(out, key=lambda x: x['name'].casefold())[:MAX_FILTERS]


def load(cfg) -> list[dict]:
    return clean(cfg.get_value(KEY, []))


def save(cfg, name: str, note: str, formula: str) -> str | None:
    """Store one filter, replacing one of the same name; returns the stored name."""
    new = clean([{'name': name, 'note': note, 'formula': formula}])
    if not new:
        return None
    rest = [x for x in load(cfg) if x['name'].casefold() != new[0]['name'].casefold()]
    if len(rest) >= MAX_FILTERS:
        return None
    cfg.set_value(KEY, clean(rest + new))
    return new[0]['name']


def delete(cfg, name: str) -> None:
    cfg.set_value(KEY, [x for x in load(cfg) if x['name'] != name])


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------

def where(formula: str) -> str:
    """The formula as a WHERE clause; one condition per line, all have to hold."""
    text = str(formula or '').replace('\\n', '\n').strip()
    if re.search(r'(?im)\b(and|or|not)\s*$|^\s*(and|or)\b', text):      # SQL spread over lines
        return f'({text})' if text else '1=1'
    return ' AND '.join(f'({x})' for x in split_conditions(text)) or '1=1'


def _columns(conn, table: str, schema: str = 'main') -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info({table})')]


def _rates(conn, system_currency: str, db_path: str) -> dict:
    """System currency per unit of each currency; Yahoo reports market values in the major unit."""
    home = DataUtils.normalize_currency(system_currency)[0]
    out = {}
    for (c,) in conn.execute('SELECT DISTINCT currency FROM info_db.asset_info WHERE currency IS NOT NULL'):
        major = DataUtils.normalize_currency(c)[0]
        fx = None if major == home else fx_history.per_unit(major, home, db_path)
        if major == home:
            out[c] = 1.0
        elif fx is not None and len(fx):
            out[c] = float(fx.iloc[-1])
    return out


def _open(sim_db: str, db_path: str):
    conn = open_db(Tools().get_path(path=db_path, file_name=sim_db), readonly=True)
    try:
        attach_db(conn, Tools().get_path(path=db_path, file_name='asset_info.db'), 'info_db')
    except Exception:
        conn.close()
        raise
    return conn


def _source(conn, system_currency: str, db_path: str) -> str:
    """Subquery: simulation rows with name, fundamentals and the derived columns.

    The fundamentals are picked one by one: asset_info also has ``open`` and others that
    SQLite, which ignores case, would mix up with the columns of asset_simulation.
    """
    sim = {c.lower() for c in _columns(conn, 'asset_simulation')}
    info = set(_columns(conn, 'asset_info', 'info_db'))
    quality = set(_columns(conn, 'quality_scores', 'info_db'))
    pick = [f'i.{c}' if c in info else f'NULL AS {c}' for c in _TEXT if c.lower() not in sim]
    pick += [f"CASE WHEN typeof(i.{c}) IN ('real', 'integer') THEN i.{c} END AS {c}" if c in info
             else f'NULL AS {c}' for c in _NUMBERS if c.lower() not in sim]
    pick += [f'q.{c}' if c in quality else f'NULL AS {c}' for c in _QUALITY]
    case = ' '.join(f"WHEN '{c}' THEN {r!r}" for c, r in _rates(conn, system_currency, db_path).items()
                    if re.fullmatch(r'[A-Za-z]{3}', c)) if {'marketCap', 'currency'} <= info else ''
    cap = (f"CASE WHEN i.marketCap > 0 AND typeof(i.marketCap) != 'text' THEN i.marketCap / 1e9 * "
           f'(CASE i.currency {case} END) END' if case else 'NULL')
    join = 'LEFT JOIN info_db.quality_scores AS q ON q.ticker = i.ticker' if quality else ''
    have = {'sma200': 'over_sma200', 'mtt_high52': 'from_high'}
    derived = [f'CASE WHEN ap.{c} > 0 THEN (ap.close / ap.{c} - 1) * 100 END AS {a}' if c in sim
               else f'NULL AS {a}' for c, a in have.items()]
    exchange = 'i.exchange' if 'exchange' in info else 'NULL AS exchange'
    return (f'SELECT ai.*, {", ".join(derived)}, ap.* FROM asset_simulation AS ap INNER JOIN '
            f'(SELECT i.ticker AS _tk, {display_name_sql("i")}, {exchange}, {cap} AS cap_bn, {", ".join(pick)} '
            f'FROM info_db.asset_info AS i {join}) AS ai ON ai._tk = ap.ticker')


def snapshot(sim_db: str, db_path: str = 'database', system_currency: str = 'EUR') -> pd.DataFrame:
    """Newest row of every ticker (at most LOOKBACK_DAYS old) with name and fundamentals."""
    conn = _open(sim_db, db_path)
    try:
        newest = conn.execute('SELECT DATE(MAX(Date)) FROM asset_simulation').fetchone()[0]
        if not newest:
            return pd.DataFrame()
        since = (pd.Timestamp(newest) - pd.Timedelta(days=LOOKBACK_DAYS)).strftime('%Y-%m-%d')
        df = pd.read_sql_query(
            f'{_source(conn, system_currency, db_path)} WHERE (ap.ticker, ap.Date) IN '
            '(SELECT ticker, MAX(Date) FROM asset_simulation WHERE Date >= ? GROUP BY ticker)', conn, params=(since,))
    finally:
        conn.close()
    df = df.drop(columns='_tk').drop_duplicates('ticker', keep='last')       # a rerun can leave two rows
    return df.replace([np.inf, -np.inf], np.nan).reset_index(drop=True)


class Matcher:
    """Runs filters against a snapshot."""

    def __init__(self, df: pd.DataFrame, sim_db: str, db_path: str = 'database'):
        self.df, self.sim_db, self.db_path = df, sim_db, db_path
        self._counts: dict[str, int | None] = {}
        self._lock = threading.Lock()                       # shared by all sessions
        self._conn = sqlite3.connect(':memory:', check_same_thread=False)
        if not df.empty:
            df.to_sql('snap', self._conn, index_label='_row')

    def rows(self, formula: str) -> np.ndarray:
        """Row numbers of the snapshot that pass *formula*; raises on an invalid one."""
        if self.df.empty:
            return np.array([], dtype=int)
        series, plain = [], str(formula or '')
        if cand.needs_pandas(plain):                        # shift(), rolling(): not in SQLite
            lines = split_conditions(plain)
            series = [x for x in lines if cand.needs_pandas(x)]
            plain = '\n'.join(x for x in lines if not cand.needs_pandas(x))
        with self._lock:
            hit = [r[0] for r in self._conn.execute(f'SELECT _row FROM snap WHERE {where(plain)}')]
        hit = np.array(sorted(hit), dtype=int)
        if series and len(hit):
            ok = self._series('\n'.join(series), set(self.df['ticker'].iloc[hit]))
            hit = hit[self.df['ticker'].iloc[hit].isin(ok).to_numpy()]
        return hit

    def _series(self, formula: str, tickers: set) -> set:
        """Tickers whose newest row passes conditions on earlier days."""
        newest = pd.Timestamp(self.df['Date'].max())
        bars = cand._history_bars(formula, 1)
        since = newest - pd.Timedelta(days=LOOKBACK_DAYS + int(bars * 1.6) + 14)
        conn = _open(self.sim_db, self.db_path)
        try:
            panel = cand._load_panel(conn, formula, since.strftime('%Y-%m-%d'), tickers)
        finally:
            conn.close()
        if panel.empty:
            return set()
        ok = np.logical_and.reduce([m.to_numpy() for m in cand._line_masks(panel, split_conditions(formula))])
        last = panel.groupby('ticker').tail(1)
        return set(last.loc[pd.Series(ok, index=panel.index)[last.index], 'ticker'])

    def select(self, formula: str) -> pd.DataFrame:
        """Passing rows, largest companies first."""
        df = self.df.iloc[self.rows(formula)]
        keys = [c for c in ('cap_bn', 'sortino') if c in df]
        return df.sort_values(keys, ascending=False, na_position='last', kind='stable') if keys else df

    def count(self, formula: str) -> int | None:
        """Number of hits, None for a formula that does not run here (or would be slow)."""
        if cand.needs_pandas(formula):
            return None
        try:
            return len(self.rows(formula))
        except Exception:
            return None

    def counts(self, formulas: dict) -> dict:
        """``count`` per filter; formulas already counted are not run again."""
        for f in formulas.values():
            if f not in self._counts:
                self._counts[f] = self.count(f) if f.strip() else len(self.df)
        return {k: self._counts[f] for k, f in formulas.items()}


def history(formula: str, sim_db: str, db_path: str = 'database', system_currency: str = 'EUR') -> pd.DataFrame:
    """Every stored day that passes *formula*, newest first (today's fundamentals on all days)."""
    conn = _open(sim_db, db_path)
    try:
        return pd.read_sql_query(
            f'SELECT * FROM ({_source(conn, system_currency, db_path)}) WHERE {where(formula)} '
            f'ORDER BY Date DESC, currency, sortino DESC LIMIT {LIMIT}', conn).drop(columns='_tk')
    finally:
        conn.close()


def hit_days(formula: str, sim_db: str, start, end, db_path: str = 'database',
             system_currency: str = 'EUR') -> pd.DataFrame:
    """``ticker, day`` of every stored row from *start* to *end* that passes *formula*."""
    conn = _open(sim_db, db_path)
    try:
        return pd.read_sql_query(
            f'SELECT DISTINCT ticker, DATE(Date) AS day FROM ({_source(conn, system_currency, db_path)} '
            f'WHERE ap.Date >= ? AND ap.Date < ?) WHERE {where(formula)} ORDER BY day', conn,
            params=(f'{start:%Y-%m-%d}', f'{end + pd.Timedelta(days=1):%Y-%m-%d}'))
    finally:
        conn.close()


def used_columns(formula: str, columns) -> list[str]:
    """Columns of the table that *formula* uses, in the order of first use."""
    by_lower = {str(c).lower(): c for c in columns}
    found = (by_lower.get(n.lower()) for n in formula_names(formula))
    return list(dict.fromkeys(c for c in found if c))


def _filled(col: pd.Series) -> bool:
    """False when every value is missing or 0 (the strength is not calculated for funds)."""
    return bool((col.notna() & (col != 0)).any())


def short_columns(df: pd.DataFrame, formula: str = '') -> list[str]:
    """Columns of the short table: the key figures that hold data, then those of the formula."""
    out = [c for c, _, _ in SHORT if c in df and (df.empty or _filled(df[c]))]
    shown = out + ['marketCap']                                       # cap_bn says the same
    return out + [c for c in used_columns(formula, df.columns) if c not in shown] + ['Date'] * ('Date' in df)


def full_columns(df: pd.DataFrame) -> list[str]:
    """All columns, the identifying ones first."""
    first = [c for c in ('ticker', 'longName', 'Date', 'close', 'currency') if c in df]
    return first + [c for c in df if c not in first]
