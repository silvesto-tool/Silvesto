"""Asset allocation page (?asset_allocation=true): target against depot, risk barometer, candidates.

All figures come from :mod:`tradinglib.asset_allocation` and
:mod:`tradinglib.asset_allocation_candidates`; this module only renders. Settings are stored by
a button, never by an on_change callback.
"""
from __future__ import annotations

import datetime as dt
import logging
from urllib.parse import quote

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# module import, not 'from tradinglib import ...': see sector_compare_page
import tradinglib.asset_allocation as al
import tradinglib.asset_allocation_candidates as ac
import tradinglib.bond_maturity as mat
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_BLUE, _RED, _INK = '#2a78d6', '#e34948', '#7a7a78'
_GRID = 'rgba(128,128,128,0.15)'


@st.cache_data(ttl=600, show_spinner=False)
def _table(db_path: str, day: str, stamp: float) -> pd.DataFrame:
    return al.monthly(al.load_series(db_path), day)


@st.cache_data(ttl=600, show_spinner=False)
def _positions(username: str, db_path: str, currency: str) -> pd.DataFrame:
    return al.positions(username, db_path, currency)


@st.cache_data(ttl=3600, show_spinner=False)
def _rated(indices: tuple, db_path: str, currency: str, day: str) -> pd.DataFrame:
    df = ac.load_stocks(indices, db_path, currency)
    return ac.rate(df) if not df.empty else df


@st.cache_data(ttl=3600, show_spinner=False)
def _prices(tickers: tuple, db_path: str, day: str) -> pd.DataFrame:
    return ac.price_state(tickers, db_path)


@st.cache_data(ttl=3600, show_spinner=False)
def _funds(cls: str, db_path: str, currency: str, day: str) -> pd.DataFrame:
    return ac.pick_funds(ac.load_funds(cls, db_path, currency))


@st.cache_data(ttl=3600, show_spinner=False)
def _yields(currency: str, day: str) -> tuple:
    mat.ensure_fresh(currency)
    return mat.yields(currency)


def _num(x, digits: int = 1, sign: bool = False) -> str:
    """Number in the notation of the display language, '–' without a value."""
    if x is None or pd.isna(x):
        return '–'
    s = f'{x:{"+" if sign else ""},.{digits}f}'
    return s.translate(str.maketrans(',.', '.,')) if t('al.decimal') == ',' else s


def _stamp() -> float:
    """Changes with every measurement, so that the cached table follows."""
    import os
    path = al.credit.db_path()
    return max((os.path.getmtime(p) for p in (path, path + '-wal') if os.path.exists(p)), default=0.0)


def render(username: str = '', db_path: str = 'database', currency: str = 'EUR',
           is_admin: bool = False) -> None:
    st.title(t('al.title'))
    st.caption(t('al.subtitle'))
    table = _table(db_path, dt.date.today().isoformat(), _stamp())
    tab_split, tab_risk, tab_cand = st.tabs(
        [t('al.tab_split'), t('al.tab_risk'), t('al.tab_candidates')], key='al_tabs', on_change='rerun')
    with tab_split:
        want = _split(table, username, db_path, currency)
        if want['bonds'] > 0:
            _maturity(username, currency)
    with tab_risk:
        _risk(table, db_path, is_admin)
    with tab_cand:
        if tab_cand.open:                # reads the prices of several hundred funds
            _candidates(username, db_path, currency)


# ---------------------------------------------------------------------------
# target and depot
# ---------------------------------------------------------------------------

def _settings_form(opt: dict, username: str) -> dict:
    with st.form('al_form'):
        mode = st.radio(t('al.mode'), al.MODES, index=al.MODES.index(opt['mode']), horizontal=True,
                        format_func=lambda m: t(f'al.mode_{m}'), help=t('al.mode_help'))
        cols = st.columns(5)
        new = {'mode': mode}
        for c, cls in zip(cols, al.CLASSES):
            new[cls] = c.number_input(f"{t(f'al.cls_{cls}')} (%)", 0, 100, int(opt[cls]), step=5)
        new['band'] = cols[3].number_input(t('al.band'), 1, 20, int(opt['band']), help=t('al.band_help'))
        new['shift'] = cols[4].number_input(t('al.shift'), 0, 20, int(opt['shift']), help=t('al.shift_help'))
        if st.form_submit_button(t('al.save'), type='primary'):
            why = al.problem(new)
            if why:
                st.error(t(f'al.problem_{why}', total=_num(sum(new[c] for c in al.CLASSES), 0), max=al.MAX_CLASS))
            else:
                al.save_settings(username, new)
                st.success(t('al.saved'))
                return al.clean(new)
    return opt


