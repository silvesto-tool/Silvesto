"""Abstract base class for market data providers."""
from abc import ABC, abstractmethod
from typing import Optional, Union, List

import pandas as pd


def resample_daily(df: pd.DataFrame, interval: Optional[str]) -> pd.DataFrame:
    """Weekly/monthly bars from daily ones; other intervals pass through.

    For sources that only know daily bars. Bars are dated on the Monday of the
    week and the first of the month, as week_data and month_data expect it.
    """
    if interval not in ("1wk", "1mo") or df.empty:
        return df
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last",
           "Volume": "sum", "Adj Close": "last"}
    bars = (df.resample("W-MON", label="left", closed="left") if interval == "1wk"
            else df.resample("MS"))
    return bars.agg({c: f for c, f in agg.items() if c in df.columns}).dropna(subset=["Close"])


class MarketDataProvider(ABC):
    """Minimal interface every provider must implement.

    All methods return pandas objects in the usual OHLCV layout so that
    existing callers in market_data.py need no changes.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider identifier string, e.g. 'yahoo' or 'fmp'."""

    @property
    def available(self) -> bool:
        """Return False when the provider cannot be used (missing library / key)."""
        return True

    def covers(self, ticker: str) -> bool:
        """True when this provider serves *ticker* whatever the priority order says.

        For sources the user fills per ticker, like the CSV files.
        """
        return False

    @abstractmethod
    def download(
        self,
        tickers: Union[str, List[str]],
        start: Optional[str] = None,
        end: Optional[str] = None,
        period: Optional[str] = None,
        interval: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV data for one or more tickers.

        Returns a DataFrame with columns Open/High/Low/Close/Volume (and
        optionally Adj Close).  For a single ticker the index is DatetimeIndex;
        for multiple tickers the columns are a MultiIndex (field, ticker).
        """

    @abstractmethod
    def ticker_history(
        self,
        ticker: str,
        period: Optional[str] = None,
        interval: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV history for a single ticker."""

    # ── Optional extras ──────────────────────────────────────────────────
    # A provider overrides what it can deliver; the defaults mean "not
    # supported". providers.lookup() asks the providers in their configured
    # order and takes the first non-empty answer.

    def info(self, ticker: str) -> dict:
        """Master data (name, sector, currency, exchange, ...)."""
        return {}

    def financials(self, ticker: str) -> pd.DataFrame:
        """Annual income statement."""
        return pd.DataFrame()

    def cashflow(self, ticker: str) -> pd.DataFrame:
        """Annual cash flow statement."""
        return pd.DataFrame()

    def balance_sheet(self, ticker: str) -> pd.DataFrame:
        """Annual balance sheet."""
        return pd.DataFrame()

    def quarterly_income_stmt(self, ticker: str) -> pd.DataFrame:
        """Quarterly income statement (columns = period ends)."""
        return pd.DataFrame()

    def quarterly_cashflow(self, ticker: str) -> pd.DataFrame:
        """Quarterly cash flow statement (columns = period ends)."""
        return pd.DataFrame()

    def revenue_estimate(self, ticker: str) -> pd.DataFrame:
        """Analyst revenue consensus."""
        return pd.DataFrame()

    def splits(self, ticker: str) -> pd.Series:
        """Split factors by date."""
        return pd.Series(dtype=float)

    def dividends(self, ticker: str) -> pd.Series:
        """Dividends per share by date."""
        return pd.Series(dtype=float)

    def earnings_dates(self, ticker: str, limit: int = 16) -> pd.DataFrame:
        """Past and upcoming earnings report dates (index = date)."""
        return pd.DataFrame()

    def isin(self, ticker: str) -> str:
        """ISIN of the ticker, '' when unknown."""
        return ''

    def search(self, query: str) -> list:
        """Instrument search: list of dicts with at least 'symbol'."""
        return []

    def news(self, ticker: str) -> list:
        """Recent headlines: list of dicts with 'title', 'link', 'published' (UTC timestamp or None)."""
        return []
