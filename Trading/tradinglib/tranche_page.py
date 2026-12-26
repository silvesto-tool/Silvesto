"""Tab 'Invest in tranches' of the asset allocation page: plan, today's step, backtest.

The figures come from :mod:`tradinglib.tranche_plan`; this module only renders. The plan is
stored by a button, never by an on_change callback.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import streamlit as st

import tradinglib.tranche_plan as tp
from tradinglib.i18n import t

NAMES = {'^SPX': 'S&P 500', '^GDAXI': 'DAX', '^STOXX50E': 'Euro Stoxx 50', '^NDX': 'Nasdaq 100',
         '^FTSE': 'FTSE 100', '^N225': 'Nikkei 225'}
EPISODES = ('1987-08', '2000-03', '2007-10', '2008-06', '2020-02', '2021-12')
CLASSES = ('stocks', 'bonds', 'commodities')


def _num(x, digits: int = 0, sign: bool = False) -> str:
    if x is None or pd.isna(x):
        return '–'
    s = f'{x:{"+" if sign else ""},.{digits}f}'
    return s.translate(str.maketrans(',.', '.,')) if t('al.decimal') == ',' else s


def _day(d) -> str:
    return d.strftime('%d.%m.%Y') if d else '–'


@st.cache_data(ttl=600, show_spinner=False)
def _frame(ticker: str, db_path: str, cash_rate: float, day: str) -> pd.DataFrame:
    close = tp.load_index(ticker, db_path)
    return tp.frame(close, tp.DIVIDENDS.get(ticker, 0.0), cash_rate) if len(close) else pd.DataFrame()


@st.cache_data(ttl=600, show_spinner=False)
def _backtest(ticker: str, db_path: str, plan_key: tuple, day: str) -> pd.DataFrame:
    months, cash_rate, crash, levels, bear_end = plan_key
    f = _frame(ticker, db_path, cash_rate, day)
    plan = {'months': months, 'crash': crash, 'levels': [list(x) for x in levels], 'bear_end': bear_end}
    return tp.backtest(f, plan) if len(f) else pd.DataFrame()


def today_step(username: str, db_path: str) -> tuple[dict, dict | None]:
    """The stored plan and, when it runs, today's state (for the buy list of the candidates)."""
    plan = tp.settings(username)
    if not plan['active']:
        return plan, None
    f = _frame(plan['index'], db_path, plan['cash_rate'], dt.date.today().isoformat())
    return plan, tp.status(plan, f if len(f) else None)


def render(username: str, db_path: str, currency: str, want: dict, amount: float) -> None:
    st.caption(t('tr.intro'))
    plan = tp.settings(username)
    _form(plan, username, db_path, currency, amount, want)
    plan = tp.settings(username)
    day = dt.date.today().isoformat()
    f = _frame(plan['index'], db_path, plan['cash_rate'], day)
    if f.empty:
        st.info(t('tr.no_index', index=NAMES.get(plan['index'], plan['index'])))
        return
    if plan['active'] and plan['total'] > 0:
        _today(plan, username, db_path, f, currency, want)
    _history(plan, db_path, day)
    with st.expander(t('tr.method_head')):
        st.markdown(t('tr.method_md'))


def _stocks_share(want: dict) -> float:
    return float(want.get('stocks', 0.0)) / 100


def _targets(username: str, db_path: str, currency: str, base: float) -> dict:
    import tradinglib.asset_allocation_page as aap
    with st.spinner(t('tr.buy_loading')):
        return aap.stock_targets(username, db_path, currency, base)