def _split(table: pd.DataFrame, username: str, db_path: str, currency: str) -> dict[str, float]:
    """Target against depot; returns the target in force."""
    opt = _settings_form(al.settings(username), username)
    now = al.decision(table)
    want = al.target(opt, now['alert'])
    text = ' / '.join(f"{t(f'al.cls_{c}')} {_num(want[c], 0)} %" for c in al.CLASSES)
    st.markdown(f"**{t('al.target_now')}** {text}")
    if opt['mode'] == 'variable':
        if now['alert'] is None:
            st.warning(t('al.no_verdict', n=now['readable'], min=al.MIN_SIGNALS))
        else:
            st.caption(t('al.verdict_on' if now['alert'] else 'al.verdict_off', n=now['warnings'],
                         total=now['readable'], day=now['day'].strftime('%d.%m.%Y'), at=al.ALERT_AT))
    _profile_hint(opt, username)

    pos = _positions(username, db_path, currency)
    if pos.empty:
        st.info(t('al.no_positions'))
        return want
    split = pos[pos['cls'] != al.OTHER]
    plan, due = al.plan(split, want, opt['band'])
    if due:
        # name the classes, otherwise the warning seems to be about whichever weight was just changed
        off = plan[plan['gap'].abs() > opt['band'] + 1e-9]
        st.warning(t('al.due', band=_num(opt['band'], 0), classes=', '.join(
            t('al.due_class', cls=t(f'al.cls_{c}'), share=_num(r['share'], 0), target=_num(r['target'], 0))
            for c, r in off.iterrows())))
    else:
        st.success(t('al.not_due', band=_num(opt['band'], 0)))
    st.plotly_chart(_split_chart(plan, opt['band']), width='stretch', key='al_split_chart')
    st.dataframe(pd.DataFrame({
        t('al.col_class'): [t(f'al.cls_{c}') for c in plan.index],
        t('al.col_value', cur=currency): [_num(v, 0) for v in plan['value']],
        t('al.col_share'): [f'{_num(v)} %' for v in plan['share']],
        t('al.col_target'): [f'{_num(v, 0)} %' for v in plan['target']],
        t('al.col_gap'): [f"{_num(v, 1, True)}" for v in plan['gap']],
        t('al.col_move', cur=currency): [_num(v, 0, True) if abs(v) >= 1 else '–' for v in plan['move']],
    }), hide_index=True, width='stretch')
    if due:
        st.caption(t('al.move_note'))
    with st.expander(t('al.positions', n=len(pos))):
        st.caption(t('al.positions_note'))
        order = {c: i for i, c in enumerate(al.CLASSES + (al.OTHER,))}
        show = pos.sort_values(['cls', 'value'], key=lambda s: s.map(order) if s.name == 'cls' else -s)
        st.dataframe(pd.DataFrame({
            t('al.col_class'): [t(f'al.cls_{c}') for c in show['cls']],
            t('al.col_ticker'): show['ticker'].to_numpy(), t('al.col_name'): show['name'].to_numpy(),
            t('al.col_value', cur=currency): show['value'].round(0).to_numpy()}),
            hide_index=True, width='stretch')
    return want


def _profile_hint(opt: dict, username: str) -> None:
    """Warn when the split and the risk profile ask for different amounts of risk.

    Compared with the weights the user entered: a shift by the barometer is temporary.
    """
    from tradinglib import bond_mix as bm, risk_profile as rp
    name = rp.settings(username)['profile']
    vol = bm.settings(username, name)
    gap = mat.profile_gap(opt['stocks'], vol['target_vol'])
    if not gap:
        return
    pct = _num(vol['target_vol'] * 100, 0 if abs(vol['target_vol'] * 100 % 1) < 1e-6 else 1)
    source = (t('al.profile_source', name=t(f'risk.name_{name}'), vol=pct)
              if abs(vol['target_vol'] - bm.target_for(name)) < 1e-9 else t('al.profile_source_own', vol=pct))
    st.warning(t('al.profile_gap', source=source, expected=_num(gap['expected'], 0), stocks=_num(opt['stocks'], 0),
                 effect=t('al.profile_fewer' if gap['expected'] > opt['stocks'] else 'al.profile_more'),
                 nearest=t(f"risk.name_{gap['nearest']}")))


