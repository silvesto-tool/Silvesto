"""Light/dark theme of the app, switched at runtime.

``.streamlit/config.toml`` holds one static palette (dark). The choice of a user
is applied over it with ``config.set_option`` — no server restart, no rewrite of
the file. Two properties of Streamlit shape this module:

* The theme options are global to the server process and travel to the browser in
  the message that opens a script run. That message is sent BEFORE the script
  starts, so a change made by the script only shows from the next run on.
* After a server restart the options are back at the file's palette. The first run
  of every session would therefore be drawn dark, for as long as that run takes.

``restore_last()`` closes that gap: called before the heavy imports, it puts back
the theme used last and starts the run over if this run was opened without it.
``sync_session()`` does the same once the user, and with it the own setting, is
known. Either one starts a session over at most once, so two users with different
themes cannot keep restarting each other's pages.
"""

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

import streamlit as st

logger = logging.getLogger(__name__)

THEMES = {
    'dark': {
        'theme.base': 'dark',
        'theme.primaryColor': '#60a5fa',
        'theme.backgroundColor': '#0f172a',
        'theme.secondaryBackgroundColor': '#1e293b',
        'theme.textColor': '#e2e8f0',
    },
    'light': {
        'theme.base': 'light',
        'theme.primaryColor': '#3b82f6',
        'theme.backgroundColor': '#ffffff',
        'theme.secondaryBackgroundColor': '#eaf2fd',
        'theme.textColor': '#1e293b',
    },
}
DEFAULT = 'dark'

# App-wide memory of the theme used last; the user is unknown that early.
LAST_THEME_KEY = '_app:last_theme'

# The opening message leaves the server slightly before the script's first line.
_OPEN_MARGIN = 0.5

_lock = threading.Lock()
_restored = False       # restore_last() has done its work in this process
_changed_at = None      # perf_counter() of the last visible change


def normalise(mode) -> str:
    """Return a known mode; anything else is the default."""
    return mode if mode in THEMES else DEFAULT


def apply(mode) -> bool:
    """Set the theme options of the server. True when the colours changed."""
    global _changed_at
    from streamlit import config
    palette = THEMES[normalise(mode)]
    changed = config.get_option('theme.backgroundColor') != palette['theme.backgroundColor']
    for key, value in palette.items():
        config.set_option(key, value)
    if changed:
        _changed_at = time.perf_counter()
    return changed


def opened_before_change(run_started) -> bool:
    """True when this run was opened with other colours than the ones set now."""
    return _changed_at is not None and _changed_at > run_started - _OPEN_MARGIN


def restore_last(run_started, rerun=True) -> None:
    """Put back the theme used last, once per server process.

    Every tab reconnects at the same moment after a restart. Only the first one
    changes the options, but the others were opened with the old colours as well —
    hence the comparison with the start of the own run.
    """
    global _restored
    with _lock:
        if not _restored:
            _restored = True
            mode = read_last()
            if mode:
                apply(mode)
    if rerun:
        _start_over_once('_theme_restored', run_started)


def sync_session(mode, run_started) -> None:
    """Apply the user's theme; on the first call of a session make it visible now."""
    mode = normalise(mode)
    first = '_theme_synced' not in st.session_state
    apply(mode)
    if not first:
        return
    remember(mode)
    _start_over_once('_theme_synced', run_started)


def _start_over_once(flag, run_started):
    """st.rerun() when the run shows outdated colours — once per session and flag."""
    if flag in st.session_state:
        return
    st.session_state[flag] = True
    # The restarted run begins within the margin of the same change; it was opened
    # after it all the same.
    if opened_before_change(run_started) and st.session_state.get('_theme_seen') != _changed_at:
        st.session_state['_theme_seen'] = _changed_at
        st.rerun()


def _config_path():
    folder = os.environ.get('TradingDB') or Path(__file__).resolve().parent.parent / 'database'
    return Path(folder) / 'config.db'


def read_last():
    """Return the theme used last, or None. Read-only and without heavy imports."""
    path = _config_path()
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute("SELECT value FROM config WHERE key = ?",
                               (LAST_THEME_KEY,)).fetchone()
        finally:
            conn.close()
        mode = json.loads(row[0]) if row and row[0] else None
    except (sqlite3.Error, ValueError):
        logger.debug("could not read the theme used last", exc_info=True)
        return None
    return mode if mode in THEMES else None


def remember(mode) -> None:
    """Store the theme for the next server start, if it is a new one."""
    mode = normalise(mode)
    if read_last() == mode:
        return
    try:
        from tradinglib import system_config
        user, key = LAST_THEME_KEY.split(':')
        system_config.SystemConfig(username=user, bare_mode=True).set_value(key, mode)
    except Exception:
        logger.warning("could not store the theme for the next start", exc_info=True)
