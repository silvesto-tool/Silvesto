"""Rate of Change — a minimal oscillator, also meant as a template for own indicators.

A file ``tradinglib/indicator/<name>.py`` with a class ``<Name>`` derived from
``_Indicator`` is picked up automatically. The constructor computes the columns
into ``self.df``; ``add_fig`` draws them.
"""
import plotly.graph_objects as go

from tradinglib.indicator import _indicator


class Roc(_indicator._Indicator):

    is_oszilator = True          # False = drawn over the price chart
    name = 'Rate of Change'

    params = {
        'window': {'type': 'int', 'default': 12, 'min': 1, 'max': 250, 'label': 'Period'},
    }

    def __init__(self, df, symbol='', window=12):
        """Compute the indicator; parameters arrive by name from ``params``."""
        self.window = int(window)
        super().__init__(df=df, symbol=symbol)
        self.data()

    def data(self):
        """Percentage change of the close over ``window`` bars (column ``roc``)."""
        self.df['roc'] = self.df['Close'].pct_change(self.window) * 100

    def add_fig(self):
        """Draw the column into ``self.fig``."""
        self.fig = go.Figure()
        df = self.df.reset_index() if 'Date' not in self.df.columns else self.df
        self.fig.add_trace(go.Scatter(x=df['Date'], y=df['roc'], name='roc',
                                      line_color='darkblue', showlegend=False))
        self.fig.add_hline(y=0, line_width=1, line_dash='dash', line_color='grey')