def _maturity(username: str, currency: str) -> None:
    """Which maturities the bond part should have, and what a rate change costs."""
    from tradinglib import bond_mix as bm
    st.subheader(t('al.mat_head'))
    dur = mat.durations(currency)
    horizon = bm.settings(username)['horizon']
    lo, hi, split = mat.fitting(horizon, dur)
    parts = ', '.join(f"{_num(w * 100, 0)} % {t(f'bm.mat.{m}')}" for m, w in split.items() if w > 0)
    st.markdown(t('al.mat_fit', horizon=_num(horizon, 0), lo=_num(lo), hi=_num(hi), split=parts))
    now, day = _yields(currency, dt.date.today().isoformat())
    if not now:
        st.caption(t('al.mat_no_yields' if currency in mat.REGION else 'al.mat_no_curve', cur=currency))
        return
    df = mat.table(now, dur)
    st.dataframe(pd.DataFrame({
        t('al.mat_col'): [t(f'bm.mat.{m}') for m in df.index],
        t('al.mat_yield'): [f'{_num(v, 2)} %' for v in df['yield']],
        t('al.mat_duration'): [_num(v) for v in df['duration']],
        t('al.mat_up'): [f'{_num(v, 1, True)} %' for v in df['up']],
        t('al.mat_down'): [f'{_num(v, 1, True)} %' for v in df['down']],
    }), hide_index=True, width='stretch')
    extra, used_up = mat.advantage(df)
    st.markdown(t('al.mat_advantage', extra=_num(extra, 2), rise=_num(used_up, 2)) if extra > 0
                else t('al.mat_no_advantage', less=_num(-extra, 2)))
    st.caption(t(f'al.mat_note_{mat.REGION[currency]}', day=day.strftime('%d.%m.%Y')) + ' ' + t('al.mat_note'))


def _split_chart(plan: pd.DataFrame, band: float) -> go.Figure:
    """Share per class as a bar, the target as a line with its band."""
    names = [t(f'al.cls_{c}') for c in plan.index]
    fig = go.Figure(go.Bar(
        x=plan['share'], y=names, orientation='h', width=0.5, marker_color=_BLUE,
        text=[f'{_num(v)} %' for v in plan['share']], textposition='inside', insidetextanchor='start',
        hovertemplate='%{y}: %{x:.1f} %<extra></extra>', showlegend=False))
    for i, (_, r) in enumerate(plan.iterrows()):
        fig.add_shape(type='rect', x0=max(r['target'] - band, 0), x1=r['target'] + band, y0=i - 0.38, y1=i + 0.38,
                      fillcolor=_INK, opacity=0.22, line_width=0, layer='above')
        fig.add_shape(type='line', x0=r['target'], x1=r['target'], y0=i - 0.38, y1=i + 0.38,
                      line=dict(color=_INK, width=3))
    fig.update_layout(height=210, margin=dict(l=10, r=10, t=30, b=30), bargap=0.4,
                      title=dict(text=t('al.chart_title', band=_num(band, 0)), font=dict(size=13)),
                      xaxis=dict(range=[0, 100], ticksuffix=' %', gridcolor=_GRID),
                      yaxis=dict(autorange='reversed', automargin=True))
    return fig


# ---------------------------------------------------------------------------
# risk barometer
# ---------------------------------------------------------------------------

def _reading(name: str, r: pd.Series) -> str:
    value, change = r['value'], r['change']
    if pd.isna(value):
        return '–'
    return t(f'al.read_{name}', value=_num(value, 0 if name == 'trend' else 2 if name in ('spread', 'financial') else 1),
             change=_num(change, 2 if name == 'spread' else 1, True))


def _risk(table: pd.DataFrame, db_path: str, is_admin: bool) -> None:
    st.caption(t('al.risk_intro', at=al.ALERT_AT))
    if is_admin and st.button(t('al.measure')):
        with st.spinner(t('al.measuring')):
            try:
                res = al.measure(db_path)
            except Exception as e:
                logger.exception('risk barometer failed')
                st.error(t('al.measure_failed', error=e))
                return
        if res['failed']:
            st.warning(t('al.measure_partly', names=', '.join(t(f'al.sig_{n}') for n in res['failed'])))
        table = al.monthly(al.load_series(db_path))
    c = al.counts(table)
    last = c.iloc[-1]
    if not last['readable']:
        st.info(t('al.never_measured'))
        return
    now = al.decision(table)
    a, b = st.columns(2)
    a.metric(t('al.today'), t('al.of', n=int(last['warnings']), total=int(last['readable'])))
    b.metric(t('al.in_force'), t('al.of', n=now['warnings'], total=now['readable']),
             help=t('al.in_force_help'))
    icon = {1.0: '🔴', 0.0: '🟢'}
    rows = [{t('al.col_sign'): t(f'al.sig_{n}'), t('al.col_reading'): _reading(n, table[n].iloc[-1]),
             t('al.col_rule'): t(f'al.rule_{n}'),
             t('al.col_state'): (f"{icon[w]} {t('al.warn' if w else 'al.calm')}"
                                 if pd.notna(w := table[n]['warn'].iloc[-1]) else f"⚪ {t('al.unknown')}")}
            for n in al.SIGNALS]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width='stretch')
    st.plotly_chart(_history_chart(c), width='stretch', key='al_history')
    st.caption(t('al.history_note'))
    log = al.log()
    if not log.empty:
        with st.expander(t('al.log')):
            st.dataframe(pd.DataFrame(
                {t('al.col_day'): log.index,
                 **{t(f'al.sig_{n}'): [icon.get(v, '⚪') for v in log[n]] for n in al.SIGNALS}}),
                hide_index=True, width='stretch')
    with st.expander(t('al.measured_title')):
        st.markdown(t('al.measured_text'))


