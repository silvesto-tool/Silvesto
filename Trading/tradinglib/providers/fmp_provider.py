"""Financial Modeling Prep (FMP) data provider.

Docs: https://site.financialmodelingprep.com/developer/docs/stable

Uses the /stable API (the old /api/v3 endpoints answer 403 "Legacy Endpoint"
for accounts created since August 2025).

Ticker compatibility (app symbols use the Yahoo-style notation):
  - US equities, indices (^GSPC, ^TNX), FX (EURUSD): identical
  - Exchange suffixes (SAP.DE, VOD.L): identical
  - Crypto:        BTC-USD → BTCUSD
  - Otherwise override via fmp_ticker_overrides in config.

Free plan (checked 2026-12-12): US equities, indices and FX end-of-day, profile,
quote, TTM ratios/metrics, annual and quarterly statements, earnings dates,
dividends, splits, analyst estimates. Not included: non-US symbols, intraday,
ISIN search, news. Those answer 402; the provider then stops asking for that
symbol or endpoint until the process restarts. 250 requests/day.
"""
import datetime as dt
import logging
import re
import time
from typing import Optional, Union, List, Dict

import pandas as pd

from tradinglib.providers.base import MarketDataProvider, resample_daily
from tradinglib.providers import fmp_fundamentals as ff

logger = logging.getLogger(__name__)

try:
    import requests as _requests
    _REQUESTS_AVAILABLE = True
except Exception:
    _requests = None
    _REQUESTS_AVAILABLE = False

_BASE_URL = "https://financialmodelingprep.com/stable"

# Yahoo exchange suffix → FMP exchange suffix where they differ (none known on /stable).
_SUFFIX_MAP: Dict[str, str] = {}

# Answers "not in your subscription" (HTTP 402): a symbol (e.g. non-US on the free
# plan) or a whole endpoint (e.g. intraday). Remembered for the process lifetime so
# a batch run does not spend its daily quota on requests that cannot succeed.
_DENIED_SYMBOLS: set = set()
_DENIED_ENDPOINTS: set = set()
# After a 429 nothing is asked for this long: a batch run would otherwise spend
# one useless request per ticker.
_RATE_LIMIT_PAUSE = 60
_PAUSE = {"until": 0.0}
# Largest 'limit' the plan accepts per endpoint (free plan: 5 for statements and
# earnings), learnt from the first 402 that names it.
_LIMIT_CAP: Dict[str, int] = {}
_LIMIT_RE = re.compile(r"'limit' must be between 0 and (\d+)")


class FMPNotIncluded(Exception):
    """The request is not part of the FMP subscription (HTTP 402)."""

# Yahoo period string → approximate days for date-range calculation.
_PERIOD_DAYS: Dict[str, int] = {
    "1d": 1, "5d": 5, "1mo": 31, "3mo": 92, "6mo": 183,
    "1y": 365, "2y": 730, "5y": 1826, "10y": 3652,
    "ytd": 365, "max": 365 * 30,
}

# Yahoo intraday interval → FMP chart endpoint segment.
_INTRADAY_MAP: Dict[str, str] = {
    "1m": "1min", "2m": "5min", "5m": "5min",
    "15m": "15min", "30m": "30min",
    "60m": "1hour", "1h": "1hour",
}


def _map_ticker(yahoo_ticker: str, overrides: Optional[Dict[str, str]] = None) -> str:
    """Convert a Yahoo-style ticker to FMP format."""
    if overrides and yahoo_ticker in overrides:
        return overrides[yahoo_ticker]
    # Crypto: BTC-USD → BTCUSD
    if yahoo_ticker.endswith("-USD") and "-" in yahoo_ticker:
        return yahoo_ticker.replace("-USD", "USD")
    # Exchange suffix remapping
    for yf_sfx, fmp_sfx in _SUFFIX_MAP.items():
        if yahoo_ticker.endswith(yf_sfx):
            return yahoo_ticker[: -len(yf_sfx)] + fmp_sfx
    return yahoo_ticker


def _fmp_to_yahoo(fmp_ticker: str) -> str:
    """Convert an FMP symbol back to Yahoo style (inverse of the known suffix map).

    Used for ISIN resolution, where downstream consumers (charts, market_data)
    expect Yahoo-style tickers.
    """
    if not fmp_ticker:
        return ""
    for yf_sfx, fmp_sfx in _SUFFIX_MAP.items():
        if fmp_sfx != yf_sfx and fmp_ticker.endswith(fmp_sfx):
            return fmp_ticker[: -len(fmp_sfx)] + yf_sfx
    return fmp_ticker


def _extract_symbol(data) -> str:
    """Pull the first 'symbol' field out of an FMP search response (list or dict)."""
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            return (first.get("symbol") or "").strip()
    elif isinstance(data, dict):
        return (data.get("symbol") or "").strip()
    return ""


def _period_to_dates(period: Optional[str], start: Optional[str], end: Optional[str]):
    """Return (from_str, to_str) as YYYY-MM-DD strings."""
    today = dt.date.today()
    to_date = dt.date.fromisoformat(end) if end else today
    if start:
        from_date = dt.date.fromisoformat(start)
    else:
        days = _PERIOD_DAYS.get(period or "1y", 365)
        from_date = today - dt.timedelta(days=days)
    return from_date.strftime("%Y-%m-%d"), to_date.strftime("%Y-%m-%d")


