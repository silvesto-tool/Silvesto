import math
import os
import pandas as pd
from tradinglib import market_data as md
import logging
import sqlite3
import json
import re
from zoneinfo import ZoneInfo
from datetime import datetime

from tradinglib.indicator import indicator

from tradinglib import ticker_tools as tt
from tradinglib import system_config as sysconf
from tradinglib.tools import open_db
from tradinglib.utils import DataUtils
from datetime import datetime, timedelta
import streamlit as st


# ---------------------------------------------------------------------------
# Columns a buy/sell formula may reference that only an indicator produces
# ---------------------------------------------------------------------------
#
# The same column names live in asset_simulation AND in the live chart frame —
# that is the promise that lets a formula run in the backtest and in the chart
# alike. The live frame only carries an indicator's columns when that indicator
# is switched on, though, and a formula does not care which oscillators happen to
# be selected. So a saved buy query failed with "name '…' is not defined" the
# moment the matching oscillator was not ticked (e.g. trendScore from prof).
# The indicators such a formula needs are now computed for it, without being
# drawn.

_EXPR_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Columns not covered by asset_perf2.INDICATOR_BACKFILL_MAP.
_EXTRA_COLUMN_INDICATORS = {
    # Cross-sectional, written by minervini.update_rs, read back by mtt.
    'mtt_rs': 'mtt',
}

# Map keys that are not indicator modules and must never be instantiated.
_NOT_AN_INDICATOR = {'ohlc', 'trend'}

_COLUMN_INDICATOR_CACHE = None


def _column_indicator_map() -> dict:
    """{column: indicator}, built once from the engine's backfill map."""
    global _COLUMN_INDICATOR_CACHE
    if _COLUMN_INDICATOR_CACHE is not None:
        return _COLUMN_INDICATOR_CACHE
    mapping = dict(_EXTRA_COLUMN_INDICATORS)
    try:
        # Lazy: asset_perf2 is a large script module.
        from asset_perf2 import INDICATOR_BACKFILL_MAP
        for name, columns in INDICATOR_BACKFILL_MAP.items():
            if name in _NOT_AN_INDICATOR:
                continue
            for column in columns:
                mapping.setdefault(column, name)
    except Exception:
        # Without the engine map at least the profile scores keep working.
        for column in ('riskScore', 'riskBucket', 'trendScore'):
            mapping.setdefault(column, 'prof')
    _COLUMN_INDICATOR_CACHE = mapping
    return mapping


def indicators_for_expressions(expressions, selected=()) -> list:
    """Indicators whose columns *expressions* reference and that are not selected.

    Returned in first-reference order, each once.
    """
    mapping = _column_indicator_map()
    chosen = set(selected or ())
    out = []
    for expression in expressions or ():
        for token in _EXPR_TOKEN.findall(expression or ''):
            if token.startswith('entry_'):
                token = token[len('entry_'):]        # entry value of the same column
            name = mapping.get(token)
            if name and name not in chosen and name not in out:
                out.append(name)
    return out


class CurrencyConverter:
    def __init__(self, local_currency="EUR"):
        """Set up the converter, targeting local_currency as the output currency."""
        self.local_currency = local_currency
        self.cache = pd.DataFrame(columns=["Date", "Currency", "LocalCurrency", "Rate"])
    
    def _parse_date(self, date_str):
        """Converts various date formats into a consistent datetime object."""
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(date_str, fmt).date()
            except ValueError:
                pass
        raise ValueError("Date not in supported format.")
    
    def _get_cached_rate(self, date, currency):
        """Checks if the exchange rate for the date and currency is already cached."""
        cached = self.cache[(self.cache["Date"] == date) & (self.cache["Currency"] == currency)]
        return cached["Rate"].values[0] if not cached.empty else None
    
    def _fetch_exchange_rate(self, date, currency):
        """Fetches the exchange rate from Yahoo Finance if not cached."""
        ticker = f"{currency}{self.local_currency}=X"
#        if isinstance(date,str):
        start_date = date + timedelta(days=-5)
        end_date = date + timedelta(days=1)
        data = md.download(ticker, start=start_date, end=end_date, actions=False, progress=False, auto_adjust=False, prepost=True)
        
        rate = 1
        try:
            rate = data.loc[data.index.date == date, "Close"].iloc[-1]
        except (IndexError, KeyError):
            # exact date not in data — fall back to last available close
            try:
                rate = data["Close"].iloc[-1]
            except (IndexError, KeyError):
                pass

        self.cache = pd.concat([self.cache, pd.DataFrame([[date, currency, self.local_currency, rate]],
                                                         columns=self.cache.columns)], ignore_index=True)
        return rate
    
    def convert(self, date_str, close_price, currency):
        """Converts the close price to the local currency."""
        if self.local_currency == currency:
            return float(close_price)

        if date_str == None:
            return 0

        date = self._parse_date(date_str)
        rate = self._get_cached_rate(date, currency)
        
        if rate is None:
            rate = self._fetch_exchange_rate(date, currency)

        return round(float(close_price) * rate,2)


