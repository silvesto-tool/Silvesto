"""Minervini overlay — template levels and possible entry/exit points on the price.

Draws on the price chart what the ``mtt`` oscillator only scores:

* sma50 / sma150 / sma200 (conditions 1, 2, 4, 5),
* the 52-week closing high and the band 25 % below it (condition 7),
* possible entries (template 7/7 + new 52-week closing high + RS rating),
  possible exits (8 % stop, close below sma50 on heavy volume, template score
  <= 4) and the stop line while a position is open.

All of it comes from :func:`tradinglib.minervini.overlay` on the full local
daily history (like ``mtt``: 200 days of averages and a 252-bar range need more
bars than a zoomed chart holds), cut at the chart's last bar so nothing after it
leaks in. The RS rating is the stored, cross-sectional ``mtt_rs``.

Measured (2026-10-19) these entries had no edge over the
equal-weighted market; the markers are points to look at, not signals. The
columns are not stored in ``asset_simulation`` and are not formula columns —
for formulas use ``mtt_pass``, ``mtt_score``, ``mtt_rs``, ``mtt_high52``.
"""
import sys

import numpy as np
import pandas as pd
import plotly.graph_objects as go

try:
    sys.path.insert(0, "../../tradinglib/indicator")
except ImportError:
    pass

from tradinglib.indicator import _indicator

COLUMNS = ('mvo_sma50', 'mvo_sma150', 'mvo_sma200', 'mvo_high52', 'mvo_band25',
           'mvo_stop', 'mvo_entry', 'mvo_exit')
# Same colours as the moving averages of the mam overlay (sma50 black,
# sma100 grey, sma200 red); the template's sma150 takes the grey slot.
SMA_COLORS = {'sma50': '#000000', 'sma150': '#8d9194', 'sma200': '#ff1810'}

# Levels are carried onto every chart bar; events land on one bar only.
_LEVELS = ('sma50', 'sma150', 'sma200', 'high52', 'band25', 'stop')
_EVENTS = ('entry', 'exit')


