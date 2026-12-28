"""Morning briefing for the own and the Multi Strategies depot (no Streamlit).

One run collects, per depot, value and moves, the fixed-rule findings of the
portfolio review (risk profile, concentration, volatility, stops), the trailing
stops of the own depot, and around it the market assessment, sector leaders
(week / month / quarter), trend candidates of the user's funnel, upcoming
earnings and ex-dividend dates, and headlines for the biggest movers.

Admins share one archive about their depots; every other user gets an own one
about the own sample depot only (no Multi Strategies, no AI summary, no push --
see ``owner``).

The result is archived per day in ``briefing.db`` (``kind`` 'daily' or 'weekly'),
compared with the previous report and the one a week earlier, optionally
summarised by the configured AI provider, and announced by one Pushover message
that links to the Briefing page (login required).

Framing, as in the portfolio review: the market, sector and news parts are a
picture of the situation, not signals -- our own measurements found no timing
edge in them. Suggestions come from the fixed risk rules only; the section
"Buy / Sell" (``briefing_actions``) lists new hits of the user's own stop rule
and strategies.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import socket
import sqlite3

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

DB_NAME = 'briefing.db'
KINDS = ('daily', 'weekly')
SOURCES = ('own', 'multi')
EVENT_DAYS = 14
NEWS_TICKERS = 5
NEWS_PER_TICKER = 3
SECTOR_WINDOWS = {'1w': 5, '1m': 21, '3m': 63}
MAX_PUSH = 1000

ADMIN_OWNER = 'admin'

_SCHEMA = """CREATE TABLE IF NOT EXISTS reports (
    owner    TEXT NOT NULL DEFAULT 'admin',
    date     TEXT NOT NULL,
    kind     TEXT NOT NULL,
    created  TEXT NOT NULL,
    payload  TEXT NOT NULL,
    ai_text  TEXT,
    push_text TEXT,
    sent     INTEGER DEFAULT 0,
    PRIMARY KEY (owner, date, kind)
)"""


def _ai_available() -> bool:
    """True when the AI extension is installed (the summary is skipped otherwise)."""
    from tradinglib.ext_availability import AI_AVAILABLE
    return AI_AVAILABLE


# ── storage ──────────────────────────────────────────────────────────────────

def _db_file(db_path: str) -> str:
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=DB_NAME)


def owner(username: str | None, is_admin: bool | None = None) -> str:
    """Whose briefings a user reads and writes.

    Admins (and the system user of the scheduler job) share one archive -- the
    one about the admins' depot. Every other user works on an own sample depot
    (tradinglib.depot) and gets an own archive.
    """
    from tradinglib import depot
    return (username or '').strip() if depot.uses_own_db(username, is_admin) else ADMIN_OWNER


def sources_for(username: str | None, is_admin: bool | None = None) -> tuple:
    """Depots of a briefing: Multi Strategies belong to the admins (and need the strategy extension)."""
    if owner(username, is_admin) != ADMIN_OWNER:
        return ('own',)
    from tradinglib.ext_availability import STRATEGY_ENGINE_AVAILABLE
    return SOURCES if STRATEGY_ENGINE_AVAILABLE else ('own',)


# Hits of the user's candidate funnel in the briefing: off unless switched on.
# They are the user's own filter settings, not a recommendation -- and none of
# the funnel steps has a measured edge (trendScore is a calm filter, the
# quality score cannot be measured yet).
CANDIDATE_DEFAULTS = {'enabled': False, 'top': 10}
CANDIDATE_MAX_TOP = 25
PUSH_CANDIDATES = 5


def candidate_settings(username: str | None, db_path: str = 'database',
                       is_admin: bool | None = None) -> dict:
    """Candidate block settings of the archive owner (admins share one)."""
    out = dict(CANDIDATE_DEFAULTS)
    try:
        from tradinglib import system_config as sysconf
        stored = sysconf.SystemConfig(username=owner(username, is_admin), db_path=db_path,
                                      bare_mode=True).get_value('briefing_candidates', None)
        if isinstance(stored, dict):
            out.update({k: stored[k] for k in CANDIDATE_DEFAULTS if k in stored})
    except Exception:
        logger.debug('briefing: candidate settings not readable', exc_info=True)
    out['enabled'] = bool(out['enabled'])
    try:
        out['top'] = max(1, min(int(out['top']), CANDIDATE_MAX_TOP))
    except (TypeError, ValueError):
        out['top'] = CANDIDATE_DEFAULTS['top']
    return out


def save_candidate_settings(username: str | None, values: dict, db_path: str = 'database',
                            is_admin: bool | None = None) -> None:
    from tradinglib import system_config as sysconf
    sysconf.SystemConfig(username=owner(username, is_admin), db_path=db_path, bare_mode=True).set_value(
        'briefing_candidates', {k: values[k] for k in CANDIDATE_DEFAULTS if k in values})


def report_sources(payload: dict) -> tuple:
    """Depots a stored briefing covers (older reports: both)."""
    deps = payload.get('depots') or {}
    return tuple(src for src in SOURCES if src in deps) or SOURCES


def has_multi_weights(rows: list) -> bool:
    """Whether a sector table carries weights of the Multi Strategies depot."""
    return any(r.get('w_multi') is not None for r in rows or [])


def _migrate(con) -> None:
    """Archives from before per-user briefings: every report belongs to the admins."""
    cols = [r[1] for r in con.execute('PRAGMA table_info(reports)')]
    if not cols or 'owner' in cols:
        return
    con.execute('ALTER TABLE reports RENAME TO reports_old')
    con.execute(_SCHEMA)
    con.execute('INSERT INTO reports (owner, date, kind, created, payload, ai_text, push_text, sent) '
                'SELECT ?, date, kind, created, payload, ai_text, push_text, sent FROM reports_old',
                (ADMIN_OWNER,))
    con.execute('DROP TABLE reports_old')
    con.commit()


def _conn(db_path: str):
    con = sqlite3.connect(_db_file(db_path))
    _migrate(con)
    con.execute(_SCHEMA)
    return con


def _clean(obj):
    """JSON-safe copy (numpy scalars, NaN, timestamps)."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (pd.Timestamp, dt.date, dt.datetime)):
        return str(obj)[:19]
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    return str(obj)


def save(report: dict, db_path: str = 'database') -> None:
    con = _conn(db_path)
    try:
        con.execute(
            'INSERT INTO reports (owner, date, kind, created, payload, ai_text, push_text, sent) '
            'VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(owner, date, kind) DO UPDATE SET '
            'created=excluded.created, payload=excluded.payload, ai_text=excluded.ai_text, '
            'push_text=excluded.push_text, sent=MAX(reports.sent, excluded.sent)',
            (report.get('owner') or ADMIN_OWNER, report['date'], report['kind'], report.get('created', ''),
             json.dumps(_clean(report.get('payload', {})), ensure_ascii=False),
             report.get('ai_text') or '', report.get('push_text') or '',
             int(bool(report.get('sent')))))
        con.commit()
    finally:
        con.close()


def mark_sent(day: str, kind: str, db_path: str = 'database', who: str = ADMIN_OWNER) -> None:
    con = _conn(db_path)
    try:
        con.execute('UPDATE reports SET sent=1 WHERE owner=? AND date=? AND kind=?', (who, day, kind))
        con.commit()
    finally:
        con.close()


def load(day: str, kind: str = 'daily', db_path: str = 'database',
         who: str = ADMIN_OWNER) -> dict | None:
    if not os.path.exists(_db_file(db_path)):
        return None
    con = _conn(db_path)
    try:
        row = con.execute('SELECT date, kind, created, payload, ai_text, push_text, sent '
                          'FROM reports WHERE owner=? AND date=? AND kind=?',
                          (who, day, kind)).fetchone()
    finally:
        con.close()
    if not row:
        return None
    return {'owner': who, 'date': row[0], 'kind': row[1], 'created': row[2],
            'payload': json.loads(row[3]), 'ai_text': row[4] or '', 'push_text': row[5] or '',
            'sent': bool(row[6])}


DAILY_KEEP_DAYS = 14


def prune(db_path: str = 'database', today: str | None = None,
          keep_days: int = DAILY_KEEP_DAYS) -> int:
    """Delete daily reports older than *keep_days* whose week a weekly report covers.

    Weekly reports are the long-term history and are never deleted. Daily ones are
    kept two weeks: the comparison with yesterday / a week ago and the reminder
    logic need them. Without a later weekly report (job failed) they stay.
    """
    if not os.path.exists(_db_file(db_path)):
        return 0
    limit = (pd.Timestamp(today or dt.date.today().isoformat())
             - pd.Timedelta(days=keep_days)).strftime('%Y-%m-%d')
    con = _conn(db_path)
    try:
        n = con.execute(
            "DELETE FROM reports WHERE kind='daily' AND date < ? AND EXISTS ("
            "SELECT 1 FROM reports w WHERE w.owner = reports.owner AND w.kind='weekly' "
            "AND w.date >= reports.date "
            "AND julianday(w.date) - julianday(reports.date) < 7)", (limit,)).rowcount
        con.commit()
    finally:
        con.close()
    return n