def _history_chart(c: pd.DataFrame) -> go.Figure:
    c = c[c['readable'] >= al.MIN_SIGNALS]
    fig = go.Figure(go.Bar(
        x=c.index, y=c['warnings'], marker_line_width=0,
        marker_color=np.where(c['warnings'] >= al.ALERT_AT, _RED, _BLUE),
        hovertemplate='%{x|%m/%Y}: %{y:.0f}<extra></extra>'))
    fig.add_hline(y=al.ALERT_AT, line=dict(color=_INK, width=1, dash='dot'))
    fig.update_layout(height=230, margin=dict(l=10, r=10, t=30, b=20), bargap=0, showlegend=False,
                      title=dict(text=t('al.history_title'), font=dict(size=13)),
                      yaxis=dict(range=[0, len(al.SIGNALS)], dtick=1, gridcolor=_GRID))
    return fig


# ---------------------------------------------------------------------------
# candidates
# ---------------------------------------------------------------------------

def _viewer_url(ticker: str) -> str:
    return f'/asset?symbol={quote(str(ticker))}&details=true'


def _candidates(username: str, db_path: str, currency: str) -> None:
    import tradinglib.sector_compare as sc
    st.caption(t('al.cand_intro'))
    opt = ac.settings(username)
    options = sc.indices(db_path)
    if not options:
        st.info(t('al.no_stocks'))
        return
    with st.form('al_cand_form'):
        new = {'indices': st.multiselect(t('al.indices'), options, [i for i in opt['indices'] if i in options])}
        new['balanced'] = st.radio(t('al.balance'), ac.BALANCED, ac.BALANCED.index(opt['balanced']), horizontal=True,
                                   format_func=lambda n: t('al.balance_on', n=n) if n else t('al.balance_off'),
                                   help=t('al.balance_help'))
        keys = ('min_cap', 'min_yield', 'max_payout', 'per_sector', 'count', 'min_home')
        for c, key in zip(st.columns(len(keys)), keys):
            lo, hi = ac.LIMITS[key]
            kind = type(ac.DEFAULTS[key])
            new[key] = c.number_input(t(f'al.opt_{key}', cur=currency), kind(lo), kind(hi), kind(opt[key]),
                                      help=t(f'al.opt_{key}_help', cur=currency))
        if st.form_submit_button(t('al.apply'), type='primary'):
            ac.save_settings(username, new)
            opt = ac.clean(new)
    day = dt.date.today().isoformat()
    held = set(_positions(username, db_path, currency)['ticker'])

    st.subheader(t('al.cls_stocks'))
    with st.spinner(t('al.loading')):
        rated = _rated(tuple(opt['indices']), db_path, currency, day)
        found, why, cut = ac.pick_stocks(rated, opt, currency)
    if found.empty:
        st.info(t('al.no_stocks') if rated.empty else t('al.none_left'))
    else:
        with st.spinner(t('al.loading')):
            found = found.join(_prices(tuple(found.index), db_path, day))
        _stock_table(found, held, currency)
    if len(why):
        st.caption(t('al.left_out', n=len(rated)) + ' '
                   + ', '.join(f"{t(f'al.why_{k}')} {n}" for k, n in why.items()))
    if len(found):
        st.caption(_cut_text(cut, len(found), opt, currency))
    for cls in ('bonds', 'commodities'):
        st.subheader(t(f'al.cls_{cls}'))
        with st.spinner(t('al.loading')):
            funds = _funds(cls, db_path, currency, day)
        if funds.empty:
            st.info(t('al.no_funds'))
        else:
            _fund_table(funds, held, currency, cls)
    st.caption(t('al.cand_note'))


