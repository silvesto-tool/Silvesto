"""Briefing page: archived morning and weekly reports, picked from a calendar."""
from __future__ import annotations

import calendar
import datetime as dt
import logging

import pandas as pd
import streamlit as st

from tradinglib import briefing
from tradinglib import briefing_actions, briefing_hype
from tradinglib import briefing_export
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_LEVEL_ICON = {'check': '🔴', 'note': '🟠', 'data': '🔵'}


def _f(v, d: int = 1, sign: bool = False) -> str:
    try:
        return f"{float(v):{'+' if sign else ''},.{d}f}"
    except (TypeError, ValueError):
        return '–'


def _viewer(ticker: str) -> str:
    return f'/asset?symbol={ticker}'


# ── calendar ─────────────────────────────────────────────────────────────────

def _calendar(arch: pd.DataFrame, selected: tuple) -> tuple | None:
    """Month grid; days with a report are clickable. Returns a new (date, kind) or None."""
    days = {}
    for r in arch.itertuples():
        days.setdefault(r.date, set()).add(r.kind)
    month = st.session_state.get('_brief_month') or selected[0][:7]
    y, m = int(month[:4]), int(month[5:7])
    c1, c2, c3 = st.columns([1, 3, 1])
    if c1.button('◀', key='brief_prev', use_container_width=True):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    if c3.button('▶', key='brief_next', use_container_width=True):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    st.session_state['_brief_month'] = f'{y:04d}-{m:02d}'
    c2.markdown(f"<div style='text-align:center;font-weight:600;padding-top:6px'>"
                f"{t(f'brief.month_{m}')} {y}</div>", unsafe_allow_html=True)

    # Compact grid: small numbers on one line, tight gaps (scoped to this container).
    st.markdown(
        "<style>"
        ".st-key-brief_cal [data-testid='stHorizontalBlock']{gap:0.25rem;}"
        ".st-key-brief_cal [data-testid='stColumn']{min-width:0;}"
        ".st-key-brief_cal button{padding:0.15rem 0;min-height:1.9rem;}"
        ".st-key-brief_cal button p{font-size:0.8rem;white-space:nowrap;}"
        ".st-key-brief_cal [data-testid='stCaptionContainer']{text-align:center;}"
        "</style>", unsafe_allow_html=True)
    picked = None
    with st.container(key='brief_cal'):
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
                kinds = days.get(key, set())
                label = f'{day.day}' + ('ʷ' if 'weekly' in kinds and 'daily' not in kinds else '')
                is_sel = key == selected[0]
                if col.button(label, key=f'brief_day_{key}', disabled=not kinds,
                              type='primary' if is_sel else 'secondary', use_container_width=True):
                    picked = (key, 'weekly' if kinds == {'weekly'} else 'daily')
    st.caption(t('brief.calendar_hint'))
    return picked


# ── sections ─────────────────────────────────────────────────────────────────

def _reason_text(r: dict) -> str:
    """Full text of one attention reason (finding text where there is one)."""
    if r.get('text'):
        return r['text']
    if r['code'] == 'move':
        return t('brief.reason_move', d=_f(r.get('d1'), 1, True))
    if r['code'] == 'event':
        return t('brief.reason_event', what=t('brief.ev_earnings' if r.get('kind') == 'earnings'
                                                else 'brief.ev_exdiv'),
                 date=pd.Timestamp(r['date']).strftime('%d.%m.'))
    return t(f"brief.r_{r['code']}")