def archive(db_path: str = 'database', who: str = ADMIN_OWNER) -> pd.DataFrame:
    """Stored reports of *who*: date, kind, created, sent (newest first)."""
    if not os.path.exists(_db_file(db_path)):
        return pd.DataFrame(columns=['date', 'kind', 'created', 'sent'])
    con = _conn(db_path)
    try:
        return pd.read_sql_query('SELECT date, kind, created, sent FROM reports WHERE owner=? '
                                 'ORDER BY date DESC, kind', con, params=(who,))
    finally:
        con.close()


def previous(day: str, kind: str = 'daily', db_path: str = 'database',
             at_least_days: int = 1, who: str = ADMIN_OWNER) -> dict | None:
    """Latest report of *kind* at least *at_least_days* before *day*."""
    if not os.path.exists(_db_file(db_path)):
        return None
    limit = (pd.Timestamp(day) - pd.Timedelta(days=at_least_days)).strftime('%Y-%m-%d')
    con = _conn(db_path)
    try:
        row = con.execute('SELECT date FROM reports WHERE owner=? AND kind=? AND date<=? '
                          'ORDER BY date DESC LIMIT 1', (who, kind, limit)).fetchone()
    finally:
        con.close()
    return load(row[0], kind, db_path, who) if row else None


# ── blocks ───────────────────────────────────────────────────────────────────

def _close(df: pd.DataFrame) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)
    col = 'Close' if 'Close' in df.columns else ('close' if 'close' in df.columns else None)
    if col is None:
        return pd.Series(dtype=float)
    return pd.to_numeric(df[col], errors='coerce').dropna()


def _ret(s: pd.Series, bars: int) -> float | None:
    if len(s) <= bars or not s.iloc[-1 - bars]:
        return None
    return float(s.iloc[-1] / s.iloc[-1 - bars] - 1) * 100


def _profile(username: str, lang: dict) -> dict:
    try:
        from tradinglib import risk_profile as rp
        prof = rp.resolve(username)
        prof['label'] = lang.get(f"risk.name_{prof['name']}", prof['name'])
        return prof
    except Exception:
        return {}


def depot_block(source: str, username: str, db_path: str, currency: str, lang: dict,
                today: str) -> dict:
    """Value, moves and rule findings of one depot."""
    from tradinglib import portfolio_review as pr

    pos = pr.load_positions(source, username, db_path, currency)
    if pos is None or pos.empty:
        return {'source': source, 'n': 0, 'total': 0.0, 'positions': [], 'findings': []}
    tickers = pos['ticker'].tolist()
    prices = pr.load_prices(tickers, db_path)
    stops = pr.own_stops(pos, db_path, currency) if source == 'own' else None
    try:
        quality = pr.load_quality(tickers, db_path)
    except Exception:
        quality = None
    prof = _profile(username, lang)
    rv = pr.review(pos, prices, stops=stops,
                   stop_tab=lang.get('own_trades.tab_risk', 'Risk'),
                   quality=quality, profile=prof or None, thresholds=pr.settings(username),
                   today=today, home_currency=currency)

    rows, day_abs, week_abs = [], 0.0, 0.0
    weights = rv.positions.set_index('ticker')['weight'] if not rv.positions.empty else pd.Series()
    vols = rv.positions.set_index('ticker')['vol'] if 'vol' in rv.positions.columns else pd.Series()
    for r in pos.itertuples():
        s = _close(prices.get(r.ticker))
        d1, d5 = _ret(s, 1), _ret(s, 5)
        value = float(getattr(r, 'positionValue', 0) or 0)
        if d1 is not None:
            day_abs += value - value / (1 + d1 / 100)
        if d5 is not None:
            week_abs += value - value / (1 + d5 / 100)
        rows.append({'ticker': r.ticker, 'name': getattr(r, 'longName', '') or r.ticker,
                     'sector': getattr(r, 'sector', '') or '', 'value': value,
                     'weight': weights.get(r.ticker), 'gain_pct': getattr(r, 'gainPct', None),
                     'd1': d1, 'd5': d5, 'vol': vols.get(r.ticker)})
    total = float(sum(x['value'] for x in rows))
    findings = [{'level': f.level, 'rule': f.rule, 'ticker': f.ticker,
                 'text': f.text(lang)} for f in rv.findings]
    m = rv.metrics or {}
    reb = None
    try:
        from tradinglib import rebalance
        # own depot: Scalable sells whole shares only
        reb = rebalance.propose(rv.positions, {tk: pr._close(prices.get(tk)) for tk in tickers},
                                rv.findings, prof, pr.settings(username), home_currency=currency,
                                whole_shares=source == 'own')
    except Exception:
        logger.warning('briefing: rebalancing proposal for %s failed', source, exc_info=True)
    bonds = None
    if source == 'own':
        try:
            from tradinglib import bond_mix as bm
            from tradinglib import depot_risk as dr
            bonds = bm.evaluate(pos, prices, bm.settings(username, prof.get('name', '')),
                                currency, db_path, deposits=dr.cash_total(username))
            bonds.pop('curve', None)            # the page has the full table; keep the archive small
            bonds['profile'] = prof.get('label', '')
        except Exception:
            logger.warning('briefing: bond mix for %s failed', source, exc_info=True)
    return {'source': source, 'n': len(rows), 'total': total, 'rebalance': reb, 'bonds': bonds,
            'day_abs': day_abs, 'day_pct': (day_abs / (total - day_abs) * 100) if total else None,
            'week_abs': week_abs,
            'week_pct': (week_abs / (total - week_abs) * 100) if total else None,
            'positions': sorted(rows, key=lambda x: -x['value']),
            'findings': findings,
            'metrics': {k: m.get(k) for k in ('depot_vol', 'largest', 'largest_weight',
                                               'n_check', 'n_note', 'n_data', 'price_date')},
            'profile': prof.get('label', '')}


def trails_block(username: str, db_path: str, currency: str) -> dict:
    """Recompute the own trailing stops (same rule as the risk tab) and summarise."""
    from tradinglib import depot
    from tradinglib import own_trades_analysis as ota
    from tradinglib import system_config as sysconf
    mult = ota.trail_atr_mult(sysconf.SystemConfig(username=username, db_path=db_path,
                                                   bare_mode=True))
    db_name = depot.db_name(username)       # the user's own depot, not the admins' trades.db
    res = ota.update_trails(db_path, currency, mult, db_name=db_name)
    tr = ota.load_trails(db_path, tickers=set(res['updated']), db_name=db_name)
    rows = [{'ticker': r.ticker, 'price': r.last_price, 'stop': r.trail_stop,
             'hwm': r.high_water_mark, 'dist': r.dist_to_trail, 'breached': int(r.breached)}
            for r in tr.sort_values('dist_to_trail').itertuples()]
    return {'mult': mult, 'rows': rows, 'no_price': res['no_price'],
            'fx_failed': res['fx_failed'],
            'breached': [x['ticker'] for x in rows if x['breached']],
            'near': [x['ticker'] for x in rows if not x['breached'] and (x['dist'] or 99) < 3]}


def market_ticker(username: str) -> str:
    """The user's default index -- it decides the market and the sector universe."""
    from tradinglib import system_config as sysconf
    return sysconf.SystemConfig(username=username, bare_mode=True).get_value(
        'default_ticker', '^GDAXI') or '^GDAXI'


def sector_universe(ticker: str | None) -> str:
    """'us' or 'eu': the same rule the market assessment uses for its sector leader,
    so the leader and the sector lists come from one universe."""
    from tradinglib import market_assessment as ma
    return 'us' if ma._sector_universe_for(str(ticker or '')) == 'US Sectors' else 'eu'


def leader_universe(mk: dict, default: str = 'us') -> str:
    """Universe of the stored sector leader (archived payloads lack the key)."""
    if mk.get('sector_universe'):
        return mk['sector_universe']
    try:
        return sector_universe(mk['ticker']) if mk.get('ticker') else default
    except Exception:
        return default


def market_block(username: str, db_path: str, today: str) -> dict:
    from tradinglib import market_assessment as ma
    ticker = market_ticker(username)
    a = ma.assess(ticker, today, db_path, username=username)
    fg = a.get('fg') or {}
    sec = a.get('sector') or {}
    stress = a.get('stress') or {}
    best = a.get('best_stocks') or []
    return {'ticker': ticker, 'verdict': a.get('verdict'), 'verdict_score': a.get('verdict_score'),
            'fg_score': fg.get('score'), 'fg_band': fg.get('band'), 'fg_delta': fg.get('delta_30d'),
            'stress': stress.get('level') if isinstance(stress, dict) else None,
            'sector_universe': sector_universe(ticker),
            'sector_leader': (sec.get('leader') or [None])[0],
            'sector_leader_rsc': (list(sec.get('leader') or []) + [None, None])[1],
            'sector_laggard': (sec.get('laggard') or [None])[0],
            'sector_laggard_rsc': (list(sec.get('laggard') or []) + [None, None])[1],
            'best_stocks': [{k: b.get(k) for k in ('ticker', 'longName', 'sector', 'etf')}
                            for b in best if isinstance(b, dict)][:11]}


