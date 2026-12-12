"""App address for links in pushes (Asset Viewer, Briefing page).

The address under which the app is reachable from the phone is stored app-wide
(not per user) in config.db; Admin > System > Pushover sets it. Empty = no link.
Used by the briefing, the own-depot trailing-stop push and, in the extension,
the buy/sell signal pushes.
"""
import json
import logging
from urllib.parse import quote

from tradinglib import tools

logger = logging.getLogger(__name__)

_DB_PATH = "database"
ASSET_LINK_KEY = "_app:asset_viewer_url"


def asset_viewer_base(db_path: str = _DB_PATH) -> str:
    """Configured base URL of the app for the Asset Viewer link ('' = none)."""
    db = tools.Db_tools(db_path=db_path, database_name="config.db")
    try:
        row = db.conn.execute("SELECT value FROM config WHERE key = ?", (ASSET_LINK_KEY,)).fetchone()
    except Exception as exc:
        logger.debug("app_links: asset link lookup failed: %s", exc)
        row = None
    finally:
        db.conn.close()
    if not row or not row[0]:
        return ""
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError):
        value = row[0]
    return str(value or "").strip()


def save_asset_viewer_base(value: str, db_path: str = _DB_PATH) -> None:
    """Store the base URL app-wide (JSON like the other '_app:' keys)."""
    db = tools.Db_tools(db_path=db_path, database_name="config.db")
    try:
        db.conn.execute(
            "INSERT INTO config (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ASSET_LINK_KEY, json.dumps(str(value or "").strip())))
        db.conn.commit()
    finally:
        db.conn.close()


def valid_base_url(value: str) -> bool:
    """Empty (= off) or an http(s) address."""
    value = (value or "").strip()
    return not value or value.lower().startswith(("http://", "https://"))


def asset_viewer_url(base: str, ticker: str) -> str:
    """Link that opens *ticker* in the Asset Viewer, '' without base or ticker.

    *base* is the app address (e.g. ``https://trading.example.com``); a query or
    trailing slash is dropped. A base containing ``{ticker}`` is used as a template
    instead, for setups that need a different route.
    """
    base = (base or "").strip()
    ticker = str(ticker or "").strip()
    if not base or not ticker or not valid_base_url(base):
        return ""
    if "{ticker}" in base:
        return base.replace("{ticker}", quote(ticker))
    base = base.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return f"{base}/asset?symbol={quote(ticker)}&details=true"


def url_title(ticker: str) -> str:
    return f"Asset Viewer: {ticker}"