def _attention(att: dict, d: dict):
    """Daily view: only what changed, what is due again, and the all-clear."""
    names = {p['ticker']: p['name'] for p in d.get('positions', [])}

    def link(tk):
        return f'[{tk}]({_viewer(tk)}) {names.get(tk, "")}'
    if att.get('new'):
        st.markdown(f"**{t('brief.att_new', n=len(att['new']))}**")
        st.markdown('\n'.join(
            f"- {link(x['ticker'])}: " + '; '.join(
                (_LEVEL_ICON.get(r.get('level'), '') + ' ' if r.get('level') else '') + _reason_text(r)
                for r in x['reasons']) for x in att['new']))
    if att.get('reminder'):
        st.markdown(f"**{t('brief.att_reminder', n=len(att['reminder']), days=briefing.REMIND_BDAYS)}**")
        st.markdown('\n'.join(
            f"- {link(x['ticker'])} –{t('brief.att_since', date=pd.Timestamp(x['since']).strftime('%d.%m.'))}: "
            + '; '.join(_reason_text(r) for r in x['rules']) for x in att['reminder']))
    if att.get('resolved'):
        st.markdown(f"**{t('brief.att_resolved', n=len(att['resolved']))}** " + ', '.join(
            f"{x['ticker']} ({', '.join(t(f'brief.r_{r}') for r in x['rules'])})" for x in att['resolved']))
    if not (att.get('new') or att.get('reminder') or att.get('resolved')):
        st.success(t('brief.att_none'))
    if att.get('quiet'):
        with st.expander(t('brief.att_quiet', n=len(att['quiet'])), expanded=False):
            st.markdown(', '.join(f'[{tk}]({_viewer(tk)})' for tk in att['quiet']))


def _actions(act: dict | None, cur: str):
    """Buy / sell: new hits of the user's own rules (older reports have no such section)."""
    v = briefing_actions.view(act, t, cur)
    if not v:
        return
    st.markdown(f"#### {v['title']}")
    for side, icon in (('sell', '🔻'), ('buy', '🔺')):
        if v[side]:
            st.markdown(f"**{icon} {t(f'brief.act_{side}', n=len(v[side]))}**\n" + '\n'.join(
                f'- [{tk}]({_viewer(tk)}) {name}: {text}' for tk, name, text in v[side]))
    if v['none']:
        st.success(v['none'])
    for w in v['warnings']:
        st.warning(w)
    st.caption(' '.join(v['notes']))


def _plan(plan: dict | None):
    """Band and crisis plan at report time (older reports have no such section)."""
    lines = briefing.plan_lines(plan, t)
    if not lines:
        return
    st.markdown(f"#### {t('brief.plan_head')}")
    for kind, text in lines:
        getattr(st, kind)(text)


def _depot(src: str, d: dict, ch_day: dict, ch_week: dict, cur: str, weekly: bool,
           att: dict | None = None, hint: bool = False):
    st.markdown(f"#### {t(f'brief.src_{src}')}")
    if not d or not d.get('n'):
        st.caption(t('brief.empty_depot'))
        return
    fnd = d.get('findings', [])
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(t('brief.value'), f"{_f(d['total'], 0)} {cur}",
              delta=f"{_f(d.get('day_abs'), 0, True)} {cur}")
    m2.metric(t('brief.day'), f"{_f(d.get('day_pct'), 2, True)} %")
    m3.metric(t('brief.week'), f"{_f(d.get('week_pct'), 2, True)} %")
    m4.metric(t('brief.to_check'), sum(1 for f in fnd if f['level'] == 'check'),
              help=t('brief.to_check_help'))
    if d.get('profile'):
        st.caption(t('brief.profile', profile=d['profile'], n=d['n']))

    ch = ch_week if weekly else ch_day
    if ch:
        bits = []
        if ch.get('new_findings'):
            bits.append(t('brief.ch_new', n=len(ch['new_findings'])) + ': ' + ', '.join(
                f"{f['ticker'] or t('brief.depot')} ({f['rule']})" for f in ch['new_findings'][:8]))
        if ch.get('resolved'):
            bits.append(t('brief.ch_resolved', n=len(ch['resolved'])))
        if ch.get('opened'):
            bits.append(t('brief.ch_opened', items=', '.join(ch['opened'])))
        if ch.get('closed'):
            bits.append(t('brief.ch_closed', items=', '.join(ch['closed'])))
        if bits:
            st.markdown(f"**{t('brief.changes_since', date=ch.get('base_date', ''))}** " + ' · '.join(bits))

    if att is not None:
        _attention(att, d)
    movers = sorted([p for p in d.get('positions', []) if p.get('d1') is not None],
                    key=lambda p: -abs(p['d1']))
    box = st.expander(t('brief.all_positions', n=len(movers)), expanded=False) if att is not None else st
    if att is None:
        movers = movers[:8]
    if movers:
        box.dataframe(pd.DataFrame([{
            'link': _viewer(p['ticker']), t('brief.col_name'): p['name'],
            t('brief.col_day'): p['d1'], t('brief.col_week'): p['d5'],
            t('brief.col_weight'): p.get('weight'), t('brief.col_gain'): p.get('gain_pct'),
            t('brief.col_value'): p['value']} for p in movers]),
            hide_index=True, use_container_width=True, column_config={
                'link': st.column_config.LinkColumn(t('brief.col_ticker'),
                                                    display_text=r'/asset\?symbol=(.*)'),
                t('brief.col_day'): st.column_config.NumberColumn(format='%+.2f %%'),
                t('brief.col_week'): st.column_config.NumberColumn(format='%+.2f %%'),
                t('brief.col_weight'): st.column_config.NumberColumn(format='%.1f %%'),
                t('brief.col_gain'): st.column_config.NumberColumn(format='%+.1f %%'),
                t('brief.col_value'): st.column_config.NumberColumn(format=f'%.0f {cur}')})
    _rebalance(src, d, cur, weekly)
    if src == 'own':
        _bonds(d.get('bonds'), cur, hint)
    if fnd:
        with st.expander(t('brief.findings', n=len(fnd)), expanded=False):
            st.markdown('\n'.join(f"- {_LEVEL_ICON.get(f['level'], '•')} **{f['ticker'] or t('brief.depot')}**: "
                                  f"{f['text']}" for f in fnd))