def _form(plan: dict, username: str, db_path: str, currency: str, amount: float, want: dict) -> None:
    with st.form('tr_form'):
        c = st.columns(4)
        total = c[0].number_input(t('tr.total', cur=currency), 0.0, 1e9,
                                  float(plan['total'] or amount), step=1000.0, format='%.0f', help=t('tr.total_help'))
        months = c[1].number_input(t('tr.months'), tp.MONTHS[0], tp.MONTHS[1], int(plan['months']),
                                   help=t('tr.months_help'))
        start = c[2].date_input(t('tr.start'), dt.date.fromisoformat(plan['start']) if plan['start'] else dt.date.today(),
                                format='DD.MM.YYYY', help=t('tr.start_help'))
        index = c[3].selectbox(t('tr.index'), tp.INDICES, tp.INDICES.index(plan['index']),
                               format_func=lambda k: NAMES.get(k, k), help=t('tr.index_help'))
        c = st.columns(4)
        cash_rate = c[0].number_input(t('tr.cash_rate'), -2.0, 20.0, float(plan['cash_rate']), step=0.25,
                                      format='%.2f', help=t('tr.cash_rate_help'))
        crash = c[1].checkbox(t('tr.crash'), plan['crash'], help=t('tr.crash_help'))
        bear_end = c[1].checkbox(t('tr.bear_end'), plan['bear_end'], help=t('tr.bear_end_help'))
        levels = []
        for k, (drop, share) in enumerate((plan['levels'] + [list(x) for x in tp.LEVELS])[:2]):
            levels.append([c[2].number_input(t('tr.level_drop', n=k + 1), 1.0, 90.0, float(drop), step=1.0,
                                             format='%.0f', key=f'tr_drop_{k}'),
                           c[3].number_input(t('tr.level_share', n=k + 1), 1.0, 100.0, float(share), step=5.0,
                                             format='%.0f', key=f'tr_share_{k}')])
        selection = st.radio(t('tr.selection'), tp.SELECTIONS, tp.SELECTIONS.index(plan['selection']),
                             format_func=lambda k: t(f'tr.sel_{k}'), horizontal=True, help=t('tr.selection_help'))
        if st.form_submit_button(t('tr.save'), type='primary'):
            new = {**plan, 'active': True, 'total': total, 'months': months, 'start': start.isoformat(),
                   'index': index, 'cash_rate': cash_rate, 'crash': crash, 'bear_end': bear_end, 'levels': levels,
                   'selection': selection}
            if selection == 'frozen' and (not plan['frozen'] or plan['selection'] != 'frozen'):
                new['frozen'] = tp.freeze(_targets(username, db_path, currency, total * _stocks_share(want)))
            tp.save_settings(username, new)
            st.rerun()


def _reason(state: dict) -> str:
    r = state['reason']
    if r.startswith('crash'):
        return t('tr.reason_crash', drop=r[5:])
    return t(f'tr.reason_{r}')


def _today(plan: dict, username: str, db_path: str, f: pd.DataFrame, currency: str, want: dict) -> None:
    state = tp.status(plan, f)
    st.subheader(t('tr.today_head'))
    c = st.columns(4)
    c[0].metric(t('tr.m_month'), f"{state['month']} / {state['months']}")
    c[1].metric(t('tr.m_invested', cur=currency), _num(state['invested']))
    c[2].metric(t('tr.m_rest', cur=currency), _num(state['rest']))
    c[3].metric(t('tr.m_due', cur=currency), _num(state['due']))
    st.markdown(_reason(state))
    name = NAMES.get(plan['index'], plan['index'])
    if pd.notna(state['drop']):
        parts = [t('tr.level_state', drop=_num(d), day=_day(state['levels'].get(d)))
                 if state['levels'].get(d) else t('tr.level_open', drop=_num(d)) for d, _ in plan['levels']]
        st.caption(t('tr.market_line', index=name, move=_num(state['drop'], 1, sign=True),
                     level=_num(state['start_level'], 2), day=_day(state['last_day']))
                   + (' ' + ' · '.join(parts) if plan['crash'] else ''))
    hint = tp.rest_hint(f)
    b = st.columns(4)
    if b[0].button(t('tr.record_due', amount=_num(state['due']), cur=currency), type='primary',
                   disabled=state['due'] <= 0, key='tr_rec'):
        kind = 'tranche' if state['reason'] == 'tranche' else ('bear' if state['reason'] == 'bear' else 'crash')
        tp.save_settings(username, tp.record(plan, state['due'], kind))
        st.rerun()
    if b[1].button(t('tr.record_rest', amount=_num(state['rest']), cur=currency),
                   type='primary' if hint['state'] == 'ended' else 'secondary', disabled=state['rest'] <= 0,
                   key='tr_rest', help=t('tr.record_rest_help')):
        tp.save_settings(username, tp.record(plan, state['rest'], 'manual'))
        st.rerun()
    if b[2].button(t('tr.undo'), disabled=not plan['done'], key='tr_undo'):
        tp.save_settings(username, {**plan, 'done': plan['done'][:-1]})
        st.rerun()
    if b[3].button(t('tr.stop'), key='tr_stop', help=t('tr.stop_help')):
        tp.save_settings(username, {**plan, 'active': False})
        st.rerun()
    st.caption(_hint_text(hint, name))
    _buy_list(plan, state, username, db_path, currency, want)
    _tables(plan, state, currency)


