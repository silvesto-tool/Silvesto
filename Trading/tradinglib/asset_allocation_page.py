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
import tradinglib.currency_mix as cm
import tradinglib.stock_styles as ss
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_BLUE, _RED, _INK = '#2a78d6', '#e34948', '#7a7a78'
_GRID = 'rgba(128,128,128,0.15)'
_GREEN = '#2e9e5b'
_ORANGE = '#d9822b'
_DIV_KEY = '_al_with_dividends'       # once a backtest ran, the panel with dividends is used
_BT_KEY = '_al_backtest'


@st.cache_data(ttl=600, show_spinner=False)
def _table(db_path: str, day: str, stamp: float) -> pd.DataFrame:
    return al.monthly(al.load_series(db_path), day)


@st.cache_data(ttl=600, show_spinner=False)
def _positions(username: str, db_path: str, currency: str) -> pd.DataFrame:
    return al.positions(username, db_path, currency)


@st.cache_data(ttl=600, show_spinner=False)
def _held_meta(tickers: tuple, db_path: str, day: str) -> pd.DataFrame:
    return ac.held_meta(list(tickers), db_path)


@st.cache_data(ttl=3600, show_spinner=False)
def _rated(indices: tuple, db_path: str, currency: str, day: str) -> pd.DataFrame:
    df = ac.load_stocks(indices, db_path, currency)
    return ac.rate(df) if not df.empty else df


@st.cache_data(ttl=3600, show_spinner=False)
def _prices(tickers: tuple, db_path: str, day: str) -> pd.DataFrame:
    return ac.price_state(tickers, db_path)


@st.cache_data(ttl=86400, show_spinner=False)
def _dividends(tickers: tuple, day: str) -> dict:
    import tradinglib.depot_evolution as de
    return de.load_dividends(tickers, workers=8)


# Investable benchmark of the replay: a world ETF as it could be bought back then
# (later fallers and failures included), in its quote currency.
ETFS = {'SPYI.DE': ('MSCI ACWI IMI', 'EUR'), 'EUNL.DE': ('MSCI World', 'EUR')}
ETF_DEFAULT = 'SPYI.DE'
ETF_KEY = 'etf'                 # row / curve key of the ETF in the replay


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _etf_level(ticker: str, currency: str, db_path: str) -> pd.Series:
    """Daily total-return level of *ticker* in *currency* (empty when no prices came)."""
    from tradinglib import factor_depot as fd
    try:
        out = fd.load_total_returns([ticker], currency, db_path, {ticker: ETFS.get(ticker, ('', currency))[1]})
    except Exception:
        logger.exception('ETF benchmark %s not loaded', ticker)
        return pd.Series(dtype=float)
    lv = out.get(ticker, pd.Series(dtype=float))
    if len(lv) and getattr(lv.index, 'tz', None) is not None:
        lv.index = lv.index.tz_localize(None)
    return lv


def etf_curve(level: pd.Series, bench: pd.Series) -> pd.Series:
    """*level* over the span of *bench*, starting at bench's value on the ETF's first day
    (1.0 when the ETF covers the whole span), so both lines share one scale."""
    if level is None or len(level) < 2 or bench is None or len(bench) < 2:
        return pd.Series(dtype=float)
    lv = level[(level.index >= bench.index[0]) & (level.index <= bench.index[-1])].dropna()
    if len(lv) < 2:
        return pd.Series(dtype=float)
    return lv / lv.iloc[0] * float(bench.asof(lv.index[0]))


@st.cache_resource(ttl=43200, max_entries=2, show_spinner=False)
def _panel(tickers: tuple, currencies: tuple, db_path: str, currency: str, day: str, with_div: bool) -> dict:
    """Price (and dividend) history of the universe; shared, not copied (several 100 MB)."""
    div = _dividends(tickers, day) if with_div else None
    return ss.load_panel(list(tickers), dict(currencies), db_path, currency, dividends=div)


@st.cache_data(ttl=3600, show_spinner=False)
def _funds(cls: str, db_path: str, currency: str, day: str) -> pd.DataFrame:
    return ac.pick_funds(ac.load_funds(cls, db_path, currency))


@st.cache_data(ttl=3600, show_spinner=False)
def _yields(currency: str, day: str) -> tuple:
    mat.ensure_fresh(currency)
    return mat.yields(currency)


# Form fields that feed the replay: grey = every line, blue = the rules (blue line and table).
# The same colours mark the rows of the key above the chart.
_TAG = {'all': 'gray', 'rule': 'blue'}


def _tag(label: str, group: str) -> str:
    """*label* with the background of its replay group (see ``_TAG``)."""
    return f':{_TAG[group]}-background[{label}]'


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
    from tradinglib.my_profile_page import render_basis
    render_basis(username, ('profile', 'split', 'tax', 'cash'), currency, key='al')
    top = st.container()                 # the verdict, filled after the form may have saved
    table = _table(db_path, dt.date.today().isoformat(), _stamp())
    tab_split, tab_risk, tab_cand, tab_tranche = st.tabs(
        [t('al.tab_split'), t('al.tab_risk'), t('al.tab_candidates'), t('tr.tab')],
        key='al_tabs', on_change='rerun')
    want = {c: 0.0 for c in al.CLASSES}
    with tab_split:
        want = _split(table, username, db_path, currency)
        if want['bonds'] > 0:
            _maturity(username, currency)
    with tab_risk:
        _risk(table, db_path, is_admin)
    with tab_cand:
        if tab_cand.open:                # reads the prices of several hundred funds
            _candidates(username, db_path, currency, want)
    with tab_tranche:
        if tab_tranche.open:
            import tradinglib.tranche_page as tpg
            tpg.render(username, db_path, currency, want, float(ac.settings(username)['amount']))
    _verdict(top, username, db_path, currency, is_admin)