def _rebalance(src: str, d: dict, cur: str, weekly: bool):
    """Rule-based proposal: own depot open in the weekly report, else collapsed."""
    reb = (d or {}).get('rebalance')
    if not reb or not d.get('n'):
        return
    trades = reb.get('trades') or []
    with st.expander(t('brief.reb_title', n=len(trades)), expanded=weekly and src == 'own'):
        if src == 'multi':
            st.caption(t('brief.reb_multi'))
        if not trades:
            st.success(t('brief.reb_none'))
        else:
            before, after = reb.get('before') or {}, reb.get('after') or {}
            c1, c2, c3, c4 = st.columns(4)
            c1.metric(t('brief.reb_sell'), f"{_f(reb['sell'], 0)} {cur}")
            c2.metric(t('brief.reb_buy'), f"{_f(reb['buy'], 0)} {cur}",
                      help=t('brief.reb_buy_help'))
            c3.metric(t('brief.reb_cash'), f"{_f(reb['cash'], 0)} {cur}")
            c4.metric(t('brief.reb_vol'), f"{_f((after.get('vol') or 0) * 100, 1)} %",
                      delta=f"{_f(((after.get('vol') or 0) - (before.get('vol') or 0)) * 100, 1, True)} pp",
                      delta_color='inverse', help=t('brief.reb_vol_help'))
            st.dataframe(pd.DataFrame([{
                t('brief.reb_side'): t(f"brief.reb_side_{x['side']}"), 'link': _viewer(x['ticker']),
                t('brief.col_name'): x['name'], t('brief.reb_shares'): x['shares'],
                t('brief.col_value'): x['value'], t('brief.reb_now'): x['weight'],
                t('brief.reb_target'): x['target'], t('brief.reb_new'): x['new_weight'],
                t('brief.reb_vol90'): (x.get('vol') or 0) * 100, t('brief.reb_realised'): x.get('realised'),
                t('brief.reb_reason'): t(f"brief.reb_r_{x['reason']}")
                + (' · ' + t('brief.r_stop_breached') if x.get('stop_breached') else '')}
                for x in trades]), hide_index=True, use_container_width=True, column_config={
                    'link': st.column_config.LinkColumn(t('brief.col_ticker'),
                                                        display_text=r'/asset\?symbol=(.*)'),
                    t('brief.reb_shares'): st.column_config.NumberColumn(format='%.4g'),
                    t('brief.col_value'): st.column_config.NumberColumn(format=f'%.0f {cur}'),
                    **{k: st.column_config.NumberColumn(format='%.1f %%') for k in (
                        t('brief.reb_now'), t('brief.reb_target'), t('brief.reb_new'), t('brief.reb_vol90'))},
                    t('brief.reb_realised'): st.column_config.NumberColumn(format=f'%+.0f {cur}')})
        # reports archived before the option existed were always calculated with the exemption
        home = t('brief.reb_home_exempt' if reb.get('home_exempt', True) else 'brief.reb_home_limited')
        st.caption(t('brief.reb_caption', home=home, no_buy=reb.get('n_no_buy', 0),
                     no_touch=reb.get('n_no_touch', 0)))
        if src == 'own':
            hit = {f['ticker'] for f in d.get('findings', []) if f['rule'] == 'stop_breached'}
            if hit:
                val = sum(p['value'] for p in d.get('positions', []) if p['ticker'] in hit)
                st.warning(t('brief.reb_stops', n=len(hit), value=f'{_f(val, 0)} {cur}'), icon='⚠️')


