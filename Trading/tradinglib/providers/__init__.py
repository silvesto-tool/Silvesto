"""Provider factory for market data.

Usage:
    from tradinglib.providers import get_provider
    provider = get_provider()          # uses config.db setting
    df = provider.download("AAPL", period="1y")

Priority order:  '_app:data_provider_order' in config.db, e.g. ["fmp", "csv"].
                 The first provider in the list that is usable (API key present,
                 library installed) serves every request; providers left out
                 are never used. Without a stored order the old single setting
                 '_app:data_provider' applies (default 'fmp').
Own providers:   modules in tradinglib/providers/plugins/ (and optional
                 extension modules named *_provider in tradinglib/ext/).
Extras:          lookup('info', ticker) etc. asks the providers of the order
                 for optional data (master data, statements, splits, ISIN).
API keys:        KSP entry named like the provider ('fmp' / 'eodhd'), field
                 'password' or, if empty, 'user'.
"""
import json
import logging
import os
import sqlite3
from typing import Optional

from tradinglib.providers.base import MarketDataProvider
from tradinglib.tools import Tools, open_db

logger = logging.getLogger(__name__)

_KSP_FMP_NAME = "fmp"
_KSP_EODHD_NAME = "eodhd"

# Providers that need an API key from KSP, in the order shown in the UI.
KEYED_PROVIDERS = ("fmp", "eodhd")
# Built-in providers; further ones come from the plugin folders.
PROVIDERS = KEYED_PROVIDERS
DEFAULT_PROVIDER = "fmp"

_PLUGINS: Optional[dict] = None


def plugin_providers() -> dict:
    """{name: class} of the own providers (plugin folder and extension modules)."""
    global _PLUGINS
    if _PLUGINS is None:
        import importlib
        import inspect
        import pkgutil
        from tradinglib.providers import plugins
        packages = [(plugins, lambda n: True)]
        try:
            from tradinglib import ext
            packages.append((ext, lambda n: n.endswith("_provider")))
        except ImportError:
            pass
        modules = [f"{pkg.__name__}.{info.name}" for pkg, wanted in packages
                   for info in pkgutil.iter_modules(pkg.__path__)
                   if not info.name.startswith("_") and wanted(info.name)]
        found = {}
        for module in modules:
            try:
                mod = importlib.import_module(module)
                for _n, cls in inspect.getmembers(mod, inspect.isclass):
                    if (issubclass(cls, MarketDataProvider) and cls.__module__ == mod.__name__
                            and not inspect.isabstract(cls)):
                        name = cls().name
                        if name and name not in PROVIDERS:
                            found[name] = cls
            except Exception:
                logger.exception("data provider plugin '%s' could not be loaded", module)
        _PLUGINS = found
    return _PLUGINS


def all_providers() -> tuple:
    """Built-in providers followed by the own ones from the plugins folder."""
    return PROVIDERS + tuple(n for n in plugin_providers() if n not in PROVIDERS)


def provider_label(name: str) -> str:
    """Display name of a plugin provider (its ``label`` attribute), else the name."""
    cls = plugin_providers().get(name)
    return getattr(cls, "label", None) or name


def _config_path() -> str:
    """config.db of the running installation.

    Honours the TradingDB environment variable like every other database. A path
    relative to the working directory misses the configured provider there and
    silently serves the default one instead.
    """
    return Tools().get_path(file_name="config.db")


def _read_app_config(key: str, default=None):
    """Read a value stored under the '_app:{key}' prefix in config.db."""
    path = _config_path()
    if not os.path.exists(path):            # fresh installation: nothing stored yet
        return default
    try:
        with open_db(path, readonly=True) as conn:
            row = conn.execute(
                "SELECT value FROM config WHERE key = ?", (f"_app:{key}",)
            ).fetchone()
            if row and row[0]:
                try:
                    return json.loads(row[0])
                except json.JSONDecodeError:
                    return row[0]
    except Exception:
        _warn_once(f"config:{path}", "data provider setting could not be read from %s "
                   "- the default provider order applies.", path)
    return default


