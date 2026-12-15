"""Charts read earlier prices for averages and indicators, the shown period stays the same."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import fetch_data

SMAS = ['sma20', 'sma50', 'sma100', 'sma200']


def _prices(n, end='2026-06-30'):
    close = 100 + np.sin(np.arange(n) / 9) * 5 + np.arange(n) * 0.05
    idx = pd.bdate_range(end=end, periods=n).strftime('%Y-%m-%d 00:00:00')
    return pd.DataFrame({'Open': close - 0.2, 'High': close + 1, 'Low': close - 1,
                         'Close': close, 'Volume': 1000.0}, index=pd.Index(idx, name='Date'))


def _loader(monkeypatch, prices, indicators=('rsi',), shown=126):
    """FetchData over *prices*: the period '6mo' returns the last *shown* rows."""
    fd = fetch_data.FetchData(indicators=list(indicators), buy_query='(close > sma200)',
                              sell_query='(close < sma200)')
    monkeypatch.setattr(fd, 'load_ticker_data', lambda s: pd.DataFrame({'ticker': [s]}))
    monkeypatch.setattr(fd, 'load_performance_data', lambda s='': pd.DataFrame())
    calls = []

    def load(symbol, period, interval, aggregate=False):
        calls.append(period)
        return (prices.iloc[-shown:] if period == '6mo' else prices).copy()
    monkeypatch.setattr(fd, 'load_price_data', load)
    return fd, calls


def test_sma200_is_filled_and_the_period_unchanged(monkeypatch):
    prices = _prices(600)
    fd, _ = _loader(monkeypatch, prices)
    plain, _ = fd.fetch_data('AAA', period='6mo', region=None)
    fd, _ = _loader(monkeypatch, prices)
    chart, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)

    assert plain['sma200'].isna().all()
    assert list(chart.index) == list(plain.index) and len(chart) == 126
    for col in SMAS:
        n = int(col[3:])
        want = prices['Close'].rolling(n).mean().iloc[-126:]
        np.testing.assert_allclose(chart[col], want)
    pd.testing.assert_frame_equal(chart[['Open', 'High', 'Low', 'Close']],
                                  plain[['Open', 'High', 'Low', 'Close']])
    assert plain['buy_close'].isna().all() and chart['buy_close'].notna().any()


def _long_chart(monkeypatch, prices, indicators, shown=126):
    """The same chart computed over the whole history, cut to the shown rows."""
    fd, _ = _loader(monkeypatch, prices, indicators=indicators)
    df, _ = fd.fetch_data('AAA', period='5y', region=None)     # all 600 rows
    assert len(df) == len(prices)
    return fd, df.iloc[-shown:]


def test_indicators_get_the_earlier_bars(monkeypatch):
    prices = _prices(600)
    inds = ('rsi', 'macd', 'ewo')
    _, want = _long_chart(monkeypatch, prices, inds)
    fd, _ = _loader(monkeypatch, prices, indicators=inds)
    plain, _ = fd.fetch_data('AAA', period='6mo', region=None)
    fd, _ = _loader(monkeypatch, prices, indicators=inds)
    chart, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)

    assert plain['macd_signal'].isna().any()            # the gap the chart had
    for col in ('ema9', 'ema50', 'rsi', 'macd', 'macd_signal', 'ewo', 'ewo_ema'):
        assert chart[col].notna().all(), col
        np.testing.assert_allclose(chart[col], want[col], rtol=1e-6, err_msg=col)
    # the indicators draw from their own frames: cut to the shown rows as well
    for name in inds:
        assert list(getattr(fd, name).df.index) == list(chart.index), name


def test_period_scoped_indicators_still_see_the_period_only(monkeypatch):
    prices = _prices(600)
    fd, _ = _loader(monkeypatch, prices, indicators=('fib',))
    plain, _ = fd.fetch_data('AAA', period='6mo', region=None)
    plain_inst = fd.fib
    fd, _ = _loader(monkeypatch, prices, indicators=('fib',))
    chart, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)

    assert len(fd.fib.df) == 126
    pd.testing.assert_frame_equal(fd.fib.df[['Close']], plain_inst.df[['Close']])
    assert fetch_data.FetchData._PERIOD_SCOPED >= {'fib', 'gan', 'cumd', 'vol', 'markov', 'pre'}


def test_second_frames_of_an_indicator_are_cut_too(monkeypatch):
    """heikin draws its candles from df_ha: nothing may appear before the period."""
    fd, _ = _loader(monkeypatch, _prices(600), indicators=('heikin',))
    chart, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)
    assert len(fd.heikin.df) == len(fd.heikin.df_ha) == 126
    assert chart['ha_ema_high'].notna().all()


def test_markers_start_flat_on_the_first_shown_bar(monkeypatch):
    """Buy/sell positions are not carried in from the earlier bars."""
    prices = _prices(600)
    fd, _ = _loader(monkeypatch, prices)
    fd.buy_query, fd.sell_query = '(close > 0)', '(close < 0)'
    chart, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)
    assert chart['buy_close'].notna().iloc[0]           # first shown bar buys


def test_off_by_default_reads_nothing_extra(monkeypatch):
    fd, calls = _loader(monkeypatch, _prices(600))
    fd.fetch_data('AAA', period='6mo', region=None)
    assert calls.count('6mo') == len(calls)


def test_short_history_leaves_the_average_empty(monkeypatch):
    fd, _ = _loader(monkeypatch, _prices(150))
    df, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)
    assert len(df) == 126
    assert df['sma200'].isna().all()
    assert df['sma100'].notna().sum() == 51     # 150 bars hold 51 full windows


def test_without_indicators_only_sma200_is_added(monkeypatch):
    fd, _ = _loader(monkeypatch, _prices(600), indicators=())
    df, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)
    assert df['sma200'].notna().all()
    assert 'sma50' not in df.columns


def test_ticker_without_local_prices_asks_the_provider_for_more(monkeypatch):
    prices = _prices(600)
    fd, _ = _loader(monkeypatch, prices)
    asked = []

    def provider(symbol, period, interval):
        asked.append(period)
        return (prices.iloc[-126:] if period == '6mo' else prices).copy()
    monkeypatch.setattr(fd, 'load_price_data', lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(fd, 'fetch_yahoo_ticker_data',
                        lambda symbol, period, interval: (provider(symbol, period, interval),
                                                          {'ticker': symbol}))
    monkeypatch.setattr(fd, '_provider_prices', provider)
    df, _ = fd.fetch_data('AAA', period='6mo', region=None, chart_history=True)
    assert len(asked) == 2 and asked[0] == '6mo'
    assert len(df) == 126 and df['sma200'].notna().all()


@pytest.mark.parametrize('interval,period,want', [
    ('1d', '6mo', 126 + 199),            # day rows
    ('1wk', '2y', 504 + 199 * 7),        # a week never holds more than 7 days
    ('1mo', '5y', (60 + 199) * 21),      # month rows, 21 trading days each
    ('4h', '1y', 252 + 100),             # 8 hour rows a day: 199 * 4 / 8
    ('5m', '5d', 5 + 3),                 # 480 minute rows a day: 199 * 5 / 480
])
def test_load_period_reaches_back_far_enough(interval, period, want):
    assert fetch_data.FetchData._period_with_warmup(interval, period, 199) == f'{want}d'


def test_daily_rows_on_weekends_are_counted():
    """Crypto: 6 months are 183 rows, not 126."""
    assert fetch_data.FetchData._period_with_warmup('1d', '6mo', 199, shown_days=183) == '382d'


def test_chart_and_depot_signal_use_the_same_averages():
    """The depot signal promises the markers of the chart."""
    import inspect

    from tradinglib import portfolio_analysis, tiny_chart
    assert 'chart_history=True' in inspect.getsource(tiny_chart.tiny_chart.get_data)
    assert 'chart_history=True' in inspect.getsource(portfolio_analysis._live_signal_for_ticker)