def _cut_text(cut: dict, listed: int, opt: dict, currency: str) -> str:
    """How many stocks pass all filters, and why some of them are not in the list."""
    missing = cut['sector'] + cut['length'] + cut['double']
    out = [t('al.cut_passed', n=listed + missing, listed=listed)]
    if missing:
        bits = [t(f'al.cut_{k}', n=cut[k], max=opt['balanced'] or opt['per_sector'], count=opt['count'])
                for k in ('sector', 'length', 'double') if cut[k]]
        out.append(t('al.cut_missing', n=missing) + ' ' + '; '.join(bits) + '.')
    if opt['balanced']:
        out.append(t('al.cut_abroad', n=cut['abroad'], listed=listed, cur=cut['main']))
        if cut['short']:
            out.append(t('al.cut_short', max=opt['balanced'],
                         sectors=', '.join(f'{s} ({n})' for s, n in cut['short'].items())))
        return ' '.join(out)
    out.append(t('al.cut_home', n=cut['home'], listed=listed, cur=currency))
    if cut['home'] < cut['wanted']:
        out.append(t('al.cut_home_short', n=cut['wanted'], cur=currency))
    return ' '.join(out)


def _link() -> st.column_config.LinkColumn:
    return st.column_config.LinkColumn(t('al.col_ticker'), display_text=r'symbol=([^&]+)')


def _stock_table(df: pd.DataFrame, held: set, currency: str) -> None:
    score = {k: st.column_config.ProgressColumn(t(f'al.part_{k}'), min_value=0, max_value=100, format='%.0f',
                                                help=t(f'al.part_{k}_help')) for k in ac.PARTS + ('score',)}
    show = pd.DataFrame({
        'ticker': [_viewer_url(x) for x in df.index], 'name': df['name'], 'sector': df['sector'],
        'score': df['score'], **{p: df[p] for p in ac.PARTS},
        'pe': df['fwd_pe'], 'roe': df['returnOnEquity'] * 100, 'dy': df['dividendYield'],
        'payout': df['payoutRatio'] * 100, 'cap': df['market_cap'],
        'ret': df['ret_12m'], 'high': df['from_high'],
        'note': [', '.join([t('al.held')] * (tk in held)
                           + [t(f'al.{k}') for k in ('hot', 'fallen', 'yield_jump') if df.at[tk, k]])
                 for tk in df.index]})
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'ticker': _link(), 'name': t('al.col_name'), 'sector': t('al.col_sector'), **score,
        'pe': st.column_config.NumberColumn(t('al.col_pe'), format='%.1f'),
        'roe': st.column_config.NumberColumn(t('al.col_roe'), format='%.0f'),
        'dy': st.column_config.NumberColumn(t('al.col_yield'), format='%.1f'),
        'payout': st.column_config.NumberColumn(t('al.col_payout'), format='%.0f'),
        'cap': st.column_config.NumberColumn(t('al.col_cap', cur=currency), format='%.0f'),
        'ret': st.column_config.NumberColumn(t('al.col_ret'), format='%.0f', help=t('al.col_ret_stock_help')),
        'high': st.column_config.NumberColumn(t('al.col_high'), format='%.0f', help=t('al.col_high_help')),
        'note': st.column_config.TextColumn(t('al.col_note'), help=t(
            'al.note_help', hot=_num(ac.HOT, 0), fallen=_num(-ac.FALLEN, 0)))})


def _fund_table(df: pd.DataFrame, held: set, currency: str, cls: str) -> None:
    show = pd.DataFrame({
        'ticker': [_viewer_url(x) for x in df.index], 'kind': [t(f'al.kind_{k}') for k in df['kind']],
        'name': df['name'], 'cost': df['cost'], 'dy': df['yield'], 'turnover': df['turnover'] / 1e6,
        'ret': df['ret_12m'], 'note': [t('al.held') if tk in held else '' for tk in df.index]})
    if cls == 'commodities':
        show = show.drop(columns='dy')
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'ticker': _link(), 'kind': t('al.col_kind'), 'name': t('al.col_name'),
        'cost': st.column_config.NumberColumn(t('al.col_cost'), format='%.2f'),
        'dy': st.column_config.NumberColumn(t('al.col_yield'), format='%.1f', help=t('al.fund_yield_help')),
        'turnover': st.column_config.NumberColumn(t('al.col_turnover', cur=currency), format='%.1f'),
        'ret': st.column_config.NumberColumn(t('al.col_ret'), format='%.1f', help=t('al.col_ret_help')),
        'note': t('al.col_note')})