def key_from_creds(creds) -> str:
    """API key of a KSP entry: field 'password', else field 'user'.

    The admin form labels the user field "User / API Key", and the AI providers
    read their key from there; entries made that way must work here as well.
    """
    if not isinstance(creds, dict):
        return ""
    return (creds.get("password") or creds.get("user") or "").strip()


def _read_provider_key(provider: str, db_path: str = "database") -> str:
    """Read a provider's API key from KSP (entry '{provider}', see key_from_creds)."""
    try:
        from tradinglib.ksplib import Ksp
        creds = Ksp(storage_path=db_path, secrets_path=db_path).get_ksp(provider)
        return key_from_creds(creds)
    except Exception as e:
        logger.debug("KSP lookup for %s key failed: %s", provider, e)
    return ""


def _read_fmp_key(db_path: str = "database") -> str:
    """Read the FMP API key from KSP (entry 'fmp')."""
    return _read_provider_key(_KSP_FMP_NAME, db_path)


def _read_eodhd_key(db_path: str = "database") -> str:
    """Read the EODHD API key from KSP (entry 'eodhd')."""
    return _read_provider_key(_KSP_EODHD_NAME, db_path)


def _build_keyed_provider(name: str, db_path: str = "database"):
    """Build an API-key-based provider, or None when key/library is missing."""
    api_key = _read_provider_key(name, db_path)
    if not api_key:
        return None
    overrides_raw = _read_app_config(f"{name}_ticker_overrides", {})
    overrides = overrides_raw if isinstance(overrides_raw, dict) else {}
    if name == "fmp":
        from tradinglib.providers.fmp_provider import FMPProvider
        provider = FMPProvider(api_key=api_key, overrides=overrides)
    elif name == "eodhd":
        from tradinglib.providers.eodhd_provider import EODHDProvider
        provider = EODHDProvider(api_key=api_key, overrides=overrides)
    else:
        return None
    return provider if provider.available else None


# Missing keys are reported once per process, not on every call.
_WARNED: set = set()


def _warn_once(tag: str, msg: str, *args) -> None:
    if tag not in _WARNED:
        _WARNED.add(tag)
        logger.warning(msg, *args)


class _NoProvider(MarketDataProvider):
    """Stand-in when no provider in the priority list is usable: returns no data."""

    @property
    def name(self) -> str:
        return "none"

    @property
    def available(self) -> bool:
        return False

    def download(self, tickers, start=None, end=None, period=None, interval=None, **kwargs):
        import pandas as pd
        return pd.DataFrame()

    def ticker_history(self, ticker, period=None, interval=None, **kwargs):
        import pandas as pd
        return pd.DataFrame()


def provider_order() -> list:
    """The configured priority list of data providers (known names only, no duplicates)."""
    raw = _read_app_config("data_provider_order")
    order = []
    if isinstance(raw, list):
        for p in raw:
            if p in all_providers() and p not in order:
                order.append(p)
    if not order:
        primary = _read_app_config("data_provider") or DEFAULT_PROVIDER
        if primary not in all_providers():
            primary = DEFAULT_PROVIDER
        # Own providers may ask to follow the primary source by default.
        order = [primary] + [n for n, cls in plugin_providers().items()
                             if n != primary and getattr(cls, "default_fallback", False)]
    return order


def _usable_provider(name: str, db_path: str = "database"):
    """Provider instance for *name* when it can serve requests, else None."""
    if name in KEYED_PROVIDERS:
        return _build_keyed_provider(name, db_path)
    cls = plugin_providers().get(name)
    if cls is not None:
        try:
            p = cls()
            return p if p.available else None
        except Exception:
            logger.exception("data provider '%s' failed", name)
    return None


def active_provider_name(db_path: str = "database") -> Optional[str]:
    """Name of the provider that get_provider() serves, None when none is usable."""
    for name in provider_order():
        if _usable_provider(name, db_path) is not None:
            return name
    return None