def _bonds(bd: dict | None, cur: str, hint: bool):
    """Bond allocation of the own depot: open with a hint, otherwise collapsed."""
    if not bd or not bd.get('ok'):
        return
    from tradinglib.bond_mix import hint_text
    title = t('brief.bonds_title', share=f"{bd['bond_share'] * 100:.0f}",
              existing=f"{(bd.get('existing') or 0) * 100:.0f}")
    with st.expander(title, expanded=hint):
        st.markdown(hint_text(bd, bd.get('profile', ''), cur))
        rows = [{t('brief.bonds_scenario'): t(f"bm.sc.{s['scenario']}"),
                 t('brief.bonds_now'): (s.get('now_dd') or 0) * 100 if s.get('now_dd') is not None else None,
                 t('brief.bonds_mix'): (s.get('mix_dd') or 0) * 100 if s.get('mix_dd') is not None else None}
                for s in bd.get('scenarios') or []]
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config={
                t('brief.bonds_now'): st.column_config.NumberColumn(format='%.0f %%'),
                t('brief.bonds_mix'): st.column_config.NumberColumn(format='%.0f %%')})
        st.caption(t('brief.bonds_caption'))


def _trails(tr: dict, cur: str, collapsed: bool = False):
    if not tr or not tr.get('rows'):
        return
    st.markdown(f"#### {t('brief.trails', mult=_f(tr.get('mult'), 1))}")
    st.caption(t('brief.trails_caption', b=len(tr.get('breached', [])), n=len(tr.get('near', []))))
    box = st.expander(t('brief.trails_all'), expanded=False) if collapsed else st
    df = pd.DataFrame([{
        'link': _viewer(r['ticker']),
        t('brief.col_status'): '🔴' if r['breached'] else ('🟠' if (r['dist'] or 99) < 3 else '🟢'),
        t('brief.col_price'): r['price'], t('brief.col_stop'): r['stop'],
        t('brief.col_dist'): r['dist']} for r in tr['rows']])
    box.dataframe(df, hide_index=True, use_container_width=True, column_config={
        'link': st.column_config.LinkColumn(t('brief.col_ticker'), display_text=r'/asset\?symbol=(.*)'),
        t('brief.col_price'): st.column_config.NumberColumn(format=f'%.2f {cur}'),
        t('brief.col_stop'): st.column_config.NumberColumn(format=f'%.2f {cur}'),
        t('brief.col_dist'): st.column_config.NumberColumn(format='%+.1f %%')})


def _universe(p: dict) -> str:
    """Sector universe of a payload; archived ones without the key were US."""
    return p.get('sector_universe') or 'us'


