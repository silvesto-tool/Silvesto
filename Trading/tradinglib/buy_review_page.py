"""Own Transactions, tab "My buys": every buy lot against its index over the same days."""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tradinglib import buy_review as br
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

AHEAD, BEHIND = '#2a78d6', '#eb6834'      # diverging poles, never status colours


@st.cache_data(ttl=3600, show_spinner=False)
def _run(trades_path: str, db_path: str, day: str) -> pd.DataFrame:
    return br.run(trades_path, db_path, today=day)


@st.cache_data(ttl=3600, show_spinner=False)
def _suggest(trades_path: str, db_path: str, day: str, username: str) -> pd.DataFrame:
    """Suggested buy source per lot: strategy signals, trading tips, recorded tranches."""
    lots = br.fifo_lots(br.load_trades(trades_path))
    if lots.empty:
        return pd.DataFrame()
    years = range(lots['buy_date'].min().year, pd.Timestamp(day).year + 1)
    return br.suggest(lots, br.load_signals(db_path, years), br.load_tips(db_path),
                      br.plan_days(username))


def _source_label(src: str) -> str:
    return t(f'br.src_{src}') if src else t('br.src_unknown')


def _reasons_section(res: pd.DataFrame, path: str, system_currency: str) -> None:
    """Results per buy source, the gap to the strategy trade, and the editor."""
    num = st.column_config.NumberColumn
    st.markdown(f"#### {t('br.by_source')}")
    st.caption(t('br.by_source_caption'))
    src = br.by_source(res)
    if not src.empty:
        st.dataframe(pd.DataFrame({
            'source': [_source_label(x) for x in src['source']], 'n': src['n'],
            'invested': src['invested'], 'own': src['own'] * 100, 'index': src['index'] * 100,
            'diff': src['diff'] * 100, 'ahead': src['ahead'] * 100}),
            hide_index=True, use_container_width=True, column_config={
                'source': st.column_config.TextColumn(t('br.col_source')),
                'n': num(t('br.col_n'), format='%d'),
                'invested': num(t('br.col_invested'), format='%.0f'),
                'own': num(t('br.col_own'), format='%+.1f %%'),
                'index': num(t('br.col_index'), format='%+.1f %%'),
                'diff': num(t('br.col_diff'), format='%+.1f pp'),
                'ahead': num(t('br.col_ahead'), format='%.0f %%')})
        unknown = int((res['source'] == '').sum())
        if unknown:
            st.caption(t('br.unknown_hint', n=unknown))
    adh = br.adherence(res)
    if adh:
        st.markdown(f"#### {t('br.adherence')}")
        c = st.columns(3)
        c[0].metric(t('br.adh_own'), _pct(adh['own']))
        c[1].metric(t('br.adh_system'), _pct(adh['system']), help=t('br.adh_system_help'))
        c[2].metric(t('br.adh_gap'), f"{adh['gap'] * 100:+.1f} pp",
                    help=t('br.adh_gap_help', money=f"{adh['gap_money']:+,.0f} {system_currency}"))
        st.caption(t('br.adh_caption', n=adh['n'], better=adh['better']))

    with st.expander(t('br.edit'), expanded=bool((res['source'] == '').any())):
        st.caption(t('br.edit_caption'))
        lots = res.drop_duplicates('buy_key').sort_values('buy_date', ascending=False)
        opts = [''] + list(br.SOURCES)
        frame = pd.DataFrame({
            'key': lots['buy_key'], 'buy': lots['buy_date'].dt.date, 'name': lots['name'],
            'source': lots['source'], 'auto': lots['auto'], 'strategy': lots['strategy'],
            'note': lots['note']}).reset_index(drop=True)
        with st.form('br_reasons'):
            edited = st.data_editor(
                frame, hide_index=True, use_container_width=True, key='br_reason_editor',
                disabled=['key', 'buy', 'name', 'auto', 'strategy'],
                column_order=['buy', 'name', 'source', 'auto', 'strategy', 'note'],
                column_config={
                    'buy': st.column_config.DateColumn(t('br.col_buy')),
                    'name': st.column_config.TextColumn(t('br.col_name')),
                    'source': st.column_config.SelectboxColumn(
                        t('br.col_source'), options=opts, format_func=_source_label),
                    'auto': st.column_config.CheckboxColumn(t('br.col_auto'),
                                                            help=t('br.col_auto_help')),
                    'strategy': st.column_config.TextColumn(t('br.col_strategy')),
                    'note': st.column_config.TextColumn(t('br.col_note'), max_chars=200)})
            if st.form_submit_button(t('br.save')):
                changes = {}
                for old, new in zip(frame.itertuples(index=False), edited.itertuples(index=False)):
                    src_changed = (new.source or '') != (old.source or '') or (old.auto and new.source)
                    if src_changed or (new.note or '') != (old.note or ''):
                        changes[old.key] = {'source': new.source or '', 'note': new.note or ''}
                try:
                    n = br.save_reasons(path, changes)
                except Exception as exc:
                    logger.warning('buy review: saving reasons failed', exc_info=True)
                    st.error(t('br.save_error', err=exc))
                else:
                    # fresh editor on the saved values; the message survives the rerun
                    st.session_state.pop('br_reason_editor', None)
                    st.session_state['_br_saved'] = n
                    st.rerun()
        if '_br_saved' in st.session_state:
            st.success(t('br.saved', n=st.session_state.pop('_br_saved')))


