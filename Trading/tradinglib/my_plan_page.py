"""Page "My plan" (``?my_plan=true``): five questions, their status, one link each.

The statuses come from :mod:`tradinglib.my_plan`; this page only words them and
sends the user to the page that answers the question.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import streamlit as st

import tradinglib.asset_allocation as al
import tradinglib.my_plan as mp
from tradinglib.i18n import t


def _num(x, digits: int = 0) -> str:
    if x is None or pd.isna(x):
        return '–'
    s = f'{x:,.{digits}f}'
    return s.translate(str.maketrans(',.', '.,')) if t('al.decimal') == ',' else s


def _cls(c: str) -> str:
    return t('plan.cls_cash') if c == 'cash' else t(f'al.cls_{c}')


def _target(want: dict) -> str:
    return ' / '.join(f"{t(f'al.cls_{c}')} {_num(want[c])} %" for c in al.CLASSES)


@st.cache_data(ttl=300, show_spinner=False)
def _positions(username: str, db_path: str, currency: str) -> pd.DataFrame:
    return mp.read_positions(username, db_path, currency)


@st.cache_data(ttl=3600, show_spinner=False)
def _decision(db_path: str, day: str) -> dict:
    return al.decision(al.monthly(al.load_series(db_path), day))


# menu label of the page behind each step (the button names the page as the menu does)
NAV_LABELS = {'wealth': 'nav.own_transactions', 'risk': 'nav.risk_profile', 'split': 'nav.asset_allocation',
              'lifetime': 'nav.withdrawal_simulation', 'routine': 'nav.briefing'}


def _go(route: dict) -> None:
    st.session_state['_nav_params'] = dict(route)


# ---------------------------------------------------------------------------
# result sentence per step
# ---------------------------------------------------------------------------

def _wealth(s: mp.Step, cur: str) -> list[str]:
    f = s.facts
    if s.state == mp.TODO:
        return [t('plan.wealth_todo', page=t(NAV_LABELS['wealth']), sim=t(NAV_LABELS['lifetime']))]
    order = list(al.CLASSES) + [al.OTHER, 'cash']
    split = ', '.join(f'{_cls(c)} {_num(f["shares"][c])} %' for c in order if f['shares'].get(c, 0) >= 0.5)
    out = [t('plan.wealth_done', wealth=_num(f['wealth']), cur=cur, depot=_num(f['depot']), n=f['positions'],
             cash=_num(f['cash'])), t('plan.wealth_split', split=split)]
    if f['cash'] <= 0:
        out.append(t('plan.wealth_no_cash', sim=t(NAV_LABELS['lifetime'])))
    return out


def _risk(s: mp.Step) -> list[str]:
    f = s.facts
    name = t(f"risk.name_{f['profile']}")
    key = 'plan.risk_done' if s.state == mp.DONE else 'plan.risk_todo'
    return [t(key, name=name, vol=_num(f['target_vol'] * 100), stocks=_num(f['stocks']))]


def _split(s: mp.Step) -> list[str]:
    f = s.facts
    target = _target(f['want'])
    if s.state == mp.TODO:
        return [t('plan.split_todo', target=target)]
    out = [t('plan.split_target', target=target, band=_num(f['band']))]
    if f['due']:
        out.append(t('plan.split_due', classes=', '.join(
            t('plan.split_due_class', cls=_cls(c), share=_num(share), target=_num(goal))
            for c, share, goal in f['due'])))
    elif f['compared']:
        out.append(t('plan.split_in_band'))
    else:
        out.append(t('plan.split_no_positions'))
    if f.get('deposits', 0) > 0:
        out.append(t('plan.split_deposits'))
    if f['gap']:
        out.append(t('plan.split_gap', expected=_num(f['gap']['expected']), stocks=_num(f['want']['stocks'])))
    return out


def _lifetime(s: mp.Step) -> list[str]:
    out = [t('plan.lifetime_done' if s.state == mp.DONE else 'plan.lifetime_todo')]
    if s.facts['deposits'] == 0:
        out.append(t('plan.lifetime_deposits'))
    return out


def _routine(s: mp.Step) -> list[str]:
    f = s.facts
    out = []
    if f['last'] is None:
        out.append(t('plan.routine_todo', page=t(NAV_LABELS['routine'])))
    elif f['age'] > mp.BRIEFING_MAX_AGE:
        out.append(t('plan.routine_stale', date=f['last'].strftime('%d.%m.%Y'), age=f['age']))
    else:
        out.append(t('plan.routine_fresh', date=f['last'].strftime('%d.%m.%Y')))
    out.append(t('plan.routine_rule', band=_num(f['band'])) if f['split_saved'] else t('plan.routine_no_rule'))
    if f.get('crisis') == 'done' and f.get('crisis_date'):
        out.append(t('plan.routine_crisis_done', date=pd.Timestamp(f['crisis_date']).strftime('%d.%m.%Y')))
    else:
        out.append(t(f"plan.routine_crisis_{f.get('crisis') or 'todo'}", page=t('nav.crisis_plan')))
    out.append(t('plan.routine_tranche', tab=t('tr.tab'), page=t(NAV_LABELS['split'])))
    return out


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------

def render(username: str = '', db_path: str = 'database', currency: str = 'EUR',
           is_admin: bool = False) -> None:
    st.title(t('plan.title'))
    st.caption(t('plan.subtitle'))
    st.caption(t('plan.help_hint'))
    from tradinglib.my_profile_page import render_basis
    render_basis(username, ('profile', 'split', 'tax', 'cash'), currency, key='plan')

    today = dt.date.today().isoformat()
    steps = mp.read_steps(username, db_path, currency, is_admin,
                          positions=_positions(username, db_path, currency),
                          decision=lambda: _decision(db_path, today))
    done, nxt = mp.progress(steps)
    checks = sum(s.state == mp.CHECK for s in steps)

    if mp.verdict(steps) == 'green':
        st.markdown(f"#### 🟢 {t('plan.head_green')}")
        st.caption(t('plan.head_green_note'))
    elif done == len(steps):
        st.markdown(f"#### 🟡 {t('plan.head_check', n=checks)}")
        st.caption(t('plan.head_next', question=t(f'plan.q_{nxt}')))
    else:
        st.markdown(f"#### 🟡 {t('plan.head_open', done=done, total=len(steps))}")
        st.caption(t('plan.head_next', question=t(f'plan.q_{nxt}')))
    st.progress(done / len(steps))

    texts = {'wealth': lambda s: _wealth(s, currency), 'risk': _risk, 'split': _split,
             'lifetime': _lifetime, 'routine': _routine}
    for i, s in enumerate(steps, 1):
        with st.container(border=True):
            left, right = st.columns([5, 2], vertical_alignment='center')
            badge = f"  ·  **{t('plan.next_badge')}**" if s.key == nxt else ''
            left.markdown(f"##### {mp.ICONS[s.state]} {i}. {t(f'plan.q_{s.key}')}{badge}")
            left.markdown('  \n'.join(texts[s.key](s)))
            if s.key == 'wealth' and s.facts.get('sample'):
                left.caption(t('plan.wealth_sample'))
            left.caption(t(f'plan.why_{s.key}'))
            right.button(t(NAV_LABELS[s.key]), key=f'plan_go_{s.key}', on_click=_go, args=(mp.ROUTES[s.key],),
                         type='primary' if s.key == nxt else 'secondary', width='stretch')
            if s.key == 'routine':
                right.button(t('nav.crisis_plan'), key='plan_go_crisis', on_click=_go,
                             args=({'crisis_plan': 'true'},), width='stretch')

    st.divider()
    st.caption(t('plan.time'))
    st.caption(t('plan.workshop'))
    st.caption(t('plan.disclaimer'))