def _verdict(top, username: str, db_path: str, currency: str, is_admin: bool) -> None:
    from tradinglib import page_verdict as pv
    try:
        steps = pv.plan_steps(username, db_path, currency, is_admin)
    except Exception:
        logger.warning('asset allocation: verdict not readable', exc_info=True)
        return
    pv.render(pv.allocation(steps['split']), 'al', top)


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

    from tradinglib import depot_risk as dr
    deposits = dr.cash_total(username)
    pos = al.with_deposits(_positions(username, db_path, currency), deposits, t('al.deposits_name'))
    if pos.empty:
        st.info(t('al.no_positions'))
        return want
    if deposits > 0:
        st.caption(t('al.deposits_counted', amount=_num(deposits, 0), cur=currency))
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
    if is_admin:
        # Same command as the weekly scheduler job, run in a pop-up with live output.
        from tradinglib import data_jobs, run_dialog
        run_dialog.offer(data_jobs.risk_barometer(), label=t('al.measure'), key='al_measure')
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


def _candidates(username: str, db_path: str, currency: str, want: dict | None = None) -> None:
    import tradinglib.sector_compare as sc
    from tradinglib import risk_profile as rp
    st.caption(t('al.cand_intro'))
    opt = ac.settings(username)
    options = sc.indices(db_path)
    if not options:
        st.info(t('al.no_stocks'))
        return
    profile = rp.resolve(username=username)
    weighting = rp.settings(username)['weighting']
    with st.form('al_cand_form'):
        new = {'indices': st.multiselect(_tag(t('al.indices'), 'all'), options, [i for i in opt['indices'] if i in options])}
        new['style'] = st.radio(_tag(t('al.style'), 'rule'), ss.STYLES, ss.STYLES.index(opt['style']), horizontal=True,
                                format_func=lambda s: t(f'al.style_{s}'), help=t('al.style_help'))
        new['balanced'] = st.radio(_tag(t('al.balance'), 'rule'), ac.BALANCED, ac.BALANCED.index(opt['balanced']), horizontal=True,
                                   format_func=lambda n: t('al.balance_on', n=n) if n else t('al.balance_off'),
                                   help=t('al.balance_help'))
        keys = ('min_cap', 'min_yield', 'max_payout', 'per_sector', 'count', 'min_home')
        idle = ac.idle_fields(opt)          # from the saved settings: a form is read on submit only
        for c, key in zip(st.columns(len(keys)), keys):
            lo, hi = ac.LIMITS[key]
            kind = type(ac.DEFAULTS[key])
            hint = t(f'al.opt_{key}_help', cur=currency)
            if key in idle:
                hint += '\n\n' + t(f'al.idle_{idle[key]}')
            label = t(f'al.opt_{key}', cur=currency)
            new[key] = c.number_input(_tag(label, 'all') if key == 'min_cap' else label,
                                      kind(lo), kind(hi), kind(opt[key]),
                                      help=hint, disabled=key in idle)
        c1, c3, c2 = st.columns([1, 1, 2])
        new['amount'] = c1.number_input(t('al.amount', cur=currency), 0.0, float(ac.AMOUNT_MAX),
                                        float(opt['amount']), step=1000.0, format='%.0f',
                                        help=t('al.amount_help', cur=currency))
        lo, hi = ac.LIMITS['min_position']
        hint = t('al.opt_min_position_help', cur=currency)
        if 'min_position' in idle:
            hint += '\n\n' + t(f"al.idle_{idle['min_position']}")
        new['min_position'] = c3.number_input(_tag(t('al.opt_min_position', cur=currency), 'rule'),
                                              float(lo), float(hi),
                                              float(opt['min_position']), step=100.0, format='%.0f',
                                              help=hint, disabled='min_position' in idle)
        new['profile_cut'] = c2.checkbox(_tag(t('al.profile_cut', name=t(f"risk.name_{profile['name']}")), 'rule'),
                                         value=opt['profile_cut'], help=t('al.profile_cut_help'))
        new['keep_depot'] = c2.checkbox(t('al.keep_depot'), value=opt['keep_depot'], help=t('al.keep_depot_help'))
        cols = st.columns([2, 1, 1, 1])
        new['region_mix'] = cols[0].checkbox(_tag(t('al.region_mix'), 'rule'), value=opt['region_mix'],
                                             help=t('al.region_mix_help'))
        regions = {r: c.number_input(t(f'al.region_{r}'), 0, 100, int(opt['regions'][r]), step=5,
                                     help=t('al.region_world_help') if r == 'world' else None)
                   for c, r in zip(cols[1:], cm.REGIONS)}
        if idle:
            st.caption(t('al.idle_note'))
        if st.form_submit_button(t('al.apply'), type='primary'):
            new['regions'] = cm.clean(regions)
            if new['regions'] is None:
                st.warning(t('al.region_sum', sum=sum(regions.values())))
                new['regions'] = opt['regions']
            ac.save_settings(username, new)
            opt = ac.clean(new)
    style, per = opt['style'], opt['balanced'] or 3
    mix = ac.shares(opt)
    max_atr = profile.get('max_atr_pct') if opt['profile_cut'] else None
    st.caption(t('al.rule_line', weighting=t(f'risk.rule_{weighting}'), profile=t(f"risk.name_{profile['name']}"),
                 cut=t('al.cut_atr', atr=_num(max_atr * 100)) if max_atr else t('al.cut_none')))
    day = dt.date.today().isoformat()
    pos = _positions(username, db_path, currency)
    held = set(pos['ticker'])
    now = pd.Series(dtype=float)
    if opt['keep_depot'] and len(pos):
        stocks = pos[(pos['cls'] == 'stocks') & (pos['value'] > 0)]
        now = stocks.groupby('ticker')['value'].sum()
    keep_meta = _held_meta(tuple(now.index), db_path, day) if len(now) else None
    want = want or al.target(al.settings(username), None)
    amount = {c: opt['amount'] * want.get(c, 0.0) / 100 for c in al.CLASSES}
    min_w = ac.min_weight(opt, max(amount['stocks'], float(now.sum())))
    min_buy = float(opt['min_position']) if min_w > 0 else 0.0
    if opt['amount'] > 0:
        st.markdown(t('al.amount_split', total=_num(opt['amount'], 0), cur=currency,
                      **{c: _num(v, 0) for c, v in amount.items()},
                      **{f'{c}_pct': _num(want.get(c, 0.0), 0) for c in al.CLASSES}))

    st.subheader(t('al.cls_stocks'))
    rated, universe = _universe(opt, db_path, currency, day)
    sig = pd.DataFrame()
    if len(universe) and (style != 'quality' or opt['amount'] > 0 or max_atr is not None):
        sig = _signals_now(universe, style, weighting, db_path, currency, day)

    if style == 'quality':
        found, why, cut, dropped, listed = _pick_quality(rated, opt, currency, keep_meta, sig, max_atr, now)
        if found.empty:
            st.info(t('al.no_stocks') if rated.empty else t('al.none_left'))
        else:
            with st.spinner(t('al.loading')):
                found = found.join(_prices(tuple(found.index), db_path, day))
            for c in ('hot', 'fallen', 'yield_jump'):
                found[c] = found[c].astype('boolean').fillna(False).astype(bool)
            region = cm.region_of(found['currency']) if mix else None
            first = _book(found.index, sig, weighting, 1.0, found, region, mix, min_w)
            weights = first['weight']
            if len(now):
                book = _keep_book(now, weights, amount['stocks'], sig, opt['amount'] > 0, region, min_buy)
            else:
                book = (_book(found.index, sig, weighting, amount['stocks'], found, region, mix, min_w)
                        if opt['amount'] > 0 else None)
            out = _without_money(found.index, weights, book, first.attrs['small'], weighting)
            book = book.drop(index=out.index.intersection(book.index)) if book is not None else None
            gone, found = found.loc[out.index], found.drop(index=out.index)
            _stock_table(found, held, currency, book, region)
            _book_caption(book if opt['amount'] > 0 else None, currency)
            _top_up_caption(book, opt['min_position'], currency)
            if len(now):
                _keep_caption(book, found['name'], amount['stocks'], opt['amount'] > 0, currency)
            if mix:
                after = book['after'] / book['after'].sum() if len(now) and book['after'].sum() > 0 else weights
                _region_caption(after, region, mix, opt['count'] if not opt['balanced'] else None)
            _out_table(gone, out, gone['dividendYield'], region, opt, currency)
            if not len(now):
                _rebalance(username, db_path, currency, weights, found['name'])
        if len(why):
            st.caption(t('al.left_out', n=len(rated)) + ' '
                       + ', '.join(f"{t(f'al.why_{k}')} {n}" for k, n in why.items()))
        if listed:
            st.caption(_cut_text(cut, listed, opt, currency))
        if dropped:
            st.caption(t('al.cut_profile', n=dropped))
    elif sig.empty:
        st.info(t('al.no_stocks'))
    else:
        names, meta = _pick_style(sig, style, universe, keep_meta, now, per, max_atr, mix)
        if not names:
            st.info(t('al.none_left'))
        else:
            region = cm.region_of(meta['currency'].reindex(names)) if mix else None
            if len(now):
                first = _book(names, sig, weighting, 1.0, region=region, shares=mix, min_weight=min_w)
                book = _keep_book(now, first['weight'], amount['stocks'], sig, opt['amount'] > 0, region, min_buy)
            else:
                first = book = _book(names, sig, weighting, amount['stocks'], region=region, shares=mix,
                                     min_weight=min_w)
            out = _without_money(names, first['weight'], book, first.attrs['small'], weighting)
            book = book.drop(index=out.index.intersection(book.index))
            gone = meta.loc[list(out.index)]
            names = [tk for tk in names if tk not in out.index]
            _style_table(meta.loc[names], sig.reindex(names), book, held, currency, style, region)
            _book_caption(book if opt['amount'] > 0 else None, currency)
            _top_up_caption(book, opt['min_position'], currency)
            if len(now):
                _keep_caption(book, meta['name'], amount['stocks'], opt['amount'] > 0, currency)
            if mix:
                after = (book['after'] / book['after'].sum() if len(now) and book['after'].sum() > 0
                         else book['weight'])
                _region_caption(after, region, mix, None)
            _out_table(gone, out, sig['yield'].reindex(gone.index) * 100, region, opt, currency)
            if not len(now):
                _rebalance(username, db_path, currency, book['weight'], universe['name'])
            st.caption(t('al.style_note', n=len(names), per=per, sectors=meta.loc[names, 'sector'].nunique(),
                         universe=len(sig), day=sig.attrs['day'].strftime('%d.%m.%Y')))
    if len(universe):
        _backtest(universe, opt, weighting, max_atr, per, amount['stocks'], db_path, currency, day, mix,
                  profile['name'])

    for cls in ('bonds', 'commodities'):
        st.subheader(t(f'al.cls_{cls}'))
        if opt['amount'] > 0:
            st.caption(t('al.fund_budget', amount=_num(amount[cls], 0), cur=currency))
        with st.spinner(t('al.loading')):
            funds = _funds(cls, db_path, currency, day)
        if funds.empty:
            st.info(t('al.no_funds'))
        else:
            _fund_table(funds, held, currency, cls)
    st.caption(t('al.cand_note'))