def _leader_help(mk: dict, uni: str) -> str:
    def v(x):
        return '–' if x is None else f'{x:+.1f}'
    return t('brief.sector_leader_help', region=t(f'brief.region_{uni}'),
             lead=mk.get('sector_leader') or '–', lr=v(mk.get('sector_leader_rsc')),
             lag=mk.get('sector_laggard') or '–', gr=v(mk.get('sector_laggard_rsc')))


def _sector_lists(sectors: dict, ch: dict | None):
    cols = st.columns(3)
    for col, key in zip(cols, ('1w', '1m', '3m')):
        rows = sectors.get(key, [])[:5]
        col.markdown(f"**{t(f'brief.win_{key}')}**")
        col.markdown('\n'.join(f"{i + 1}. {r['sector']} {_f(r['ret'], 1, True)} %"
                               for i, r in enumerate(rows)) or '–')
        c = ((ch or {}).get('sectors') or {}).get(key) or {}
        if c.get('in') or c.get('out'):
            col.caption(t('brief.sector_change', i=', '.join(c.get('in', [])) or '–',
                          o=', '.join(c.get('out', [])) or '–'))


def _market(mk: dict, sectors: dict, ch: dict, uni: str = 'us', sectors_us: dict | None = None):
    if not mk and not sectors:
        return
    st.markdown(f"#### {t('brief.market')}")
    if mk:
        lead_uni = briefing.leader_universe(mk, uni)
        c1, c2, c3 = st.columns(3)
        c1.metric(t('brief.verdict', ticker=str(mk.get('ticker', '')).lstrip('^')),
                  t(f"ma.verdict_{mk.get('verdict')}") if mk.get('verdict') else '–')
        c2.metric('Fear & Greed', _f(mk.get('fg_score'), 0),
                  delta=(f"{_f(mk.get('fg_delta'), 1, True)}" if mk.get('fg_delta') is not None else None),
                  help=mk.get('fg_band') or None)
        c3.metric(t(f'brief.sector_leader_{lead_uni}'), mk.get('sector_leader') or '–',
                  help=_leader_help(mk, lead_uni))
        if mk.get('sector_leader'):
            rsc = mk.get('sector_leader_rsc')
            c3.caption(t('brief.sector_leader_note', v='–' if rsc is None else f'{rsc:+.1f}',
                         lag=mk.get('sector_laggard') or '–'))
    if sectors:
        st.markdown(f"##### {t(f'brief.sectors_{uni}')}")
        _sector_lists(sectors, ch)
    if sectors_us:
        st.markdown(f"##### {t('brief.sectors_us_cmp')}")
        _sector_lists(sectors_us, None)
    st.caption(t('brief.market_caption'))


def _pct_cols(keys: list) -> dict:
    return {k: st.column_config.NumberColumn(format='%+.1f %%') for k in keys}


def _indices(indices: list):
    if not indices:
        return
    st.markdown(f"#### {t('brief.indices')}")
    cols = [t('brief.col_day'), t('brief.col_week'), t('brief.col_month'), t('brief.col_ytd'),
            t('brief.col_sma200'), t('brief.col_high')]
    df = pd.DataFrame([{
        t('brief.col_index'): x['name'], t('brief.col_level'): x['close'],
        cols[0]: x.get('d1'), cols[1]: x.get('d5'), cols[2]: x.get('d21'), cols[3]: x.get('ytd'),
        cols[4]: x.get('vs_sma200'), cols[5]: x.get('from_high'), t('brief.col_date'): x.get('date')}
        for x in indices])
    st.dataframe(df, hide_index=True, use_container_width=True, column_config={
        t('brief.col_level'): st.column_config.NumberColumn(format='%,.0f'), **_pct_cols(cols)})
    st.caption(t('brief.indices_caption'))


