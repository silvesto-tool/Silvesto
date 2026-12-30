"""Which own-transactions database belongs to which user.

The app keeps the own depot (Scalable import, manual entries, trailing stops) in
``trades.db``. That file is the admins' depot. Every user without the admin flag
in config.yaml gets an own file ``trades_<user>.db`` that starts with sample data
(``depot_sample``), so a demo or video account never sees or changes the real
depot.

Rules of ``db_name``:
- no username (CLI jobs, scheduler)           -> trades.db
- 'admin', the default name of jobs/CLI calls -> trades.db (not a login)
- admin per config.yaml                      -> trades.db
- no config.yaml at all (single-user install) -> trades.db
- any other user, also unknown ones           -> trades_<user>.db

Pages pass the username explicitly; nothing here reads the Streamlit session, so
a worker thread cannot fall back to the admin depot by accident.
"""
import logging
import os
import re
import threading

logger = logging.getLogger(__name__)

DEFAULT_DB = 'trades.db'
BASKET_DB = 'scalable_orders.db'   # the admins' order basket (extension: ext/scalable_orders.py)
# Default username of CLI jobs and SystemConfig; not a login of config.yaml.
_SYSTEM_USERS = {'admin'}
_CONFIG_FILE = 'config.yaml'

_lock = threading.Lock()
_admin_cache: dict = {'key': None, 'admins': None}


def _config_path() -> str:
    from tradinglib.tools import Tools
    return Tools().get_path('', _CONFIG_FILE)


def _admins() -> set | None:
    """Usernames with the admin flag; None when there is no config.yaml.

    Cached on the file's mtime/size. A file that exists but cannot be read gives
    an empty set: every user is then treated as non-admin (own sample depot), the
    safe direction.
    """
    path = _config_path()
    try:
        st_ = os.stat(path)
    except OSError:
        return None
    key = (path, st_.st_mtime_ns, st_.st_size)
    with _lock:
        if _admin_cache['key'] == key:
            return _admin_cache['admins']
    try:
        from tradinglib import auth_config_io
        users = (auth_config_io.read_config(path).get('credentials') or {}).get('usernames') or {}
        admins = {str(u) for u, v in users.items() if isinstance(v, dict) and v.get('admin')}
    except Exception as e:
        logger.warning('depot: cannot read %s (%s) -- treating all users as non-admin', path, e)
        admins = set()
    with _lock:
        _admin_cache.update(key=key, admins=admins)
    return admins


def _slug(username: str) -> str:
    return re.sub(r'[^A-Za-z0-9_-]', '_', username.strip())[:64] or 'user'


def uses_own_db(username: str | None, is_admin: bool | None = None) -> bool:
    """True when *username* works on an own (sample) depot instead of trades.db."""
    user = (username or '').strip()
    if not user or user in _SYSTEM_USERS:
        return False
    if is_admin is None:
        admins = _admins()
        if admins is None:
            return False
        is_admin = user in admins
    return not is_admin


def db_name(username: str | None = None, is_admin: bool | None = None) -> str:
    """File name of the own-transactions database for *username*."""
    if uses_own_db(username, is_admin):
        return f'trades_{_slug(username)}.db'
    return DEFAULT_DB


def basket_db_name(username: str | None = None, is_admin: bool | None = None) -> str:
    """File name of the Scalable order basket that belongs to the user's depot."""
    if uses_own_db(username, is_admin):
        return f'scalable_orders_{_slug(username)}.db'
    return BASKET_DB


def db_file(username: str | None = None, is_admin: bool | None = None,
            db_path: str = 'database') -> str:
    from tradinglib.tools import Tools
    return Tools().get_path(path=db_path, file_name=db_name(username, is_admin))


def _has_trades(path: str) -> bool:
    """True when *path* exists and holds a trades table (empty or not)."""
    if not os.path.exists(path):
        return False
    import sqlite3
    try:
        con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                               "AND name='trades'").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


def ensure(username: str | None, is_admin: bool | None = None,
           db_path: str = 'database') -> bool:
    """Create the sample depot of a non-admin user on first use.

    Returns True when sample data was written. Never touches trades.db.
    """
    if not uses_own_db(username, is_admin):
        return False
    path = db_file(username, is_admin, db_path)
    if _has_trades(path):
        return False
    from tradinglib import depot_sample
    with _lock:
        if _has_trades(path):
            return False
        n = depot_sample.write(path, db_path=db_path, replace=True, allow_empty=False)
    if not n:
        logger.info('depot: no local prices yet, sample depot for %s not created', username)
        return False
    logger.info('depot: sample depot for %s created (%d rows)', username, n)
    return True


def reset(username: str | None, is_admin: bool | None = None,
          db_path: str = 'database') -> int:
    """Replace the user's depot with fresh sample data; returns the row count.

    Also empties the user's own order basket. Refuses to work on trades.db.
    """
    if not uses_own_db(username, is_admin):
        raise PermissionError('reset is only allowed for an own sample depot')
    from tradinglib import depot_sample
    from tradinglib.tools import Tools
    path = db_file(username, is_admin, db_path)
    basket = Tools().get_path(path=db_path, file_name=basket_db_name(username, is_admin))
    with _lock:
        n = depot_sample.write(path, db_path=db_path, replace=True)
        if os.path.exists(basket):
            try:
                os.remove(basket)
            except OSError as e:
                logger.warning('depot: basket %s not removed (%s)', basket, e)
    logger.info('depot: sample depot for %s reset (%d rows)', username, n)
    return n


# ── Depots inside one trades database ────────────────────────────────────────
# The column ``broker`` of the trades table says which depot a row belongs to.
# Rows of an import carry the import's name; the delete button of that import
# removes exactly those rows, so a manual entry must never use such a name.
IMPORT_BROKERS = ('ScalableCapital',)
# Depots kept by hand (manual entry form); further names come from the data.
MANUAL_BROKERS = ('CaixaBank',)
_BROKER_LABELS = {'ScalableCapital': 'Scalable Capital'}


def broker_label(broker) -> str:
    """Display name of a depot; rows without a depot get the locale text."""
    b = '' if broker is None else str(broker).strip()
    if not b or b.lower() in ('none', 'nan'):
        from tradinglib.i18n import t
        return t('own_trades.depot_none')
    return _BROKER_LABELS.get(b, b)


def broker_key(broker) -> str:
    """Normalised depot value ('' for none), for grouping and filters."""
    b = '' if broker is None else str(broker).strip()
    return '' if b.lower() in ('none', 'nan') else b


def entry_brokers(known: list | None = None) -> list[str]:
    """Depot choices of the manual entry: '' (none), the manual depots, other names in *known*.

    Import depots are left out (see IMPORT_BROKERS).
    """
    opts = ['', *MANUAL_BROKERS]
    for b in known or []:
        b = broker_key(b)
        if b and b not in opts and b not in IMPORT_BROKERS:
            opts.append(b)
    return opts
