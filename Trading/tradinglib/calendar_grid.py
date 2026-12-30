"""Month calendar with clickable days, shared by the archive pages.

Used by the Briefing page and the Market Overview: days that have an entry are
buttons, the others are disabled. A short marker after the day number tells kinds
apart (e.g. a weekly-only report).
"""
from __future__ import annotations

import calendar

import streamlit as st

from tradinglib.i18n import t


def month_grid(marks: dict[str, str], selected: str | None, prefix: str) -> str | None:
    """Draw one month and return the ISO date of a clicked day, else ``None``.

    ``marks`` maps an ISO date with an entry to the marker shown after its number
    ('' for none). ``selected`` is highlighted. ``prefix`` scopes the widget keys
    and the month in session state (``_<prefix>_month``), so two calendars never
    share state.
    """
    month_key = f'_{prefix}_month'
    month = st.session_state.get(month_key) or (selected or '')[:7]
    if len(month) != 7:
        import datetime as dt
        month = dt.date.today().isoformat()[:7]
    y, m = int(month[:4]), int(month[5:7])
    c1, c2, c3 = st.columns([1, 3, 1])
    if c1.button('◀', key=f'{prefix}_prev', use_container_width=True):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    if c3.button('▶', key=f'{prefix}_next', use_container_width=True):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    st.session_state[month_key] = f'{y:04d}-{m:02d}'
    c2.markdown(f"<div style='text-align:center;font-weight:600;padding-top:6px'>"
                f"{t(f'brief.month_{m}')} {y}</div>", unsafe_allow_html=True)

    # Compact grid: small numbers on one line, tight gaps (scoped to this container).
    scope = f'.st-key-{prefix}_cal'
    st.markdown(
        "<style>"
        f"{scope} [data-testid='stHorizontalBlock']{{gap:0.25rem;}}"
        f"{scope} [data-testid='stColumn']{{min-width:0;}}"
        f"{scope} button{{padding:0.15rem 0;min-height:1.9rem;}}"
        f"{scope} button p{{font-size:0.8rem;white-space:nowrap;}}"
        f"{scope} [data-testid='stCaptionContainer']{{text-align:center;}}"
        "</style>", unsafe_allow_html=True)
    picked = None
    with st.container(key=f'{prefix}_cal'):
        head = st.columns(7)
        for i, col in enumerate(head):
            col.caption(t(f'brief.wd_{i}'))
        for week in calendar.Calendar(firstweekday=0).monthdatescalendar(y, m):
            cols = st.columns(7)
            for col, day in zip(cols, week):
                if day.month != m:
                    col.write('')
                    continue
                key = day.isoformat()
                has = key in marks
                label = f'{day.day}' + (marks.get(key) or '')
                if col.button(label, key=f'{prefix}_day_{key}', disabled=not has,
                              type='primary' if key == selected else 'secondary',
                              use_container_width=True):
                    picked = key
    return picked