def _pct(x) -> str:
    return '' if x is None or pd.isna(x) else f'{x * 100:+.1f} %'


def _band_label(lo: float, hi: float) -> str:
    """Bin (lo, hi] in % relative to the 52-week high -> "more than 40 % below" etc."""
    if lo <= -100:
        return t('br.band_deep', pct=f'{-hi:.0f}')
    if hi >= 0:
        return t('br.band_near', pct=f'{-lo:.0f}')
    return t('br.band', lo=f'{-hi:.0f}', hi=f'{-lo:.0f}')


def _bar_chart(pos: pd.DataFrame) -> go.Figure:
    d = pos.sort_values('diff')
    y = d['diff'] * 100
    fig = go.Figure(go.Bar(
        x=y, y=d['name'], orientation='h',
        marker_color=np.where(y >= 0, AHEAD, BEHIND),
        customdata=np.c_[d['own'] * 100, d['index'] * 100, d['invested']],
        hovertemplate=('%{y}<br>' + t('br.col_diff') + ' %{x:+.1f} pp<br>'
                       + t('br.col_own') + ' %{customdata[0]:+.1f} %<br>'
                       + t('br.col_index') + ' %{customdata[1]:+.1f} %<br>'
                       + t('br.col_invested') + ' %{customdata[2]:,.0f}<extra></extra>')))
    fig.update_layout(height=max(260, 22 * len(d) + 60), margin=dict(l=10, r=10, t=10, b=30),
                      xaxis=dict(title=t('br.axis_diff'), ticksuffix=' pp', zeroline=True,
                                 zerolinecolor='#8a8984', gridcolor='rgba(128,128,128,0.15)'),
                      yaxis=dict(automargin=True), showlegend=False, bargap=0.35)
    return fig