def sector_etfs(universe: str = 'us') -> dict[str, str]:
    """Sector name -> ETF. 'us': SPDR sector ETFs (names = Yahoo sectors);
    'eu': iShares STOXX Europe 600 sector ETFs (the market assessment's universe)."""
    if universe == 'eu':
        from tradinglib.sector_rotation import EU_SECTOR_ETFS
        return dict(EU_SECTOR_ETFS)
    from tradinglib.sector_stocks import SECTOR_ETF_MAP
    return dict(SECTOR_ETF_MAP)


def _remote_daily(ticker: str) -> pd.DataFrame:
    """Daily closes from the provider when there is no local file (writes nothing)."""
    from tradinglib import market_data
    try:
        df = market_data.download(ticker, period='1y', interval='1d', force_remote=True)
    except Exception:
        logger.debug('briefing: remote prices for %s failed', ticker, exc_info=True)
        return pd.DataFrame()
    if df is None or df.empty or 'Close' not in df.columns.get_level_values(0):
        return pd.DataFrame()
    close = df['Close']
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    return pd.DataFrame({'Close': pd.to_numeric(close, errors='coerce')}).dropna()


def sectors_block(db_path: str, universe: str = 'us') -> dict:
    """Sector ETF returns over a day, week, month and quarter, ranked.

    Local prices; an ETF without a local file is fetched from the provider."""
    from tradinglib import portfolio_review as pr
    etfs = sector_etfs(universe)
    prices = pr.load_prices(list(etfs.values()), db_path)
    for etf in etfs.values():
        if _close(prices.get(etf)).empty:
            prices[etf] = _remote_daily(etf)
    out = {}
    for key, bars in {'1d': 1, **SECTOR_WINDOWS}.items():
        ranked = []
        for name, etf in etfs.items():
            r = _ret(_close(prices.get(etf)), bars)
            if r is not None:
                ranked.append({'sector': name, 'etf': etf, 'ret': r})
        out[key] = sorted(ranked, key=lambda x: -x['ret'])
    return out


# Yahoo sector/industry -> STOXX Europe 600 sector (only those with an ETF above).
# Industry first: Yahoo files banks, insurers and asset managers all under
# "Financial Services", autos under "Consumer Cyclical", chemicals under
# "Basic Materials". Whatever has no STOXX counterpart (retail, media, real
# estate, construction, household goods) lands in OTHER_SECTOR.
_EU_BY_INDUSTRY = (('Banks', 'Banks'), ('Insurance', 'Insurance'),
                   ('Auto Manufacturers', 'Automobiles'), ('Auto Parts', 'Automobiles'),
                   ('Telecom Services', 'Telecom'),
                   ('Specialty Chemicals', 'Chemicals'), ('Chemicals', 'Chemicals'),
                   ('Agricultural Inputs', 'Chemicals'),
                   ('Packaged Foods', 'Food & Beverage'), ('Beverages', 'Food & Beverage'),
                   ('Farm Products', 'Food & Beverage'), ('Food Distribution', 'Food & Beverage'),
                   ('Confectioners', 'Food & Beverage'), ('Tobacco', 'Food & Beverage'),
                   ('Building Materials', None), ('Engineering & Construction', None),
                   ('Building Products', None))
_EU_BY_SECTOR = {'Technology': 'Technology', 'Healthcare': 'Health Care',
                 'Industrials': 'Industrials', 'Energy': 'Oil & Gas', 'Utilities': 'Utilities',
                 'Financial Services': 'Fin. Services', 'Basic Materials': 'Basic Resources'}
OTHER_SECTOR = 'other'


def eu_sector(sector: str | None, industry: str | None) -> str:
    """STOXX 600 sector of a stock from its Yahoo sector and industry (approximate)."""
    ind = str(industry or '')
    for prefix, name in _EU_BY_INDUSTRY:
        if ind.startswith(prefix):
            return name or OTHER_SECTOR
    return _EU_BY_SECTOR.get(str(sector or ''), OTHER_SECTOR)


def industries(tickers, db_path: str = 'database') -> dict[str, str]:
    """Yahoo industry per ticker from asset_info (read-only)."""
    tickers = sorted(set(tickers or []))
    path = os.path.join(db_path, 'asset_info.db')
    if not tickers or not os.path.exists(path):
        return {}
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        ph = ','.join('?' * len(tickers))
        return {t: i or '' for t, i in con.execute(
            f'SELECT ticker, industry FROM asset_info WHERE ticker IN ({ph})', tickers)}
    except Exception:
        logger.debug('briefing: industries failed', exc_info=True)
        return {}
    finally:
        con.close()


INDEX_NAMES = {
    '^GDAXI': 'DAX', '^MDAXI': 'MDAX', '^SDAXI': 'SDAX', '^STOXX50E': 'Euro Stoxx 50',
    '^SPX': 'S&P 500', '^NDX': 'Nasdaq 100', '^RUT': 'Russell 2000', '^FTSE': 'FTSE 100',
    '^IBEX': 'IBEX 35', '^N225': 'Nikkei 225',
}
PUSH_INDICES = ('^GDAXI', '^SPX', '^NDX')


def index_figures(df: pd.DataFrame) -> dict | None:
    """Key figures of one index from its local daily closes."""
    s = _close(df)
    if len(s) < 2:
        return None
    idx = pd.to_datetime(s.index, errors='coerce')
    last = float(s.iloc[-1])
    prev_year = s[idx.year < idx[-1].year]
    sma200 = float(s.iloc[-200:].mean()) if len(s) >= 200 else None
    high52 = float(s.iloc[-252:].max())
    return {'close': last, 'date': str(idx[-1])[:10], 'd1': _ret(s, 1), 'd5': _ret(s, 5),
            'd21': _ret(s, 21),
            'ytd': (last / float(prev_year.iloc[-1]) - 1) * 100 if len(prev_year) else None,
            'vs_sma200': (last / sma200 - 1) * 100 if sma200 else None,
            'from_high': (last / high52 - 1) * 100 if high52 else None}


def indices_block(db_path: str, tickers=None) -> list:
    """Level and moves of the main indices (local prices only)."""
    from tradinglib import portfolio_review as pr
    tickers = list(tickers or INDEX_NAMES)
    prices = pr.load_prices(tickers, db_path)
    out = []
    for tk in tickers:
        fig = index_figures(prices.get(tk))
        if fig:
            out.append({'ticker': tk, 'name': INDEX_NAMES.get(tk, tk), **fig})
    return out


CHART_BARS = 126        # about six months of trading days


def _r6(v):
    """Rounded to 6 significant digits, None for missing values (keeps the payload small)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(v) else float(f'{v:.6g}')


def trend_state(close: float | None, sma50: float | None, sma200: float | None) -> str | None:
    """'up' (close > SMA50 > SMA200), 'down' (close < SMA50 < SMA200), else 'side'."""
    if close is None or sma50 is None or sma200 is None:
        return None
    if close > sma50 > sma200:
        return 'up'
    if close < sma50 < sma200:
        return 'down'
    return 'side'


def trend_chart(df: pd.DataFrame, bars: int = CHART_BARS) -> dict | None:
    """Last *bars* daily closes with SMA 50/200 (computed over the full history).

    The series is archived with the report, so an old report keeps showing the
    picture of its own day.
    """
    s = _close(df)
    if len(s) < 20:
        return None
    s.index = pd.to_datetime(s.index, errors='coerce')
    s = s[~s.index.isna()]
    if len(s) < 20:
        return None
    sma50, sma200 = s.rolling(50).mean(), s.rolling(200).mean()
    tail = s.iloc[-bars:]
    s50, s200 = sma50.loc[tail.index], sma200.loc[tail.index]
    last, l50, l200 = float(tail.iloc[-1]), _r6(s50.iloc[-1]), _r6(s200.iloc[-1])
    return {'dates': [d.strftime('%Y-%m-%d') for d in tail.index],
            'close': [_r6(v) for v in tail], 'sma50': [_r6(v) for v in s50],
            'sma200': [_r6(v) for v in s200], 'last': _r6(last),
            'chg': _r6((last / float(tail.iloc[0]) - 1) * 100) if tail.iloc[0] else None,
            'vs_sma50': _r6((last / l50 - 1) * 100) if l50 else None,
            'vs_sma200': _r6((last / l200 - 1) * 100) if l200 else None,
            'trend': trend_state(last, l50, l200)}


def plan_block(username: str, db_path: str, currency: str, today: str) -> dict:
    """The user's own rules at report time: allocation band and crisis plan (as on "My plan")."""
    import tradinglib.asset_allocation as al
    from tradinglib import my_plan as mp
    steps = {s.key: s for s in mp.read_steps(
        username, db_path, currency, is_admin=owner(username) == ADMIN_OWNER,
        decision=lambda: al.decision(al.monthly(al.load_series(db_path), today)))}
    split, routine = steps['split'], steps['routine']
    f = split.facts
    due = [{'cls': c, 'share': share, 'target': goal} for c, share, goal in f.get('due') or []]
    far = any(abs(d['share'] - d['target']) >= PLAN_RED_BAND_FACTOR * float(f['band']) - 1e-9 for d in due)
    return {'saved': split.state != mp.TODO, 'compared': bool(f.get('compared')), 'want': dict(f['want']),
            'band': float(f['band']), 'due': due, 'far': far,
            'crisis': routine.facts.get('crisis') or 'todo', 'crisis_date': routine.facts.get('crisis_date')}


