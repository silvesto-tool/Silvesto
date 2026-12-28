"""The verdict at the top of a page: traffic light, one sentence, the next step.

Someone who reads only this box is correctly informed; the details follow below.
The rules reuse what :mod:`tradinglib.my_plan` already reads, so the start page
"My plan" and the single pages never judge the same thing differently.

Colours:
- green  nothing to do,
- yellow look at it (open, a hint, or slightly outside the own rule),
- red    the own rule asks for action now (far outside the band, a stop breached,
         a ruin risk far above the own limit),
- none   nothing computed yet.

The rules return finished text (via :func:`tradinglib.i18n.t`); :func:`render` only
draws. No Streamlit outside :func:`render`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from tradinglib.i18n import t
from tradinglib.my_plan import BRIEFING_MAX_AGE

GREEN, YELLOW, RED, NONE = 'green', 'yellow', 'red', 'none'
ICONS = {GREEN: '🟢', YELLOW: '🟡', RED: '🔴', NONE: '⚪'}
_ORDER = (NONE, GREEN, YELLOW, RED)

RED_BAND_FACTOR = 2.0      # a class this many band widths away from its target is red
RED_RUIN_FACTOR = 2.0      # a ruin risk this many times the own limit is red

ROUTES = {
    'own_trades': {'own_trades': 'true'},
    'risk_profile': {'risk_profile': 'true'},
    'asset_allocation': {'asset_allocation': 'true'},
    'withdrawal': {'withdrawal': 'true'},
    'briefing': {'briefing': 'true'},
    'crisis_plan': {'crisis_plan': 'true'},
}
NAV = {'own_trades': 'nav.own_transactions', 'risk_profile': 'nav.risk_profile',
       'asset_allocation': 'nav.asset_allocation', 'withdrawal': 'nav.withdrawal_simulation',
       'briefing': 'nav.briefing', 'crisis_plan': 'nav.crisis_plan'}


@dataclass
class Verdict:
    color: str
    head: str
    steps: list[tuple[str, str | None]] = field(default_factory=list)   # (text, page key or None)
    notes: list[tuple[str, str | None]] = field(default_factory=list)   # facts, no "next step" label


def worst(colors) -> str:
    return max(colors, key=_ORDER.index, default=NONE)


def _num(x, digits: int = 0) -> str:
    s = f'{float(x):,.{digits}f}'
    return s.translate(str.maketrans(',.', '.,')) if t('al.decimal') == ',' else s


def _cls(c: str) -> str:
    return t('plan.cls_cash') if c == 'cash' else t(f'al.cls_{c}')


def _off(due) -> str:
    return ', '.join(t('plan.split_due_class', cls=_cls(c), share=_num(share), target=_num(goal))
                     for c, share, goal in due)


def _split_color(facts: dict) -> str:
    if not facts.get('due'):
        return GREEN
    far = max(abs(share - goal) for _, share, goal in facts['due'])
    return RED if far >= RED_BAND_FACTOR * float(facts['band']) - 1e-9 else YELLOW


# ---------------------------------------------------------------------------
# rules per page
# ---------------------------------------------------------------------------

def allocation(split) -> Verdict:
    """*split*: the ``split`` step of :func:`tradinglib.my_plan.read_steps`."""
    f = split.facts
    band = _num(f['band'])
    if split.state == 'todo':
        return Verdict(YELLOW, t('verdict.split_todo'), [(t('verdict.split_todo_next'), None)])
    if not f.get('compared'):
        return Verdict(NONE, t('verdict.split_no_depot'), [(t('verdict.split_no_depot_next'), 'own_trades')])
    if f['due']:
        color = _split_color(f)
        return Verdict(color, t(f'verdict.split_due_{color}', classes=_off(f['due']), band=band),
                       [(t('verdict.split_due_next', tab=t('tr.tab')), None)],
                       [(t('verdict.crisis_hint'), 'crisis_plan')])
    if f.get('gap'):
        return Verdict(YELLOW, t('verdict.split_gap', band=band, expected=_num(f['gap']['expected']),
                                 stocks=_num(f['want']['stocks'])),
                       [(t('verdict.split_gap_next'), 'risk_profile')])
    return Verdict(GREEN, t('verdict.split_ok', band=band), [(t('verdict.split_ok_next'), None)])


def risk(risk_step, split) -> Verdict:
    f = risk_step.facts
    name = t(f"risk.name_{f['profile']}")
    if risk_step.state == 'todo':
        return Verdict(YELLOW, t('verdict.risk_todo', profile=name),
                       [(t('verdict.risk_todo_next', save=t('risk.save'), box=t('risk.tuning')), None)])
    if split.state == 'todo':
        return Verdict(GREEN, t('verdict.risk_ok', profile=name),
                       [(t('verdict.risk_split_next'), 'asset_allocation')])
    gap = split.facts.get('gap')
    if gap:
        return Verdict(YELLOW, t('verdict.risk_gap', profile=name, stocks=_num(split.facts['want']['stocks']),
                                 expected=_num(gap['expected']), nearest=t(f"risk.name_{gap['nearest']}")),
                       [(t('verdict.risk_gap_next'), 'asset_allocation')])
    return Verdict(GREEN, t('verdict.risk_ok_fit', profile=name), [(t('verdict.risk_ok_next'), None)])


def lifetime(p_ruin: float | None, limit: float, scenario: str = '') -> Verdict:
    """*p_ruin*: share of households that go broke (0..1) of the last run, None = not run.

    *limit*: the user's own acceptable ruin risk (0..1, slider "sustainable spending").
    """
    if p_ruin is None:
        return Verdict(NONE, t('verdict.life_none'), [(t('verdict.life_none_next', run=t('wd.run')), None)])
    kw = {'p': _num(p_ruin * 100, 1), 'limit': _num(limit * 100), 'scenario': scenario}
    steps = [(t('verdict.life_next_reduce', box=t('wd.sustain_expander')), None)]
    if p_ruin <= limit + 1e-12:
        return Verdict(GREEN, t('verdict.life_ok', **kw), [(t('verdict.life_ok_next'), None)])
    if p_ruin <= RED_RUIN_FACTOR * limit + 1e-12:
        return Verdict(YELLOW, t('verdict.life_yellow', **kw), steps)
    return Verdict(RED, t('verdict.life_red', **kw), steps)


def routine(routine_step, split) -> Verdict:
    """The briefing page: is anything of the monthly routine due?"""
    f = routine_step.facts
    items: list[tuple[str, str, str | None]] = []          # (colour, text, page)
    if split.state != 'todo' and split.facts.get('due'):
        items.append((_split_color(split.facts), t('verdict.routine_split', classes=_off(split.facts['due'])),
                      'asset_allocation'))
    crisis = f.get('crisis') or 'todo'
    if crisis != 'done':
        items.append((YELLOW, t(f'verdict.routine_crisis_{crisis}'), 'crisis_plan'))
    if f.get('last') is None:
        items.append((YELLOW, t('verdict.routine_none', create=t('brief.create')), None))
    elif f['age'] > BRIEFING_MAX_AGE:
        items.append((YELLOW, t('verdict.routine_old', date=f['last'].strftime('%d.%m.%Y'), age=f['age'],
                                create=t('brief.create')), None))
    if not items:
        return Verdict(GREEN, t('verdict.routine_ok'), [(t('verdict.routine_ok_next'), None)])
    color = worst(c for c, _, _ in items)
    return Verdict(color, t('verdict.routine_head', n=len(items)), [(t('verdict.routine_next'), None)],
                   [(text, page) for _, text, page in items])


def review(n_check: int, n_note: int, n_data: int) -> Verdict:
    """The fixed rules of the depot review (:mod:`tradinglib.portfolio_review`)."""
    head = t('pr.findings_head')
    if n_check:
        notes = [(t('verdict.review_notes_too', n=n_note), None)] if n_note else []
        if n_data:
            notes.append((t('verdict.review_data_next', n=n_data), None))
        return Verdict(RED, t('verdict.review_check', n=n_check),
                       [(t('verdict.review_check_next', head=head), None)], notes)
    if n_note or n_data:
        steps = [(t('verdict.review_note_next', n=n_note, head=head), None)] if n_note else []
        notes = [(t('verdict.review_data_next', n=n_data), None)] if n_data else []
        return Verdict(YELLOW, t('verdict.review_note', n=n_note + n_data), steps, notes)
    return Verdict(GREEN, t('verdict.review_ok'), [(t('verdict.review_ok_next'), None)])


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------

def _go(page: str) -> None:
    import streamlit as st
    st.session_state['_nav_params'] = dict(ROUTES[page])


def render(v: Verdict, key: str, region=None) -> None:
    """Draw *v* in a bordered box (inside *region*, e.g. a placeholder at the page top)."""
    import streamlit as st
    box = (region or st).container(border=True)
    box.markdown(f"#### {ICONS[v.color]} {v.head}")
    lines = [(f"- {text}", page) for text, page in v.notes] + \
            [(f"**{t('verdict.next')}** {text}", page) for text, page in v.steps]
    for i, (text, page) in enumerate(lines):
        if page:
            a, b = box.columns([5, 2], vertical_alignment='center')
            a.markdown(text)
            b.button(t(NAV[page]), key=f'_verdict_{key}_{i}', on_click=_go, args=(page,), width='stretch')
        else:
            box.markdown(text)


def plan_steps(username: str, db_path: str, currency: str, is_admin: bool) -> dict:
    """The steps of "My plan" by key, with the page caches of :mod:`tradinglib.my_plan_page`."""
    import datetime as dt
    from tradinglib import my_plan as mp, my_plan_page as mpp
    today = dt.date.today().isoformat()
    steps = mp.read_steps(username, db_path, currency, is_admin,
                          positions=mpp._positions(username, db_path, currency),
                          decision=lambda: mpp._decision(db_path, today))
    return {s.key: s for s in steps}