def render(username: str = '', db_path: str = 'database', system_currency: str = 'EUR') -> None:
    st.markdown(f"### {t('br.title')}")
    st.caption(t('br.caption'))
    try:
        from tradinglib import depot
        path = depot.db_file(username, db_path=db_path)
        day = pd.Timestamp.today().strftime('%Y-%m-%d')
        with st.spinner(t('br.loading')):
            res = _run(path, db_path, day)
            # Signals and tips belong to the admins' strategies: no suggestions in a
            # user's own sample depot.
            sug = None if depot.uses_own_db(username) else _suggest(path, db_path, day, username)
        if not res.empty:
            res = br.with_reasons(res, br.load_reasons(path), sug)
    except Exception as exc:
        logger.warning('buy review failed', exc_info=True)
        st.error(t('br.error', err=exc))
        return
    s = br.summary(res) if not res.empty else {}
    if not s:
        st.info(t('br.empty'))
        return

    c = st.columns(4)
    c[0].metric(t('br.m_own'), _pct(s['own']), help=t('br.m_own_help'))
    c[1].metric(t('br.m_index'), _pct(s['index']), help=t('br.m_index_help'))
    c[2].metric(t('br.m_gap'), f"{(s['own'] - s['index']) * 100:+.1f} pp",
                help=t('br.m_gap_help', money=f"{s['gap_money']:+,.0f} {system_currency}"))
    c[3].metric(t('br.m_ahead'), f"{s['ahead_n']} / {s['n']}",
                help=t('br.m_ahead_help', pct=f"{s['ahead_money'] * 100:.0f}"))
    st.caption(t('br.summary', n=s['n'], invested=f"{s['invested']:,.0f}", cur=system_currency,
                 median=f"{s['median_diff'] * 100:+.1f}"))
    if s['missing']:
        st.caption(t('br.missing', n=s['missing']))

    _reasons_section(res, path, system_currency)

    pos = br.by_position(res)
    st.markdown(f"#### {t('br.by_position')}")
    st.plotly_chart(_bar_chart(pos), use_container_width=True, key='br_bars')
    num = st.column_config.NumberColumn
    cfg_pct = dict(format='%+.1f %%')
    st.dataframe(pos.assign(own=pos['own'] * 100, index=pos['index'] * 100, diff=pos['diff'] * 100)
                 .sort_values('diff', ascending=False),
                 hide_index=True, use_container_width=True, column_config={
                     'ticker': st.column_config.TextColumn(t('br.col_ticker')),
                     'name': st.column_config.TextColumn(t('br.col_name')),
                     'invested': num(t('br.col_invested'), format='%.0f'),
                     'own': num(t('br.col_own'), **cfg_pct),
                     'index': num(t('br.col_index'), **cfg_pct),
                     'diff': num(t('br.col_diff'), format='%+.1f pp')})

    st.markdown(f"#### {t('br.by_drawdown')}")
    st.caption(t('br.by_drawdown_caption'))
    dd = br.by_drawdown(res)
    if not dd.empty:
        dd = pd.DataFrame({'band': [_band_label(r.lo, r.hi) for r in dd.itertuples()],
                           'n': dd['n'], 'mean': dd['mean'] * 100, 'median': dd['median'] * 100})
        st.dataframe(dd, hide_index=True, use_container_width=True, column_config={
            'band': st.column_config.TextColumn(t('br.col_band')),
            'n': num(t('br.col_n'), format='%d'),
            'mean': num(t('br.col_mean'), format='%+.1f pp'),
            'median': num(t('br.col_median'), format='%+.1f pp')})
        if s['n'] < 100:
            st.caption(t('br.small_sample', n=s['n']))

    with st.expander(t('br.lots')):
        lots = res.sort_values('buy_date', ascending=False)
        st.dataframe(pd.DataFrame({
            'name': lots['name'], 'buy': lots['buy_date'].dt.date,
            'sold': lots['sell_date'].dt.date.where(lots['sell_date'].notna(), None),
            'invested': lots['invested'], 'own': lots['own'] * 100, 'bench': lots['bench'],
            'index': lots['index'] * 100, 'diff': lots['diff'] * 100,
            'below': lots['below_high'] * 100, 'days': lots['days']}),
            hide_index=True, use_container_width=True, column_config={
                'name': st.column_config.TextColumn(t('br.col_name')),
                'buy': st.column_config.DateColumn(t('br.col_buy')),
                'sold': st.column_config.DateColumn(t('br.col_sold')),
                'invested': num(t('br.col_invested'), format='%.0f'),
                'own': num(t('br.col_own'), **cfg_pct),
                'bench': st.column_config.TextColumn(t('br.col_bench')),
                'index': num(t('br.col_index'), **cfg_pct),
                'diff': num(t('br.col_diff'), format='%+.1f pp'),
                'below': num(t('br.col_below'), format='%.0f %%', help=t('br.col_below_help')),
                'days': num(t('br.col_days'), format='%d')})

    with st.expander(t('br.how')):
        st.markdown(t('br.how_md'))
    st.caption(t('br.note'))