PLAN_RED_BAND_FACTOR = 2.0      # same as tradinglib.page_verdict.RED_BAND_FACTOR


def plan_classes(due: list, lang: dict) -> str:
    return ', '.join(lang.get('plan.split_due_class', '{cls} {share} % statt {target} %').format(
        cls=lang.get(f"al.cls_{d['cls']}", d['cls']), share=_f(d['share'], 0), target=_f(d['target'], 0))
        for d in due)


def plan_lines(plan: dict | None, tr) -> list[tuple[str, str]]:
    """The block as (kind, text) for page and export; kind: error, warning, success, info, caption.

    *tr* is the translation function (``tradinglib.i18n.t``).
    """
    if not plan:
        return []
    out = []
    band = _f(plan.get('band'), 0)
    if not plan.get('saved'):
        out.append(('caption', tr('brief.plan_unsaved', page=tr('nav.asset_allocation'))))
    elif plan.get('due'):
        lang = {k: tr(k) for k in ('plan.split_due_class', 'al.cls_stocks', 'al.cls_bonds', 'al.cls_commodities')}
        out.append(('error' if plan.get('far') else 'warning',
                    tr('brief.plan_due', band=band, classes=plan_classes(plan['due'], lang))))
    elif plan.get('compared'):
        out.append(('success', tr('brief.plan_in_band', band=band)))
    crisis = plan.get('crisis') or 'todo'
    if crisis == 'done' and plan.get('crisis_date'):
        out.append(('caption', tr('brief.plan_crisis_done',
                                  date=pd.Timestamp(plan['crisis_date']).strftime('%d.%m.%Y'))))
    elif crisis in ('todo', 'stale'):
        out.append(('info', tr(f'brief.plan_crisis_{crisis}', page=tr('nav.crisis_plan'))))
    return out


def plan_push_line(plan: dict | None, prev_plan: dict | None, weekly: bool, lang: dict) -> str | None:
    """One push line, only when the own rule asks for something.

    Leaving the band is announced on the day it happens and in every weekly report;
    an unconfirmed crisis plan only weekly (it does not change from day to day).
    """
    if not plan or not plan.get('saved'):
        return None
    parts = []
    due, was_due = plan.get('due') or [], bool((prev_plan or {}).get('due'))
    if due and (weekly or not was_due):
        parts.append(lang.get('brief.push_plan_band', 'außerhalb des Bands: {classes}').format(
            classes=plan_classes(due, lang)))
    elif not due and was_due and not weekly:
        parts.append(lang.get('brief.push_plan_back', 'wieder im Band'))
    if weekly and plan.get('crisis') in ('todo', 'stale'):
        parts.append(lang.get(f"brief.push_plan_crisis_{plan['crisis']}", 'Krisenplan offen'))
    return lang.get('brief.push_plan', 'Plan: {items}').format(items='; '.join(parts)) if parts else None


def charts_block(depots: dict, trails: dict, db_path: str, indices=None) -> dict:
    """Trend charts of the own positions (largest first) and of the main indices.

    Entry and stop are drawn in the listing currency of the chart: the stop is
    stored in the system currency and scaled with today's price ratio; the
    entry is the break-even price at today's exchange rate
    (close / (1 + gain since buy)).
    """
    from tradinglib import portfolio_review as pr
    own = [p for p in ((depots or {}).get('own') or {}).get('positions', []) if p.get('ticker')]
    idx = list(indices or INDEX_NAMES)
    prices = pr.load_prices([p['ticker'] for p in own] + idx, db_path)
    stops = {r['ticker']: r for r in (trails or {}).get('rows', [])}
    out_own = []
    for p in own:
        ch = trend_chart(prices.get(p['ticker']))
        if not ch:
            continue
        last = ch['last']
        gain = p.get('gain_pct')
        if gain is not None and last and gain > -100:
            ch['entry'] = _r6(last / (1 + gain / 100))
            ch['since_buy'] = _r6(gain)      # position gain, system currency incl. FX
        tr = stops.get(p['ticker'])
        if tr and tr.get('stop') and tr.get('price') and last:
            ch['stop'] = _r6(tr['stop'] * last / tr['price'])
        out_own.append({'ticker': p['ticker'], 'name': p.get('name') or p['ticker'],
                        'weight': p.get('weight'), **ch})
    out_idx = []
    for tk in idx:
        ch = trend_chart(prices.get(tk))
        if ch:
            out_idx.append({'ticker': tk, 'name': INDEX_NAMES.get(tk, tk), **ch})
    return {'own': out_own, 'indices': out_idx, 'bars': CHART_BARS}


def with_since_buy(charts: dict, depots: dict) -> dict:
    """Charts with the gain since buy filled in from the own depot.

    Reports stored before the field existed carry the gain in the depot block
    only; this lets them show it too. Stored values win."""
    gains = {p.get('ticker'): p.get('gain_pct')
             for p in ((depots or {}).get('own') or {}).get('positions', [])}
    own = []
    for x in (charts or {}).get('own') or []:
        g = gains.get(x.get('ticker'))
        if x.get('since_buy') is None and g is not None and g > -100:
            x = {**x, 'since_buy': _r6(g)}
        own.append(x)
    return {**(charts or {}), 'own': own} if charts else {}


def sector_table(sectors: dict, depots: dict, universe: str = 'us',
                 industry: dict | None = None) -> list:
    """One row per sector: returns over day/week/month/quarter and the depot weights.

    'eu': positions are mapped to STOXX sectors via their Yahoo industry
    (*industry* = {ticker: industry}); the unmapped rest is one OTHER_SECTOR row,
    so the shares still add up to the whole depot."""
    etfs = sector_etfs(universe)
    rets = {key: {x['sector']: x['ret'] for x in sectors.get(key, [])} for key in sectors}
    weights = {}
    for src, d in (depots or {}).items():
        total = d.get('total') or 0
        if not total:
            continue
        w = {}
        for p in d.get('positions', []):
            sec = p.get('sector') or ''
            if universe == 'eu':
                sec = eu_sector(sec, (industry or {}).get(p.get('ticker'), ''))
            w[sec] = w.get(sec, 0.0) + p['value'] / total * 100
        weights[src] = w
    rows = []
    for name, etf in etfs.items():
        row = {'sector': name, 'etf': etf}
        for key in ('1d',) + tuple(SECTOR_WINDOWS):
            row[key] = rets.get(key, {}).get(name)
        for src in SOURCES:
            row[f'w_{src}'] = (weights.get(src) or {}).get(name, 0.0) if src in weights else None
        rows.append(row)
    rows = sorted(rows, key=lambda r: -(r.get('1m') if r.get('1m') is not None else -999))
    if universe == 'eu' and any((w or {}).get(OTHER_SECTOR) for w in weights.values()):
        row = {'sector': OTHER_SECTOR, 'etf': '', **{k: None for k in ('1d',) + tuple(SECTOR_WINDOWS)}}
        for src in SOURCES:
            row[f'w_{src}'] = (weights.get(src) or {}).get(OTHER_SECTOR, 0.0) if src in weights else None
        rows.append(row)
    return rows


def trend_block(username: str, db_path: str, top: int = 10) -> dict:
    """Top of the user's candidate funnel (risk profile, trend value, quality)."""
    from tradinglib import candidates
    df, steps = candidates.find(username, db_path)
    if df is None or df.empty:
        return {'rows': [], 'n': 0}
    # Minervini-Kontext (RS-Rating 1..99, Template-Score 0..7) aus den Sim-DBs;
    # 0 beim Rating heisst "nicht berechnet" und wird leer gezeigt.
    keep = [c for c in ('ticker', 'longName', 'sector', 'trendScore', 'riskScore',
                        'quality_score', 'sortino', 'mtt_rs', 'mtt_score')
            if c in df.columns]
    out = df.head(top)[keep].copy()
    if 'mtt_rs' in out.columns:
        rs = pd.to_numeric(out['mtt_rs'], errors='coerce')
        out['mtt_rs'] = rs.where(rs > 0).round(0)
    if 'mtt_score' in out.columns:
        out['mtt_score'] = pd.to_numeric(out['mtt_score'], errors='coerce').round(0)
    out = out.astype(object).where(out.notna(), None)
    return {'rows': out.to_dict('records'), 'n': int(len(df))}