def _sector_df(rows: list):
    cols = [t('brief.col_day'), t('brief.col_week'), t('brief.col_month'), t('brief.col_quarter')]
    w_own, w_multi = t('brief.col_w_own'), t('brief.col_w_multi')
    df = pd.DataFrame([{
        t('brief.col_sector'): (t('brief.sector_other') if r['sector'] == briefing.OTHER_SECTOR
                                else r['sector']), 'ETF': r['etf'],
        cols[0]: r.get('1d'), cols[1]: r.get('1w'), cols[2]: r.get('1m'), cols[3]: r.get('3m'),
        w_own: r.get('w_own'), w_multi: r.get('w_multi')} for r in rows])
    if not briefing.has_multi_weights(rows):     # briefings without the Multi Strategies depot
        df = df.drop(columns=[w_multi])
    st.dataframe(df, hide_index=True, use_container_width=True, column_config={
        **_pct_cols(cols),
        w_own: st.column_config.ProgressColumn(w_own, format='%.0f %%', min_value=0, max_value=100),
        w_multi: st.column_config.ProgressColumn(w_multi, format='%.0f %%', min_value=0, max_value=100)})


def _sector_table(rows: list, uni: str = 'us', rows_us: list | None = None):
    if not rows:
        return
    st.markdown(f"#### {t(f'brief.sectors_{uni}')}")
    _sector_df(rows)
    st.caption(t(f'brief.sectors_caption_{uni}'))
    if rows_us:
        with st.expander(t('brief.sectors_us_cmp'), expanded=False):
            _sector_df(rows_us)
            st.caption(t('brief.sectors_caption_us'))


def _trend(tb: dict):
    rows = (tb or {}).get('rows') or []
    if not rows:
        return
    st.markdown(f"#### {t('brief.trend', n=tb.get('n', len(rows)))}")
    df = pd.DataFrame(rows)
    df.insert(0, 'link', df['ticker'].map(_viewer))
    df = df.drop(columns=['ticker'])
    st.dataframe(df, hide_index=True, use_container_width=True, column_config={
        'link': st.column_config.LinkColumn(t('brief.col_ticker'), display_text=r'/asset\?symbol=(.*)')})
    st.caption(t('brief.trend_caption'))


def _hype(h: dict | None, cur: str):
    """Weekly reports only (``briefing_hype``)."""
    v = briefing_hype.view(h, t, cur)
    if not v:
        return
    st.markdown(f"#### {v['title']}")
    st.markdown('  \n'.join(v['lines']))
    if v['held']:
        st.markdown(f"**{t('brief.hype_held')}**\n" + '\n'.join(
            f'- [{tk}]({_viewer(tk)}) {name}: {text}' for tk, name, text in v['held']))
    else:
        st.markdown(v['held_none'])
    if v['rows']:
        st.markdown(f"**{v['new_title']}**")
        df = pd.DataFrame(v['rows'], columns=v['columns'])
        tick, _, _, over, cap, pe = v['columns']
        df[tick] = df[tick].map(_viewer)
        df[[over, cap, pe]] = df[[over, cap, pe]].astype(float)
        st.dataframe(df, hide_index=True, width='stretch', column_config={
            tick: st.column_config.LinkColumn(tick, display_text=r'/asset\?symbol=(.*)'),
            **{c: st.column_config.NumberColumn(c, format=f) for c, f in ((over, '%.0f'), (cap, '%.1f'), (pe, '%.1f'))}})
    st.caption(' '.join(v['notes']))


def _dark() -> bool:
    try:
        return (st.context.theme.type or 'light') == 'dark'
    except Exception:
        return False


def _charts(charts: dict, which: str, lang: str, expanded: bool):
    """Trend charts (own positions or indices); collapsed in the daily view."""
    items = (charts or {}).get(which) or []
    if not items:
        return
    own, idx = briefing_export.charts_section({which: items}, lang, _dark(), _viewer,
                                                  img=True)  # st.html drops inline <svg>
    body = own or idx
    label = t('brief.charts_own' if which == 'own' else 'brief.charts_idx')
    up = sum(1 for x in items if x.get('trend') == 'up')
    down = sum(1 for x in items if x.get('trend') == 'down')
    head = f"{label} ({t('brief.chart_count', n=len(items), up=up, down=down)})"
    with st.expander(head, expanded=expanded):
        st.html(body)
        if which == 'own':
            st.caption(t('brief.charts_caption'))