class Mvo(_indicator._Indicator):

    is_oszilator = False
    name = 'Minervini Overlay (Trend Template, Ein-/Ausstiege)'

    params = {
        'rs_min':     {'type': 'int', 'default': 70, 'min': 0, 'max': 99,
                       'label': 'Minimum RS rating for an entry (0 = ignore)'},
        'stop_pct':   {'type': 'float', 'default': 8.0, 'min': 1.0, 'max': 30.0,
                       'label': 'Stop below entry (%)'},
        'show_smas':  {'type': 'bool', 'default': True, 'label': 'Show SMA 50/150/200'},
        'show_band':  {'type': 'bool', 'default': True, 'label': 'Show 52-week high band'},
        'color_sma50':  {'type': 'color', 'default': '', 'label': 'SMA 50 color'},
        'color_sma150': {'type': 'color', 'default': '', 'label': 'SMA 150 color'},
        'color_sma200': {'type': 'color', 'default': '', 'label': 'SMA 200 color'},
    }

    def __init__(self, df, symbol="", rs_min=70, stop_pct=8.0, show_smas=True,
                 show_band=True, color_sma50='', color_sma150='', color_sma200=''):
        """Initialize the indicator with the provided DataFrame and optional symbol/params."""
        super().__init__(df=df, symbol=symbol)
        self.rs_min = rs_min
        self.stop_pct = stop_pct
        self.show_smas = show_smas
        self.show_band = show_band
        self.sma_colors = {'sma50': color_sma50 or SMA_COLORS['sma50'],
                           'sma150': color_sma150 or SMA_COLORS['sma150'],
                           'sma200': color_sma200 or SMA_COLORS['sma200']}
        self.data()

    def _target_index(self) -> pd.DatetimeIndex:
        idx = pd.to_datetime(self.df.index, errors='coerce')
        if idx.isna().all() and 'Date' in self.df.columns:
            idx = pd.to_datetime(self.df['Date'], errors='coerce')
        idx = pd.DatetimeIndex(idx)
        return idx.tz_localize(None) if idx.tz is not None else idx

    def _history(self, target: pd.DatetimeIndex) -> pd.DataFrame:
        """Full local daily OHLCV, or the chart's own bars on daily frames."""
        if self.symbol:
            try:
                from tradinglib import four_ps
                hist = four_ps.cap_to_chart(four_ps.load_daily(self.symbol), target)
                if hist is not None and not hist.empty:
                    return hist
            except Exception:
                pass
        if len(target) < 2 or 'Close' not in self.df.columns:
            return pd.DataFrame()
        # Weekly bars would turn 200 days into 200 weeks — daily or finer only.
        spacing = pd.Series(target).diff().dt.total_seconds().median()
        if not spacing or spacing > 4 * 24 * 3600:
            return pd.DataFrame()
        frame = pd.DataFrame({'Close': pd.to_numeric(self.df['Close'], errors='coerce').to_numpy()},
                             index=target)
        if 'Volume' in self.df.columns:
            frame['Volume'] = pd.to_numeric(self.df['Volume'], errors='coerce').to_numpy()
        return frame.dropna(subset=['Close'])

    def data(self):
        """Attach the overlay columns (mvo_*) to self.df."""
        from tradinglib import minervini

        target = self._target_index()
        try:
            hist = self._history(target)
        except Exception:
            hist = pd.DataFrame()
        if hist.empty or target.isna().all():
            for column in COLUMNS:
                self.df[column] = np.nan
            return
        hist = hist.sort_index()
        rs = None
        if self.symbol and self.rs_min:
            try:
                years = range(int(hist.index.min().year), int(target.max().year) + 1)
                rs = minervini.stored_rs(self.symbol, years)
            except Exception:
                rs = None
        frame = minervini.overlay(hist, rs=rs, rs_min=float(self.rs_min or 0),
                                  stop_pct=float(self.stop_pct or 8.0) / 100.0)

        projected = frame[list(_LEVELS)].reindex(target, method='ffill')
        for name in _LEVELS:
            self.df[f'mvo_{name}'] = projected[name].to_numpy()
        # An event belongs to the chart bar that covers its day: the last bar
        # before the end of that day (daily: the day, weekly: its week's bar,
        # intraday: the day's last bar).
        for name in _EVENTS:
            values = np.full(len(target), np.nan)
            hits = frame[name].dropna()
            if not hits.empty:
                ends = hits.index.normalize() + pd.Timedelta(days=1)
                pos = target.searchsorted(ends, side='left') - 1
                for p, day, v in zip(pos, hits.index.normalize(), hits.to_numpy()):
                    # Only map onto a bar of that day or the bar of its period
                    # (weekly); never onto a bar long before (gap in the chart).
                    if 0 <= p < len(target) and day - target[p].normalize() < pd.Timedelta(days=7):
                        values[p] = v
            self.df[f'mvo_{name}'] = values

    def add_fig(self):
        """SMAs, 52-week band, stop line and entry/exit markers on the price."""
        self.fig = go.Figure()
        try:
            self.df = self.df.reset_index()
        except Exception:
            pass
        if 'Date' not in self.df.columns and len(self.df.columns):
            self.df = self.df.rename(columns={self.df.columns[0]: 'Date'})
        x = self.df['Date']

        if self.show_band:
            xs, ys = self.segmented_band(x, self.df['mvo_high52'], self.df['mvo_band25'])
            self.fig.add_trace(go.Scatter(
                x=xs, y=ys, fill='toself', fillcolor='rgba(46,139,87,0.08)',
                line=dict(width=0), hoverinfo='skip', showlegend=False,
                name='52W band'))
            self.fig.add_trace(go.Scatter(
                x=x, y=self.df['mvo_high52'], name='52W high (close)', showlegend=False,
                mode='lines', line=dict(color='seagreen', width=1, dash='dot')))
        if self.show_smas:
            for key, label in (('sma50', 'SMA 50'), ('sma150', 'SMA 150'),
                               ('sma200', 'SMA 200')):
                self.fig.add_trace(go.Scatter(
                    x=x, y=self.df[f'mvo_{key}'], name=label, showlegend=False,
                    mode='lines', line=dict(color=self.sma_colors[key], width=1)))
        self.fig.add_trace(go.Scatter(
            x=x, y=self.df['mvo_stop'], name=f'Stop -{float(self.stop_pct):g} %',
            showlegend=False, mode='lines', connectgaps=False,
            line=dict(color='crimson', width=1, dash='dash')))
        self.fig.add_trace(go.Scatter(
            x=x, y=self.df['mvo_entry'], name='Minervini entry', showlegend=False,
            mode='markers', marker=dict(symbol='triangle-up', size=11, color='seagreen',
                                        line=dict(width=1, color='white')),
            hovertemplate='Minervini: possible entry %{y:.2f}<extra></extra>'))
        self.fig.add_trace(go.Scatter(
            x=x, y=self.df['mvo_exit'], name='Minervini exit', showlegend=False,
            mode='markers', marker=dict(symbol='triangle-down', size=11, color='crimson',
                                        line=dict(width=1, color='white')),
            hovertemplate='Minervini: possible exit %{y:.2f}<extra></extra>'))