def _universe(opt: dict, db_path: str, currency: str, day: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rated stocks of the chosen indices, the part above the smallest market value with a sector)."""
    with st.spinner(t('al.loading')):
        rated = _rated(tuple(opt['indices']), db_path, currency, day)
    universe = (rated[(rated['market_cap'] >= opt['min_cap']) & rated['sector'].fillna('').ne('')]
                if not rated.empty else rated)
    return rated, universe


def _signals_now(universe: pd.DataFrame, style: str, weighting: str, db_path: str, currency: str,
                 day: str) -> pd.DataFrame:
    """Price figures of the universe as of the last day of the panel (empty without prices)."""
    need_div = (style in ss.NEEDS_DIVIDENDS or (weighting == 'evo' and style != 'quality')
                or bool(st.session_state.get(_DIV_KEY)))
    with st.spinner(t('al.loading_history_div' if need_div else 'al.loading_history')):
        panel = _panel(tuple(universe.index), tuple(universe['currency'].fillna(currency).items()),
                       db_path, currency, day, need_div)
    return ss.signals(panel, panel['close'].index[-1]) if panel else pd.DataFrame()


def _pick_quality(rated: pd.DataFrame, opt: dict, currency: str, keep_meta, sig: pd.DataFrame, max_atr,
                  now: pd.Series) -> tuple:
    """(list, reasons left out, cut, number cut by the profile, number listed) of the quality rule;
    the kept stocks of the depot join the list."""
    found, why, cut = ac.pick_stocks(rated, opt, currency, keep_meta)
    dropped = 0
    if max_atr is not None and len(found) and len(sig):
        keep = ss.allowed(sig.reindex(found.index), max_atr)
        dropped = int((~keep).sum())
        found = found[keep.to_numpy()]
    listed = len(found)
    if len(now):
        found = _with_held(found, rated, keep_meta)
    return found, why, cut, dropped, listed


def _pick_style(sig: pd.DataFrame, style: str, universe: pd.DataFrame, keep_meta, now: pd.Series, per: int,
                max_atr, mix) -> tuple[list, pd.DataFrame]:
    """(names, master data) of a price rule; kept stocks fill their sector places first."""
    meta = universe
    if len(now):
        outside = keep_meta.loc[~keep_meta.index.isin(universe.index)]
        meta = pd.concat([universe, outside]) if len(outside) else universe
    names = ss.select(sig, style, meta, per, max_atr, mix, taken=list(now.index))
    names += [tk for tk in now.index if tk not in names]
    return names, meta


def stock_targets(username: str, db_path: str, currency: str, base: float) -> dict:
    """Target list of the stock part for a purchase plan of another tab (tranches): the same
    rule, weighting, profile cut, currency shares and smallest position as the candidates tab.

    *base*: value the stock part will reach (sets the smallest weight). With 'keep depot' the
    held stocks take their places first and count as held; without it only held stocks that
    are on the list count. Returns ``weights`` (sum 1), ``price`` (every stock of the universe),
    ``region`` (None without
    currency shares), ``names`` (ticker -> name), ``now`` (held value per stock in *currency*),
    ``min_buy`` and ``day``; ``weights`` is empty when nothing is left."""
    from tradinglib import risk_profile as rp
    opt = ac.settings(username)
    profile = rp.resolve(username=username)
    weighting = rp.settings(username)['weighting']
    style, per, mix = opt['style'], opt['balanced'] or 3, ac.shares(opt)
    max_atr = profile.get('max_atr_pct') if opt['profile_cut'] else None
    day = dt.date.today().isoformat()
    pos = _positions(username, db_path, currency)
    stocks = pos[(pos['cls'] == 'stocks') & (pos['value'] > 0)] if len(pos) else pos
    held = stocks.groupby('ticker')['value'].sum() if len(stocks) else pd.Series(dtype=float)
    now = held if opt['keep_depot'] else pd.Series(dtype=float)
    keep_meta = _held_meta(tuple(now.index), db_path, day) if len(now) else None
    min_w = ac.min_weight({**opt, 'amount': max(opt['amount'], 1.0)}, max(base, float(now.sum()), 1.0))
    out = {'weights': pd.Series(dtype=float), 'price': pd.Series(dtype=float), 'region': None,
           'names': {}, 'now': now, 'min_buy': float(opt['min_position']), 'day': day}
    rated, universe = _universe(opt, db_path, currency, day)
    if universe.empty:
        return out
    sig = _signals_now(universe, style, weighting, db_path, currency, day)
    if style == 'quality':
        found = _pick_quality(rated, opt, currency, keep_meta, sig, max_atr, now)[0]
        if found.empty:
            return out
        names, meta = list(found.index), found
        region = cm.region_of(found['currency']) if mix else None
        first = _book(names, sig, weighting, 1.0, found, region, mix, min_w)
    else:
        if sig.empty:
            return out
        names, meta = _pick_style(sig, style, universe, keep_meta, now, per, max_atr, mix)
        if not names:
            return out
        region = cm.region_of(meta['currency'].reindex(names)) if mix else None
        first = _book(names, sig, weighting, 1.0, region=region, shares=mix, min_weight=min_w)
    w = first['weight'][first['weight'] > 0]
    if not opt['keep_depot']:
        out['now'] = held.reindex(held.index.intersection(w.index))
    out.update(weights=w, price=sig['price'] if len(sig) else pd.Series(np.nan, index=w.index),
               region=region.reindex(w.index) if region is not None else None,
               names=meta['name'].reindex(w.index).fillna('').to_dict())
    return out


def _book(names, sig: pd.DataFrame, weighting: str, amount: float,
          found: pd.DataFrame | None = None, region: pd.Series | None = None,
          shares: dict | None = None, min_weight: float = 0.0) -> pd.DataFrame:
    """Weight, amount and whole shares per stock. A quality list weighs 'evo' by today's
    dividends (market value x yield); its stocks need not have a dividend history. With
    *region* and *shares* each trading-currency region holds its share. Stocks left out by
    *min_weight* are in ``attrs['small']``."""
    names = list(names)
    s = (sig.reindex(names) if len(sig)
         else pd.DataFrame(np.nan, index=names, columns=['price', 'vol', 'evo']))
    if found is not None and weighting == 'evo':
        s = s.copy()
        s['evo'] = (found['market_cap'] * found['dividendYield']).reindex(names)
    if s['vol'].isna().any():                     # a kept stock outside the panel: an average volatility
        s = s.copy()
        s['vol'] = s['vol'].fillna(s['vol'].median())
    w = ss.weigh(names, s, weighting, region=region, shares=shares, min_weight=min_weight)
    out = ss.order(amount, w, s['price'])
    out.attrs['small'] = [tk for tk in names if tk not in w.index]
    return out


def _with_held(found: pd.DataFrame, rated: pd.DataFrame, meta: pd.DataFrame) -> pd.DataFrame:
    """The new stocks of the list plus the kept ones (figures from *rated* where known)."""
    keep = [tk for tk in meta.index if tk not in found.index]
    known = rated.reindex([tk for tk in keep if tk in rated.index])
    if len(known):
        known = ac._listed(known, list(known.index))
    other = meta.loc[[tk for tk in keep if tk not in rated.index]]
    return pd.concat([f for f in (found, known, other) if len(f)])


def _keep_book(now: pd.Series, weights: pd.Series, goal: float, sig: pd.DataFrame, has_amount: bool,
               region: pd.Series | None = None, min_buy: float = 0.0) -> pd.DataFrame:
    """Buy-only plan: the money up to *goal* (stock part of the amount) goes to stocks below their weight."""
    money = max(goal - float(now.sum()), 0.0) if has_amount else 0.0
    price = sig['price'] if len(sig) else None
    return ss.buy_plan(now, weights, money, price, region, min_buy)


def _without_money(names, weights: pd.Series, book: pd.DataFrame | None, light: list,
                   weighting: str) -> pd.Series:
    """Reason per listed, not held stock that gets no money: ``small`` (below the smallest
    position), ``nodiv``/``zero`` (the weighting gives it nothing -- 'evo' without dividends)
    or ``region`` (keeping the depot: its region is already full). *weights* hold the positive
    weights only, *light* the stocks the minimum weight took out."""
    keep = book is not None and 'action' in book
    held = book['now'] > 0 if keep else pd.Series(dtype=bool)
    funded = keep and book['buy'].sum() > 0
    out = {}
    for tk in names:
        if held.get(tk, False):
            continue
        if tk in light or (keep and tk in book.index and book.at[tk, 'action'] == 'small'):
            out[tk] = 'small'
        elif weights.get(tk, 0) <= 0:
            out[tk] = 'nodiv' if weighting == 'evo' else 'zero'
        elif funded and tk in book.index and book.at[tk, 'action'] == 'none':
            out[tk] = 'region'
    return pd.Series(out, dtype=object)


def _top_up_caption(book: pd.DataFrame | None, minimum: float, currency: str) -> None:
    """Note on the top-ups of held stocks the smallest position dropped."""
    if book is None or 'now' not in book:
        return
    top = [tk for tk in book.attrs.get('small', []) if tk in book.index and book.at[tk, 'now'] > 0]
    if top:
        st.caption(t('al.min_top', n=len(top), min=_num(minimum, 0), cur=currency))


def _out_table(gone: pd.DataFrame, why: pd.Series, dy: pd.Series, region: pd.Series | None,
               opt: dict, currency: str) -> None:
    """Second table: stocks the rule picked that get no money, with the reason."""
    if gone.empty:
        return
    st.markdown(f"**{t('al.out_head', n=len(gone))}**")
    st.caption(t('al.out_note'))
    text = {'small': t('al.out_small', min=_num(opt['min_position'], 0), cur=currency),
            'nodiv': t('al.out_nodiv'), 'zero': t('al.out_zero'), 'region': t('al.out_region')}
    show = pd.DataFrame({'ticker': [_viewer_url(x) for x in gone.index], 'name': gone['name'].to_numpy(),
                         'sector': gone['sector'].to_numpy(),
                         'dy': pd.to_numeric(dy.reindex(gone.index), errors='coerce').to_numpy(),
                         'why': [text[why[tk]] for tk in gone.index]})
    if region is not None:
        show.insert(3, 'region', [t(f'al.region_name_{r}') for r in region.reindex(gone.index)])
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'ticker': _link(), 'name': t('al.col_name'), 'sector': t('al.col_sector'), 'region': t('al.col_region'),
        'dy': st.column_config.NumberColumn(t('al.col_yield'), format='%.1f'),
        'why': t('al.col_why')})


def _keep_caption(book: pd.DataFrame, names: pd.Series, goal: float, has_amount: bool, currency: str) -> None:
    held = book[book['now'] > 0]
    args = dict(n=len(held), held=_num(held['now'].sum(), 0), cur=currency, goal=_num(goal, 0))
    if not has_amount:
        text = t('al.keep_no_amount', **args)
    elif goal <= held['now'].sum():
        text = t('al.keep_full', **args)
    else:
        text = t('al.keep_line', **args, money=_num(goal - held['now'].sum(), 0),
                 new=int((book['action'] == 'new').sum()), top=int((book['action'] == 'top_up').sum()))
    over = held[held['now'] > held['target'] + 0.5].copy()
    if len(over):
        over['ex'] = over['now'] - over['target']
        top = over.sort_values('ex', ascending=False).index[:5]
        label = names[~names.index.duplicated()].reindex(top).fillna('')
        text += ' ' + t('al.keep_over', n=len(over),
                        names=', '.join(f'{label[tk] or tk} ({_num(over.at[tk, "now"], 0)} → '
                                        f'{_num(over.at[tk, "target"], 0)})' for tk in top))
    st.caption(text)


def _region_caption(weights: pd.Series, region: pd.Series, shares: dict, count: int | None) -> None:
    """Target against the list: stocks and weight per currency region, and short regions."""
    got = cm.summary(weights, region)
    parts = [t('al.region_part', region=t(f'al.region_name_{r}'), target=shares[r], n=int(got.at[r, 'n']),
               weight=_num(got.at[r, 'weight'], 0)) for r in cm.REGIONS if shares[r] or got.at[r, 'n']]
    text = t('al.region_line', parts='; '.join(parts))
    places = cm.quotas(count if count else len(weights), shares)
    short = [t('al.region_short_one', region=t(f'al.region_name_{r}'), n=int(got.at[r, 'n']), want=places[r])
             for r in cm.REGIONS if shares[r] and 0 < got.at[r, 'n'] < places[r]]
    gone = [t(f'al.region_name_{r}') for r in cm.REGIONS if shares[r] and not got.at[r, 'n']]
    if short:
        text += ' ' + t('al.region_short', regions=', '.join(short))
    if gone:
        text += ' ' + t('al.region_none', regions=', '.join(gone))
    st.caption(text)


def _book_caption(book: pd.DataFrame | None, currency: str) -> None:
    if book is None or book.empty:
        return
    wants = book['buy'] > 0.5 if 'buy' in book else pd.Series(True, index=book.index)
    dear = book.index[(book['shares'] <= 0) & book['price'].notna() & wants]
    blind = book.index[book['price'].isna() & wants]
    text = t('al.book_note', invested=_num(book['value'].sum(), 0), rest=_num(book.attrs['rest'], 0),
             cur=currency, cap=_num(ss.CAP * 100, 0))
    if len(dear):
        text += ' ' + t('al.book_dear', names=', '.join(dear))
    if len(blind):
        text += ' ' + t('al.book_blind', names=', '.join(blind))
    st.caption(text)


def _rebalance(username: str, db_path: str, currency: str, target: pd.Series, names: pd.Series) -> None:
    """From the stocks in the depot to the proposed list: what to buy and sell (5/25 rule)."""
    pos = _positions(username, db_path, currency)
    pos = pos[pos['cls'] == 'stocks'] if len(pos) else pos
    if pos.empty or target.empty:
        return
    now = pos.groupby('ticker')['value'].sum()
    plan = ss.rebalance_plan(now, target)
    with st.expander(t('al.reb_head', n=int((plan['action'] != 'hold').sum())), expanded=False):
        st.caption(t('al.reb_intro', total=_num(now.sum(), 0), cur=currency, abs=_num(ss.REB_ABS * 100, 0),
                     rel=_num(ss.REB_REL * 100, 0)))
        kept = now.reindex(target[target > 0].index).sum() / now.sum()
        if kept < 0.5:
            st.warning(t('al.reb_rebuild', share=_num(kept * 100, 0)))
        label = pos.drop_duplicates('ticker').set_index('ticker')['name'].combine_first(names)
        show = plan.sort_values(['action', 'diff'], key=lambda s: s.map(ss.REB_ORDER) if s.name == 'action' else s)
        st.dataframe(pd.DataFrame({
            'ticker': [_viewer_url(x) for x in show.index], 'name': label.reindex(show.index).to_numpy(),
            'now': show['now'].to_numpy(), 'target': show['target'].to_numpy(), 'diff': show['diff'].to_numpy(),
            'action': [t(f'al.reb_{a}') for a in show['action']]}), hide_index=True, width='stretch',
            column_config={'ticker': _link(), 'name': t('al.col_name'),
                           'now': st.column_config.NumberColumn(t('al.reb_now', cur=currency), format='%.0f'),
                           'target': st.column_config.NumberColumn(t('al.reb_target', cur=currency), format='%.0f'),
                           'diff': st.column_config.NumberColumn(t('al.reb_diff', cur=currency), format='%+.0f'),
                           'action': t('al.reb_action')})
        moved = plan.loc[plan['action'] != 'hold', 'diff']
        st.caption(t('al.reb_note', buy=_num(moved[moved > 0].sum(), 0), sell=_num(-moved[moved < 0].sum(), 0),
                     cur=currency))


def _style_table(meta: pd.DataFrame, sig: pd.DataFrame, book: pd.DataFrame, held: set, currency: str,
                 style: str, region: pd.Series | None = None) -> None:
    show = pd.DataFrame({
        'ticker': [_viewer_url(x) for x in meta.index], 'name': meta['name'], 'sector': meta['sector'],
        'evo': sig['evo'] * 100, 'dy': sig['yield'] * 100, 'mom': sig['mom'] * 100,
        'high': sig['from_high'] * 100, 'vol': sig['vol'] * 100, 'atr': sig['atr'] * 100,
        'weight': book['weight'].reindex(meta.index) * 100,
        'target': book['target'].reindex(meta.index), 'shares': book['shares'].reindex(meta.index),
        'note': [t('al.held') if tk in held else '' for tk in meta.index]})
    if 'buy' in book:
        show.insert(show.columns.get_loc('target'), 'now', book['now'].reindex(meta.index))
        show.insert(show.columns.get_loc('shares'), 'buy', book['buy'].reindex(meta.index))
    elif not book['target'].sum():
        show = show.drop(columns=['target', 'shares'])
    if region is not None:
        show.insert(3, 'region', [t(f'al.region_name_{r}') for r in region.reindex(meta.index)])
    if style not in ('cashflow', 'mix') or show['evo'].isna().all():
        show = show.drop(columns='evo')
    num = st.column_config.NumberColumn
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'ticker': _link(), 'name': t('al.col_name'), 'sector': t('al.col_sector'),
        'region': t('al.col_region'),
        'evo': num(t('al.col_evo'), format='%.2f', help=t('al.col_evo_help')),
        'dy': num(t('al.col_yield'), format='%.1f', help=t('al.col_ttm_help')),
        'mom': num(t('al.col_mom'), format='%.0f', help=t('al.col_mom_help')),
        'high': num(t('al.col_high'), format='%.0f', help=t('al.col_high_help')),
        'vol': num(t('al.col_vol'), format='%.0f', help=t('al.col_vol_help')),
        'atr': num(t('al.col_atr'), format='%.1f', help=t('al.col_atr_help')),
        'weight': num(t('al.col_weight'), format='%.1f'),
        **_plan_columns(book, currency), 'note': t('al.col_note')})


def _backtest(universe: pd.DataFrame, opt: dict, weighting: str, max_atr, per: int, amount: float,
              db_path: str, currency: str, day: str, mix: dict | None = None, profile_name: str = '') -> None:
    """Every replayable rule over 5 or 10 years, point in time, against all stocks equally weighted."""
    st.markdown(f"**{t('al.bt_head')}**")
    with st.form('al_bt_form'):
        c1, c2, c3 = st.columns(3)
        years = c1.radio(t('al.bt_years'), ss.YEARS, index=len(ss.YEARS) - 1, horizontal=True,
                         format_func=lambda y: t('al.bt_years_n', n=y))
        reb = c2.radio(t('al.bt_rebalance'), tuple(ss.REBALANCE), horizontal=True,
                       format_func=lambda r: t(f'al.bt_{r}'))
        etf = c3.selectbox(t('al.bt_etf_pick'), (*ETFS, ''), index=list(ETFS).index(ETF_DEFAULT),
                           format_func=lambda k: f'{k} – {ETFS[k][0]}' if k else t('al.bt_etf_none'),
                           help=t('al.bt_etf_pick_help'))
        run = st.form_submit_button(t('al.bt_run'), help=t('al.bt_run_help'))
    min_w = ac.min_weight(opt, amount)
    key = (tuple(universe.index), weighting, per, max_atr, years, reb, day,
           tuple(sorted(mix.items())) if mix else None, min_w)
    store = st.session_state.setdefault(_BT_KEY, {})
    if run and key not in store:
        st.session_state[_DIV_KEY] = True
        with st.spinner(t('al.loading_history_div')):
            panel = _panel(tuple(universe.index), tuple(universe['currency'].fillna(currency).items()),
                           db_path, currency, day, True)
        with st.spinner(t('al.bt_running')):
            store.clear()
            store[key] = ss.compare(panel, universe, weighting, per, years, reb, max_atr, mix, min_w)
    if key not in store:
        st.caption(t('al.bt_intro'))
        return
    table, curves = store[key]
    style = opt['style']
    etf_note = None
    if etf:
        with st.spinner(t('al.bt_etf_loading', ticker=etf)):
            line = etf_curve(_etf_level(etf, currency, db_path), curves.get(ss.BENCH))
        if len(line) > 1:
            curves = {**curves, ETF_KEY: line}
            row = pd.Series({**ss.stats(line, curves.get(ss.BENCH)), 'turnover': np.nan})
            refs = [r for r in table.index if r in (ss.BENCH, ss.BENCH_MIX, ss.EVO_MARKET)]
            table = pd.concat([table.loc[refs], row.to_frame(ETF_KEY).T.reindex(columns=table.columns),
                               table.drop(index=refs)])
            late = line.index[0] > curves[ss.BENCH].index[0] + pd.Timedelta(days=10)
            etf_note = t('al.bt_etf_note', ticker=etf) + (
                ' ' + t('al.bt_etf_late', start=line.index[0].strftime('%m.%Y')) if late else '')
        else:
            etf_note = t('al.bt_etf_missing', ticker=etf)

    def label(r):
        if r == ETF_KEY:
            return t('al.bt_etf', ticker=etf, index=ETFS[etf][0])
        if r == ss.BENCH:
            return t('al.bt_bench')
        if r == ss.BENCH_MIX:
            return t('al.bt_bench_mix')
        return t('al.bt_evo_market') if r == ss.EVO_MARKET else t(f'al.style_{r}')

    if style == 'quality':
        st.info(t('al.bt_quality'))
    _line_key(curves, style, opt, weighting, per, max_atr, mix, min_w, currency, profile_name, label)
    scale = amount if amount > 0 else 100.0
    fig = go.Figure()
    for r, (colour, dash, width) in _LINES.items():
        r = style if r == 'rule' else r
        c = curves.get(r)
        if c is None or len(c) < 2:
            continue
        fig.add_trace(go.Scatter(x=c.index, y=c * scale, name=label(r),
                                 line=dict(color=colour, width=width, dash=dash),
                                 hovertemplate='%{x|%d.%m.%Y}: %{y:,.0f}<extra>' + label(r) + '</extra>'))
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation='h', y=1.08),
                      yaxis=dict(title=t('al.bt_value', cur=currency) if amount > 0 else t('al.bt_index'),
                                 gridcolor=_GRID), xaxis=dict(gridcolor=_GRID))
    st.plotly_chart(fig, width='stretch', key='al_bt_chart')
    if etf_note:
        st.caption(etf_note)
    if amount > 0 and style in curves and len(curves[style]) > 1:
        st.markdown(t('al.bt_amount', amount=_num(amount, 0), cur=currency, years=years,
                      end=_num(amount * curves[style].iloc[-1], 0)))
    rows = list(table.index)
    ahead = table['ahead'] if 'ahead' in table else pd.Series(np.nan, index=rows)
    count = table['years'] if 'years' in table else pd.Series(np.nan, index=rows)
    st.dataframe(pd.DataFrame({
        'rule': [label(r) + ('  ◀' if r == style else '') for r in rows],
        'pa': table['pa'].to_numpy(), 'vol': table['vol'].to_numpy(), 'dd': table['dd'].to_numpy(),
        'best': table['best'].to_numpy(), 'worst': table['worst'].to_numpy(),
        'ahead': [f'{int(a)}/{int(n)}' if pd.notna(a) else '–' for a, n in zip(ahead, count)],
        'turnover': table['turnover'].to_numpy()}), hide_index=True, width='stretch', column_config={
        'rule': t('al.bt_rule'), 'pa': st.column_config.NumberColumn(t('al.bt_pa'), format='%.1f'), 'vol': st.column_config.NumberColumn(t('al.bt_vol'), format='%.1f'),
        'dd': st.column_config.NumberColumn(t('al.bt_dd'), format='%.1f'), 'best': st.column_config.NumberColumn(t('al.bt_best'), format='%.1f'),
        'worst': st.column_config.NumberColumn(t('al.bt_worst'), format='%.1f'),
        'ahead': st.column_config.TextColumn(t('al.bt_ahead'), help=t('al.bt_ahead_help')),
        'turnover': st.column_config.NumberColumn(t('al.bt_turnover'), format='%.0f',
                                                  help=t('al.bt_turnover_help'))})
    if style in curves and len(curves[style]) > 1 and ss.BENCH in curves:
        a, b = ss.yearly(curves[style]), ss.yearly(curves[ss.BENCH]).reindex(ss.yearly(curves[style]).index)
        years_tab = pd.DataFrame({t(f'al.style_{style}'): a, t('al.bt_bench'): b, t('al.bt_diff'): a - b}).T
        years_tab.columns = [str(c) for c in years_tab.columns]
        st.dataframe(years_tab.round(1), width='stretch')
    st.caption(t('al.bt_note', weighting=t(f'risk.rule_{weighting}'), per=per, cost=_num(ss.COST * 100),
                 rebalance=t(f'al.bt_{reb}')))
    if min_w > 0:
        st.caption(t('al.bt_min_note', min=_num(opt['min_position'], 0), cur=currency, pct=_num(min_w * 100)))
    if mix:
        st.caption(t('al.bt_mix_note' if style in curves else 'al.bt_mix_note_table',
                     **{r: mix[r] for r in cm.REGIONS}))


# Line style of the replay chart: reference or 'rule' (the chosen rule) -> (colour, dash, width).
_LINES = {ss.BENCH: (_INK, None, 1.5), ss.BENCH_MIX: (_INK, 'dot', 1.5),
          ss.EVO_MARKET: (_GREEN, None, 1.5), ETF_KEY: (_ORANGE, 'dash', 1.8), 'rule': (_BLUE, None, 2.5)}


def _swatch(colour: str | None, dash: str | None, width: float) -> str:
    """A short line in the style of a chart trace (empty cell for rows without a line)."""
    if colour is None:
        return ''
    kind = {'dot': 'dotted', 'dash': 'dashed'}.get(dash, 'solid')
    return (f'<span style="display:inline-block;width:30px;vertical-align:middle;'
            f'border-top:{max(2, round(width))}px {kind} {colour}"></span>')


def _line_key(curves: dict, style: str, opt: dict, weighting: str, per: int, max_atr, mix: dict | None,
              min_w: float, currency: str, profile_name: str, label) -> None:
    """Which stocks, weighting, currency split and filters make up each line of the chart.

    The rows are tinted like the form fields that feed them (grey: every line,
    blue: the rules), so a setting can be traced to the line it moves."""
    dash = t('al.bt_key_none')
    stocks = t('al.bt_key_all_stocks', cap=_num(opt['min_cap']), cur=currency)
    split = t('al.bt_key_mix_val', **{r: mix[r] for r in cm.REGIONS}) if mix else dash
    filters = []
    if max_atr:
        filters.append(t('al.bt_key_atr', atr=_num(max_atr * 100),
                         profile=t(f'risk.name_{profile_name}') if profile_name else ''))
    if min_w > 0:
        filters.append(t('al.bt_key_min', min=_num(opt['min_position'], 0), cur=currency))
    rule_row = (t('al.bt_key_rule_stocks', per=per), t('al.bt_key_rule_weight', weighting=t(f'risk.rule_{weighting}')),
                split, ', '.join(filters) or dash)
    def has(r):
        return r in curves and len(curves[r]) > 1

    rows = []                                           # (line key, name, tint, cells)
    if has(ss.BENCH):
        rows.append((ss.BENCH, label(ss.BENCH), 'all', (stocks, t('al.bt_key_equal'), dash, dash)))
    if has(ss.BENCH_MIX):
        rows.append((ss.BENCH_MIX, label(ss.BENCH_MIX), 'all',
                     (stocks, t('al.bt_key_equal_region'), split, dash)))
    if has(ss.EVO_MARKET):
        rows.append((ss.EVO_MARKET, label(ss.EVO_MARKET), 'all',
                     (t('al.bt_key_div_stocks'), t('al.bt_key_div_weight'), dash, dash)))
    if has(ETF_KEY):
        rows.append((ETF_KEY, label(ETF_KEY), 'none',
                     (t('al.bt_key_etf_stocks'), t('al.bt_key_etf_weight'), dash, t('al.bt_key_etf_filter'))))
    if has(style):
        rows.append(('rule', t('al.bt_key_chosen', rule=label(style)), 'rule', rule_row))
        others = t('al.bt_key_others')
    else:
        others = t('al.bt_key_quality', rule=label(style))
    rows.append((None, others, 'rule', rule_row))
    tint = {'all': 'rgba(128,128,128,0.10)', 'rule': 'rgba(42,120,214,0.10)', 'none': 'transparent'}
    cell = 'padding:4px 8px;border-bottom:1px solid rgba(128,128,128,0.2);vertical-align:top'
    head = ''.join(f'<th style="{cell};text-align:left;font-weight:600">{h}</th>'
                   for h in ('', t('al.bt_key_line'), t('al.bt_key_stocks'), t('al.bt_key_weight'),
                             t('al.bt_key_mix'), t('al.bt_key_filter')))
    body = ''
    for key, name, group, cells in rows:
        colour, line_dash, width = _LINES.get(key, (None, None, 0))
        body += (f'<tr style="background:{tint[group]}"><td style="{cell}">{_swatch(colour, line_dash, width)}</td>'
                 f'<td style="{cell}"><b>{name}</b></td>'
                 + ''.join(f'<td style="{cell}">{v}</td>' for v in cells) + '</tr>')
    st.markdown(f"**{t('al.bt_key_head')}**")
    st.markdown(f'<table style="border-collapse:collapse;width:100%;font-size:0.88em">'
                f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>', unsafe_allow_html=True)
    st.caption(t('al.bt_key_form', all=_tag(t('al.bt_key_tag_all'), 'all'), rule=_tag(t('al.bt_key_tag_rule'), 'rule')))


def _cut_text(cut: dict, listed: int, opt: dict, currency: str) -> str:
    """How many stocks pass all filters, and why some of them are not in the list."""
    missing = cut['sector'] + cut['length'] + cut['double']
    out = [t('al.cut_passed', n=listed + missing, listed=listed)]
    if missing:
        args = {'max': opt['balanced'] or opt['per_sector'], 'count': opt['count']}
        reasons = [k for k in ('sector', 'length', 'double') if cut[k]]
        if len(reasons) == 1:
            out.append(t(f'al.cut_only_{reasons[0]}', n=missing, **args))
        else:
            bits = [t(f'al.cut_{k}', n=cut[k], **args) for k in reasons]
            out.append(t('al.cut_missing', n=missing) + ' ' + '; '.join(bits) + '.')
    if ac.shares(opt):
        if opt['balanced'] and cut['short']:
            out.append(t('al.cut_short', max=opt['balanced'],
                         sectors=', '.join(f'{s} ({n})' for s, n in cut['short'].items())))
        return ' '.join(out)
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


def _plan_columns(book: pd.DataFrame | None, currency: str) -> dict:
    num = st.column_config.NumberColumn
    keep = book is not None and 'buy' in book
    out = {'target': num(t('al.col_target_amount', cur=currency), format='%.0f'),
           'shares': num(t('al.col_buy_shares' if keep else 'al.col_shares'), format='%.0f')}
    if keep:
        out['now'] = num(t('al.col_now', cur=currency), format='%.0f')
        out['buy'] = num(t('al.col_buy', cur=currency), format='%.0f')
    return out


def _stock_table(df: pd.DataFrame, held: set, currency: str, book: pd.DataFrame | None = None,
                 region: pd.Series | None = None) -> None:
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
    if region is not None:
        show.insert(3, 'region', [t(f'al.region_name_{r}') for r in region.reindex(df.index)])
    if book is not None:
        show['weight'] = book['weight'].reindex(df.index).to_numpy() * 100
        if 'buy' in book:
            show['now'] = book['now'].reindex(df.index).to_numpy()
        show['target'] = book['target'].reindex(df.index).to_numpy()
        if 'buy' in book:
            show['buy'] = book['buy'].reindex(df.index).to_numpy()
        show['shares'] = book['shares'].reindex(df.index).to_numpy()
    st.dataframe(show, hide_index=True, width='stretch', column_config={
        'weight': st.column_config.NumberColumn(t('al.col_weight'), format='%.1f'),
        **_plan_columns(book, currency),
        'ticker': _link(), 'name': t('al.col_name'), 'sector': t('al.col_sector'), **score,
        'region': t('al.col_region'),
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
