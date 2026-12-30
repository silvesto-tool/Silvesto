"""Tab "Funds" on the own-transactions page: the fund list with prices and key figures.

Funds are added by ISIN (``fund_list.find`` picks the Yahoo listing with prices),
the user maintains TER, tracked index, traspaso flag and a note, and the prices
come from the group FUNDS (button here, daily scheduler job in the full plan).
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from tradinglib import data_jobs, fund_list as fl, run_dialog
from tradinglib.i18n import t

_VER = '_fund_editor_ver'
_MSG = '_fund_saved_msg'


def _bump() -> None:
    """New editor key: its stored edits belong to the old rows."""
    st.session_state[_VER] = st.session_state.get(_VER, 0) + 1


def _add_form(db_path: str) -> None:
    with st.form('fund_add_form', clear_on_submit=True):
        text = st.text_area(t('funds.isin_input'), placeholder='ES0138792033\nIE00B03HD191',
                            height=100, help=t('funds.isin_help'))
        go = st.form_submit_button(t('funds.add'), type='primary')
    if not go:
        return
    valid, rejected = fl.parse_isins(text)
    if rejected:
        st.warning(t('funds.isin_invalid', items=', '.join(rejected)))
    if not valid:
        if not rejected:
            st.warning(t('funds.isin_none'))
        return
    found, missing, added = [], [], []
    with st.spinner(t('funds.searching')):
        for isin in valid:
            rec = fl.find(isin)
            if rec:
                fl.add(rec, db_path)
                added.append(rec['ticker'])
                found.append(f"{rec['ticker']} ({rec['name'] or isin})")
            else:
                missing.append(isin)
    if found:
        st.success(t('funds.added', n=len(found), items='; '.join(found)))
        with st.spinner(t('funds.loading_details')):
            res = fl.fetch_details(added, db_path)
        st.caption(t('funds.details_loaded', info=res['info'], prices=res['prices']))
        if res['info_failed']:
            st.warning(t('funds.details_failed', n=res['info_failed']))
        short = fl.short_history(added, db_path)
        if short:
            st.warning(t('funds.no_history', items=', '.join(short)))
        _bump()
    if missing:
        st.warning(t('funds.not_found', items=', '.join(missing)))


def table_frame(funds: pd.DataFrame, db_path: str = 'database') -> pd.DataFrame:
    """Rows of the editor: stored fields plus key figures from the local prices."""
    rows = []
    for r in funds.itertuples(index=False):
        k = fl.stats(r.ticker, db_path)
        rows.append({
            'remove': False,
            'chart': f'/asset?symbol={r.ticker}&details=True',
            'isin': r.isin, 'name': r.name or '', 'ticker': r.ticker,
            'currency': r.currency or '',
            'ter': None if pd.isna(r.ter) else float(r.ter),
            'benchmark': r.benchmark or '',
            'traspaso': bool(r.traspaso) if not pd.isna(r.traspaso) else False,
            'note': r.note or '',
            'price': k['price'], 'price_date': k['price_date'], 'since': k['since'],
            'ret_1y': k['ret_1y'], 'ret_3y_pa': k['ret_3y_pa'],
        })
    df = pd.DataFrame(rows)
    for c in ('ter', 'price', 'ret_1y', 'ret_3y_pa'):
        df[c] = pd.to_numeric(df[c], errors='coerce').astype('float64')
    return df


def _table(funds: pd.DataFrame, db_path: str) -> None:
    df = table_frame(funds, db_path)
    if df['price'].isna().any():
        st.info(t('funds.no_prices'))
    cfg = {
        'remove':     st.column_config.CheckboxColumn(t('funds.col_remove'), width='small'),
        'chart':      st.column_config.LinkColumn(t('funds.col_chart'), display_text=t('funds.col_chart_open'),
                                                  width='small'),
        'isin':       st.column_config.TextColumn('ISIN'),
        'name':       st.column_config.TextColumn(t('funds.col_name'), width='large'),
        'ticker':     st.column_config.TextColumn(t('funds.col_ticker')),
        'currency':   st.column_config.TextColumn(t('funds.col_currency'), width='small'),
        'ter':        st.column_config.NumberColumn(t('funds.col_ter'), format='%.2f', min_value=0.0,
                                                    max_value=10.0, step=0.01, help=t('funds.col_ter_help')),
        'benchmark':  st.column_config.TextColumn(t('funds.col_benchmark')),
        'traspaso':   st.column_config.CheckboxColumn(t('funds.col_traspaso'), help=t('funds.col_traspaso_help')),
        'note':       st.column_config.TextColumn(t('funds.col_note')),
        'price':      st.column_config.NumberColumn(t('funds.col_price'), format='%.4f'),
        'price_date': st.column_config.DateColumn(t('funds.col_price_date'), format='DD.MM.YYYY'),
        'since':      st.column_config.DateColumn(t('funds.col_since'), format='DD.MM.YYYY'),
        'ret_1y':     st.column_config.NumberColumn(t('funds.col_ret_1y'), format='%.1f'),
        'ret_3y_pa':  st.column_config.NumberColumn(t('funds.col_ret_3y'), format='%.1f'),
    }
    locked = ['chart', 'isin', 'ticker', 'currency', 'price', 'price_date', 'since', 'ret_1y', 'ret_3y_pa']
    with st.form('fund_table_form'):
        edited = st.data_editor(df, column_config=cfg, disabled=locked, hide_index=True,
                                use_container_width=True, num_rows='fixed',
                                key=f'fund_editor_{st.session_state.get(_VER, 0)}')
        save = st.form_submit_button(t('funds.save'))
    if save:
        drop = edited.loc[edited['remove'].astype(bool), 'isin'].tolist()
        keep = edited[~edited['isin'].isin(drop)]
        changed = fl.update(keep.to_dict('records'), db_path)
        removed = fl.remove(drop, db_path)
        st.session_state[_MSG] = t('funds.saved', n=changed, removed=removed)
        _bump()
        st.rerun()


def render(db_path: str = 'database', username: str = '') -> None:
    st.markdown(f"### {t('funds.header')}")
    st.caption(t('funds.intro'))
    msg = st.session_state.pop(_MSG, None)
    if msg:
        st.success(msg)
    _add_form(db_path)
    funds = fl.load(db_path)
    if funds.empty:
        st.info(t('funds.empty'))
        return
    _table(funds, db_path)
    short = fl.short_history(funds['ticker'].astype(str).tolist(), db_path)
    if short:
        st.caption(t('funds.short_history', items=', '.join(short), n=fl.SHORT_HISTORY_DAYS))
    run_dialog.offer(data_jobs.fund_prices(), label=t('funds.load_prices'), key='fund_prices')
    st.caption(t('funds.prices_note'))