def get_provider(name: Optional[str] = None, db_path: str = "database") -> MarketDataProvider:
    """Return the provider instance that serves market data.

    Args:
        name:    Override ('fmp', 'eodhd' or an own provider). None = the first
                 usable provider of provider_order().
        db_path: Path to the database directory (for KSP and config.db lookup).
    """
    if name is None:
        order = provider_order()
        for n in order:
            provider = _usable_provider(n, db_path)
            if provider is not None:
                return provider
            if n in KEYED_PROVIDERS:
                _warn_once(f"key:{n}", "%s API key missing in KSP (entry '%s') - skipped, "
                           "next data provider in the priority list is used.", n.upper(), n)
        _warn_once(f"none:{','.join(order)}", "No usable data provider in the priority list %s "
                   "- no market data is loaded.", order)
        return _NoProvider()

    if name in plugin_providers():
        return _usable_provider(name, db_path) or _NoProvider()

    if name in KEYED_PROVIDERS:
        provider = _build_keyed_provider(name, db_path)
        if provider is not None:
            return provider
        logger.warning("%s provider selected but API key missing in KSP (entry '%s').",
                       name.upper(), name)
    return _NoProvider()


def _empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, (str, dict, list, tuple)):
        return len(value) == 0
    return bool(getattr(value, "empty", False))


# Usable providers of the order, rebuilt at most every _CHAIN_TTL seconds:
# building them reads config.db and the key store (~40 ms), and batch jobs
# call lookup() several times per ticker.
_CHAIN_TTL = 300.0
_CHAIN: dict = {}


def _provider_chain(db_path: str = "database") -> list:
    import time
    now = time.monotonic()
    hit = _CHAIN.get(db_path)
    if hit and now - hit[0] < _CHAIN_TTL:
        return hit[1]
    chain = [(n, _usable_provider(n, db_path)) for n in provider_order()]
    chain = [(n, p) for n, p in chain if p is not None]
    _CHAIN[db_path] = (now, chain)
    return chain


def covering_provider(ticker: str, db_path: str = "database") -> Optional[MarketDataProvider]:
    """The provider in the order that claims *ticker* for itself, else None."""
    for _name, provider in _provider_chain(db_path):
        if provider.covers(ticker):
            return provider
    return None


def lookup(method: str, *args, db_path: str = "database", default=None, **kwargs):
    """First non-empty answer of ``provider.<method>(...)`` in the configured order.

    For the optional extras of MarketDataProvider (info, financials, splits,
    isin, ...). Returns *default* when no provider delivers anything.
    """
    for name, provider in _provider_chain(db_path):
        fn = getattr(provider, method, None)
        if fn is None:
            continue
        try:
            value = fn(*args, **kwargs)
        except Exception:
            logger.debug("lookup %s via %s failed", method, name, exc_info=True)
            continue
        if not _empty(value):
            return value
    return default


def get_fmp_provider(db_path: str = "database"):
    """Return an FMPProvider when an API key is configured, else None.

    Independent of the configured default provider — used e.g. for ISIN→ticker
    resolution, regardless of which provider serves prices.
    """
    return _build_keyed_provider("fmp", db_path)


def get_eodhd_provider(db_path: str = "database"):
    """Return an EODHDProvider when an API key is configured, else None.

    Counterpart to get_fmp_provider() — EODHD also resolves ISINs via its
    search endpoint.
    """
    return _build_keyed_provider("eodhd", db_path)


def get_isin_resolver(db_path: str = "database"):
    """Return a provider able to resolve ISINs (search_isin/profile_isin), else None.

    Follows the priority list of the data providers, so a user running EODHD
    is not forced to also hold an FMP key. Falls back to whichever keyed
    provider has a key.
    """
    configured = provider_order()
    order = configured + [p for p in KEYED_PROVIDERS if p not in configured]
    for name in order:
        if name not in KEYED_PROVIDERS:
            continue
        provider = _build_keyed_provider(name, db_path)
        if provider is not None:
            return provider
    return None
