"""Own Transactions, tab "Factor depot": a world depot of index funds against its plan.

Sections: settings (sleeves, band, depot), drift with a rebalancing proposal
as traspasos, success of the booked depot against plan and benchmark, replay
of the plan over the available history, factor check (Fama-French).
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tradinglib import depot, factor_data as fdata, factor_depot as fd, fund_list as fl
from tradinglib import traspaso as tr
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_TTL = 6 * 3600
_VER = '_fd_editor_ver'
_MSG = '_fd_msg'
# fixed per entity, categorical order of the app palette
COLORS = {'depot': '#2a78d6', 'plan': '#eb6834', 'bench': '#8a8984'}


# ── cached loaders ───────────────────────────────────────────────────────────

@st.cache_data(ttl=_TTL, show_spinner=False)
def _remote(tickers: tuple, system_currency: str, db_path: str, currencies: tuple) -> dict:
    return fd.load_total_returns(list(tickers), system_currency, db_path, dict(currencies))


@st.cache_data(ttl=300, show_spinner=False)
def _local(tickers: tuple, system_currency: str, db_path: str, currencies: tuple) -> dict:
    return fd.local_closes(list(tickers), system_currency, db_path, dict(currencies))


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def _names(tickers: tuple, db_path: str) -> dict:
    import os
    import sqlite3
    from tradinglib.tools import Tools
    out = fl.names(db_path)
    p = Tools().get_path(path=db_path, file_name='asset_info.db')
    rest = [x for x in tickers if x not in out]
    if rest and os.path.exists(p):
        con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        try:
            q = f"SELECT ticker, longName FROM asset_info WHERE ticker IN ({','.join('?' * len(rest))})"
            out.update({a: b for a, b in con.execute(q, rest) if b})
        except Exception:
            pass
        finally:
            con.close()
    return out


# ── formatting ───────────────────────────────────────────────────────────────

def _pct(v, d: int = 1, sign: bool = False) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return '–'
    s = f'{v * 100:+.{d}f}' if sign else f'{v * 100:.{d}f}'
    return s.replace('.', ',') + ' %'


def _money(v, cur: str) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return '–'
    return f'{v:,.0f}'.replace(',', '.') + f' {cur}'


def _broker_label(b: str) -> str:
    return t('fd.all_depots') if not b else depot.broker_label(b)


# ── settings ─────────────────────────────────────────────────────────────────

def _settings(username: str, s: dict, funds: pd.DataFrame, brokers: list, db_path: str) -> dict:
    with st.expander(t('fd.settings_header'), expanded=not s['sleeves']):
        st.caption(t('fd.settings_intro'))
        fund_opts = [''] + sorted(funds['ticker'].astype(str).tolist()) if not funds.empty else ['']
        proxy_opts = [''] + list(dict.fromkeys([*fd.PROXY_CATALOG,
                                                *[x['proxy'] for x in s['sleeves'] if x['proxy']]]))
        rows = pd.DataFrame(s['sleeves'] or [], columns=['name', 'target', 'fund', 'proxy'])
        ver = st.session_state.get(_VER, 0)
        with st.form('fd_settings_form'):
            ed = st.data_editor(
                rows, num_rows='dynamic', use_container_width=True, hide_index=True,
                key=f'fd_sleeves_{ver}',
                column_config={
                    'name': st.column_config.TextColumn(t('fd.col_sleeve'), required=True),
                    'target': st.column_config.NumberColumn(t('fd.col_target'), min_value=0.0,
                                                            max_value=100.0, step=0.5, format='%.1f'),
                    'fund': st.column_config.SelectboxColumn(t('fd.col_fund'), options=fund_opts,
                                                             help=t('fd.col_fund_help')),
                    'proxy': st.column_config.SelectboxColumn(t('fd.col_proxy'), options=proxy_opts,
                                                              help=t('fd.col_proxy_help')),
                })
            c1, c2, c3 = st.columns(3)
            bench_opts = list(dict.fromkeys([s['benchmark'], *fd.PROXY_CATALOG]))
            bench = c1.selectbox(t('fd.benchmark'), bench_opts, index=0, help=t('fd.benchmark_help'))
            b_opts = list(dict.fromkeys([s['broker'], '', *brokers]))
            broker = c2.selectbox(t('fd.depot'), b_opts, index=0, format_func=_broker_label,
                                  help=t('fd.depot_help'))
            mode = c3.selectbox(t('fd.rebalance'), list(fd.REBALANCE_MODES),
                                index=list(fd.REBALANCE_MODES).index(s['rebalance']),
                                format_func=lambda m: t(f'fd.reb_{m}'), help=t('fd.rebalance_help'))
            c4, c5, c6 = st.columns(3)
            band_pp = c4.number_input(t('fd.band_pp'), min_value=0.0, max_value=50.0,
                                      value=float(s['band_pp']), step=0.5, help=t('fd.band_pp_help'))
            band_rel = c5.number_input(t('fd.band_rel'), min_value=0.0, max_value=100.0,
                                       value=float(s['band_rel']), step=5.0, help=t('fd.band_rel_help'))
            min_trade = c6.number_input(t('fd.min_trade'), min_value=0.0, value=float(s['min_trade']),
                                        step=100.0, help=t('fd.min_trade_help'))
            go_ = st.form_submit_button(t('fd.save'), type='primary')
        names = _names(tuple(fd.PROXY_CATALOG), db_path)
        with st.popover(t('fd.proxy_list')):
            st.dataframe(pd.DataFrame({'ticker': list(fd.PROXY_CATALOG),
                                       'name': [names.get(x, '') for x in fd.PROXY_CATALOG]}),
                         hide_index=True, use_container_width=True)
    if not go_:
        return s
    new = fd.save_settings(username, {
        'sleeves': ed.to_dict('records'), 'benchmark': bench, 'broker': broker,
        'band_pp': band_pp, 'band_rel': band_rel, 'min_trade': min_trade, 'rebalance': mode})
    st.session_state[_VER] = ver + 1
    st.session_state[_MSG] = t('fd.saved', n=len(new['sleeves']))
    st.rerun()
    return new


# ── drift and proposal ───────────────────────────────────────────────────────

def _preselect(src: str, dst: str) -> None:
    st.session_state['tr_src'] = src
    st.session_state['tr_dst'] = dst
    st.session_state[_MSG] = t('fd.preselected', src=src, dst=dst)


def _drift(s: dict, hold: pd.DataFrame, trades: pd.DataFrame, meta: dict, cur: str) -> None:
    st.markdown(f"#### {t('fd.drift_header')}")
    if hold.empty:
        st.info(t('fd.no_holdings', depot=_broker_label(s['broker'])))
        return
    nopx = hold[hold['value'].isna()]['ticker'].tolist()
    if nopx:
        st.warning(t('fd.no_price', items=', '.join(nopx)))
    dr = fd.drift(s, hold)
    total = dr.attrs['total']
    un = hold[hold['sleeve'] == '']
    if not un.empty:
        st.caption(t('fd.unassigned', items=', '.join(un['ticker']),
                     value=_money(dr.attrs['unassigned'], cur)))
    if total <= 0:
        st.info(t('fd.no_sleeve_holdings'))
        return
    view = pd.DataFrame({
        t('fd.col_sleeve'): dr['sleeve'],
        t('fd.col_fund'): dr['fund'],
        t('fd.col_target'): dr['target'],
        t('fd.col_actual'): dr['actual'].round(1),
        t('fd.col_diff'): dr['diff'].round(1),
        t('fd.col_value'): dr['value'].round(0),
        t('fd.col_state'): np.where(dr['outside'], '⚠ ' + t('fd.state_out'), '✓ ' + t('fd.state_in')),
    })
    st.dataframe(view, hide_index=True, use_container_width=True, column_config={
        t('fd.col_target'): st.column_config.NumberColumn(format='%.1f %%'),
        t('fd.col_actual'): st.column_config.NumberColumn(format='%.1f %%'),
        t('fd.col_diff'): st.column_config.NumberColumn(format='%+.1f'),
        t('fd.col_value'): st.column_config.NumberColumn(format=f'%.0f {cur}'),
    })
    st.caption(t('fd.drift_caption', total=_money(total, cur), pp=s['band_pp'], rel=s['band_rel']))

    st.markdown(f"#### {t('fd.proposal_header')}")
    c1, c2 = st.columns(2)
    cash = c1.number_input(t('fd.new_cash', currency=cur), min_value=0.0, step=500.0, key='fd_new_cash',
                           help=t('fd.new_cash_help'))
    force = c2.checkbox(t('fd.force'), key='fd_force', help=t('fd.force_help'))
    p = fd.proposal(dr, s, new_cash=cash, force=force)
    if p['buys']:
        st.markdown(f"**{t('fd.buys_header')}**")
        st.dataframe(pd.DataFrame({t('fd.col_sleeve'): [b['sleeve'] for b in p['buys']],
                                   t('fd.col_fund'): [b['fund'] or '–' for b in p['buys']],
                                   t('fd.col_amount'): [round(b['amount'], 2) for b in p['buys']]}),
                     hide_index=True, use_container_width=True,
                     column_config={t('fd.col_amount'): st.column_config.NumberColumn(format=f'%.2f {cur}')})
    if not p['triggered']:
        st.success(t('fd.in_band'))
        return
    if p['outside']:
        st.warning(t('fd.out_band', items=', '.join(p['outside'])))
    if not p['switches']:
        st.info(t('fd.no_switch', min=_money(s['min_trade'], cur)))
        return
    st.markdown(f"**{t('fd.switches_header')}**")
    held = {tk for tk in hold['ticker']}
    for i, m in enumerate(p['switches']):
        c1, c2 = st.columns([4, 1])
        src = m['src_fund'] or t('fd.no_fund')
        dst = m['dst_fund'] or t('fd.no_fund')
        c1.markdown(t('fd.switch_line', src=m['src'], src_fund=src, dst=m['dst'], dst_fund=dst,
                      amount=_money(m['amount'], cur)))
        ok = m['src_fund'] in held and m['dst_fund'] in meta and m['src_fund'] != m['dst_fund']
        # a callback: it runs before the next script run, i.e. before the traspaso
        # form of the tab "Add trade" (drawn earlier on the page) creates its widgets
        c2.button(t('fd.preselect'), key=f'fd_pre_{i}', disabled=not ok, on_click=_preselect,
                  args=(m['src_fund'], m['dst_fund']))
    if any(not m['dst_fund'] or not m['src_fund'] for m in p['switches']):
        st.warning(t('fd.switch_no_fund'))
    st.caption(t('fd.switch_caption'))


# ── success of the booked depot ──────────────────────────────────────────────

def _chart(paths: dict, labels: dict) -> go.Figure:
    fig = go.Figure()
    for k, pth in paths.items():
        if pth is None or len(pth) < 2:
            continue
        fig.add_trace(go.Scatter(x=pth.index, y=(pth / pth.iloc[0] - 1) * 100, name=labels[k],
                                 mode='lines', line=dict(color=COLORS[k], width=2,
                                                         dash='dot' if k == 'bench' else None),
                                 hovertemplate='%{x|%d.%m.%Y}: %{y:.1f} %<extra>' + labels[k] + '</extra>'))
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=30, b=10), hovermode='x unified',
                      yaxis_title=t('fd.axis_return'), legend=dict(orientation='h', y=1.08))
    return fig


def _success(s: dict, trades: pd.DataFrame, sleeves_ret: pd.DataFrame, bench_ret: pd.Series | None,
             closes: dict) -> None:
    st.markdown(f"#### {t('fd.success_header')}")
    path, value = fd.depot_path(trades, s, closes)
    if path.empty:
        st.info(t('fd.no_depot_history', depot=_broker_label(s['broker'])))
        return
    start = path.index[1]
    w = fd.target_weights(s)
    paths = {'depot': path}
    if not sleeves_ret.empty:
        r = sleeves_ret[sleeves_ret.index >= start]
        if len(r) and all(r[c].notna().any() for c in w.index if c in r.columns):
            paths['plan'] = fd.simulate(r.fillna(0.0), w, s['rebalance'], s['band_pp'],
                                        s['band_rel'])[0]
    if bench_ret is not None and len(bench_ret):
        b = bench_ret[bench_ret.index >= start].fillna(0.0)
        if len(b):
            paths['bench'] = pd.concat([pd.Series([1.0], index=[b.index[0] - pd.Timedelta(days=1)]),
                                        (1 + b).cumprod()])
    labels = {'depot': t('fd.l_depot'), 'plan': t('fd.l_plan'), 'bench': t('fd.l_bench', ticker=s['benchmark'])}
    st.plotly_chart(_chart(paths, labels), use_container_width=True)
    cmp = fd.compare_since(paths, start)
    if not cmp.empty:
        tot = dict(zip(cmp['name'], cmp['total']))
        rows = [{t('fd.col_what'): labels[k], t('fd.col_total'): _pct(tot.get(k), sign=True),
                 t('fd.col_pa'): _pct(dict(zip(cmp['name'], cmp['pa'])).get(k), sign=True)}
                for k in paths if k in tot]
        if 'depot' in tot and 'plan' in tot:
            rows.append({t('fd.col_what'): t('fd.l_impl'), t('fd.col_total'): _pct(tot['depot'] - tot['plan'], sign=True),
                         t('fd.col_pa'): ''})
        if 'plan' in tot and 'bench' in tot:
            rows.append({t('fd.col_what'): t('fd.l_choice'), t('fd.col_total'): _pct(tot['plan'] - tot['bench'], sign=True),
                         t('fd.col_pa'): ''})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption(t('fd.success_caption', start=f'{start:%d.%m.%Y}'))


# ── replay ───────────────────────────────────────────────────────────────────

def _figures_table(figs: dict, labels: dict) -> pd.DataFrame:
    def wait(m):
        w = m.get('wait')
        if not w:
            return '–'
        return t('fd.wait_open' if w['open'] else 'fd.wait_val', years=w['years'], start=w['start'],
                 until=w['until'])
    rows = [
        ('fd.f_since', lambda m: _pct(m.get('cagr'), 2)),
        ('fd.f_p10', lambda m: _pct(m.get('p10'), 2)),
        ('fd.f_p5', lambda m: _pct(m.get('p5'), 2)),
        ('fd.f_p3', lambda m: _pct(m.get('p3'), 2)),
        ('fd.f_p1', lambda m: _pct(m.get('p1'), 2)),
        ('fd.f_vol', lambda m: _pct(m.get('vol'))),
        ('fd.f_dd', lambda m: _pct(m.get('max_dd'))),
        ('fd.f_worst', lambda m: f"{_pct(m.get('worst_year'))} ({m.get('worst_year_label', '')})"),
        ('fd.f_wait', wait),
        ('fd.f_recovery', lambda m: f"{m.get('recovery_months', 0):.0f}" if m else '–'),
    ]
    data = {t('fd.col_figure'): [t(k) for k, _ in rows]}
    for key, m in figs.items():
        data[labels[key]] = [f(m) for _, f in rows]
    return pd.DataFrame(data)


def _years_table(paths: dict, labels: dict) -> pd.DataFrame:
    out = {}
    for k, pth in paths.items():
        ye = pth.groupby(pth.index.year).last()
        ye = pd.concat([pd.Series([float(pth.iloc[0])], index=[pth.index[0].year - 1]), ye])
        out[labels[k]] = ye.pct_change().iloc[1:]
    df = pd.DataFrame(out)
    if len(df.columns) == 2:
        df[t('fd.col_diff_pp')] = (df.iloc[:, 0] - df.iloc[:, 1]) * 100
    df.index.name = t('fd.col_year')
    return df.sort_index(ascending=False)


def _replay(s: dict, sleeves_ret: pd.DataFrame, first_own: dict, bench_ret: pd.Series | None) -> dict:
    st.markdown(f"#### {t('fd.replay_header')}")
    st.caption(t('fd.replay_intro'))
    w = fd.target_weights(s)
    if sleeves_ret.empty or any(c not in sleeves_ret.columns for c in w.index):
        missing = [c for c in w.index if c not in sleeves_ret.columns]
        st.warning(t('fd.replay_missing', items=', '.join(missing) or '–'))
        return {}
    start = fd.common_start(sleeves_ret[list(w.index)])
    if bench_ret is not None and len(bench_ret):
        start = max(start, bench_ret.dropna().index[0])
    r = sleeves_ret.loc[sleeves_ret.index >= start, list(w.index)].fillna(0.0)
    if len(r) < fd.TRADING_DAYS:
        st.info(t('fd.replay_short'))
        return {}
    plan, n = fd.simulate(r, w, s['rebalance'], s['band_pp'], s['band_rel'])
    paths = {'plan': plan}
    if bench_ret is not None and len(bench_ret):
        b = bench_ret[bench_ret.index >= start].fillna(0.0)
        paths['bench'] = pd.concat([pd.Series([1.0], index=[b.index[0] - pd.Timedelta(days=1)]),
                                    (1 + b).cumprod()])
    labels = {'plan': t('fd.l_plan'), 'bench': t('fd.l_bench', ticker=s['benchmark'])}
    st.plotly_chart(_chart(paths, labels), use_container_width=True)
    figs = {k: fd.key_figures(p) for k, p in paths.items()}
    st.dataframe(_figures_table(figs, labels), hide_index=True, use_container_width=True)
    st.caption(t('fd.replay_caption', start=f'{plan.index[1]:%d.%m.%Y}', n=n,
                 mode=t(f"fd.reb_{s['rebalance']}")))
    cov = []
    for x in s['sleeves']:
        if x['name'] not in w.index:
            continue
        own = first_own.get(x['name'])
        cov.append({t('fd.col_sleeve'): x['name'], t('fd.col_fund'): x['fund'] or '–',
                    t('fd.col_own_since'): f'{own:%d.%m.%Y}' if own is not None else '–',
                    t('fd.col_proxy'): x['proxy'] or '–'})
    with st.expander(t('fd.coverage_header')):
        st.dataframe(pd.DataFrame(cov), hide_index=True, use_container_width=True)
        st.caption(t('fd.coverage_caption'))
    with st.expander(t('fd.years_header')):
        yt = _years_table(paths, labels)
        view = pd.DataFrame(index=yt.index)
        for c in yt.columns:
            pp = c == t('fd.col_diff_pp')
            view[c] = [('–' if pd.isna(v) else (f'{v:+.1f}' if pp else f'{v * 100:+.1f} %').replace('.', ','))
                       for v in yt[c]]
        st.dataframe(view, use_container_width=True)
    st.caption(t('fd.replay_limits'))
    return paths


# ── factor check ─────────────────────────────────────────────────────────────

_FACTOR_KEYS = {'mkt_rf': 'fd.fac_mkt', 'smb': 'fd.fac_smb', 'hml': 'fd.fac_hml',
                'rmw': 'fd.fac_rmw', 'cma': 'fd.fac_cma'}


def _factor_check(paths: dict, depot_path: pd.Series | None, s: dict, db_path: str,
                  system_currency: str) -> None:
    st.markdown(f"#### {t('fd.factor_header')}")
    st.caption(t('fd.factor_intro'))
    m = fdata.meta(db_path)
    c1, c2 = st.columns([1, 3])
    if c1.button(t('fd.factor_load'), key='fd_factor_load'):
        with st.spinner(t('fd.factor_loading')):
            ok, code = fdata.ensure_fresh(db_path, force=True)
        st.session_state[_MSG] = t(f'fd.factor_{code}')
        st.rerun()
    if m.get('fetched'):
        c2.caption(t('fd.factor_meta', fetched=m.get('fetched'), last=m.get('last_month', '–')))
    factors = fdata.load(db_path)
    if factors.empty:
        st.info(t('fd.factor_none'))
        return
    labels = {'plan': t('fd.l_plan'), 'bench': t('fd.l_bench', ticker=s['benchmark']), 'depot': t('fd.l_depot')}
    cand = dict(paths)
    if depot_path is not None and len(depot_path) > 2:
        cand['depot'] = depot_path
    res = {}
    for k, pth in cand.items():
        mon = fdata.monthly(pth.pct_change().dropna())
        usd = fd.usd_monthly(mon, system_currency, db_path)
        res[k] = fdata.regress(usd, factors)
    rows = []
    for f, key in _FACTOR_KEYS.items():
        rows.append([t(key)] + [f"{r['coef'][f]:+.2f} (t {r['t'][f]:+.1f})" if r else '–' for r in res.values()])
    rows.append([t('fd.fac_alpha')] + [f"{_pct(r['alpha_pa'], 1, True)} (t {r['alpha_t']:+.1f})" if r else '–'
                                       for r in res.values()])
    rows.append([t('fd.fac_r2')] + [f"{r['r2']:.2f}" if r else '–' for r in res.values()])
    rows.append([t('fd.fac_months')] + [f"{r['months']} ({r['start']:%m/%Y}–{r['end']:%m/%Y})" if r else
                                        t('fd.fac_too_short', n=fdata.MIN_MONTHS) for r in res.values()])
    st.dataframe(pd.DataFrame(rows, columns=[t('fd.col_figure'), *[labels[k] for k in res]]),
                 hide_index=True, use_container_width=True)
    for k, r in res.items():
        if not r:
            continue
        tilts = [t(f'fd.tilt_{f}_{"pos" if r["coef"][f] > 0 else "neg"}') for f in ('smb', 'hml', 'rmw', 'cma')
                 if abs(r['t'][f]) >= 2 and abs(r['coef'][f]) >= 0.05]
        st.caption(f"**{labels[k]}:** " + (', '.join(tilts) if tilts else t('fd.tilt_none')))
    st.caption(t('fd.factor_caption'))


# ── page ─────────────────────────────────────────────────────────────────────

def render(username: str = '', db_path: str = 'database', system_currency: str = 'EUR') -> None:
    st.markdown(f"### {t('fd.header')}")
    st.caption(t('fd.intro'))
    msg = st.session_state.pop(_MSG, None)
    if msg:
        st.success(msg)
    s = fd.load_settings(username)
    funds = fl.load(db_path)
    trades_db = depot.db_name(username)
    trades = tr.load_trades(db_path, trades_db)
    brokers = sorted({depot.broker_key(b) for b in trades.get('broker', pd.Series(dtype=object))} - {''}) \
        if not trades.empty else []
    brokers = list(dict.fromkeys([*depot.MANUAL_BROKERS, *brokers]))
    s = _settings(username, s, funds, brokers, db_path)
    probs = fd.problems(s)
    if probs:
        for code, params in probs:
            st.warning(t(f'fd.err_{code}', **params))
        if probs[0][0] == 'no_sleeves':
            return
    meta = {str(f['ticker']).upper(): f for f in funds.to_dict('records')} if not funds.empty else {}
    fund_ccy = {k: (v.get('currency') or '') for k, v in meta.items()}

    # prices of the held funds and of all traded tickers of the depot (local, read-only)
    rows = fd._broker_rows(trades, s['broker'])
    traded = sorted(set(rows['ticker'].astype(str).str.upper().str.strip()) - {'', 'NAN', 'NONE'}) \
        if not rows.empty and 'ticker' in rows.columns else []
    closes = _local(tuple(traded), system_currency, db_path, tuple(sorted(fund_ccy.items())))
    prices = {tk: float(c.iloc[-1]) for tk, c in closes.items() if len(c)}
    hold = fd.holdings(trades, s, prices)

    tab_now, tab_success, tab_replay, tab_factor = st.tabs(
        [t('fd.tab_now'), t('fd.tab_success'), t('fd.tab_replay'), t('fd.tab_factor')],
        key='fd_tabs', on_change='rerun')
    with tab_now:
        _drift(s, hold, trades, meta, system_currency)
    need_remote = tab_success.open or tab_replay.open or tab_factor.open
    if not need_remote:
        return
    tickers = sorted({x['fund'] for x in s['sleeves'] if x['fund']} |
                     {x['proxy'] for x in s['sleeves'] if x['proxy']} | {s['benchmark']})
    with st.spinner(t('fd.loading_prices')):
        levels = _remote(tuple(tickers), system_currency, db_path, tuple(sorted(fund_ccy.items())))
    rets = fd.returns_of(levels)
    fund_ret = {x['fund']: rets.get(x['fund']) for x in s['sleeves'] if x['fund']}
    proxy_ret = {x['proxy']: rets.get(x['proxy']) for x in s['sleeves'] if x['proxy']}
    sleeves_ret, first_own = fd.sleeve_returns(fund_ret, proxy_ret, s)
    bench_ret = rets.get(s['benchmark'])
    if bench_ret is None:
        st.warning(t('fd.no_benchmark', ticker=s['benchmark']))
    depot_path = None
    with tab_success:
        if tab_success.open:
            _success(s, trades, sleeves_ret, bench_ret, closes)
    paths = {}
    with tab_replay:
        if tab_replay.open:
            paths = _replay(s, sleeves_ret, first_own, bench_ret)
    with tab_factor:
        if tab_factor.open:
            if not paths:
                w = fd.target_weights(s)
                if not sleeves_ret.empty and all(c in sleeves_ret.columns for c in w.index):
                    start = fd.common_start(sleeves_ret[list(w.index)])
                    r = sleeves_ret.loc[sleeves_ret.index >= start, list(w.index)].fillna(0.0)
                    if len(r):
                        paths['plan'] = fd.simulate(r, w, s['rebalance'], s['band_pp'], s['band_rel'])[0]
                if bench_ret is not None and len(bench_ret):
                    b = bench_ret.dropna()
                    paths['bench'] = (1 + b).cumprod()
            depot_path = fd.depot_path(trades, s, closes)[0]
            _factor_check(paths, depot_path, s, db_path, system_currency)