def events_block(tickers: list, db_path: str, today: str, days: int = EVENT_DAYS) -> list:
    """Earnings and ex-dividend dates of the held tickers within *days*.

    Yahoo has no AGM dates; in Germany the ex-dividend day is the trading day
    after the AGM, so it marks the AGM as well for .DE listings.
    """
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name='asset_info.db')
    if not tickers or not os.path.exists(p):
        return []
    t0 = pd.Timestamp(today)
    t1 = t0 + pd.Timedelta(days=days)
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        ph = ','.join('?' * len(tickers))
        df = pd.read_sql_query(
            f'SELECT ticker, longName, earningsTimestampStart, isEarningsDateEstimate, '
            f'exDividendDate, dividendRate FROM asset_info WHERE ticker IN ({ph})',
            con, params=list(tickers)).drop_duplicates('ticker')
    except Exception:
        return []
    finally:
        con.close()
    out = []
    for r in df.itertuples():
        for kind, col in (('earnings', 'earningsTimestampStart'), ('ex_div', 'exDividendDate')):
            v = pd.to_numeric(getattr(r, col), errors='coerce')
            if pd.isna(v):
                continue
            when = pd.Timestamp(dt.datetime.fromtimestamp(float(v))).normalize()
            if t0 <= when <= t1:
                out.append({'date': when.strftime('%Y-%m-%d'), 'kind': kind, 'ticker': r.ticker,
                            'name': r.longName or r.ticker,
                            'estimate': bool(r.isEarningsDateEstimate) if kind == 'earnings' else False,
                            'agm': kind == 'ex_div' and str(r.ticker).upper().endswith('.DE')})
    return sorted(out, key=lambda x: (x['date'], x['ticker']))


def news_block(movers: list, per_ticker: int = NEWS_PER_TICKER, max_age_days: int = 3) -> list:
    """Headlines for the biggest movers from the data providers (failures are skipped)."""
    from tradinglib.providers import lookup
    out = []
    old = socket.getdefaulttimeout()
    socket.setdefaulttimeout(10)
    try:
        cutoff = pd.Timestamp.now(tz='UTC') - pd.Timedelta(days=max_age_days)
        for tk in movers:
            entries = lookup('news', tk, default=[]) or []
            items = []
            for e in entries:
                when = pd.to_datetime(e.get('published'), errors='coerce', utc=True)
                if pd.notna(when) and when < cutoff:
                    continue
                items.append({'title': e.get('title', ''), 'link': e.get('link', ''),
                              'published': str(when)[:16] if pd.notna(when) else ''})
                if len(items) >= per_ticker:
                    break
            if items:
                out.append({'ticker': tk, 'items': items})
    finally:
        socket.setdefaulttimeout(old)
    return out


# ── comparison ───────────────────────────────────────────────────────────────

def compare(cur: dict, prev: dict | None) -> dict:
    """What changed against an earlier payload: depot values, findings, sector top 3."""
    if not prev:
        return {}
    out = {'base_date': prev.get('date')}
    pp = prev.get('payload', prev)
    for src in SOURCES:
        a, b = (cur.get('depots') or {}).get(src), (pp.get('depots') or {}).get(src)
        if not a or not b:
            continue
        fa = {(f['rule'], f['ticker']) for f in a.get('findings', []) if f['level'] != 'data'}
        fb = {(f['rule'], f['ticker']) for f in b.get('findings', []) if f['level'] != 'data'}
        ta = {p['ticker'] for p in a.get('positions', [])}
        tb = {p['ticker'] for p in b.get('positions', [])}
        out[src] = {'value_abs': a.get('total', 0) - b.get('total', 0),
                    'value_pct': ((a.get('total', 0) / b['total'] - 1) * 100) if b.get('total') else None,
                    'new_findings': [f for f in a.get('findings', [])
                                     if (f['rule'], f['ticker']) in fa - fb],
                    'resolved': sorted(f'{r}:{t}' for r, t in fb - fa),
                    'opened': sorted(ta - tb), 'closed': sorted(tb - ta)}
    sa, sb = cur.get('sectors') or {}, pp.get('sectors') or {}
    if cur.get('sector_universe', 'us') != pp.get('sector_universe', 'us'):
        sb = {}                     # different universes: nothing to compare
    sec = {}
    for key in SECTOR_WINDOWS:
        top_a = [x['sector'] for x in sa.get(key, [])[:3]]
        top_b = [x['sector'] for x in sb.get(key, [])[:3]]
        if top_a and top_b:
            sec[key] = {'in': [s for s in top_a if s not in top_b],
                        'out': [s for s in top_b if s not in top_a]}
    out['sectors'] = sec
    ma, mb = cur.get('market') or {}, pp.get('market') or {}
    if ma.get('verdict') and mb.get('verdict') and ma['verdict'] != mb['verdict']:
        out['verdict'] = {'from': mb['verdict'], 'to': ma['verdict']}
    return out


# ── attention: what is worth showing today ───────────────────────────────────

REMIND_BDAYS = 5        # unchanged open issues come back after this many trading days
EVENT_SOON_DAYS = 3     # an event this close counts as a change
MOVE_SIGMA = 2.0        # a day move beyond 2x the usual daily swing counts as a change
MOVE_FLOOR = 2.0        # ... but never below 2 % (very calm assets)
MOVE_FALLBACK = 5.0     # without a volatility figure


def _issues(depot: dict, trails: dict | None) -> dict:
    """{ticker: {rule: finding}} of the open issues (data findings excluded)."""
    out: dict = {}
    for f in depot.get('findings', []):
        if f['level'] != 'data' and f.get('ticker'):
            out.setdefault(f['ticker'], {})[f['rule']] = f
    if trails:
        for tk in trails.get('near', []):
            out.setdefault(tk, {}).setdefault(
                'trail_near', {'level': 'note', 'rule': 'trail_near', 'ticker': tk, 'text': ''})
    return out


def _move_limit(pos: dict) -> float:
    vol = pos.get('vol')
    try:
        vol = float(vol)
    except (TypeError, ValueError):
        vol = None
    if not vol or math.isnan(vol):
        return MOVE_FALLBACK
    return max(MOVE_SIGMA * vol / math.sqrt(252) * 100, MOVE_FLOOR)


def _bdays(a: str, b: str) -> int:
    """Trading days from *a* to *b* (weekdays; *a* excluded)."""
    try:
        return max(len(pd.bdate_range(pd.Timestamp(a), pd.Timestamp(b))) - 1, 0)
    except Exception:
        return 0


def attention(payload: dict, prev: dict | None, today: str) -> dict:
    """Per depot: which tickers changed in an important way since the previous report.

    'new'      -- new or changed issue, unusual move, event within 3 days, bought
    'resolved' -- an issue of yesterday is gone (all clear)
    'reminder' -- unchanged open issue, last shown >= 5 trading days ago
    'quiet'    -- the rest; the page keeps them collapsed
    'state'    -- per ticker: issue rules, open since, last shown (carried forward)
    Without a previous report everything with an issue is 'new'.
    """
    pp = (prev or {}).get('payload', prev or {}) or {}
    soon = (pd.Timestamp(today) + pd.Timedelta(days=EVENT_SOON_DAYS)).strftime('%Y-%m-%d')
    # An event counts once: on the day it enters the window, not on every day until it.
    prev_soon = set()
    if pp:
        p_limit = (pd.Timestamp((prev or {}).get('date') or today)
                   + pd.Timedelta(days=EVENT_SOON_DAYS)).strftime('%Y-%m-%d')
        prev_soon = {(e['ticker'], e['kind'], e['date']) for e in pp.get('events') or []
                     if e['date'] <= p_limit}
    events = {}
    for e in payload.get('events') or []:
        if e['date'] <= soon and (e['ticker'], e['kind'], e['date']) not in prev_soon:
            events.setdefault(e['ticker'], []).append(e)
    out = {}
    for src in SOURCES:
        dep = (payload.get('depots') or {}).get(src) or {}
        if not dep.get('n'):
            continue
        pdep = (pp.get('depots') or {}).get(src) or {}
        trails = payload.get('trails') if src == 'own' else None
        ptrails = pp.get('trails') if src == 'own' else None
        cur, old = _issues(dep, trails), _issues(pdep, ptrails)
        pstate = ((pp.get('attention') or {}).get(src) or {}).get('state') or {}
        prev_tickers = {p['ticker'] for p in pdep.get('positions', [])}
        new, reminder, quiet, state = [], [], [], {}
        for pos in dep.get('positions', []):
            tk = pos['ticker']
            rules = cur.get(tk, {})
            reasons = []
            if pp and tk not in prev_tickers:
                reasons.append({'code': 'opened'})
            for rule, f in rules.items():
                if rule not in old.get(tk, {}):
                    reasons.append({'code': rule, 'level': f['level'], 'text': f.get('text', '')})
            if pos.get('d1') is not None and abs(pos['d1']) >= _move_limit(pos):
                reasons.append({'code': 'move', 'd1': pos['d1']})
            for e in events.get(tk, []):
                reasons.append({'code': 'event', 'kind': e['kind'], 'date': e['date']})
            st_prev = pstate.get(tk) or {}
            same_rules = set(rules) == set(st_prev.get('rules', []))
            since = st_prev.get('since') if (rules and same_rules and st_prev.get('since')) else today
            last_shown = st_prev.get('shown')
            if reasons:
                new.append({'ticker': tk, 'name': pos.get('name', tk), 'reasons': reasons})
                last_shown = today
            elif rules and (not last_shown or _bdays(last_shown, today) >= REMIND_BDAYS):
                reminder.append({'ticker': tk, 'name': pos.get('name', tk), 'since': since,
                                 'rules': [{'code': r, 'level': f['level'], 'text': f.get('text', '')}
                                           for r, f in rules.items()]})
                last_shown = today
            else:
                quiet.append(tk)
            state[tk] = {'rules': sorted(rules), 'since': since if rules else None, 'shown': last_shown}
        held = {p['ticker'] for p in dep.get('positions', [])}
        resolved = [{'ticker': tk, 'rules': sorted(set(old[tk]) - set(cur.get(tk, {})))}
                    for tk in sorted(old) if tk in held and set(old[tk]) - set(cur.get(tk, {}))]
        out[src] = {'new': new, 'reminder': reminder, 'resolved': resolved, 'quiet': quiet,
                    'state': state}
    return out


