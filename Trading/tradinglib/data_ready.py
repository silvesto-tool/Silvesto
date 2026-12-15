"""Is there anything to show yet? Notice for pages on a fresh installation.

After the first start the database folder holds the ticker list only: prices
(yf_<TICKER>.db), master data (asset_info.db) and simulation values
(asset_simulation_.db) appear with the first download and calculation. The files
may also exist without a table, because opening a connection creates them.
Pages that need these data ask here first and show the missing steps instead of
failing with "no such table".
"""
import glob
import os
import sqlite3
from pathlib import Path

import streamlit as st

from tradinglib.i18n import t
from tradinglib.tools import Tools

EXAMPLE = '/tickers:AAPL,MSFT'
# what is missing -> (locale key, command)
STEPS = {
    'prices': ('data.step_prices', f'prices {EXAMPLE} 1d:max 1mo:max'),
    'info': ('data.step_info', f'info {EXAMPLE}'),
    'sim': ('data.step_sim', f'simulate init {EXAMPLE}'),
}


def has_rows(file_name: str, table: str, db_path: str = 'database') -> bool:
    """True when the database file exists and *table* holds at least one row."""
    path = Tools().get_path(path=db_path, file_name=file_name)
    if not os.path.exists(path):
        return False
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5.0)
        try:
            return con.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone() is not None
        finally:
            con.close()
    except sqlite3.OperationalError as exc:
        # Only an unreadable schema means "nothing there". A locked database has
        # data that is being written; the page itself deals with that.
        return 'no such table' not in str(exc) and 'unable to open' not in str(exc)


def _has_prices() -> bool:
    folder = os.path.dirname(Tools().get_path(path='database', file_name='yf_tickers.db'))
    return any(os.path.basename(p) != 'yf_tickers.db'
               for p in glob.iglob(os.path.join(glob.escape(folder), 'yf_*.db')))


def missing(needs=('info', 'sim'), sim_db: str = 'asset_simulation_.db') -> list[str]:
    """The entries of *needs* ('prices', 'info', 'sim') without data, in loading order."""
    checks = {'prices': _has_prices,
              'info': lambda: has_rows('asset_info.db', 'asset_info'),
              'sim': lambda: has_rows(sim_db, 'asset_simulation')}
    return [k for k in STEPS if k in needs and not checks[k]()]


def command_line(command: str) -> str:
    """*command* of silvesto.py as it is typed in the folder Trading on this system."""
    python = r'.venv\Scripts\python.exe' if os.name == 'nt' else '.venv/bin/python'
    return f'{python} silvesto.py {command}'


def show_notice(steps) -> None:
    """The hint with one command per missing step."""
    st.info(t('data.not_loaded'), icon='ℹ️')
    for key in steps:
        label, command = STEPS[key]
        st.markdown(t(label))
        st.code(command_line(command), language=None)
    st.caption(t('data.steps_hint'))


def require(needs=('info', 'sim'), sim_db: str = 'asset_simulation_.db') -> bool:
    """True when all *needs* have data; otherwise show what to load and return False."""
    gaps = missing(needs, sim_db)
    if not gaps:
        return True
    # Simulation needs prices: name that step too, or the command would find nothing.
    if 'prices' not in gaps and not _has_prices():
        gaps.insert(0, 'prices')
    show_notice(gaps)
    return False