class FetchData(tt.TickerTools):

    def __init__(self, database_path='database', database_name='asset_info.db', tz_info="Europe/Berlin", indicators=[], buy_query="(ewo>ewo_ema)", sell_query="(ewo<ewo_ema)", sys_conf=None):
        """Configure FetchData with database paths, timezone, indicator list, and buy/sell queries.

        sys_conf: optional shared SystemConfig instance — pass one to keep username
        consistent with the calling dialog. A fresh instance is created if omitted.
        """
        self.logger = logging.getLogger(__name__)

        self.database_path = database_path
        self.indicators = indicators
        self.database_name = database_name
        self.database = self.get_path(path = database_path, file_name=database_name)
        # Accept sys_conf from outside (e.g. from tiny_chart) to keep username
        # consistent with the saving dialog. Fall back to own instance.
        if sys_conf is not None:
            self.sys_conf = sys_conf
            self.config = sys_conf
        else:
            self.config = sysconf.SystemConfig()
            self.sys_conf = self.config
        # Always read tz_info from config (default = passed/constructor value)
        self.tz_info = self.sys_conf.get_value("tz_info", default=tz_info)
        self.system_currency = self.sys_conf.get_value("system_currency", "EUR")
        self.buy_query = buy_query
        # Nachleucht-Fenster fuer mehrzeilige Buy/Sell-Formeln; 1 = aus.
        try:
            from tradinglib.tools import signal_window as _sig_win
            self.signal_window = _sig_win(getattr(sys_conf, 'username', '') or '')
        except Exception:
            self.signal_window = 1
        self.sell_query = sell_query

    def load_ticker_data(self, symbol, period='max', interval='1d'):
        """Load ticker metadata from asset_info.db for the given symbol.

        Falls back to Yahoo Finance when the symbol is not found locally, and
        persists the result so subsequent calls hit the local cache.
        Returns an empty DataFrame when both sources fail.
        """
        # Connect to the SQLite database
        asset_db = self.get_path(path = self.database_path, file_name='asset_info.db')

        # Function to load data for a specific ticker symbol into a DataFrame
        def load_data_into_dataframe(symbol):
            # Fresh installation: no file yet, or a file without the table.
            if not os.path.exists(asset_db):
                return pd.DataFrame()
            conn = open_db(asset_db, readonly=True)
            try:
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'asset_info'").fetchone():
                    return pd.DataFrame()
                # Parameterised queries — no f-string with user values (SQL injection guard)
                if symbol == '':
                    df = pd.read_sql_query("SELECT ticker FROM asset_info", conn)
                else:
                    df = pd.read_sql_query(
                        "SELECT * FROM asset_info WHERE ticker = ?", conn, params=(symbol,)
                    )
            finally:
                conn.close()

            # Convert JSON columns (lists) back to lists
            for col in df.columns:
                if df[col].dtype == 'object':  # Check text columns only
                    try:
                        df[col] = df[col].apply(json.loads)
                    except Exception:
                        pass  # Ignore columns that contain no JSON data

            return pd.DataFrame(df)

        df = load_data_into_dataframe(symbol)

        # Fallback: fetch ticker info from Yahoo and store locally when not found
        if symbol != '' and df.empty:
            try:
                self.logger.info("load_ticker_data: %s nicht in asset_info.db -- lade von Yahoo", symbol)
                info = md.ticker_info(symbol, use_cache=False)
                if info:
                    import json as _json
                    row_map = {'ticker': symbol}
                    for key, value in info.items():
                        col = f"_{key}" if key and key[0].isdigit() else key
                        if isinstance(value, (list, dict)):
                            value = _json.dumps(value)
                        row_map[col] = value
                    from tradinglib.utils import DataUtils
                    conn2 = open_db(asset_db)
                    try:
                        DataUtils.bulk_upsert_dicts(conn2, 'asset_info', [row_map])
                    finally:
                        conn2.close()
                    # Neu laden
                    df = load_data_into_dataframe(symbol)
            except Exception as e:
                self.logger.warning("load_ticker_data Yahoo-Fallback fuer %s fehlgeschlagen: %s", symbol, e)

        return df
    
    # Kalendertage je period-Einheit. Bewusst KALENDARISCH und nicht in
    # Handelstagen — der Sinn ist ja gerade, die Handelstags-Annahme des
    # OHLCQueryPlanner gegenzupruefen.
    _PERIOD_CALENDAR_DAYS = {'y': 365, 'mo': 30, 'wk': 7, 'd': 1}

    # Ab welchem Anteil des angeforderten Zeitraums eine Luecke als
    # "abgeschnitten" gilt. Feiertage und Handelspausen schieben den aeltesten
    # Tag immer etwas nach hinten; das ist normal und darf keine zweite Abfrage
    # ausloesen. 10 % trennt sauber: bei 8 Jahren fehlten einer Aktie ~50 Tage
    # (1,7 %), einem Krypto-Wert dagegen 2,5 Jahre (31 %).
    _TRUNCATION_TOLERANCE = 0.1

    @classmethod
    def _period_span_days(cls, period):
        """Angeforderter Zeitraum in Kalendertagen, oder None.

        None bei 'max', leer oder unbekannter Einheit — dort laesst sich kein
        Sollzeitraum ableiten, also wird auch nicht geprueft.
        """
        m = re.fullmatch(r'\s*(\d+)\s*(y|mo|wk|d)\s*', str(period or ''))
        if not m:
            return None
        return int(m.group(1)) * cls._PERIOD_CALENDAR_DAYS[m.group(2)]

    @classmethod
    def _rows_for_period(cls, df, period, max_periods):
        """Zeilenzahl fuer den Schnitt in fetch_data — nie unter dem Zeitraum.

        Gegenstueck zu :meth:`_extend_if_truncated` auf der anderen Engstelle:
        dort begrenzt das SQL-LIMIT, hier der Schnitt ``df[-max_periods:]``.
        Beide leiten die Zeilenzahl aus Handelstagen ab und greifen bei Werten,
        die auch am Wochenende handeln, zu kurz.

        Zurueckgegeben wird das Maximum aus *max_periods* und der Zahl der
        Zeilen, die kalendarisch in den angeforderten Zeitraum fallen. Damit
        kann der Wert nur wachsen — fuer Aktien aendert sich nichts, und ein
        zu klein geratener Schnitt kann keine Jahre mehr abschneiden.
        """
        span = cls._period_span_days(period)
        if not span or df is None or len(df) <= max_periods:
            return max_periods
        try:
            # Echtes Datums-Parsen statt Zeichenvergleich: ein nicht-datumsartiger
            # Index ist sonst lexikographisch immer 'groesser' als der Stichtag
            # ('k' > '2') und der Deckel waere still wirkungslos.
            idx = pd.to_datetime(pd.Index(df.index).astype(str).str.slice(0, 10),
                                 errors='coerce')
            if idx.isna().all():
                return max_periods
            cutoff = pd.Timestamp((datetime.now() - timedelta(days=span)).date())
            need = int((idx >= cutoff).sum())
        except Exception:
            return max_periods
        return max(max_periods, need)

    def _extend_if_truncated(self, conn, loader, df, symbol, price_tbl, period, limit):
        """Zweiter Anlauf, wenn die Zeilengrenze den Zeitraum verfehlt hat.

        `OHLCQueryPlanner` rechnet ein Jahr pauschal als 252 Handelstage. Werte,
        die auch am Wochenende handeln — Krypto —, haben aber 365 Zeilen pro
        Jahr: dieselbe Zeilenzahl reicht dort nur gut 5,5 statt 8 Jahre zurueck.
        Ein `/year:2020`-Lauf bekam fuer BTC-EUR deshalb nur Daten ab 2021-03
        und meldete "no data" (asset_perf2.py), waehrend GC=F sauber durchlief.

        Nachgeladen wird nur, wenn BEIDES zutrifft:
          * die Zeilenzahl klebt exakt am LIMIT -> es wurde abgeschnitten
            (ist die Datei kuerzer, gibt es schlicht nichts mehr zu holen), und
          * der aelteste gelieferte Tag verfehlt den Sollzeitraum deutlich.
        Im Regelfall faellt daher keine zweite Abfrage an.

        Nur fuer Tagesdaten: bei Intraday-Tabellen haengt die Zeilenzahl an den
        Handelsstunden, das ist eine andere Rechnung und ein anderer Fix.
        """
        span = self._period_span_days(period)
        if price_tbl != 'day_data' or not span or not limit:
            return df
        if self.get_num_rows(df) < limit:
            return df                      # nicht abgeschnitten
        try:
            oldest = pd.Timestamp(str(df['Date'].iloc[0])[:10]).date()
        except Exception:
            return df
        need = (datetime.now() - timedelta(days=span)).date()
        gap = (oldest - need).days
        if gap <= span * self._TRUNCATION_TOLERANCE:
            return df
        wider = int(limit * 366 / 252) + 1
        self.logger.info(
            'load_price_data: %s deckt %s nicht ab (aeltester Tag %s bei LIMIT %s, '
            '%d Tage zu spaet) -> Nachladen mit LIMIT %s',
            symbol, need, oldest, limit, gap, wider)
        try:
            wider_df = loader(conn, price_tbl, limit=wider)
        except Exception as e:
            self.logger.warning('Nachladen fuer %s fehlgeschlagen: %s', symbol, e)
            return df
        return wider_df if self.get_num_rows(wider_df) > self.get_num_rows(df) else df

    def load_price_data(self, symbol, period, interval, aggregate=False):
        """Load OHLCV price data from the local yf_<symbol>.db file.

        Uses OHLCQueryPlanner to select the right table and row limit.
        Returns an empty DataFrame when no local data exists.
        """
        # (value_i,unit_i) = self.split_interval(interval)

        # Function to load data for a specific ticker symbol into a DataFrame
        def load_data_into_dataframe(conn, price_tbl, limit):
            # SQL query to retrieve all data from the corresponding table
            query = f"SELECT * FROM {price_tbl} GROUP BY Date ORDER BY Date DESC LIMIT {limit}"
            try:
                df = pd.read_sql_query(query, conn)
            except Exception as e:
                self.logger.error("Error: %s - %s %s %s", symbol, e, period, interval)
                df = pd.DataFrame()

            try:
                df = df.sort_values(['Date'], ascending=[True])
                df = df.reset_index()
            except Exception:
                pass

            return df

        self.logger.debug(f'load_price_data: symbol={symbol} period={period} interval={interval} aggregate={aggregate}')
        price_db = self.get_path(path=self.database_path, file_name=f'yf_{symbol}.db')
        (price_tbl, limit) = tt.OHLCQueryPlanner(interval=interval, period=period).get_plan()
        # Debug: report the SQL LIMIT (required rows) chosen by the planner
        try:
            self.logger.debug("load_price_data: OHLCQueryPlanner -> price_tbl=%s limit=%s", price_tbl, limit)
        except Exception:
            pass

        df = pd.DataFrame()
        if price_tbl and os.path.exists(price_db):
            conn = open_db(price_db, readonly=True)
            df = load_data_into_dataframe(conn, price_tbl, limit=limit)
            df = self._extend_if_truncated(
                conn, load_data_into_dataframe, df,
                symbol=symbol, price_tbl=price_tbl, period=period, limit=limit)
            conn.close()

            if self.get_num_rows(df) > 0:
                df = df.set_index('Date')
                df.index = pd.to_datetime(df.index, format='mixed')

                # Stored timestamps are tz-naive UTC -> convert to configured
                # display timezone (e.g. Europe/Berlin)
                df.index = DataUtils.convert_utc_naive_to_tz(df.index, tz=self.tz_info)

                # Freeze the index as chronologically sorted while it is still a
                # real DatetimeIndex: the raw sort above was lexicographic on the
                # stored string, and tz conversion can reorder bars across a DST
                # boundary. Downstream .loc[start:end] slicing needs monotonic.
                df = df.sort_index()

                df.index = df.index.strftime(self.ftime_str)
                df.index.name = 'Date'
                # tz conversion can map two intraday UTC instants onto the same
                # wall-clock label -> drop the resulting duplicate string keys so
                # nearest-indexer / reindex calls stay valid.
                df = df[~df.index.duplicated(keep='last')]

            try:
                df = self.aggregate_ohlc(df, interval=interval)
                df = df[df['Low'] != 0]
            except Exception:
                df = pd.DataFrame()

        return df
            
    def load_performance_data(self, symbol=''):
        """Load the latest simulation row for symbol from asset_simulation_.db.

        Returns an empty DataFrame when no simulation data is available.
        """
        # Database name — reads directly from asset_simulation_.db (WAL allows
        # concurrent reads and writes without lock conflicts)
        table = "asset_simulation"
        db_name = self.get_path(path = 'database', file_name=f"{table}_.db")

        if not os.path.exists(db_name):         # opening it would create an empty file
            return pd.DataFrame().reset_index()
        conn = open_db(db_name)
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sim_ticker_date ON asset_simulation (ticker, Date)")
        except Exception:
            pass
        # Pass ticker value via ? — no f-string (SQL injection guard)
        query = f"""
        SELECT p1.* FROM {table} p1
            INNER JOIN (
            SELECT ticker, MAX(Date) AS max_date
            FROM {table}
            WHERE ticker = ?
            GROUP BY ticker
        ) p2
        ON p1.ticker = p2.ticker AND p1.Date = p2.max_date;
        """
        try:
            df = pd.read_sql_query(query, conn, params=(symbol,))
        except Exception:
            df = pd.DataFrame()
        df = df.reset_index()
        conn.close()
        return df

    def calc_max_periods(self, interval, period, max_periods=512):
        """Compute the maximum number of candles needed for an interval/period combination.

        Uses a lookup table of trading-unit ratios. Returns max_periods unchanged
        when the combination is unrecognised.
        """
        # periods m, d, wk, mo, y, max
        # intervals m, d, wk, mo
        m_pe = max_periods 
        (value_i,unit_i) = self.split_interval(interval)
        (value_p,unit_p) = self.split_interval(period)
        
        units = {
                'm:d'   : (60*9),
                'm:wk'  : (60*9*5),
                'm:mo'  : (60*9*5*4),
                'm:y'  : (60*9*5*4*12),
                # Stunden-Intervalle ('1h', '4h', ...). Ohne diese Zeilen findet
                # die Schleife unten keinen Treffer und m_pe bleibt auf dem
                # Default (360) stehen -- '1h'/'1y' lieferte dadurch nur ~55
                # Tage, waehrend das gleichwertige '60m'/'1y' auf 2160 Kerzen
                # kam. Gleiche Basis wie oben: 9 Handelsstunden pro Tag.
                'h:d'   : 9,
                'h:wk'  : (9*5),
                'h:mo'  : (9*5*4),
                'h:y'   : (9*5*4*12),
                'd:wk'  : 5,
                'd:mo'  : 22,
                'd:y'   : 256,
                'wk:mo' : 4,
                'wk:y' : 52,
                'mo:y' : 12,
                'y:y' : 20,
         }

        for m in units:
            if m == f"{unit_i}:{unit_p}":
                u = units[m]
                m_pe = int(int(u) * int(value_p) / int(value_i))
            
        if not unit_i == '' and not unit_p == '':
            if unit_i == unit_p:
                m_pe = int(int(value_p) / int(value_i))
        if m_pe == 1:
            m_pe = max_periods

        return m_pe
        

    def get_xrate(self, symbol='EUR'):
        """Fetch the current exchange rate of system_currency vs symbol.

        Returns (rate, date) on success, or (1, None) on any failure.
        """
        if symbol == self.system_currency:
            return 1
    
        symbol = symbol.upper()
    
    
