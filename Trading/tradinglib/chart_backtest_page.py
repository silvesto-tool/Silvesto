"""Asset Viewer tab "Backtest": the chart's buy/sell markers as trades.

Compares the chart formula (the markers that are drawn) with a test formula
typed into the tab, on exactly the prices and the period of the chart. The
main chart is not changed; a test formula only becomes the chart formula via
the explicit "use as chart formula" button.

The chart formula is evaluated on every rerun (cheap: the markers already
exist). The test formula only on "Calculate"; its result is kept per chart
state, so switching ticker or period shows a hint instead of a stale result.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tradinglib import chart_backtest as cb
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_RESULT_KEY = '_cbt_result'
_SIGNAL_COLUMNS = ('buySell', 'buy_close', 'sell_close', 'position')
# tiny_chart adds 'Date' as display text (e.g. dd.mm.yyyy). The signal engine
# sorts by a 'Date' column when one exists, so the test formula runs without it
# and the engine uses the frame's own (sortable) index instead.
_DROP_COLUMNS = _SIGNAL_COLUMNS + ('Date',)


def _dated(df: pd.DataFrame, fmt: str | None = None) -> pd.DataFrame:
    """Copy of a price frame indexed by its dates.

    tiny_chart keeps the bars on a RangeIndex and the dates as display text in
    'Date'; other frames carry them in the index (as text or timestamps).
    Without 'Date' and with a non-date index the frame is returned unchanged.
    """
    out = df.copy()
    for col in ('Date', 'index', 'timestamp'):
        if col not in out.columns:
            continue
        dates = pd.to_datetime(out[col], format=fmt, errors='coerce') if fmt else None
        if dates is None or dates.isna().all():
            dates = pd.to_datetime(out[col], errors='coerce')
        if dates.notna().all():
            out = out.drop(columns=[col])
            out.index = pd.DatetimeIndex(dates, name='Date')
            return out
    # Only text or timestamps in the index -- integers would become 1970 dates.
    if not isinstance(out.index, pd.DatetimeIndex) and out.index.dtype == object:
        idx = pd.to_datetime(out.index, errors='coerce')
        if idx.notna().all():
            out.index = pd.DatetimeIndex(idx, name=out.index.name)
    return out


def _chart_frame(chart) -> pd.DataFrame:
    return _dated(chart.df, getattr(chart, 'ftime_str', None))


def _chart_key(chart) -> tuple:
    df = chart.df
    return (str(getattr(chart, 'symbol', '')), str(getattr(chart, 'interval', '')),
            str(getattr(chart, 'period', '')), str(getattr(chart, 'end_date', '')),
            str(df.index[0]) if len(df) else '', str(df.index[-1]) if len(df) else '',
            int(len(df)))


def _signal_window(chart) -> int:
    try:
        return int(getattr(chart.fd, 'signal_window', 1) or 1)
    except Exception:
        return 1


def _modules_for_unknown(frame: pd.DataFrame, buy: str, sell: str, selected) -> list:
    """Indicator modules for formula names the frame lacks (cci -> cci, adx_plus -> adx).

    Covers indicators that are not in the backfill map (so not known to
    fetch_data.indicators_for_expressions) but whose columns carry the module
    name as prefix, as the naming convention asks.
    """
    import importlib.util
    from tradinglib import tools
    cols = list(frame.columns) + [c.lower() for c in ('Open', 'High', 'Low', 'Close', 'Volume')]
    unknown = []
    for expr, role in ((buy, 'buy'), (sell, 'sell')):
        for p in tools.formula_problems(expr, cols, role):
            if p.get('kind') == 'unknown':
                unknown.extend(p.get('names', []))
    out = []
    for name in unknown:
        name = name[len('entry_'):] if name.startswith('entry_') else name
        for cand in (name, name.split('_')[0]):
            if (cand and cand not in out and cand not in (selected or ())
                    and cand.isidentifier() and cand not in ('indicator', 'base')
                    and not cand.startswith('_')
                    and importlib.util.find_spec(f'tradinglib.indicator.{cand}') is not None):
                out.append(cand)
                break
    return out


def _with_columns_for(chart, buy: str, sell: str) -> pd.DataFrame:
    """The chart frame plus the columns the test formula needs and the chart lacks.

    Missing indicators are computed with a separate fetch over the chart's
    period (with warm-up, without the range slider) and joined on the chart's
    bars, so the values match what the chart would show for them.
    """
    from tradinglib import fetch_data as ft
    base = _chart_frame(chart)
    base = base.drop(columns=[c for c in _DROP_COLUMNS if c in base.columns])
    selected = list(getattr(chart.fd, 'indicators', []) or [])
    needed = ft.indicators_for_expressions([buy, sell], selected)
    for name in _modules_for_unknown(base, buy, sell, selected + needed):
        needed.append(name)
    if needed:
        fd = ft.FetchData(database_path='database', tz_info=getattr(chart, 'tz_info', 'Europe/Berlin'),
                          indicators=needed, buy_query=buy, sell_query=sell,
                          sys_conf=getattr(chart, 'sys_conf', None))
        extra, _ = fd.fetch_data(chart.symbol, period=chart.period, interval=chart.interval,
                                 add_current=getattr(chart, 'add_current', False),
                                 max_periods=getattr(chart, 'max_periods', 0), pips_select=0,
                                 end_date=getattr(chart, 'end_date', None), chart_history=True)
        extra = _dated(extra)
        new = [c for c in extra.columns if c not in base.columns and c not in _DROP_COLUMNS]
        if new and isinstance(extra.index, pd.DatetimeIndex):
            extra = extra[~extra.index.duplicated(keep='last')]
            base = base.join(extra[new], how='left')
    try:
        from tradinglib import market_context as mc
        if mc.references_context(buy, sell):
            base = mc.attach_context(base, (buy, sell), symbol=chart.symbol)
    except Exception as e:
        logger.debug('market breadth for the test formula not joined: %s', e)
    return base


def _formula_errors(frame: pd.DataFrame, buy: str, sell: str) -> str:
    from tradinglib import tools
    cols = list(frame.columns) + [c.lower() for c in ('Open', 'High', 'Low', 'Close', 'Volume')]
    found = {'buy': tools.formula_problems(buy, cols, 'buy'),
             'sell': tools.formula_problems(sell, cols, 'sell')}
    return ' | '.join(f"{t('cbt.' + side)}: {tools.describe_formula_problems(p)}"
                      for side, p in found.items() if p)


def _run_test(chart, buy: str, sell: str, fill: str, fee: float) -> dict:
    from tradinglib.indicator import indicator
    frame = _with_columns_for(chart, buy, sell)
    err = _formula_errors(frame, buy, sell)
    if err:
        return {'error': err}
    marked = indicator.buy_sell(frame, buy_query=buy, sell_query=sell,
                                signal_window=_signal_window(chart))
    marked = marked.reindex(frame.index)
    res = cb.summary(marked, fill=fill, fee_pct=fee)
    res['frame'] = marked
    return res


def _fmt(v, kind='pct'):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return '∞' if v == float('inf') else '–'
    if kind == 'pct':
        return f'{v:+.1f} %'
    if kind == 'share':
        return f'{v:.0f} %'
    if kind == 'pf':
        return f'{v:.2f}'
    if kind == 'bars':
        return f'{v:.1f}'
    return str(v)


def _table(chart_res: dict, test_res: dict | None) -> pd.DataFrame:
    rows = [('total_return', 'pct'), ('max_drawdown', 'pct'), ('n_trades', 'int'),
            ('win_rate', 'share'), ('profit_factor', 'pf'), ('avg_trade', 'pct'),
            ('avg_bars', 'bars'), ('exposure', 'share'), ('beats_random', 'share'),
            ('random_median', 'pct')]
    bh = {'total_return': chart_res['buy_hold_return'],
          'max_drawdown': chart_res['buy_hold_drawdown'], 'exposure': 100.0}
    data = {t('cbt.col_chart'): [], t('cbt.col_test'): [], t('cbt.col_bh'): []}
    for key, kind in rows:
        data[t('cbt.col_chart')].append(_fmt(chart_res[key], kind))
        data[t('cbt.col_test')].append(_fmt(test_res[key], kind) if test_res else '')
        data[t('cbt.col_bh')].append(_fmt(bh[key], kind) if key in bh else '')
    return pd.DataFrame(data, index=[t('cbt.row_' + k) for k, _ in rows])


def _equity_figure(chart_res: dict, test_res: dict | None) -> go.Figure:
    fig = go.Figure()
    bh = chart_res['buy_hold']
    fig.add_trace(go.Scatter(x=bh.index, y=(bh - 1) * 100, name=t('cbt.col_bh'),
                             line=dict(color='#8d9194', width=1.5)))
    fig.add_trace(go.Scatter(x=chart_res['equity'].index, y=(chart_res['equity'] - 1) * 100,
                             name=t('cbt.col_chart'), line=dict(color='#1f77b4', width=2)))
    if test_res:
        fig.add_trace(go.Scatter(x=test_res['equity'].index, y=(test_res['equity'] - 1) * 100,
                                 name=t('cbt.col_test'), line=dict(color='#ff7f0e', width=2)))
    fig.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10),
                      yaxis_title='%', legend=dict(orientation='h', y=1.12, x=0),
                      title=dict(text=t('cbt.equity_title'), font=dict(size=14)))
    return fig


def _trades_figure(frame: pd.DataFrame, trades: pd.DataFrame, title: str) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=frame.index, y=frame['Close'], name='Close',
                             line=dict(color='#444', width=1.2), showlegend=False))
    for _, tr in trades.iterrows():
        color = 'rgba(46,160,67,0.15)' if tr['return_pct'] > 0 else 'rgba(214,39,40,0.15)'
        # Plain strings: shapes keep raw values, and Timestamps do not serialise everywhere.
        fig.add_vrect(x0=str(tr['entry_date']), x1=str(tr['exit_date']), fillcolor=color,
                      line_width=0, layer='below')
    if len(trades):
        fig.add_trace(go.Scatter(x=trades['entry_date'], y=trades['entry_price'], mode='markers',
                                 marker=dict(symbol='triangle-up', size=10, color='#2ea043'),
                                 name=t('cbt.entry'), showlegend=False))
        closed = trades[~trades['open']]
        fig.add_trace(go.Scatter(x=closed['exit_date'], y=closed['exit_price'], mode='markers',
                                 marker=dict(symbol='triangle-down', size=10, color='#d62728'),
                                 name=t('cbt.exit'), showlegend=False))
    fig.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                      title=dict(text=title, font=dict(size=14)))
    return fig


def _trade_list(trades: pd.DataFrame) -> pd.DataFrame:
    stamps = pd.to_datetime(pd.concat([trades['entry_date'], trades['exit_date']]))
    intraday = bool(len(stamps)) and bool((stamps != stamps.dt.normalize()).any())
    fmt = '%Y-%m-%d %H:%M' if intraday else '%Y-%m-%d'
    out = pd.DataFrame({
        t('cbt.tl_entry'): pd.to_datetime(trades['entry_date']).dt.strftime(fmt),
        t('cbt.tl_entry_price'): trades['entry_price'].map(lambda v: f'{v:,.2f}'),
        t('cbt.tl_exit'): [t('cbt.tl_open') if o else pd.Timestamp(d).strftime(fmt)
                           for d, o in zip(trades['exit_date'], trades['open'])],
        t('cbt.tl_exit_price'): trades['exit_price'].map(lambda v: f'{v:,.2f}'),
        t('cbt.tl_bars'): trades['bars'].astype(int),
        t('cbt.tl_return'): trades['return_pct'].map(lambda v: f'{v:+.2f} %'),
    })
    return out.iloc[::-1].reset_index(drop=True)


def _day(ts) -> str:
    ts = pd.Timestamp(ts)
    return ts.strftime('%Y-%m-%d' if ts == ts.normalize() else '%Y-%m-%d %H:%M')


def _load_chart_formula(buy_key: str, sell_key: str, buy: str, sell: str) -> None:
    st.session_state[buy_key] = buy
    st.session_state[sell_key] = sell


def render(chart, sys_conf=None, is_admin: bool = False, strategy_finder: bool = False) -> None:
    """Draw the tab for ``chart`` (a tiny_chart with df, fd, buy/sell queries)."""
    df = getattr(chart, 'df', None)
    if df is None or df.empty or 'Close' not in df.columns:
        st.info(t('cbt.no_data'))
        return
    df = _chart_frame(chart)
    chart_buy = str(getattr(chart, 'buy_query', '') or '')
    chart_sell = str(getattr(chart, 'sell_query', '') or '')
    st.caption(t('cbt.intro'))

    buy_key, sell_key = '_cbt_buy', '_cbt_sell'
    if buy_key not in st.session_state:
        st.session_state[buy_key] = chart_buy
    if sell_key not in st.session_state:
        st.session_state[sell_key] = chart_sell

    with st.form('_cbt_form', border=False):
        c1, c2 = st.columns(2)
        buy = c1.text_area(t('cbt.buy_formula'), key=buy_key, height=90)
        sell = c2.text_area(t('cbt.sell_formula'), key=sell_key, height=90)
        c3, c4, c5 = st.columns([2, 1, 1])
        fill = c3.selectbox(t('cbt.fill'), cb.FILLS, key='_cbt_fill',
                            format_func=lambda f: t('cbt.fill_' + f), help=t('cbt.fill_help'))
        fee = c4.number_input(t('cbt.fee'), min_value=0.0, max_value=2.0, value=0.1,
                              step=0.05, format='%.2f', key='_cbt_fee')
        c5.write('')
        submitted = c5.form_submit_button(t('cbt.calc'), type='primary', use_container_width=True)

    from tradinglib import measured
    for note in measured.formula_notes(buy, sell):
        st.warning(note)

    b1, b2, b3 = st.columns(3)
    b1.button(t('cbt.load_chart'), on_click=_load_chart_formula,
              args=(buy_key, sell_key, chart_buy, chart_sell), use_container_width=True)

    key = _chart_key(chart)
    if submitted:
        with st.spinner(t('cbt.running')):
            try:
                res = _run_test(chart, buy.strip(), sell.strip(), fill, float(fee))
            except Exception as e:
                logger.exception('chart backtest failed')
                res = {'error': str(e)}
        st.session_state[_RESULT_KEY] = {'key': key, 'buy': buy.strip(), 'sell': sell.strip(),
                                         'fill': fill, 'fee': float(fee), 'res': res}

    stored = st.session_state.get(_RESULT_KEY)
    test_res = None
    if stored and stored['key'] == key and stored['fill'] == fill and stored['fee'] == float(fee):
        if 'error' in stored['res']:
            st.error(t('cbt.formula_error', error=stored['res']['error']))
        else:
            test_res = stored['res']
    elif stored:
        st.info(t('cbt.stale'))

    if test_res is not None:
        if b2.button(t('cbt.use_as_chart'), use_container_width=True,
                     help=t('cbt.use_as_chart_help')) and sys_conf is not None:
            sys_conf.set_value('buy_query', stored['buy'])
            sys_conf.set_value('sell_query', stored['sell'])
            st.session_state.pop(_RESULT_KEY, None)
            st.rerun()
        if is_admin and strategy_finder and b3.button(
                t('cbt.to_strategy_finder'), use_container_width=True,
                help=t('cbt.to_strategy_finder_help')) and sys_conf is not None:
            sys_conf.set_value('sf_buy_query', stored['buy'])
            sys_conf.set_value('sf_sell_query', stored['sell'])
            st.session_state['asset_sim_buy_assets'] = stored['buy']
            st.session_state['asset_sim_sell_assets'] = stored['sell']
            st.success(t('cbt.to_strategy_finder_done'))

    chart_res = cb.summary(df, fill=fill, fee_pct=float(fee))
    st.caption(t('cbt.period', start=_day(chart_res['start']), end=_day(chart_res['end']),
                 bars=chart_res['bars']))
    st.dataframe(_table(chart_res, test_res), use_container_width=True)
    if chart_res['n_trades'] and len(chart_res['random']):
        st.caption(t('cbt.random_note', runs=len(chart_res['random'])))

    st.plotly_chart(_equity_figure(chart_res, test_res), use_container_width=True,
                    key='_cbt_equity')
    if test_res is not None:
        st.plotly_chart(_trades_figure(test_res['frame'], test_res['trades'],
                                       t('cbt.trades_title_test')),
                        use_container_width=True, key='_cbt_trades')
    else:
        st.plotly_chart(_trades_figure(df, chart_res['trades'], t('cbt.trades_title_chart')),
                        use_container_width=True, key='_cbt_trades')

    shown = test_res if test_res is not None else chart_res
    with st.expander(t('cbt.trade_list', n=shown['n_trades'])):
        if shown['n_trades']:
            st.dataframe(_trade_list(shown['trades']), use_container_width=True, hide_index=True)
        else:
            st.write(t('cbt.no_trades'))

    with st.expander(t('cbt.limits_title')):
        st.markdown(t('cbt.limits_md'))