def _events(ev: list):
    if not ev:
        return
    st.markdown(f"#### {t('brief.events', days=briefing.EVENT_DAYS)}")
    st.dataframe(pd.DataFrame([{
        t('brief.col_date'): e['date'], 'link': _viewer(e['ticker']), t('brief.col_name'): e['name'],
        t('brief.col_event'): (t('brief.ev_earnings') + (' ' + t('brief.ev_estimate') if e.get('estimate') else ''))
        if e['kind'] == 'earnings' else (t('brief.ev_exdiv') + (' ' + t('brief.ev_agm') if e.get('agm') else ''))}
        for e in ev]), hide_index=True, use_container_width=True, column_config={
        'link': st.column_config.LinkColumn(t('brief.col_ticker'), display_text=r'/asset\?symbol=(.*)')})


def _news(news: list):
    if not news:
        return
    st.markdown(f"#### {t('brief.news')}")
    for n in news:
        st.markdown(f"**{n['ticker']}**  \n" + '  \n'.join(
            f"[{i['title']}]({i['link']}) <span style='color:grey;font-size:0.8em'>{i['published']}</span>"
            for i in n['items']), unsafe_allow_html=True)


def render_report(rep: dict):
    p = rep['payload']
    cur = p.get('currency', '')
    weekly = rep['kind'] == 'weekly'
    day = pd.Timestamp(rep['date'])
    if weekly:
        st.subheader(t('brief.title_weekly', week=day.isocalendar()[1], date=day.strftime('%d.%m.%Y')))
    else:
        st.subheader(t('brief.title_daily', date=day.strftime('%d.%m.%Y')))
    c1, c2 = st.columns([3, 1])
    c1.caption(t('brief.created', ts=rep.get('created', '')[:16].replace('T', ' ')))
    try:
        c2.download_button(t('brief.export_btn'), data=briefing_export.to_html(rep).encode('utf-8'),
                           file_name=briefing_export.file_name(rep), mime='text/html',
                           help=t('brief.export_help'), key=f"brief_export_{rep['date']}_{rep['kind']}",
                           width='stretch')
    except Exception:
        logger.warning('briefing page: export failed', exc_info=True)
    if rep.get('ai_text'):
        st.info(rep['ai_text'], icon='🤖')
    _actions(p.get('actions'), cur)
    _plan(p.get('plan'))
    att = None if weekly else p.get('attention')
    if att is not None:
        st.caption(t('brief.att_caption', days=briefing.REMIND_BDAYS))
    lang = p.get('language') or 'de'
    for src in briefing.report_sources(p):
        _depot(src, (p.get('depots') or {}).get(src) or {},
               (p.get('changes_day') or {}).get(src) or {},
               (p.get('changes_week') or {}).get(src) or {}, cur, weekly,
               None if att is None else (att.get(src) or {}), hint=bool(p.get('bond_hint')))
        if src == 'own':
            _charts(briefing.with_since_buy(p.get('charts') or {}, p.get('depots')), 'own', lang,
                    expanded=weekly)
    _trails(p.get('trails') or {}, cur, collapsed=att is not None)
    _market(p.get('market') or {}, p.get('sectors') or {}, p.get('changes_week') or {},
            _universe(p), p.get('sectors_us') or {})
    _indices(p.get('indices') or [])
    _charts(p.get('charts') or {}, 'indices', lang, expanded=weekly)
    _sector_table(p.get('sector_table') or [], _universe(p), p.get('sector_table_us') or [])
    _events(p.get('events') or [])
    _trend(p.get('trend') or {})
    _hype(p.get('hype'), cur)
    _news(p.get('news') or [])
    if p.get('errors'):
        with st.expander(t('brief.errors', n=len(p['errors'])), expanded=False):
            st.json(p['errors'])
    st.caption(t('brief.disclaimer') + (' ' + t('brief.disclaimer_ai') if rep.get('ai_text') else ''))