#        if 1:
        try:
            # Use centralized ticker history wrapper for FX symbols
            df = md.ticker_history(f'{self.system_currency}{symbol}=X', period='1d', interval='1m')
            if df is None or df.empty:
                return 1, None
            if hasattr(df.index, 'strftime'):
                try:
                    df.index = df.index.strftime(self.ftime_str)
                except Exception:
                    pass
        except Exception:
            return 1, None

        val = df['Close'].iloc[-1]
        date = df.index[-1]
        return val, date

    def aggregate_ohlc(self, df: pd.DataFrame, interval="5m"):
        """Resample df to the target interval using OHLCV aggregation rules.

        Adjusts weekly candle dates so they fall on Mondays instead of Fridays.
        """
        # conversion
        conversion_map = {
            "m": "min",
            "d": "D",
            "h": "H",
            "wk": "W-Fri",
            "mo": "M",
            "y": "Y"
        }

        (days, unit) = self.split_interval(interval)  
        interval = f"{int(days)}{conversion_map[unit]}"
        df = df.reset_index()
        df = df.set_index('Date')
        df.index = pd.to_datetime(df.index)

        ohlc = df.resample(interval).agg({
            'Open': 'first',
            'High': 'max',
            'Low': 'min',
            'Close': 'last',
            'Volume': 'sum'
        }).dropna()        
        if unit == "wk":
            ohlc.index = ohlc.index + pd.DateOffset(days=-4)

        ohlc = ohlc.reset_index()
        try:
            ohlc['Date'] = pd.to_datetime(ohlc['Date']).dt.strftime(self.ftime_str)
        except Exception as e:
            pass
        ohlc = ohlc.set_index('Date')
        
        return ohlc


    @staticmethod
    def _end_cutoff(end_date):
        """Exclusive upper bound for an 'as of' date: the start of the next day (or None)."""
        if end_date is None or end_date == '':
            return None
        try:
            ts = pd.Timestamp(end_date)
        except (TypeError, ValueError):
            return None
        if pd.isna(ts):
            return None
        return ts.tz_localize(None).normalize() + pd.Timedelta(days=1) if ts.tzinfo else \
            ts.normalize() + pd.Timedelta(days=1)

    @staticmethod
    def _cut_at(df, cutoff):
        """Rows of *df* before *cutoff*; the index may hold strings or be tz-aware."""
        if cutoff is None or df is None or len(df) == 0:
            return df
        idx = pd.to_datetime(pd.Index(df.index), errors='coerce')
        if getattr(idx, 'tz', None) is not None:
            idx = idx.tz_localize(None)
        return df[(idx < cutoff).tolist()]

    @staticmethod
    def _named_period(days):
        """Shortest provider period ('1mo' .. 'max') that covers *days* calendar days."""
        from tradinglib.tiny_chart_grid import _PERIOD_DAYS
        return next((name for name, d in _PERIOD_DAYS if d is None or d >= days), 'max')

    @classmethod
    def _period_reaching(cls, period, end_date, today=None):
        """Load period so that a window of *period* still fits before *end_date*."""
        from tradinglib.tiny_chart_grid import _PERIOD_DAYS
        days = dict(_PERIOD_DAYS)
        span = days.get(period)
        if span is None:                      # 'max' or unknown: load everything
            return period
        today = pd.Timestamp(today) if today is not None else pd.Timestamp.now()
        need = max((today.normalize() - pd.Timestamp(end_date).normalize()).days, 0) + span + 1
        return cls._named_period(need)

    # Simple moving averages every chart frame carries.
    _SMA_WINDOWS = (20, 50, 100, 200)

    # Bars of price history computed before a chart's period (chart_history):
    # sma200 needs 199, and an EMA has settled after about three times its span.
    _WARMUP_BARS = 300

    # Indicators computed on the shown period only, even with chart_history:
    # - their result is defined by the period itself: the period's high/low
    #   (fib, gan), sums or means from the first shown bar (cumd, vol, hbo),
    #   price bins of the period (lqz), bricks (renko), a model fitted over the
    #   period (markov, pre), a forecast cone from the period's returns (fan);
    # - or they already read the full local daily history themselves
    #   (atc, fps, prof, edge, mtt, sdc, eps), so earlier chart bars add nothing.
    _PERIOD_SCOPED = frozenset({
        'fib', 'gan', 'cumd', 'vol', 'hbo', 'lqz', 'renko', 'markov', 'pre', 'fan',
        'atc', 'fps', 'prof', 'edge', 'mtt', 'sdc', 'eps',
    })

    @staticmethod
    def _period_with_warmup(interval, period, bars, shown_days=0):
        """Load period ('<n>d') that reaches *bars* bars further back than *period*.

        Counted in rows of the source table, so it also holds for markets that
        trade around the clock: one bar never takes more source rows than minutes,
        hours, calendar days or months it spans. *shown_days*: calendar days from
        the first shown bar to today (daily rows of a market open on weekends).
        """
        plan = tt.OHLCQueryPlanner(interval=interval, period=period)
        size, unit = plan._parse_freq(interval)
        extra = bars * size * (7 if unit == 'wk' else 1)
        rows = plan.required_rows
        if plan.source_table == 'day':
            rows = max(rows, shown_days)
        return f'{math.ceil((rows + extra) / plan.DATA_RESOLUTION_PER_DAY[plan.source_table])}d'

    def _rows_before(self, df, full, symbol, period, interval, bars, from_yahoo=False,
                     aggregate=False):
        """Up to *bars* price rows that precede the first row of *df*, oldest first.

        *full* is the loaded frame before it was cut to the period; only when it
        does not reach back far enough is a longer stretch read, from the same
        source as the chart.
        """
        first = df.index[0]
        prior = full[full.index < first]
        if len(prior) >= bars:
            return prior.iloc[-bars:]
        try:
            shown = max((pd.Timestamp.now() - pd.Timestamp(first)).days, 0) + 1
            if not from_yahoo:
                longer = self.load_price_data(
                    symbol, self._period_with_warmup(interval, period, bars, shown), interval,
                    aggregate=aggregate)
            else:
                size, unit = self.split_interval(interval)
                # calendar days per bar, weekends and holidays included
                per_bar = {'d': 1.6, 'wk': 7, 'mo': 31}.get(unit)
                if per_bar is None:           # providers cap intraday history
                    return prior
                longer = self._provider_prices(
                    symbol, self._named_period(shown + bars * int(size) * per_bar), interval)
        except Exception as e:
            self.logger.warning('%s: no earlier prices for the indicators: %s', symbol, e)
            return prior
        if not self.get_num_rows(longer):
            return prior
        earlier = longer[longer.index < first]
        return earlier.iloc[-bars:] if len(earlier) > len(prior) else prior

    def _closes_before(self, df, full, symbol, period, interval, bars, from_yahoo=False):
        """Up to *bars* closes that precede the first row of *df*, oldest first."""
        rows = self._rows_before(df, full, symbol, period, interval, bars, from_yahoo)
        return rows['Close'] if 'Close' in rows.columns else pd.Series(dtype=float)

    def _smas_with_history(self, df, before, windows):
        """Add sma<n> to *df*, computed over *before* plus the closes of *df*."""
        closes = pd.concat([before, df['Close']])
        df = df.copy()
        for n in windows:
            df[f'sma{n}'] = closes.rolling(n).mean().iloc[len(before):].to_numpy()
        return df

    def _trim_to_shown(self, df, shown_index, names):
        """Cut *df* and the frames of the indicators *names* back to *shown_index*.

        The indicators draw from their own frames (``df``, and some from a
        second one such as heikin's ``df_ha``), so every frame or series of an
        indicator with exactly the computed rows is cut as well. Longer ones
        (an indicator's own full history) stay; _PERIOD_SCOPED indicators were
        computed on the period and are not touched. A ``df`` that no longer
        lines up with the chart rows is left as it is and logged.
        """
        keep = df.index.isin(shown_index)
        out = df[keep]
        n_all, n_shown = len(df), len(shown_index)
        for name in names:
            inst = getattr(self, name, None)
            if inst is None or name in self._PERIOD_SCOPED:
                continue
            for attr, frame in list(vars(inst).items()):
                if not isinstance(frame, (pd.DataFrame, pd.Series)) or len(frame) != n_all:
                    if attr == 'df' and isinstance(frame, pd.DataFrame) and len(frame) != n_shown:
                        self.logger.warning("indicator '%s': %s rows do not match the chart "
                                            "(%s), frame not cut", name, len(frame), n_all)
                    continue
                try:
                    if frame.index.isin(shown_index).sum() == n_shown:
                        setattr(inst, attr, frame[frame.index.isin(shown_index)])
                    else:                       # reset index: same rows by position
                        setattr(inst, attr, frame[keep])
                except Exception as e:
                    self.logger.warning("indicator '%s': %s not cut: %s", name, attr, e)
        return out

    def fetch_data(self, symbol, period='1y', interval='1d', max_periods=360, add_current=False, aggregate=False, pips_select=0, region=st, end_date=None, chart_history=False):
        """Load, merge, and optionally decorate price data with technical indicators.

        Data priority: local DB → Yahoo Finance fallback. When indicators is non-empty,
        computes EMA/SMA, daily returns, trend, log return, and all requested indicator
        instances, then applies buy/sell signals. Returns (price_df, ticker_df).

        *end_date* ('as of', a date): only prices up to and including that day.
        The window of *period* then ends on that day instead of today, the
        current price is not appended, and everything computed afterwards
        (indicators, buy/sell markers) sees nothing later.

        *chart_history* (charts): moving averages and indicators are computed
        over up to _WARMUP_BARS bars before the period as well, so sma200, macd
        or ewo have values from the first shown bar on. The returned rows, the
        indicators' own frames (what they draw) and the buy/sell markers stay
        those of *period*; _PERIOD_SCOPED indicators still see the period only.
        Off by default: the stored simulation values come from this method as
        well.
        """
        cutoff = self._end_cutoff(end_date)
        load_period = self._period_reaching(period, end_date) if cutoff is not None else period
        if cutoff is not None:
            add_current = False

        max_periods = self.calc_max_periods(interval=interval, period=period, max_periods=max_periods)
        # Debug: log computed max_periods which will be used to slice the dataframe
        try:
            self.logger.debug("fetch_data: symbol=%s period=%s interval=%s calc_max_periods=%s", symbol, period, interval, max_periods)
        except Exception:
            pass

        df_t = self.load_ticker_data(symbol)
        df_p = self.load_price_data(symbol, load_period, interval, aggregate=aggregate)
        df_perf = self.load_performance_data(symbol)

        # if data is not in our database then get it from yahoo
        from_yahoo = not self.get_num_rows(df_t) or not self.get_num_rows(df_p)
        if from_yahoo:
            df_p, df_t = self.fetch_yahoo_ticker_data(symbol=symbol, period=load_period, interval=interval)
        df_p = self._cut_at(df_p, cutoff)

        if add_current and not interval[-1:] == 'm': 
            df = self.add_current_price(df_p, symbol)
        else:
            df = df_p

        # No prices at all (fresh installation, unknown ticker): nothing to
        # compute, and every formula would report its columns as unknown.
        if not self.get_num_rows(df):
            return pd.DataFrame(), pd.DataFrame(df_t, index=[0]) if isinstance(df_t, dict) else df_t

        # Debug: log number of rows before slicing by max_periods
            try:
                rows_before = len(df)
                self.logger.debug("fetch_data: rows_before_slice=%s", rows_before)
            except Exception:
                rows_before = None

        full = df
        if max_periods:
            # calc_max_periods rechnet 'd:y' als 256 Handelstage — dieselbe
            # Annahme wie im OHLCQueryPlanner und derselbe Fehler bei Werten mit
            # Wochenendhandel: '8y' ergibt 2048 Zeilen, bei Krypto also nur 5,6
            # statt 8 Jahre. Der Schnitt darf den angeforderten Zeitraum nicht
            # unterschreiten; nach oben bleibt alles wie gehabt.
            max_periods = self._rows_for_period(df, period, max_periods)
            try:
                df = df[-max_periods:]
            finally:
                try:
                    rows_after = len(df)
                    self.logger.debug("fetch_data: rows_after_slice=%s (max_periods=%s)", rows_after, max_periods)
                except Exception:
                    pass
        
        if pips_select:
            stop = len(df)
            if stop > 0:
                (pips_forward, pips_back) = region.slider(
                    f"Select range:",
                    0,
                    stop,
                    (0, stop)
                    )
                df = df[pips_forward:pips_back]

        before = None
        if chart_history and self.get_num_rows(df) and 'Close' in df.columns:
            before = self._rows_before(df, full, symbol, load_period, interval,
                                       bars=self._WARMUP_BARS if self.indicators
                                       else max(self._SMA_WINDOWS) - 1,
                                       from_yahoo=from_yahoo, aggregate=aggregate)
            if not self.get_num_rows(before):
                before = None

        # Add performance indicators needed for analysis
        # If self.indicators is empty => skip heavy precompute (lazy mode)
        if self.indicators:
            shown = df
            if before is not None:
                # Everything below runs on the earlier bars plus the period;
                # _trim_to_shown() cuts frame and indicator frames back.
                df = pd.concat([before[[c for c in before.columns if c in df.columns]], df])
            # Only compute requested indicators and light helpers
            for tf in [9,21,50]:
                try:
                    df = indicator.ema(df,tf,'Close')
                except Exception:
                    pass
            try:
                df['ema9_angle'] = indicator.angle(df['ema9'])
            except Exception:
                pass
            for tf in self._SMA_WINDOWS:
                try:
                    df = indicator.sma(df,tf,'Close')
                except Exception:
                    pass
            try:
                df['daily_returns']=(df['Close'].pct_change(fill_method=None))*100
            except Exception:
                df['daily_returns'] = 0
            if interval == '1d':
                try:
                    df = indicator.trend(df)
                except Exception:
                    pass
            # dTrend/wkTrend/moTrend exist in asset_simulation but had no live
            # counterpart, so buy/sell formulas referencing them failed with
            # "name 'dTrend' is not defined" and silently produced no markers.
            # Needed on every interval: the same formula runs on 60m or 1wk too.
            try:
                if interval in indicator._COARSE_FREQ:
                    try:
                        daily = self._cut_at(self.load_price_data(symbol, load_period, '1d'), cutoff)
                    except Exception as _e:
                        self.logger.warning("daily history for dTrend/wkTrend failed: %s", _e)
                        daily = None
                    df = indicator.trend_pct_onto(df, daily, interval)
                else:
                    df = indicator.trend_pct_columns(df)
            except Exception as _e:
                self.logger.warning("trend_pct_columns failed: %s", _e)
            try:
                df = indicator.log_return(df)
            except Exception:
                pass
            # atr is a stored column (asset_perf2.fill_pdict) with no live
            # counterpart, so `atr / close` — the risk-profile cut — failed in
            # the chart. Same true range and simple mean as the engine, taken
            # from the one implementation both paths share.
            if 'atr' not in df.columns and {'High', 'Low', 'Close'} <= set(df.columns):
                try:
                    from tradinglib.indicator.prof import Prof
                    df['atr'] = Prof.atr_series(df)
                except Exception as _e:
                    self.logger.warning("live atr failed: %s", _e)

            # Indicators a buy/sell formula references but the chart has not
            # switched on — computed so the formula evaluates, not drawn.
            wanted = list(self.indicators)
            for _extra in indicators_for_expressions(
                    [self.buy_query, self.sell_query], wanted):
                self.logger.info("fetch_data %s: computing '%s' for the buy/sell "
                                 "formula (not selected in the chart)", symbol, _extra)
                wanted.append(_extra)

            # instantiate specific indicator modules requested
            for itm in wanted:
                try:
                    # use existing helper to create instance and attach to self
                    scoped = before is not None and itm in self._PERIOD_SCOPED
                    self.init_instance(itm, df=df.loc[shown.index] if scoped else df,
                                       symbol=symbol)
                    # if instance has df, adopt columns into main df
                    inst = getattr(self, itm, None)
                    # Debug: log instance df size/columns to detect unexpected truncation
                    try:
                        if inst is not None and hasattr(inst, 'df'):
                            rows = len(inst.df) if inst.df is not None else 0
                            idx_name = getattr(inst.df.index, 'name', None)
                            has_date_col = 'Date' in inst.df.columns
                            self.logger.debug("fetch_data: instantiated indicator=%s rows=%s idx_name=%s has_Date_col=%s cols=%s", itm, rows, idx_name, has_date_col, list(getattr(inst, 'df', pd.DataFrame()).columns))
                    except Exception:
                        pass
                    if inst is not None and hasattr(inst, 'df'):
                        try:
                            # Ensure index alignment: convert inst.df index to the same format/type as df.index
                            try:
                                # if main df index are strings formatted with ftime_str, convert inst index to same
                                if len(df) > 0 and len(inst.df) > 0:
                                    main_idx_sample = df.index[0]
                                    inst_idx_sample = inst.df.index[0]
                                    # main index is string timestamps
                                    if isinstance(main_idx_sample, str) and not isinstance(inst_idx_sample, str):
                                        inst_idx = pd.to_datetime(inst.df.index, errors='coerce').strftime(self.ftime_str)
                                        inst.df.index = inst_idx
                                    # main index is datetime-like and inst index is string
                                    elif (hasattr(main_idx_sample, 'tz') or hasattr(main_idx_sample, 'day')) and isinstance(inst_idx_sample, str):
                                        inst.df.index = pd.to_datetime(inst.df.index, errors='coerce')
                            except Exception:
                                pass

                            # merge columns from inst.df into df (prefer existing df values)
                            cols = [c for c in inst.df.columns if c not in df.columns]
                            df = pd.concat([df, inst.df[cols]], axis=1)
                        except Exception:
                            pass
                except Exception as e:
                    self.logger.error("Error %s instanciating %s: %s", symbol, itm, e)
                    pass

            if before is not None:
                df = self._trim_to_shown(df, shown.index, wanted)

            # Market breadth is per index and day (market_context.db); the chart
            # frame has no ticker column, so it is joined by the symbol here.
            try:
                from tradinglib import market_context as _mc
                _exprs = (self.buy_query, self.sell_query)
                if _mc.references_context(*_exprs):
                    df = _mc.attach_context(df, _exprs, symbol=symbol)
            except Exception as e:
                self.logger.debug("market breadth for %s not joined: %s", symbol, e)

            try:
                df = indicator.buy_sell(df, buy_query=self.buy_query,
                                        sell_query=self.sell_query,
                                        signal_window=self.signal_window)
            except Exception as e:
                self.logger.error(f"Error {symbol} calculating buy/sell signals: {e}")
                pass
        else:
            # Lazy mode: keep only light transforms (the chart always draws sma200)
            if before is not None:
                df = self._smas_with_history(df, before['Close'], self._SMA_WINDOWS[-1:])
            try:
                df['daily_returns']=(df['Close'].pct_change(fill_method=None))*100
            except Exception:
                df['daily_returns']=0
                pass
            
        if max_periods:
            df = df[-max_periods:]

        try:
            if type(df_t) is dict:
                df_t = pd.DataFrame(df_t, index=[0])
            df_t = pd.merge( df_t, df_perf, on=['symbol','ticker'])
        except Exception:
            pass

        return df, df_t


    def _exchange_calendar(self, symbol):
        """(exchange timezone, trades on weekends) for symbol, from asset_info.db."""
        try:
            path = self.get_path(path=self.database_path, file_name='asset_info.db')
        except Exception:
            path = ''
        return tt.exchange_calendar(path, symbol)

    def add_current_price(self, df, symbol='', from_yahoo=False):
        """Append the latest intraday candle as the final row in df.

        If the intraday date already exists in df, replaces the last daily candle
        instead of appending a duplicate.
        """
                
        if not symbol == '' and not df.empty:
            if from_yahoo:
                df_minute, _ = self.fetch_yahoo_ticker_data(symbol=symbol, period='1d', interval='1m')
                if self.get_num_rows(df_minute):
                    df_minute = df_minute.drop(['Dividends','Stock Splits'], axis=1)
            else:
                df_minute = self.load_price_data(symbol, period='1d', interval='1m', aggregate=False)    

            # No minute prices (fresh installation, closed market): nothing to append.
            if df_minute is None or df_minute.empty:
                return df

            try:
                # Bin the minutes by the exchange's own trading day. The index
                # is display wall time (tz_info) from load_price_data; binning
                # that by calendar day stamped a US post-market candle after
                # midnight Berlin onto the next day -- on Fridays a Saturday.
                tz, weekends = self._exchange_calendar(symbol)
                idx = pd.to_datetime(df_minute.index)
                if idx.tz is None:
                    idx = idx.tz_localize(getattr(self, 'tz_info', None) or 'UTC',
                                          ambiguous='NaT', nonexistent='shift_forward')
                df_minute.index = idx.tz_convert(tz).tz_localize(None)
                df_minute = df_minute[df_minute.index.notna()]
                df_minute = df_minute.resample('D').agg({
                    'Open': 'first',
                    'High': 'max',
                    'Low': 'min',
                    'Close': 'last',
                    'Volume': 'sum'
                }).dropna(subset=['Close'])
                if not weekends:
                    df_minute = df_minute[df_minute.index.dayofweek < 5]
                if df_minute.empty:
                    return df
                df_minute.index = df_minute.index.strftime('%Y-%m-%d 00:00:00')
                day_minute = df_minute.index[-1]
                existing_days = pd.to_datetime(df.index, errors="coerce").strftime("%Y-%m-%d 00:00:00")

                # Die Intraday-Daten koennen aelter sein als die Tageskerzen. Bei
                # US-Werten ist das der Regelfall, wenn die Minutensammlung nur
                # waehrend europaeischer Handelszeiten laeuft: Minutenstand
                # 07.08., Tagesstand 12.08. Eine solche Kerze ist nichts
                # "Aktuelles" mehr und darf die Reihe nicht anfassen.
                if len(existing_days) and day_minute < existing_days[-1]:
                    return df

                # Nur den Tag ersetzen, der wirklich doppelt waere. Vorher wurde
                # pauschal die LETZTE Zeile entfernt -- traf der Treffer einen
                # frueheren Tag, loeschte das die neueste Kerze und fuegte
                # stattdessen eine veraltete an. Im Chart brach die Linie am
                # rechten Rand auf den alten Zeitpunkt zurueck, und der juengste
                # Kurs fehlte.
                dup = existing_days.values == day_minute
                if dup.any():
                    df = df[~dup]

                df = pd.concat([df, df_minute.iloc[-1:]])
            except Exception as e:
                self.logger.warning("%s", e)
                pass
        return df

    
"""
# Beispielhafte Nutzung der Klasse
if __name__ == "__main__":

        ft = FetchData(database_path='./database')

        tickers = ft.load_ticker_data(symbol='')
        for symbol in tickers['ticker']:
            print(f'Fetching data for {symbol}.')
            (df_d, ticker_d) = ft.fetch_data(symbol)
            (df_m, _) = ft.fetch_data(symbol, interval='1mo')
            (df_w, _) = ft.fetch_data(symbol, interval='1wk')
            print(df_d)        
            print(ticker_d)    
            exit()
"""