def _buy_list(plan: dict, state: dict, username: str, db_path: str, currency: str, want: dict) -> None:
    """Purchases per stock for the stock part of the amount due, plus the fund budgets."""
    if state['due'] <= 0 or sum(want.get(k, 0) for k in CLASSES) <= 0:
        return
    st.markdown(f"**{t('tr.buy_head')}**")
    money = state['due'] * _stocks_share(want)
    if plan['selection'] == 'frozen':
        fz = plan['frozen']
        if fz:
            st.caption(t('tr.frozen_line', day=_day(dt.date.fromisoformat(fz['day'])) if fz['day'] else '–',
                         n=len(fz['weights'])))
        else:
            st.warning(t('tr.frozen_missing'))
        if st.button(t('tr.refreeze'), key='tr_refreeze', help=t('tr.refreeze_help')):
            fz = tp.freeze(_targets(username, db_path, currency, plan['total'] * _stocks_share(want)))
            tp.save_settings(username, {**plan, 'frozen': fz})
            st.rerun()
    if money > 0:
        targets = _targets(username, db_path, currency, plan['total'] * _stocks_share(want))
        book = tp.stock_buys(plan, targets, money)
        buys = book[book['buy'] > 0] if len(book) else book
        if buys.empty:
            st.info(t('tr.buy_none'))
        else:
            st.dataframe(pd.DataFrame({
                'name': buys['name'], 'ticker': buys.index, 'now': buys['now'], 'buy': buys['buy'],
                'price': buys['price'], 'shares': buys['shares'], 'value': buys['value'],
                'action': [t(f'tr.act_{a}') for a in buys['action']]}),
                hide_index=True, width='stretch', column_config={
                    'name': t('tr.col_name'), 'ticker': t('tr.col_ticker'),
                    'now': st.column_config.NumberColumn(t('tr.col_now', cur=currency), format='%.0f'),
                    'buy': st.column_config.NumberColumn(t('tr.col_buy', cur=currency), format='%.0f'),
                    'price': st.column_config.NumberColumn(t('tr.col_price', cur=currency), format='%.2f'),
                    'shares': st.column_config.NumberColumn(t('tr.col_shares'), format='%d'),
                    'value': st.column_config.NumberColumn(t('tr.col_value', cur=currency), format='%.0f'),
                    'action': t('tr.col_action')})
            st.caption(t('tr.buy_note', money=_num(money), cur=currency, n=len(buys),
                         listed=int((book['weight'] > 0).sum()), rest=_num(book.attrs.get('rest', 0.0)),
                         min=_num(targets.get('min_buy', 0.0))))
    funds = {k: state['due'] * want.get(k, 0) / 100 for k in ('bonds', 'commodities')}
    if any(v > 0 for v in funds.values()):
        st.caption(t('tr.fund_split', cur=currency, **{k: _num(v) for k, v in funds.items()}))


def _hint_text(hint: dict, name: str) -> str:
    high = _num(abs(hint['from_high']), 0) if pd.notna(hint['from_high']) else '–'
    if hint['state'] == 'ended':
        return t('tr.hint_ended', index=name, high=high, day=_day(hint['since']))
    if hint['state'] == 'bear':
        return t('tr.hint_bear', index=name, high=high, sma=_num(hint['to_sma'], 1, sign=True))
    return t('tr.hint_none', index=name, high=high, sma=_num(hint['to_sma'], 1, sign=True),
             drop=_num(tp.BEAR_DROP * 100, 0))