# ── texts ────────────────────────────────────────────────────────────────────

def _f(v, d: int = 1, sign: bool = False) -> str:
    try:
        return f"{float(v):{'+' if sign else ''},.{d}f}"
    except (TypeError, ValueError):
        return '–'


def bond_hint(payload: dict, prev: dict | None, kind: str) -> bool:
    """Mention the bond allocation? Weekly whenever it is off by ADJUST_GAP,
    daily only when that is new or the proposal moved (it changes slowly)."""
    from tradinglib import bond_mix as bm
    cur = ((payload.get('depots') or {}).get('own') or {}).get('bonds')
    if kind == 'weekly':
        return bm.needs_hint(cur)
    pp = (prev or {}).get('payload', prev or {})
    old = ((pp.get('depots') or {}).get('own') or {}).get('bonds')
    return bm.changed(cur, old)


def actions_block(payload: dict, prev: dict | None, kind: str, username: str, db_path: str,
                  today: str) -> dict:
    """Section "Buy / Sell": new stop breaches and, with a Multi depot, new strategy signals."""
    from tradinglib import briefing_actions as ba
    signals, errors = None, payload.setdefault('errors', {})
    if 'multi' in sources_for(username):
        def read():
            from tradinglib import depot
            from tradinglib.ext import strategy_signals as ss
            res = ss.recent(ba.signals_since(prev, kind, today), today, db_path)
            if res:
                held = ((payload.get('depots') or {}).get('own') or {}).get('positions') or []
                isins = ss.own_isins([p['ticker'] for p in held], db_path, depot.db_name(username))
                ss.mark_own(res['rows'], held, isins)
            return res
        signals = _safe('signals', read, errors)
    return ba.build(payload, prev, kind, signals, failed='signals' in errors)


def hype_block(payload: dict, db_path: str) -> dict:
    """Weekly section: stocks that have run hot, and which of the positions are among them."""
    from tradinglib import briefing_hype
    held = [p['ticker'] for d in (payload.get('depots') or {}).values() for p in d.get('positions', [])]
    return briefing_hype.build(held, db_path, payload.get('currency') or 'EUR')


def build_prompt(report: dict, lang_code: str = 'de') -> str:
    """German scaffold (as the portfolio review); the answer in the user's language."""
    p = report['payload']
    lines = [f"DEPOT-BRIEFING {report['date']} ({'Wochenbericht' if report['kind'] == 'weekly' else 'Tagesbericht'})"]
    for src, d in (p.get('depots') or {}).items():
        if not d.get('n'):
            continue
        lines.append(f"\nDEPOT {src.upper()}: {d['n']} Positionen, Wert {_f(d['total'], 0)} {p.get('currency', '')}, "
                     f"Tag {_f(d.get('day_pct'), 1, True)} %, Woche {_f(d.get('week_pct'), 1, True)} %, "
                     f"Risikoprofil {d.get('profile') or '–'}")
        movers = sorted([x for x in d['positions'] if x.get('d1') is not None],
                        key=lambda x: -abs(x['d1']))[:5]
        if movers:
            lines.append('  Groesste Bewegungen heute: ' + ', '.join(
                f"{x['ticker']} {_f(x['d1'], 1, True)} %" for x in movers))
        for f in d.get('findings', [])[:12]:
            lines.append(f"  [{f['level']}] {f['ticker'] or 'Depot'}: {f['text']}")
        reb = d.get('rebalance') or {}
        if src == 'own' and reb.get('trades'):
            lines.append('  REBALANCING-VORSCHLAG (Rechenregel: Gewicht nach Vola und Risikoprofil, '
                         'Grenzen der Depot-Bewertung): ' + '; '.join(
                             f"{'Verkauf' if x['side'] == 'sell' else 'Kauf'} {_f(x['shares'], 0)} {x['ticker']} "
                             f"({_f(x['weight'], 1)} % -> {_f(x['new_weight'], 1)} %)" for x in reb['trades'][:12])
                         + f"; Depot-Vola {_f(((reb.get('before') or {}).get('vol') or 0) * 100, 1)} % -> "
                           f"{_f(((reb.get('after') or {}).get('vol') or 0) * 100, 1)} %")
        bd = d.get('bonds') or {}
        if src == 'own' and bd.get('ok'):
            sp = bd.get('split') or {}
            lines.append(
                f"  ANLEIHEN-BEIMISCHUNG (Rechenregel Risikobudget, keine Prognose): Ziel-Vola "
                f"{_f((bd.get('target_vol') or 0) * 100, 0)} % (Profil {bd.get('profile') or '–'}) -> "
                f"rechnerisch {_f(bd['bond_share'] * 100, 0)} % Staatsanleihen (heute "
                f"{_f((bd.get('existing') or 0) * 100, 0)} %"
                + (f", Festgeld {_f(bd['deposits'], 0)} {p.get('currency', '')} zaehlt als Anleihe" if bd.get('deposits') else '')
                + f"), kurz/mittel/lang "
                f"{_f(sp.get('short', 0) * 100, 0)}/{_f(sp.get('mid', 0) * 100, 0)}/{_f(sp.get('long', 0) * 100, 0)} %, "
                f"Duration {_f(bd.get('duration'), 1)} J. bei {_f(bd.get('horizon'), 0)} J. Horizont, Depot-Vola "
                f"{_f((bd.get('vol_now') or 0) * 100, 1)} % -> {_f((bd.get('vol_mix') or 0) * 100, 1)} %"
                + ('' if p.get('bond_hint') else ' (unveraendert, nur erwaehnen wenn gefragt)'))
        ch = (p.get('changes_day') or {}).get(src) or {}
        if ch.get('new_findings'):
            lines.append('  Neu seit gestern: ' + '; '.join(
                f"{f['ticker'] or 'Depot'} {f['rule']}" for f in ch['new_findings'][:6]))
    tr = p.get('trails') or {}
    if tr.get('rows'):
        lines.append(f"\nTRAILING STOPS ({_f(tr['mult'], 1)} ATR): gerissen {len(tr['breached'])} "
                     f"({', '.join(tr['breached'][:8])}), nah {len(tr['near'])} ({', '.join(tr['near'])})")
    from tradinglib.briefing_actions import prompt_lines
    actions = prompt_lines(p.get('actions'), p.get('currency', ''))
    lines += actions
    m = p.get('market') or {}
    if m:
        region = 'USA' if (m.get('sector_universe') or p.get('sector_universe')) == 'us' else 'Europa (STOXX 600)'
        lines.append(f"\nMARKTLAGE (Lagebild, keine Prognose): {m.get('verdict') or 'kein Urteil, zu wenig Daten'}, Fear&Greed "
                     f"{_f(m.get('fg_score'), 0)} ({m.get('fg_band')}), Sektor-Fuehrer {region} nach "
                     f"relativer Staerke (Mansfield, 30 Wochen) {m.get('sector_leader')} "
                     f"{_f(m.get('sector_leader_rsc'), 1, True)}, Schlusslicht {m.get('sector_laggard')}")
    for ix in p.get('indices') or []:
        lines.append(f"  Index {ix['name']}: {_f(ix['close'], 0)}, Tag {_f(ix.get('d1'), 1, True)} %, "
                     f"Woche {_f(ix.get('d5'), 1, True)} %, Monat {_f(ix.get('d21'), 1, True)} %, "
                     f"seit Jahresbeginn {_f(ix.get('ytd'), 1, True)} %, ggue. SMA200 {_f(ix.get('vs_sma200'), 1, True)} %, "
                     f"vom 52W-Hoch {_f(ix.get('from_high'), 1, True)} %")
    held = [r for r in p.get('sector_table') or [] if (r.get('w_own') or 0) + (r.get('w_multi') or 0) > 0
            and r.get('sector') != OTHER_SECTOR]
    for r in held:
        lines.append(f"  Sektor {r['sector']}: Monat {_f(r.get('1m'), 1, True)} %, Quartal {_f(r.get('3m'), 1, True)} %, "
                     f"Depotanteil eigen {_f(r.get('w_own'), 0)} %, Multi {_f(r.get('w_multi'), 0)} %")
    region = 'USA' if p.get('sector_universe', 'us') == 'us' else 'Europa'
    for blk, reg in (('sectors', region), ('sectors_us', 'USA (Vergleich)')):
        for key, label in (('1w', 'Woche'), ('1m', 'Monat'), ('3m', 'Quartal')):
            top = (p.get(blk) or {}).get(key, [])[:3]
            if top:
                lines.append(f"  Sektoren {reg} {label}: " + ', '.join(
                    f"{x['sector']} {_f(x['ret'], 1, True)} %" for x in top))
    ev = p.get('events') or []
    if ev:
        lines.append('\nTERMINE: ' + '; '.join(
            f"{e['date']} {e['ticker']} {'Zahlen' if e['kind'] == 'earnings' else 'Ex-Dividende'}" for e in ev[:10]))
    tb = (p.get('trend') or {}).get('rows') or []
    if tb:
        lines.append('\nTREFFER DER KANDIDATEN-FILTER DES NUTZERS (eigene Kriterien, keine Empfehlung, '
                     'kein Kaufsignal): ' + ', '.join(
            x['ticker'] + (f" (RS {x['mtt_rs']:.0f})"
                           if isinstance(x.get('mtt_rs'), (int, float)) else '')
            for x in tb[:8]))
    from tradinglib import briefing_hype
    lines += briefing_hype.prompt_lines(p.get('hype'))
    news = p.get('news') or []
    for n in news:
        lines.append(f"NEWS {n['ticker']}: " + ' | '.join(i['title'] for i in n['items']))
    language = 'Deutsch' if lang_code == 'de' else 'English'
    lines.append(f"""
AUFGABE: Schreibe ein kurzes Morgen-Briefing (hoechstens 220 Woerter, Sprache: {language}) fuer den Depotinhaber:
1. Was hat sich seit gestern / letzter Woche geaendert (Werte, Bewegungen, neue Befunde).
2. Was ist heute zu pruefen, nach Dringlichkeit (gerissene Stops, Regel-Befunde).
3. Moegliche Optimierungen NUR entlang der Regel-Befunde (Klumpen, Vola gegen Risikoprofil, Stops)
   und des gerechneten Rebalancing-Vorschlags sowie der gerechneten Anleihen-Beimischung;
   keine eigenen Stueckzahlen, Titel oder Anleihe-Produkte ergaenzen.
4. Anstehende Termine der gehaltenen Werte.
REGELN: KEINE neuen Kauf- oder Verkaufsempfehlungen ueber die Regel-Befunde{' und die Liste KAUFEN / VERKAUFEN' if actions else ''} hinaus, keine Kursziele, keine Prognose.
Marktlage, Sektoren und Nachrichten sind Lagebild; ob sie Kurse vorhersagen, ist nicht belegt.
Kandidaten im Trend sind ein Filter, kein Kaufsignal.""")
    return '\n'.join(lines)


