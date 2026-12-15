"""Asset Viewer tab "Backtest" (tradinglib.chart_backtest_page), headless."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from streamlit.testing.v1 import AppTest

from tradinglib import chart_backtest_page as cbp

ROOT = Path(__file__).resolve().parents[1]


def _chart_df(n=120, seed=4):
    """Shaped like tiny_chart.df: RangeIndex, dates as text in 'Date'."""
    from tradinglib.indicator import indicator
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + rng.normal(0.001, 0.015, n))
    idx = pd.date_range('2025-01-02', periods=n, freq='B')
    df = pd.DataFrame({'Open': close * 0.998, 'High': close * 1.01, 'Low': close * 0.99,
                       'Close': close, 'Volume': 1000.0}, index=idx.strftime('%Y-%m-%d %H:%M:%S'))
    df['sma10'] = df['Close'].rolling(10).mean()
    df['sma30'] = df['Close'].rolling(30).mean()
    df = indicator.buy_sell(df, 'Close > sma10', 'Close < sma10')
    df = df.reset_index().rename(columns={'index': 'Date'})
    return df


def test_dated_frame_uses_the_date_column_not_the_row_numbers():
    df = _chart_df()
    out = cbp._dated(df, '%Y-%m-%d %H:%M:%S')
    assert isinstance(out.index, pd.DatetimeIndex)
    assert out.index[0] == pd.Timestamp('2025-01-02') and 'Date' not in out.columns
    # A frame with an integer index and no date column stays as it is.
    plain = pd.DataFrame({'Close': [1.0, 2.0]})
    assert list(cbp._dated(plain).index) == [0, 1]


class _FakeFd:
    indicators = []
    signal_window = 1


class _FakeChart:
    def __init__(self, df):
        self.df = df
        self.fd = _FakeFd()
        self.buy_query, self.sell_query = 'Close > sma10', 'Close < sma10'
        self.symbol, self.interval, self.period = 'TEST', '1d', '6mo'
        self.end_date, self.ftime_str = None, '%Y-%m-%d %H:%M:%S'


def test_test_formula_on_the_chart_formula_reproduces_the_markers():
    chart = _FakeChart(_chart_df())
    res = cbp._run_test(chart, chart.buy_query, chart.sell_query, 'next_open', 0.1)
    from tradinglib import chart_backtest as cb
    ref = cb.summary(cbp._chart_frame(chart), fill='next_open', fee_pct=0.1)
    assert res['n_trades'] == ref['n_trades'] > 0
    assert res['total_return'] == ref['total_return']
    assert res['trades']['entry_date'].iloc[0] >= pd.Timestamp('2025-01-02')


def test_unknown_column_is_reported_not_evaluated():
    chart = _FakeChart(_chart_df())
    res = cbp._run_test(chart, 'nonsense_col > 1', 'Close < sma10', 'next_open', 0.1)
    assert 'nonsense_col' in res['error']


def _app_script():
    import pandas as pd  # noqa: F401
    import streamlit as st
    from tests.test_chart_backtest_page import _FakeChart, _chart_df
    from tradinglib import chart_backtest_page as cbp

    class _Cfg:
        def __init__(self):
            self.saved = st.session_state.setdefault('_saved', {})

        def set_value(self, k, v):
            self.saved[k] = v

    cbp.render(_FakeChart(_chart_df()), sys_conf=_Cfg(), is_admin=True, strategy_finder=True)


def test_tab_renders_and_a_test_formula_can_be_taken_over():
    at = AppTest.from_function(_app_script, default_timeout=60)
    at.run()
    assert not at.exception
    table = at.dataframe[0].value
    assert table.shape[1] == 3 and (table.iloc[:, 1] == '').all()     # no test result yet

    at.text_area(key='_cbt_buy').input('Close > sma30')
    at.text_area(key='_cbt_sell').input('Close < sma30')
    at.button[0].click()                                    # form submit "Calculate"
    at.run()
    assert not at.exception
    table = at.dataframe[0].value
    assert (table.iloc[:, 1] != '').all()

    use = next(b for b in at.button if b.label == cbp.t('cbt.use_as_chart'))
    use.click()
    at.run()
    assert at.session_state['_saved'] == {'buy_query': 'Close > sma30',
                                          'sell_query': 'Close < sma30'}


def test_every_locale_key_of_the_tab_exists_in_both_languages():
    src = (ROOT / 'tradinglib' / 'chart_backtest_page.py').read_text(encoding='utf-8')
    keys = {k for k in re.findall(r"t\('(cbt\.[a-z_]+)'", src) if not k.endswith('_')}
    keys |= {f'cbt.fill_{f}' for f in ('next_open', 'close')}
    keys |= {f'cbt.{s}' for s in ('buy', 'sell')}
    keys |= {f'cbt.row_{k}' for k in re.findall(r"\('([a-z_]+)', '(?:pct|int|share|pf|bars)'\)", src)}
    keys |= {'main.tab_backtest', 'cfg.mp_backtest', 'cfg.mp_backtest_help', 'cbt.error'}
    for lang in ('de', 'en'):
        data = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in data)
        assert not missing, (lang, missing)
    assert len(keys) > 40