def _tables(plan: dict, state: dict, currency: str) -> None:
    sch = tp.schedule(plan)
    done = sum(1 for d in plan['done'] if d['kind'] == 'tranche')
    status = []
    for m in sch['month']:
        if state['rest'] <= 0.005 or m <= done:
            status.append(t('tr.st_done'))
        elif m <= done + state['due_tranches']:
            status.append(t('tr.st_due'))
        else:
            status.append(t('tr.st_open'))
    c1, c2 = st.columns(2)
    c1.markdown(f"**{t('tr.schedule_head')}**")
    c1.dataframe(pd.DataFrame({'month': sch['month'], 'date': [_day(d) for d in sch['date']],
                               'amount': sch['amount'], 'status': status}),
                 hide_index=True, width='stretch', column_config={
                     'month': t('tr.col_month'), 'date': t('tr.col_date'),
                     'amount': st.column_config.NumberColumn(t('tr.col_amount', cur=currency), format='%.0f'),
                     'status': t('tr.col_status')})
    c1.caption(t('tr.schedule_note'))
    c2.markdown(f"**{t('tr.done_head')}**")
    if plan['done']:
        c2.dataframe(pd.DataFrame({'date': [_day(dt.date.fromisoformat(d['date'])) for d in plan['done']],
                                   'kind': [t(f"tr.kind_{d['kind']}") for d in plan['done']],
                                   'amount': [d['amount'] for d in plan['done']]}),
                     hide_index=True, width='stretch', column_config={
                         'date': t('tr.col_date'), 'kind': t('tr.col_kind'),
                         'amount': st.column_config.NumberColumn(t('tr.col_amount', cur=currency), format='%.0f')})
    else:
        c2.caption(t('tr.done_none'))


def _history(plan: dict, db_path: str, day: str) -> None:
    """Backtest of the chosen settings on the chosen index, every start month."""
    st.subheader(t('tr.bt_head', index=NAMES.get(plan['index'], plan['index'])))
    key = (int(plan['months']), float(plan['cash_rate']), bool(plan['crash']),
           tuple(tuple(x) for x in plan['levels']), bool(plan['bear_end']))
    with st.spinner(t('tr.bt_running')):
        df = _backtest(plan['index'], db_path, key, day)
    if df.empty:
        st.info(t('tr.bt_none'))
        return
    sm = tp.summary(df)
    label = {'once': t('tr.v_once'), 'equal': t('tr.v_equal', n=plan['months']), 'rules': t('tr.v_rules')}
    show = pd.DataFrame({
        'years': sm['h'] // 12, 'variant': sm['variant'].map(label), 'starts': sm['starts'],
        'ahead': sm['ahead'], 'median': sm['median'], 'p10': sm['p10'], 'p90': sm['p90'],
        'worst_median': sm['worst_median'], 'worst_min': sm['worst_min']})
    num = st.column_config.NumberColumn
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'years': num(t('tr.col_years'), format='%d'), 'variant': t('tr.col_variant'),
        'starts': num(t('tr.col_starts'), format='%d'),
        'ahead': num(t('tr.col_ahead'), format='%.0f', help=t('tr.col_ahead_help')),
        'median': num(t('tr.col_median'), format='%.1f', help=t('tr.col_median_help')),
        'p10': num(t('tr.col_p10'), format='%.1f', help=t('tr.col_p10_help')),
        'p90': num(t('tr.col_p90'), format='%.1f', help=t('tr.col_p90_help')),
        'worst_median': num(t('tr.col_worst_median'), format='%.1f', help=t('tr.col_worst_help')),
        'worst_min': num(t('tr.col_worst_min'), format='%.1f', help=t('tr.col_worst_help'))})
    eps = df[(df['h'] == 36) & df['start'].dt.strftime('%Y-%m').isin(EPISODES)]
    if len(eps):
        w = eps.pivot(index='start', columns='variant', values='w') * 100
        z = eps.pivot(index='start', columns='variant', values='worst') * 100
        cols = [v for v in ('once', 'equal', 'rules') if v in w]
        table = pd.DataFrame({label[v]: [f'{_num(a)} / {_num(b, 0)} %' for a, b in zip(w[v], z[v])] for v in cols},
                             index=[d.strftime('%m/%Y') for d in w.index])
        st.markdown(f"**{t('tr.eps_head')}**")
        st.dataframe(table, width='stretch')
    first = df['start'].min()
    st.caption(t('tr.bt_note', start=first.strftime('%m/%Y'), rate=_num(plan['cash_rate'], 2),
                 div=_num(tp.DIVIDENDS.get(plan['index'], 0.0) * 100, 1)))
