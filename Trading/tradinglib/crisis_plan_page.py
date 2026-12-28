"""Page "Crisis plan" (``?crisis_plan=true``): the user's band rule applied to falling stocks.

Numbers from :mod:`tradinglib.crisis_plan`; this page words them, keeps the user's own
note and the confirmation, and offers the plan as a text file to keep at hand.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import streamlit as st

import tradinglib.asset_allocation as al
import tradinglib.crisis_plan as cp
import tradinglib.my_profile as mf
from tradinglib.i18n import t
from tradinglib.my_plan_page import _decision, _positions
from tradinglib.my_profile_page import _num, render_basis


def _go(route: dict) -> None:
    st.session_state['_nav_params'] = dict(route)


def _target(want: dict) -> str:
    return ' / '.join(f"{t(f'al.cls_{c}')} {_num(want[c])} %" for c in al.CLASSES)


def _action(s: dict, cur: str) -> str:
    if not s['due']:
        return t('crisis.act_none')
    src = ', '.join(f"{t(f'al.cls_{c}')} {_num(v)} {cur}" for c, v in s['sell'].items() if v >= 1)
    text = t('crisis.act_buy', buy=_num(s['buy']), cur=cur, src=src or '–')
    if s['from_deposits'] >= 1:
        text += ' ' + t('crisis.act_deposits', amount=_num(s['from_deposits']), cur=cur)
    return text


def _stage_table(plan: dict, cur: str) -> pd.DataFrame:
    rows = []
    for s in plan['stages']:
        rows.append({t('crisis.col_drop'): f"−{_num(s['drop'])} %",
                     t('crisis.col_loss'): f"−{_num(s['loss'])} {cur}",
                     t('crisis.col_loss_pct'): f"−{_num(s['loss_pct'], 1)} %",
                     t('crisis.col_stocks'): f"{_num(s['share']['stocks'], 1)} %",
                     t('crisis.col_action'): _action(s, cur)})
    return pd.DataFrame(rows)


def _trigger_text(plan: dict) -> str:
    trig = plan['trigger']
    lead = t('crisis.outside_today') + ' ' if plan.get('from_target') else ''
    return lead + _trigger_core(trig, plan)


def _trigger_core(trig, plan: dict) -> str:
    if trig is None:
        return t('crisis.trigger_none')
    if trig <= 0:
        return t('crisis.trigger_now')
    return t('crisis.trigger_at', drop=_num(trig), band=_num(plan['band']))


def _reserve_text(plan: dict, cur: str) -> str:
    if plan['gap'] is None:
        return t('crisis.reserve_unknown', page=t('nav.withdrawal_simulation'))
    if plan['months'] is None:
        return t('crisis.reserve_no_gap')
    years = plan['months'] / 12
    key = 'crisis.reserve_ok' if years >= 5 else 'crisis.reserve_short'
    return t(key, months=_num(plan['months']), years=_num(years, 1), gap=_num(plan['gap']), cur=cur)


def plan_markdown(plan: dict, cur: str, note: str, confirmed: str | None) -> str:
    """The plan as plain text (Markdown) for download or print."""
    lines = [f"# {t('crisis.title')}", '',
             t('crisis.md_date', date=dt.date.today().strftime('%d.%m.%Y'))
             + (f" · {t('crisis.md_confirmed', date=confirmed)}" if confirmed else ''), '',
             f"## {t('crisis.sec_today')}",
             t('crisis.today', wealth=_num(plan['total']), cur=cur, target=_target(plan['want']),
               band=_num(plan['band'])),
             ' / '.join(f"{t(f'al.cls_{c}')} {_num(plan['share'][c], 1)} %" for c in al.CLASSES), '',
             f"## {t('crisis.sec_stages')}", _trigger_text(plan), '']
    for s in plan['stages']:
        lines.append(f"- {t('crisis.md_stage', drop=_num(s['drop']), loss=_num(s['loss']), cur=cur, stocks=_num(s['share']['stocks'], 1))}"
                     f" {_action(s, cur)}")
    lines += ['', f"## {t('crisis.sec_reserve')}", _reserve_text(plan, cur), '',
              f"## {t('crisis.sec_rules')}"]
    lines += [f"{i}. {t(f'crisis.rule_{i}')}" for i in range(1, 7)]
    if note:
        lines += ['', f"## {t('crisis.sec_note')}", note]
    lines += ['', t('crisis.assumptions'), t('crisis.disclaimer')]
    return '\n'.join(lines) + '\n'


def render(username: str = '', db_path: str = 'database', currency: str = 'EUR',
           is_admin: bool = False) -> None:
    st.title(t('crisis.title'))
    st.caption(t('crisis.subtitle'))
    render_basis(username, ('split', 'cash', 'household'), currency, key='crisis')

    from tradinglib import depot_risk as dr
    opt = al.settings(username)
    alert = None
    if opt['mode'] == 'variable':
        try:
            alert = _decision(db_path, dt.date.today().isoformat()).get('alert')
        except Exception:
            alert = None
    want = al.target(opt, alert)
    snap = mf.snapshot(username)
    plan = cp.build(_positions(username, db_path, currency), dr.cash_total(username), want, opt['band'],
                    snap['gap'])
    stored = cp.load(username)
    state = cp.status(stored, want, opt['band'])

    if state == cp.DONE:
        st.markdown(f"#### 🟢 {t('crisis.head_done', date=pd.Timestamp(stored['confirmed']).strftime('%d.%m.%Y'))}")
    elif state == cp.STALE:
        st.markdown(f"#### 🟡 {t('crisis.head_stale')}")
    else:
        st.markdown(f"#### 🟡 {t('crisis.head_todo')}")
    if not snap['split_saved']:
        st.info(t('crisis.split_default', page=t('nav.asset_allocation')))
    if plan['total'] <= 0:
        st.info(t('crisis.empty', page=t('nav.own_transactions'), sim=t('nav.withdrawal_simulation')))
        return

    st.markdown(f"##### {t('crisis.sec_today')}")
    st.markdown(t('crisis.today', wealth=_num(plan['total']), cur=currency, target=_target(want),
                  band=_num(opt['band'])))
    st.caption(' / '.join(f"{t(f'al.cls_{c}')} {_num(plan['share'][c], 1)} %" for c in al.CLASSES)
               + (f" · {t('crisis.cash_included', cash=_num(plan['cash']), cur=currency)}" if plan['cash'] > 0 else ''))

    st.markdown(f"##### {t('crisis.sec_stages')}")
    st.markdown(_trigger_text(plan))
    st.dataframe(_stage_table(plan, currency), hide_index=True, use_container_width=True)
    st.caption(t('crisis.assumptions'))

    st.markdown(f"##### {t('crisis.sec_reserve')}")
    st.markdown(_reserve_text(plan, currency))

    st.markdown(f"##### {t('crisis.sec_rules')}")
    st.markdown('\n'.join(f"{i}. {t(f'crisis.rule_{i}')}" for i in range(1, 7)))
    a, b = st.columns(2)
    a.button(t('crisis.go_tranche', tab=t('tr.tab'), page=t('nav.asset_allocation')), key='_crisis_go_al',
             on_click=_go, args=({'asset_allocation': 'true'},), width='stretch')
    b.button(t('crisis.go_stress', page=t('nav.withdrawal_simulation')), key='_crisis_go_wd',
             on_click=_go, args=({'withdrawal': 'true'},), width='stretch')

    st.markdown(f"##### {t('crisis.sec_note')}")
    with st.form('_crisis_form'):
        note = st.text_area(t('crisis.note'), value=(stored or {}).get('note', ''), max_chars=2000,
                            placeholder=t('crisis.note_placeholder'), help=t('crisis.note_help'))
        c1, c2 = st.columns(2)
        do_confirm = c1.form_submit_button(t('crisis.confirm'), type='primary')
        do_note = c2.form_submit_button(t('crisis.save_note'))
    if do_confirm:
        stored = cp.confirm(username, want, opt['band'], note)
        st.success(t('crisis.confirmed'))
    elif do_note:
        cp.save_note(username, note)
        stored = cp.load(username)
        st.success(t('crisis.note_saved'))

    confirmed = (pd.Timestamp(stored['confirmed']).strftime('%d.%m.%Y')
                 if isinstance(stored, dict) and stored.get('confirmed') else None)
    st.download_button(t('crisis.download'), plan_markdown(plan, currency, (stored or {}).get('note', ''), confirmed),
                       file_name=f"krisenplan_{dt.date.today().isoformat()}.md" if t('al.decimal') == ','
                       else f"crisis_plan_{dt.date.today().isoformat()}.md",
                       mime='text/markdown', help=t('crisis.download_help'))
    st.divider()
    st.caption(t('crisis.disclaimer'))
