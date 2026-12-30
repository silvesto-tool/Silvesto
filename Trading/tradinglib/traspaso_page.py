"""Section "Book a traspaso" in the tab "Add Trade" of the own-transactions page.

Source funds are the funds of the fund list that are held; the target is any
other fund of the list. The bank's confirmation gives the units redeemed, the
units subscribed and the amount; the app moves acquisition cost and dates of
the oldest units (see ``traspaso``).
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import streamlit as st

from tradinglib import depot, fund_list, traspaso as tr
from tradinglib.i18n import t

_MSG = '_traspaso_msg'


def _held_funds(trades: pd.DataFrame, funds: pd.DataFrame) -> dict:
    """{ticker: (shares, depot)} of the list's funds that are held today."""
    out = {}
    for tk in funds['ticker'].astype(str):
        have = tr.held(trades, tk)
        if have > tr.EPS:
            rows = trades[trades['ticker'].astype(str).str.upper() == tk.upper()]
            brokers = [depot.broker_key(b) for b in rows.get('broker', pd.Series(dtype=object))]
            out[tk] = (have, next((b for b in reversed(brokers) if b), ''))
    return out


def _bookings(trades: pd.DataFrame, db_path: str, db_name: str) -> None:
    bk = tr.bookings(trades)
    if bk.empty:
        return
    st.markdown(f"**{t('traspaso.list_header')}**")
    view = bk.assign(broker=bk['broker'].map(depot.broker_label))
    st.dataframe(view.drop(columns=['traspaso_id']), hide_index=True, use_container_width=True,
                 column_config={
                     'date_out':   st.column_config.DateColumn(t('traspaso.col_date_out'), format='DD.MM.YYYY'),
                     'date_in':    st.column_config.DateColumn(t('traspaso.col_date_in'), format='DD.MM.YYYY'),
                     'src':        st.column_config.TextColumn(t('traspaso.col_src')),
                     'dst':        st.column_config.TextColumn(t('traspaso.col_dst')),
                     'shares_out': st.column_config.NumberColumn(t('traspaso.col_shares_out'), format='%.4f'),
                     'shares_in':  st.column_config.NumberColumn(t('traspaso.col_shares_in'), format='%.4f'),
                     'amount':     st.column_config.NumberColumn(t('traspaso.col_amount'), format='%.2f'),
                     'cost_basis': st.column_config.NumberColumn(t('traspaso.col_cost'), format='%.2f'),
                     'lots':       st.column_config.NumberColumn(t('traspaso.col_lots'), format='%d'),
                     'broker':     st.column_config.TextColumn(t('own_trades.entry_depot')),
                 })
    labels = {r.traspaso_id: f'{r.date_out:%d.%m.%Y} {r.src} → {r.dst} ({r.amount:,.2f})'
              for r in bk.itertuples()}
    with st.expander(t('traspaso.delete_header')):
        tid = st.selectbox(t('traspaso.delete_pick'), list(labels), format_func=labels.get,
                           key='tr_delete_pick')
        sure = st.checkbox(t('traspaso.delete_confirm'), key='tr_delete_sure')
        if st.button(t('traspaso.delete_button'), key='tr_delete_btn', disabled=not sure):
            n = tr.delete(tid, db_path, db_name)
            st.session_state[_MSG] = ('success', t('traspaso.deleted', n=n))
            st.session_state.pop('tr_delete_sure', None)
            st.rerun()


def render(region=st, db_path: str = 'database', db_name: str = 'trades.db',
           system_currency: str = 'EUR') -> None:
    r = region
    r.markdown(f"### {t('traspaso.header')}")
    r.caption(t('traspaso.intro'))
    msg = st.session_state.pop(_MSG, None)
    if msg:
        getattr(r, msg[0])(msg[1])
    trades = tr.load_trades(db_path, db_name)
    funds = fund_list.load(db_path)
    held = _held_funds(trades, funds) if not (trades.empty or funds.empty) else {}
    if not held:
        r.info(t('traspaso.no_source'))
        _bookings(trades, db_path, db_name)
        return
    meta = {str(f['ticker']).upper(): f for f in funds.to_dict('records')}

    def label(tk):
        f = meta.get(tk.upper(), {})
        return f"{f.get('name') or tk} ({tk})"

    src = r.selectbox(t('traspaso.src'), list(held), key='tr_src',
                      format_func=lambda tk: f'{label(tk)} – {held[tk][0]:,.4f} '
                                             f"{t('traspaso.units')}")
    targets = [tk for tk in meta if tk != src.upper()]
    if not targets:
        r.info(t('traspaso.no_target'))
        return
    dst = r.selectbox(t('traspaso.dst'), targets, key='tr_dst',
                      format_func=lambda tk: label(tk) + ('' if meta[tk].get('traspaso')
                                                          else f" – {t('traspaso.unconfirmed_short')}"))
    lots = tr.open_lots(trades, src)
    with r.expander(t('traspaso.lots_header', n=len(lots))):
        st.dataframe(pd.DataFrame(lots).rename(columns={
            'acq_date': t('traspaso.col_acq'), 'shares': t('traspaso.col_units'),
            'cost': t('traspaso.col_cost')}), hide_index=True, use_container_width=True)

    have, broker = held[src]
    with r.form(f'tr_form_{src}', clear_on_submit=False):
        c1, c2 = st.columns(2)
        d_out = c1.date_input(t('traspaso.date_out'), value=dt.date.today(), format='DD.MM.YYYY')
        d_in = c2.date_input(t('traspaso.date_in'), value=dt.date.today(), format='DD.MM.YYYY',
                             help=t('traspaso.date_in_help'))
        c3, c4, c5 = st.columns(3)
        sh_out = c3.number_input(t('traspaso.shares_out'), min_value=0.0, value=float(round(have, 6)),
                                 step=1.0, format='%.6f', help=t('traspaso.shares_out_help'))
        amount = c4.number_input(t('traspaso.amount', currency=system_currency), min_value=0.0,
                                 step=100.0, format='%.2f')
        sh_in = c5.number_input(t('traspaso.shares_in'), min_value=0.0, step=1.0, format='%.6f')
        go = st.form_submit_button(t('traspaso.submit'), type='primary')
    if not go:
        _bookings(trades, db_path, db_name)
        return
    try:
        rows = tr.plan(trades, src=src, dst=dst, shares_out=sh_out, shares_in=sh_in, amount=amount,
                       date_out=d_out, date_in=d_in, broker=broker, src_meta=meta.get(src.upper()),
                       dst_meta=meta.get(dst.upper()),
                       currency=meta.get(dst.upper(), {}).get('currency') or system_currency)
    except tr.TraspasoError as e:
        r.error(t(f'traspaso.err_{e.code}', **e.params))
        _bookings(trades, db_path, db_name)
        return
    tr.book(rows, db_path, db_name)
    cost = sum(x['cost_basis'] for x in rows[1:])
    text = t('traspaso.booked', src=src, dst=dst, amount=f'{amount:,.2f}', cost=f'{cost:,.2f}',
             lots=len(rows) - 1, currency=system_currency)
    if not meta.get(dst.upper(), {}).get('traspaso'):
        text += ' ' + t('traspaso.unconfirmed')
    st.session_state[_MSG] = ('success', text)
    st.rerun()