def reason_short(reasons: list, lang: dict) -> str:
    """Compact reason label(s) of an attention entry, e.g. 'Stop, +6.1 %'."""
    out = []
    for r in reasons:
        code = r['code']
        if code == 'move':
            out.append(f"{_f(r.get('d1'), 1, True)} %")
        elif code == 'event':
            key = 'brief.r_earnings' if r.get('kind') == 'earnings' else 'brief.r_exdiv'
            out.append(lang.get(key, r.get('kind', '')) + ' ' + pd.Timestamp(r['date']).strftime('%d.%m.'))
        else:
            out.append(lang.get(f'brief.r_{code}', code))
    return ', '.join(dict.fromkeys(out))


def build_push(report: dict, lang: dict, url: str = '') -> tuple[str, str]:
    """(title, text) of the morning push -- the most important points only."""
    p = report['payload']
    cur = p.get('currency', '')
    weekly = report['kind'] == 'weekly'
    day = pd.Timestamp(report['date'])
    title = (lang.get('brief.push_title_weekly', 'Wochenbericht KW {week}').format(week=day.isocalendar()[1])
             if weekly else lang.get('brief.push_title', 'Briefing {date}').format(date=day.strftime('%d.%m.')))
    lines = []
    for src in SOURCES:
        d = (p.get('depots') or {}).get(src)
        if not d or not d.get('n'):
            continue
        pct = d.get('week_pct') if weekly else d.get('day_pct')
        lines.append(f"{lang.get(f'brief.src_{src}', src)}: {_f(d['total'], 0)} {cur} "
                     f"({_f(pct, 1, True)} % {lang.get('brief.week' if weekly else 'brief.day', '')})")
    from tradinglib.briefing_actions import push_lines
    lines += push_lines(p.get('actions'), lang)
    plan_line = plan_push_line(p.get('plan'), report.get('prev_plan'), weekly, lang)
    if plan_line:
        lines.append(plan_line)
    named = {r['ticker'] for r in (p.get('actions') or {}).get('sell') or [] if r['rule'] == 'stop'}
    ix = {x['ticker']: x for x in p.get('indices') or []}
    ix_bits = [f"{ix[tk]['name']} {_f(ix[tk].get('d5' if weekly else 'd1'), 1, True)} %"
               for tk in PUSH_INDICES if tk in ix]
    if ix_bits:
        lines.append(lang.get('brief.push_indices', 'Indizes: {items}').format(items=', '.join(ix_bits)))
    tr = p.get('trails') or {}
    att = None if weekly else p.get('attention')
    if att is not None:
        # Daily: counts stay complete, names only for what changed or is due again.
        own = att.get('own') or {}
        fresh = [x['ticker'] for x in own.get('new', [])
                 if x['ticker'] not in named         # already in the sell line above
                 and any(r['code'] in ('stop_breached', 'trail_near') for r in x['reasons'])]
        if tr.get('breached') or tr.get('near'):
            lines.append(lang.get('brief.push_stops', 'Stops: {b} gerissen, {n} nah').format(
                b=len(tr.get('breached', [])), n=len(tr.get('near', [])))
                + (' – ' + lang.get('brief.push_new_short', 'neu') + ': ' + ', '.join(fresh[:5])
                   if fresh else ''))
        items = [f"{x['ticker']} ({reason_short(x['reasons'], lang)})"
                 for src in SOURCES for x in (att.get(src) or {}).get('new', [])]
        if items:
            lines.append(lang.get('brief.push_changed', 'Neu/geändert: {items}').format(
                items=', '.join(items[:6]) + (f' +{len(items) - 6}' if len(items) > 6 else '')))
        rem = [x['ticker'] for src in SOURCES for x in (att.get(src) or {}).get('reminder', [])]
        if rem:
            lines.append(lang.get('brief.push_reminder', 'Erinnerung: {items}').format(
                items=', '.join(rem[:6]) + (f' +{len(rem) - 6}' if len(rem) > 6 else '')))
        ok = [x['ticker'] for src in SOURCES for x in (att.get(src) or {}).get('resolved', [])]
        if ok:
            lines.append(lang.get('brief.push_resolved', 'Entwarnung: {items}').format(
                items=', '.join(ok[:6])))
        if not (items or rem or ok):
            lines.append(lang.get('brief.push_quiet', 'Keine wichtigen Veränderungen im Depot.'))
    else:
        if tr.get('breached') or tr.get('near'):
            lines.append(lang.get('brief.push_stops', 'Stops: {b} gerissen, {n} nah').format(
                b=len(tr.get('breached', [])), n=len(tr.get('near', [])))
                + (': ' + ', '.join(tr.get('breached', [])[:5]) if tr.get('breached') else ''))
        checks = [f for src in SOURCES for f in ((p.get('depots') or {}).get(src) or {}).get('findings', [])
                  if f['level'] == 'check' and f['rule'] != 'stop_breached']
        if checks:
            lines.append(lang.get('brief.push_checks', 'Prüfen: {n}').format(n=len(checks))
                         + f" – {checks[0]['text'][:90]}")
        ch = p.get('changes_week' if weekly else 'changes_day') or {}
        new = [f for src in SOURCES for f in (ch.get(src) or {}).get('new_findings', [])]
        if new:
            lines.append(lang.get('brief.push_new', 'Neu: {n} Befund(e)').format(n=len(new)))
    reb = ((p.get('depots') or {}).get('own') or {}).get('rebalance') or {}
    if weekly and reb.get('trades'):        # changes slowly -- once a week is enough
        n_sell = sum(1 for x in reb['trades'] if x['side'] == 'sell')
        lines.append(lang.get('brief.push_rebalance', 'Rebalancing: {s} Verkäufe, {b} Käufe').format(
            s=n_sell, b=len(reb['trades']) - n_sell))
    bd = ((p.get('depots') or {}).get('own') or {}).get('bonds') or {}
    if p.get('bond_hint') and bd.get('ok'):
        lines.append(lang.get('brief.push_bonds', 'Anleihen: rechnerisch {share} % (heute {existing} %)').format(
            share=_f(bd['bond_share'] * 100, 0), existing=_f((bd.get('existing') or 0) * 100, 0)))
    m = p.get('market') or {}
    if m.get('verdict'):
        lines.append(lang.get('brief.push_market', 'Markt: {v}, Fear & Greed {fg}').format(
            v=lang.get(f"ma.verdict_{m['verdict']}", m['verdict']), fg=_f(m.get('fg_score'), 0)))
    sec = (p.get('sectors') or {}).get('1w' if weekly else '1m', [])[:3]
    if sec:
        lines.append(lang.get('brief.push_sectors', 'Sektoren: {s}').format(
            s=', '.join(x['sector'] for x in sec)))
    cand = [x['ticker'] for x in (p.get('trend') or {}).get('rows') or []]
    if cand:
        n = (p.get('trend') or {}).get('n') or len(cand)
        lines.append(lang.get('brief.push_candidates', 'Kandidaten-Filter: {items}').format(
            items=', '.join(cand[:PUSH_CANDIDATES]) + (f' (+{n - PUSH_CANDIDATES})' if n > PUSH_CANDIDATES else '')))
    from tradinglib import briefing_hype
    hype = briefing_hype.push_line(p.get('hype'), lang)
    if hype:
        lines.append(hype)
    ev = p.get('events') or []
    if ev and att is None:            # daily: events enter as 'new' when they come close
        lines.append(lang.get('brief.push_events', 'Termine: {e}').format(e='; '.join(
            f"{pd.Timestamp(e['date']).strftime('%d.%m.')} {e['ticker']}" for e in ev[:4])))
    ai = (report.get('ai_text') or '').strip()
    text = '\n'.join(lines)
    if ai:
        room = MAX_PUSH - len(text) - 2
        if room > 80:
            snippet = ai.replace('\n', ' ')
            text += '\n\n' + (snippet if len(snippet) <= room else snippet[:room - 1].rsplit(' ', 1)[0] + '…')
    return title, text[:MAX_PUSH]


