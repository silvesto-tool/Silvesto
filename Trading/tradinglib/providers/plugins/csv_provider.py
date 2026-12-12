"""Daily prices from CSV files — a minimal data provider, also meant as a skeleton.

Every module in ``tradinglib/providers/plugins/`` with a ``MarketDataProvider``
subclass is registered under its ``name`` and can be put into the data-source
order in the system configuration.

Files: ``<database>/csv/<TICKER>.csv`` with the columns Date, Open, High, Low,
Close, Volume. A ticker with a file is always served from it; the others come
from the first usable source of the order.

Optional ``<database>/csv/info.csv`` with a column ``ticker`` and any columns of
``asset_info`` (longName, sector, industry, currency, quoteType, isin ...) gives
those tickers a name and master data. Without it the ticker is its own name.
"""
import os
from typing import List, Optional, Union

import pandas as pd

from tradinglib.providers.base import MarketDataProvider, resample_daily
from tradinglib.tools import Tools

_PERIOD_DAYS = {'d': 1, 'wk': 7, 'mo': 31, 'y': 366}


def _period_start(period: Optional[str]):
    """'5d' / '6mo' / '1y' -> start timestamp; None or 'max' -> None."""
    if not period or period == 'max':
        return None
    for unit in ('wk', 'mo', 'd', 'y'):
        if period.endswith(unit) and period[:-len(unit)].isdigit():
            days = int(period[:-len(unit)]) * _PERIOD_DAYS[unit]
            return pd.Timestamp.today().normalize() - pd.Timedelta(days=days)
    return None


class CsvProvider(MarketDataProvider):

    label = 'CSV files'

    @property
    def name(self) -> str:
        return 'csv'

    @property
    def folder(self) -> str:
        return os.path.join(os.path.dirname(Tools().get_path(file_name='x')), 'csv')

    @property
    def available(self) -> bool:
        return os.path.isdir(self.folder)

    def _path(self, ticker: str) -> str:
        return os.path.join(self.folder, f'{ticker}.csv')

    def covers(self, ticker: str) -> bool:
        return os.path.isfile(self._path(ticker))

    def info(self, ticker: str) -> dict:
        if not self.covers(ticker):
            return {}
        out = {'symbol': ticker, 'longName': ticker, 'shortName': ticker, 'quoteType': 'EQUITY'}
        path = os.path.join(self.folder, 'info.csv')
        if os.path.isfile(path):
            rows = pd.read_csv(path)
            rows = rows[rows['ticker'].astype(str) == ticker] if 'ticker' in rows.columns else rows[:0]
            if not rows.empty:
                out.update(rows.iloc[0].drop('ticker').dropna().to_dict())
        return out

    def _read(self, ticker, start=None, end=None, period=None) -> pd.DataFrame:
        path = self._path(ticker)
        if not os.path.exists(path):
            return pd.DataFrame()
        df = pd.read_csv(path, parse_dates=['Date']).set_index('Date').sort_index()
        start = pd.Timestamp(start) if start else _period_start(period)
        if start is not None:
            df = df[df.index >= start]
        if end:
            df = df[df.index < pd.Timestamp(end)]
        return df[[c for c in ('Open', 'High', 'Low', 'Close', 'Volume') if c in df.columns]]

    def download(self, tickers: Union[str, List[str]], start=None, end=None,
                 period=None, interval=None, **kwargs) -> pd.DataFrame:
        if interval not in (None, '1d', '1wk', '1mo'):
            return pd.DataFrame()                 # no intraday data in the files
        if isinstance(tickers, str):
            return resample_daily(self._read(tickers, start, end, period), interval)
        pieces = []
        for tk in tickers:
            df = resample_daily(self._read(tk, start, end, period), interval)
            if not df.empty:
                df.columns = pd.MultiIndex.from_product([df.columns, [tk]])
                pieces.append(df)
        return pd.concat(pieces, axis=1).sort_index() if pieces else pd.DataFrame()

    def ticker_history(self, ticker: str, period=None, interval=None, **kwargs) -> pd.DataFrame:
        return self.download(ticker, period=period, interval=interval)