def _to_dataframe(historical: list, ticker: str) -> pd.DataFrame:
    """Convert FMP historical list to the common OHLCV DataFrame layout."""
    if not historical:
        return pd.DataFrame()
    df = pd.DataFrame(historical)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").sort_index()
    df.index.name = "Date"
    rename = {
        "open": "Open", "high": "High", "low": "Low",
        "close": "Close", "volume": "Volume", "adjClose": "Adj Close",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
    keep = [c for c in ["Open", "High", "Low", "Close", "Volume", "Adj Close"] if c in df.columns]
    df = df[keep]
    if "Adj Close" not in df.columns and "Close" in df.columns:
        df["Adj Close"] = df["Close"]
    return df


class FMPProvider(MarketDataProvider):
    def __init__(self, api_key: str, overrides: Optional[Dict[str, str]] = None):
        self._api_key = api_key or ""
        self._overrides = overrides or {}

    @property
    def name(self) -> str:
        return "fmp"

    @property
    def available(self) -> bool:
        return _REQUESTS_AVAILABLE and bool(self._api_key)

    def _get(self, path: str, params: Optional[dict] = None):
        if not _REQUESTS_AVAILABLE:
            raise RuntimeError("requests library not installed")
        symbol = (params or {}).get("symbol")
        if path in _DENIED_ENDPOINTS or (symbol and symbol in _DENIED_SYMBOLS):
            raise FMPNotIncluded(symbol or path)
        p = dict(params or {})
        cap = _LIMIT_CAP.get(path)
        if cap is not None and "limit" in p and int(p["limit"]) > cap:
            p["limit"] = cap
        if time.monotonic() < _PAUSE["until"]:
            raise FMPNotIncluded("rate limit")
        # Key in the header, not in the URL: request errors quote the URL, and
        # those messages end up in the log file.
        try:
            resp = _requests.get(f"{_BASE_URL}{path}", params=p, timeout=15,
                                 headers={"apikey": self._api_key})
        except Exception as e:
            raise RuntimeError(f"request failed ({type(e).__name__})") from None
        if resp.status_code == 429:
            _PAUSE["until"] = time.monotonic() + _RATE_LIMIT_PAUSE
            logger.warning("FMP rate limit reached (429), no further requests for %d s",
                           _RATE_LIMIT_PAUSE)
            return {}
        if resp.status_code == 402:
            text = resp.text
            m = _LIMIT_RE.search(text)
            if m and "limit" in p and int(p["limit"]) > int(m.group(1)):
                _LIMIT_CAP[path] = int(m.group(1))       # retry once within the plan
                return self._get(path, {**(params or {}), "limit": int(m.group(1))})
            if symbol and "value set for 'symbol'" in text:
                _DENIED_SYMBOLS.add(symbol)
            elif "Restricted Endpoint" in text:
                _DENIED_ENDPOINTS.add(path)
            logger.info("FMP: %s not included in the subscription (%s)", symbol or path, path)
            raise FMPNotIncluded(symbol or path)
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}")
        return resp.json()

    def _records(self, path: str, **params) -> list:
        """List answer of an endpoint; [] when unavailable (plan, error, empty)."""
        try:
            data = self._get(path, params)
        except FMPNotIncluded:
            return []
        except Exception as e:
            logger.debug("FMP %s failed for %s: %s", path, params.get("symbol"), e)
            return []
        return data if isinstance(data, list) else []

    def _fetch_single(
        self,
        yahoo_ticker: str,
        from_str: str,
        to_str: str,
        interval: Optional[str],
    ) -> pd.DataFrame:
        fmp_ticker = _map_ticker(yahoo_ticker, self._overrides)
        try:
            intraday_seg = _INTRADAY_MAP.get(interval or "")
            if intraday_seg:
                data = self._get(f"/historical-chart/{intraday_seg}",
                                 {"symbol": fmp_ticker, "from": from_str, "to": to_str})
            else:
                data = self._get("/historical-price-eod/full",
                                 {"symbol": fmp_ticker, "from": from_str, "to": to_str})
            if isinstance(data, dict):                 # older answer shape
                data = data.get("historical", [])
            df = _to_dataframe(data if isinstance(data, list) else [], yahoo_ticker)
            return resample_daily(df, interval)          # end-of-day endpoint: daily bars only
        except FMPNotIncluded:
            return pd.DataFrame()
        except Exception as e:
            logger.warning("FMPProvider fetch failed for %s: %s", fmp_ticker, e)
            return pd.DataFrame()

    def download(
        self,
        tickers: Union[str, List[str]],
        start: Optional[str] = None,
        end: Optional[str] = None,
        period: Optional[str] = None,
        interval: Optional[str] = None,
    ) -> pd.DataFrame:
        if not self.available:
            logger.warning("FMPProvider not available (missing key or requests lib)")
            return pd.DataFrame()

        from_str, to_str = _period_to_dates(period, start, end)
        ticker_list = [tickers] if isinstance(tickers, str) else list(tickers)

        frames: Dict[str, pd.DataFrame] = {}
        for tk in ticker_list:
            df = self._fetch_single(tk, from_str, to_str, interval)
            if not df.empty:
                frames[tk] = df

        if not frames:
            return pd.DataFrame()

        if len(frames) == 1:
            return next(iter(frames.values()))

        # Multi-ticker: build MultiIndex columns (field, ticker)
        pieces = []
        for tk, df in frames.items():
            df.columns = pd.MultiIndex.from_product([df.columns, [tk]])
            pieces.append(df)
        return pd.concat(pieces, axis=1).sort_index()

    def ticker_history(
        self,
        ticker: str,
        period: Optional[str] = None,
        interval: Optional[str] = None,
    ) -> pd.DataFrame:
        from_str, to_str = _period_to_dates(period, None, None)
        return self._fetch_single(ticker, from_str, to_str, interval)

    def search_isin(self, isin: str) -> str:
        """Resolve an ISIN to a Yahoo-style ticker symbol via FMP. '' on failure.

        Tries the dedicated ISIN endpoint first, then the general search as a
        fallback (works across more FMP plan tiers).
        """
        if not self.available or not isin:
            return ""
        isin = isin.strip().upper()

        for path, params in (("/search-isin", {"isin": isin}),
                             ("/search-symbol", {"query": isin, "limit": 1})):
            sym = _extract_symbol(self._records(path, **params))
            if sym:
                return _fmp_to_yahoo(sym).upper()
        return ""

    def isin(self, ticker: str) -> str:
        """ISIN for the optional-extras interface (providers.lookup)."""
        return self.profile_isin(ticker)

    def profile_isin(self, yahoo_ticker: str) -> str:
        """Resolve a ticker to its ISIN via the FMP company profile. '' on failure.

        Inverse of search_isin(): used to backfill ISINs for tickers where
        other sources return nothing (common for young US small-caps).
        """
        if not self.available or not yahoo_ticker:
            return ""
        data = self._records("/profile", symbol=_map_ticker(yahoo_ticker, self._overrides))
        isin = (data[0].get("isin") or "").strip().upper() if data else ""
        return isin if len(isin) == 12 else ""

    def test_connection(self) -> bool:
        """Quick connectivity check — returns True when the API key is valid."""
        try:
            data = self._get("/profile", {"symbol": "AAPL"})
            return isinstance(data, list) and len(data) > 0
        except Exception:
            return False

    # ── Optional extras (see MarketDataProvider) ────────────────────────────

    def _sym(self, ticker: str) -> str:
        return _map_ticker(ticker, self._overrides)

    def info(self, ticker: str) -> dict:
        sym = self._sym(ticker)
        profile = self._records("/profile", symbol=sym)
        if not profile:                     # unknown or not in the plan: skip the rest
            return {}
        return ff.info_dict(profile, self._records("/quote", symbol=sym),
                            self._records("/ratios-ttm", symbol=sym),
                            self._records("/key-metrics-ttm", symbol=sym))

    def _statement(self, path: str, rows: dict, ticker: str, period: str) -> pd.DataFrame:
        limit = 5 if period == "annual" else 8
        return ff.statement_frame(
            self._records(path, symbol=self._sym(ticker), period=period, limit=limit), rows)

    def financials(self, ticker: str) -> pd.DataFrame:
        return self._statement("/income-statement", ff.INCOME_ROWS, ticker, "annual")

    def balance_sheet(self, ticker: str) -> pd.DataFrame:
        return self._statement("/balance-sheet-statement", ff.BALANCE_ROWS, ticker, "annual")

    def cashflow(self, ticker: str) -> pd.DataFrame:
        return self._statement("/cash-flow-statement", ff.CASHFLOW_ROWS, ticker, "annual")

    def quarterly_income_stmt(self, ticker: str) -> pd.DataFrame:
        return self._statement("/income-statement", ff.INCOME_ROWS, ticker, "quarter")

    def quarterly_cashflow(self, ticker: str) -> pd.DataFrame:
        return self._statement("/cash-flow-statement", ff.CASHFLOW_ROWS, ticker, "quarter")

    def revenue_estimate(self, ticker: str) -> pd.DataFrame:
        return ff.revenue_estimate_frame(
            self._records("/analyst-estimates", symbol=self._sym(ticker), period="annual", limit=10))

    def earnings_dates(self, ticker: str, limit: int = 16) -> pd.DataFrame:
        return ff.earnings_frame(self._records("/earnings", symbol=self._sym(ticker), limit=limit), limit)

    def splits(self, ticker: str) -> pd.Series:
        return ff.splits_series(self._records("/splits", symbol=self._sym(ticker)))

    def dividends(self, ticker: str) -> pd.Series:
        return ff.dividends_series(self._records("/dividends", symbol=self._sym(ticker)))

    def search(self, query: str) -> list:
        return ff.search_quotes(self._records("/search-symbol", query=query, limit=25))

    def news(self, ticker: str) -> list:
        return ff.news_items(self._records("/news/stock", symbols=self._sym(ticker), limit=20))