def _candidate_settings(username: str, db_path: str, is_admin: bool):
    """Switch for the candidate-funnel block (off by default), saved per archive owner."""
    cs = briefing.candidate_settings(username, db_path, is_admin)
    with st.expander(t('brief.cand_settings'), expanded=False):
        with st.form('brief_cand'):
            on = st.checkbox(t('brief.cand_enabled'), value=cs['enabled'])
            top = st.number_input(t('brief.cand_top'), min_value=1, max_value=briefing.CANDIDATE_MAX_TOP,
                                  value=int(cs['top']), step=1)
            save = st.form_submit_button(t('brief.cand_save'))
        st.caption(t('brief.cand_hint'))
        if save:
            try:
                briefing.save_candidate_settings(username, {'enabled': bool(on), 'top': int(top)},
                                                 db_path, is_admin)
                st.success(t('brief.cand_saved'))
            except Exception as exc:
                logger.warning('briefing page: saving candidate settings failed', exc_info=True)
                st.error(str(exc))


def _verdict(username: str, db_path: str, currency: str, is_admin: bool) -> None:
    """What the monthly routine asks for today (band, crisis plan, age of the briefing)."""
    from tradinglib import page_verdict as pv
    try:
        steps = pv.plan_steps(username, db_path, currency, is_admin)
    except Exception:
        logger.warning('briefing page: verdict not readable', exc_info=True)
        return
    pv.render(pv.routine(steps['routine'], steps['split']), 'brief')


def render(username: str = 'admin', db_path: str = 'database', date: str | None = None,
           kind: str | None = None, is_admin: bool = False, currency: str = 'EUR'):
    st.markdown(f"## {t('brief.page_title')}")
    _verdict(username, db_path, currency, is_admin)
    who = briefing.owner(username, is_admin)
    arch = briefing.archive(db_path, who)

    sel = st.session_state.get('_brief_sel')
    if date and (not sel or st.session_state.get('_brief_url') != (date, kind)):
        st.session_state['_brief_url'] = (date, kind)
        sel = (date, kind if kind in briefing.KINDS else 'daily')
    if not sel and not arch.empty:
        sel = (arch.iloc[0]['date'], arch.iloc[0]['kind'])
    sel = sel or (dt.date.today().isoformat(), 'daily')

    left, right = st.columns([1, 3])
    with left:
        picked = _calendar(arch, sel)
        if picked:
            st.session_state['_brief_sel'] = picked
            st.rerun()
        kinds = set(arch[arch['date'] == sel[0]]['kind']) if not arch.empty else set()
        if len(kinds) > 1:
            k = st.radio(t('brief.kind'), ['daily', 'weekly'], index=['daily', 'weekly'].index(sel[1]),
                         format_func=lambda x: t(f'brief.kind_{x}'), horizontal=True, key='brief_kind')
            if k != sel[1]:
                st.session_state['_brief_sel'] = (sel[0], k)
                st.rerun()
        # Everybody may build today's report again (it replaces the one of the day);
        # only admins get the AI option -- for other users briefing.run never uses AI.
        with st.expander(t('brief.create'), expanded=arch.empty):
            with st.form('brief_create'):
                ck = st.radio(t('brief.kind'), ['daily', 'weekly'],
                              format_func=lambda x: t(f'brief.kind_{x}'), horizontal=True)
                use_ai = st.checkbox(t('brief.create_ai'), value=True) if is_admin else False
                go = st.form_submit_button(t('brief.create_btn'))
            st.caption(t('brief.create_hint') if is_admin else t('brief.create_hint_user'))
            if go:
                with st.spinner(t('brief.creating')):
                    try:
                        rep = briefing.run(username, db_path, kind=ck, notify=False,
                                           ai=use_ai, force=True)
                        st.session_state['_brief_sel'] = (rep['date'], rep['kind'])
                        st.rerun()
                    except Exception as exc:
                        logger.warning('briefing page: create failed', exc_info=True)
                        st.error(str(exc))
        _candidate_settings(username, db_path, is_admin)
    with right:
        rep = briefing.load(sel[0], sel[1], db_path, who)
        if rep is None:
            st.info(t('brief.none') if is_admin else t('brief.none_user'))
        else:
            render_report(rep)