# ── run ──────────────────────────────────────────────────────────────────────

def _lang(username: str, db_path: str) -> tuple[str, dict]:
    from tradinglib import i18n
    from tradinglib import system_config as sysconf
    code = sysconf.SystemConfig(username=username, db_path=db_path, bare_mode=True).get_value(
        'language', 'de') or 'de'
    try:
        return code, i18n._load(code)
    except Exception:
        return 'de', i18n._load('de')


def _currency(username: str, db_path: str) -> str:
    from tradinglib import system_config as sysconf
    return str(sysconf.SystemConfig(username=username, db_path=db_path, bare_mode=True)
               .get_value('system_currency', 'EUR') or 'EUR').strip().strip('"')


def _safe(name: str, fn, errors: dict, default=None):
    try:
        return fn()
    except Exception as exc:
        logger.warning('briefing: block %s failed: %s', name, exc, exc_info=True)
        errors[name] = str(exc)[:200]
        return default


def collect(username: str = 'admin', db_path: str = 'database', today: str | None = None,
            news: bool = True) -> dict:
    """Payload of one briefing (all blocks; a failing block is recorded, not fatal)."""
    today = today or dt.date.today().isoformat()
    code, lang = _lang(username, db_path)
    currency = _currency(username, db_path)
    errors: dict = {}
    payload = {'currency': currency, 'language': code, 'errors': errors}
    if owner(username) != ADMIN_OWNER:
        # A job may run before the user's first login: create the sample depot
        # the login would create (tradinglib.depot), never touching trades.db.
        from tradinglib import depot
        _safe('sample_depot', lambda: depot.ensure(username, db_path=db_path), errors, False)
    payload['trails'] = _safe('trails', lambda: trails_block(username, db_path, currency), errors, {})
    payload['depots'] = {src: _safe(f'depot_{src}', lambda s=src: depot_block(
        s, username, db_path, currency, lang, today), errors, {'source': src, 'n': 0})
        for src in sources_for(username)}
    payload['market'] = _safe('market', lambda: market_block(username, db_path, today), errors, {})
    uni = _safe('sector_universe', lambda: payload['market'].get('sector_universe')
                or sector_universe(market_ticker(username)), errors, 'us') or 'us'
    payload['sector_universe'] = uni
    held_pos = [p for d in payload['depots'].values() for p in d.get('positions', [])]
    ind = _safe('industries', lambda: industries([p['ticker'] for p in held_pos], db_path),
                errors, {}) if uni == 'eu' else {}
    payload['sectors'] = _safe('sectors', lambda: sectors_block(db_path, uni), errors, {})
    payload['sector_table'] = _safe('sector_table', lambda: sector_table(
        payload['sectors'], payload['depots'], uni, ind), errors, [])
    if uni != 'us':                 # the US sectors as comparison
        payload['sectors_us'] = _safe('sectors_us', lambda: sectors_block(db_path, 'us'), errors, {})
        payload['sector_table_us'] = _safe('sector_table_us', lambda: sector_table(
            payload['sectors_us'], payload['depots'], 'us'), errors, [])
    payload['indices'] = _safe('indices', lambda: indices_block(db_path), errors, [])
    payload['plan'] = _safe('plan', lambda: plan_block(username, db_path, currency, today), errors, {})
    cand = candidate_settings(username, db_path)
    if cand['enabled']:
        payload['trend'] = _safe('trend', lambda: trend_block(username, db_path, cand['top']), errors, {})
    payload['charts'] = _safe('charts', lambda: charts_block(
        payload['depots'], payload['trails'], db_path), errors, {})
    held = sorted({p['ticker'] for d in payload['depots'].values() for p in d.get('positions', [])})
    payload['events'] = _safe('events', lambda: events_block(held, db_path, today), errors, [])
    if news:
        movers = sorted([p for d in payload['depots'].values() for p in d.get('positions', [])
                         if p.get('d1') is not None], key=lambda x: -abs(x['d1']))
        seen, top = set(), []
        for p in movers:
            if p['ticker'] not in seen:
                seen.add(p['ticker'])
                top.append(p['ticker'])
            if len(top) >= NEWS_TICKERS:
                break
        payload['news'] = _safe('news', lambda: news_block(top), errors, [])
    return payload


def run(username: str = 'admin', db_path: str = 'database', kind: str = 'daily',
        today: str | None = None, notify: bool = True, ai: bool = True, force: bool = False,
        news: bool = True, ai_client=None, notifier=None) -> dict:
    """Build, archive and announce one briefing. Returns the stored report."""
    kind = kind if kind in KINDS else 'daily'
    today = today or dt.date.today().isoformat()
    who = owner(username)
    if who != ADMIN_OWNER and (ai or notify):
        # Other users' briefings stay inside the app: the push goes to the admins'
        # Pushover device, and the AI summary would send the depot to an outside service.
        logger.info('briefing for %s: no AI summary, no push', who)
        ai, notify = False, False
    existing = load(today, kind, db_path, who)
    if existing and existing.get('sent') and not force:
        logger.info('briefing %s %s already sent -- nothing to do', today, kind)
        return existing

    code, lang = _lang(username, db_path)
    payload = collect(username, db_path, today, news=news)
    report = {'owner': who, 'date': today, 'kind': kind, 'created': dt.datetime.now().isoformat(timespec='seconds'),
              'payload': payload, 'ai_text': '', 'sent': False}
    payload['date'] = today
    prev_day = previous(today, 'daily', db_path, 1, who)
    payload['changes_day'] = compare(payload, prev_day)
    # Daily reports only show what changed (weekly ones show everything).
    payload['attention'] = attention(payload, prev_day, today) if kind == 'daily' else None
    prev_week = previous(today, 'daily', db_path, 7, who) or previous(today, 'weekly', db_path, 7, who)
    payload['changes_week'] = compare(payload, prev_week)
    payload['actions'] = _safe('actions', lambda: actions_block(
        payload, prev_week if kind == 'weekly' else prev_day, kind, username, db_path, today),
        payload['errors'])
    payload['bond_hint'] = bond_hint(payload, prev_day, kind)
    if kind == 'weekly':
        payload['hype'] = _safe('hype', lambda: hype_block(payload, db_path), payload['errors'], {})
    payload = _clean(payload)
    report['payload'] = payload

    if ai and (ai_client is not None or _ai_available()):
        try:
            client = ai_client
            if client is None:
                from tradinglib.ext.ai_client import AiClient
                client = AiClient(username=username)
            report['ai_text'] = (client.run_question(build_prompt(report, code), max_tokens=900) or '').strip()
        except Exception as exc:
            logger.warning('briefing: AI summary failed: %s', exc)
            payload['errors']['ai'] = str(exc)[:200]

    url = page_url(db_path, today, kind)
    report['prev_plan'] = ((prev_day or {}).get('payload') or {}).get('plan')
    title, text = build_push(report, lang, url)
    report.pop('prev_plan', None)
    report['push_text'] = f'{title}\n{text}'
    save(report, db_path)
    try:
        prune(db_path, today)
    except Exception as exc:
        logger.warning('briefing: pruning old daily reports failed: %s', exc)

    if notify:
        try:
            if notifier is None:
                from tradinglib.pushover_notifier import PushoverNotifier
                from tradinglib.tools import Tools
                notifier = PushoverNotifier(storage_file=Tools().get_path(
                    path='', file_name='pushover_briefing.json'))
            key = f'BRIEFING_{kind}_{today}'
            notifier.data.pop(key, None)            # the archive decides, not the JSON
            if notifier.send_notification(ticker=key, price=0.0, date=today, message=text,
                                          title=title, url=url,
                                          url_title=lang.get('brief.push_link', 'Briefing öffnen') if url else ''):
                report['sent'] = True
                mark_sent(today, kind, db_path, who)
        except Exception as exc:
            logger.warning('briefing: push failed: %s', exc)
    return report


def page_url(db_path: str, day: str, kind: str) -> str:
    """Link to the Briefing page (login required), '' without configured address."""
    from tradinglib import app_links as sn
    base = sn.asset_viewer_base(db_path)
    if not base or not sn.valid_base_url(base):
        return ''
    base = base.split('?', 1)[0].split('#', 1)[0].rstrip('/')
    return f'{base}/briefing?date={day}&kind={kind}'
