"""Archive of Market Overview analyses, plus the weekly headless run.

Every finished AI analysis of the Market Overview is stored in
``market_overview.db`` (data folder), one row per run, per user. The page shows
them in a calendar; a day with several runs shows the latest one.

The weekly run builds the same prompt as the page (same instruments, sections and
additional question the user saved there) but on weekly bars over two years, sends
it to the AI and stores the result as kind ``weekly``. On weekly bars of a closed
week the data does not move until the next week, so one run per week is enough;
daily runs would mostly show the AI wording things differently.

Usage:
    python -m tradinglib.market_overview_archive /user:admin            # weekly run
    python -m tradinglib.market_overview_archive /user:admin /force     # again this week
    python -m tradinglib.market_overview_archive /user:admin /dry       # build the prompt only
    python -m tradinglib.market_overview_archive /user:admin /interval:1d /period:6mo

Unknown arguments abort the run: Git Bash rewrites "/dry" into a path, and an
ignored "dry" would mean a real AI call.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import sqlite3
import sys

import pandas as pd

logger = logging.getLogger(__name__)

DB_NAME = 'market_overview.db'
KINDS = ('weekly', 'manual')
WEEKLY_INTERVAL = '1wk'
WEEKLY_PERIOD = '2y'

_SCHEMA = """CREATE TABLE IF NOT EXISTS analyses (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    owner     TEXT NOT NULL,
    date      TEXT NOT NULL,
    created   TEXT NOT NULL,
    kind      TEXT NOT NULL,
    interval  TEXT,
    period    TEXT,
    provider  TEXT,
    model     TEXT,
    verdict   TEXT,
    freetext  TEXT,
    analysis  TEXT,
    prompt    TEXT,
    payload   TEXT
)"""
_INDEX = "CREATE INDEX IF NOT EXISTS idx_analyses_owner_date ON analyses(owner, date)"


def _db_file(db_path: str) -> str:
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=DB_NAME)


def _conn(db_path: str):
    con = sqlite3.connect(_db_file(db_path))
    con.execute(_SCHEMA)
    con.execute(_INDEX)
    return con


def _clean(obj):
    """JSON-safe copy (numpy scalars, NaN, timestamps)."""
    import numpy as np
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_clean(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, (pd.Timestamp, dt.date, dt.datetime)):
        return str(obj)[:19]
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    return str(obj)


# ── storage ──────────────────────────────────────────────────────────────────

def save(rec: dict, db_path: str = 'database') -> int:
    """Store one analysis; returns its id. ``rec`` needs owner, kind and analysis."""
    now = dt.datetime.now()
    created = rec.get('created') or now.strftime('%Y-%m-%d %H:%M:%S')
    payload = {k: rec.get(k) for k in ('indicators_data', 'headlines', 'provider_log',
                                        'indicators')}
    con = _conn(db_path)
    try:
        cur = con.execute(
            'INSERT INTO analyses (owner, date, created, kind, interval, period, provider, '
            'model, verdict, freetext, analysis, prompt, payload) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (rec['owner'], rec.get('date') or created[:10], created, rec['kind'],
             rec.get('interval'), rec.get('period'), rec.get('provider'), rec.get('model'),
             rec.get('verdict'), rec.get('freetext') or '', rec.get('analysis') or '',
             rec.get('prompt') or '', json.dumps(_clean(payload), ensure_ascii=False)))
        con.commit()
        return int(cur.lastrowid)
    finally:
        con.close()


def archive(owner: str, db_path: str = 'database') -> pd.DataFrame:
    """Stored runs of *owner*: id, date, kind, created (newest first)."""
    cols = ['id', 'date', 'kind', 'created']
    if not os.path.exists(_db_file(db_path)):
        return pd.DataFrame(columns=cols)
    con = _conn(db_path)
    try:
        return pd.read_sql_query(
            'SELECT id, date, kind, created FROM analyses WHERE owner=? '
            'ORDER BY created DESC, id DESC', con, params=(owner,))
    finally:
        con.close()


def _row_to_rec(row, names) -> dict:
    rec = dict(zip(names, row))
    payload = json.loads(rec.pop('payload') or '{}')
    rec.update({k: payload.get(k) for k in ('indicators_data', 'headlines', 'provider_log',
                                            'indicators')})
    rec['indicators_data'] = rec.get('indicators_data') or []
    rec['headlines'] = rec.get('headlines') or {}
    rec['provider_log'] = rec.get('provider_log') or []
    return rec


def _query_one(sql: str, params: tuple, db_path: str) -> dict | None:
    if not os.path.exists(_db_file(db_path)):
        return None
    con = _conn(db_path)
    try:
        cur = con.execute(sql, params)
        row = cur.fetchone()
        names = [d[0] for d in cur.description]
    finally:
        con.close()
    return _row_to_rec(row, names) if row else None


def load(entry_id: int, db_path: str = 'database') -> dict | None:
    return _query_one('SELECT * FROM analyses WHERE id=?', (int(entry_id),), db_path)


def latest(owner: str, day: str | None = None, db_path: str = 'database') -> dict | None:
    """Newest run of *owner*, or the newest run on *day* (ISO date)."""
    if day:
        return _query_one('SELECT * FROM analyses WHERE owner=? AND date=? '
                          'ORDER BY created DESC, id DESC LIMIT 1', (owner, day), db_path)
    return _query_one('SELECT * FROM analyses WHERE owner=? '
                      'ORDER BY created DESC, id DESC LIMIT 1', (owner,), db_path)


def calendar_marks(arch: pd.DataFrame) -> dict[str, str]:
    """Calendar markers: weekly days plain, days with only manual runs marked 'ᵐ'."""
    marks: dict[str, str] = {}
    for day, grp in arch.groupby('date'):
        marks[str(day)] = '' if 'weekly' in set(grp['kind']) else 'ᵐ'
    return marks


def week_start(day: str) -> str:
    """Monday of the ISO week of *day*."""
    d = dt.date.fromisoformat(day)
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def has_weekly(owner: str, day: str, db_path: str = 'database') -> bool:
    """Whether a weekly run of *owner* already exists in the week of *day*."""
    if not os.path.exists(_db_file(db_path)):
        return False
    start = week_start(day)
    end = (dt.date.fromisoformat(start) + dt.timedelta(days=6)).isoformat()
    con = _conn(db_path)
    try:
        n = con.execute("SELECT COUNT(*) FROM analyses WHERE owner=? AND kind='weekly' "
                        "AND date BETWEEN ? AND ?", (owner, start, end)).fetchone()[0]
    finally:
        con.close()
    return n > 0


def needs_refresh_hint(verdict_now: str | None, last: dict | None) -> bool:
    """True when the market turned risk-off after the newest stored analysis."""
    if verdict_now != 'risk_off':
        return False
    return last is None or last.get('verdict') != 'risk_off'


def record_from(prep: dict, analysis: str, client, owner: str, kind: str,
                freetext: str = '', verdict: str | None = None) -> dict:
    """Build the archive record of one finished run."""
    return {
        'owner': owner, 'kind': kind,
        'interval': prep.get('interval'), 'period': prep.get('period'),
        'indicators': prep.get('indicators'),
        'provider': getattr(client, 'provider_name', None),
        'model': getattr(client, 'model_used', None),
        'provider_log': getattr(client, 'provider_log', None) or [],
        'verdict': verdict, 'freetext': freetext or '',
        'analysis': analysis, 'prompt': prep.get('prompt', ''),
        'indicators_data': prep.get('results', []),
        'headlines': prep.get('headlines', {}),
    }


# ── weekly run ───────────────────────────────────────────────────────────────

def run_weekly(username: str = 'admin', db_path: str = 'database',
               interval: str = WEEKLY_INTERVAL, period: str = WEEKLY_PERIOD,
               force: bool = False, dry: bool = False, today: str | None = None,
               client_factory=None) -> dict:
    """Build the Market Overview prompt headless, ask the AI, store it as 'weekly'.

    Returns a status dict: ``status`` is 'saved', 'skipped' (a weekly run of this
    week exists), 'dry' (prompt built, nothing sent) or 'error'.
    """
    from tradinglib import market_overview_page as mo
    from tradinglib import system_config as sysconf

    day = today or dt.date.today().isoformat()
    if not force and not dry and has_weekly(username, day, db_path):
        return {'status': 'skipped', 'date': day}

    sys_conf = sysconf.SystemConfig(username=username)
    _iv, _pd, indicators = mo._get_active_indicators(sys_conf)
    sections, symbols, freetext = mo.saved_selection(sys_conf)
    prep = mo.build_prep(sys_conf, interval, period, indicators, sections, symbols, freetext)
    if dry:
        return {'status': 'dry', 'date': day, 'prompt': prep['prompt'],
                'symbols': len(symbols)}

    factory = client_factory or mo.AiClient
    if factory is None:
        return {'status': 'error', 'date': day, 'error': 'AI client not available'}
    try:
        client = factory(username=username)
        analysis = client.run_question(prep['prompt'], max_tokens=2800)
    except Exception as exc:
        logger.warning('market overview weekly: AI call failed: %s', exc)
        return {'status': 'error', 'date': day, 'error': str(exc)}

    from tradinglib import market_assessment
    rec = record_from(prep, analysis, client, username, 'weekly', freetext,
                      market_assessment.cached_verdict(username))
    rec['date'] = day
    entry_id = save(rec, db_path)
    return {'status': 'saved', 'date': day, 'id': entry_id, 'model': rec['model'],
            'chars': len(analysis or '')}


def main(argv=None) -> int:
    args = (argv if argv is not None else sys.argv)[1:]
    opts = {'username': 'admin', 'force': False, 'dry': False,
            'interval': WEEKLY_INTERVAL, 'period': WEEKLY_PERIOD}
    for a in args:
        low = a.lower().lstrip('/-')
        if low.startswith('user:'):
            opts['username'] = a.split(':', 1)[1]
        elif low.startswith('interval:'):
            opts['interval'] = a.split(':', 1)[1]
        elif low.startswith('period:'):
            opts['period'] = a.split(':', 1)[1]
        elif low == 'force':
            opts['force'] = True
        elif low == 'dry':
            opts['dry'] = True
        else:
            print(f'Unknown argument: {a}')
            return 2

    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    res = run_weekly(**opts)
    status = res.get('status')
    if status == 'dry':
        print(f"prompt for {res['symbols']} instruments, {len(res['prompt']):,} characters")
    elif status == 'skipped':
        print(f"weekly analysis of the week of {res['date']} exists already (use /force)")
    elif status == 'saved':
        print(f"-> saved {res['date']} (id {res['id']}, {res.get('model')}, "
              f"{res['chars']:,} characters)")
    else:
        print(f"error: {res.get('error')}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
