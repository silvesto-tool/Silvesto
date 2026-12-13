"""Own Transactions, tab "What if": today's depot replayed over 5-20 years per risk profile."""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from tradinglib import bond_mix as bm
from tradinglib import depot_whatif as wi
from tradinglib import portfolio_review as pr
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

# fixed per entity (never by rank), categorical order of the app palette
COLORS = {wi.DEPOT: '#2a78d6', wi.MARKET: '#8a8984', 'conservative': '#1baf7a',
          'balanced': '#eda100', 'dynamic': '#eb6834', 'offensive': '#6250d6'}
DASH = {wi.MARKET: 'dot'}
_TTL = 6 * 3600
_FALLBACK_BOND = {'conservative': 0.60, 'balanced': 0.45, 'dynamic': 0.30, 'offensive': 0.15}


@st.cache_data(ttl=300, show_spinner=False)
def _positions(username: str, db_path: str, system_currency: str) -> pd.DataFrame:
    return pr.load_positions('own', username, db_path, system_currency)


@st.cache_data(ttl=_TTL, show_spinner=False)
def _inputs(positions: pd.DataFrame, system_currency: str, db_path: str, region: str,
            commodity: str) -> dict:
    return wi.load_inputs(positions, system_currency, db_path, region, commodity)


@st.cache_data(ttl=_TTL, show_spinner=False)
def _proposals(positions: pd.DataFrame, region: str, horizon: float, system_currency: str,
               db_path: str) -> dict:
    """Risk-budget bond share and maturity split per profile (as in the depot review)."""
    from tradinglib.portfolio_review_page import _bond_returns_cached
    prices = pr.load_prices(positions['ticker'].tolist(), db_path)
    out = {}
    for prof in wi.PROFILES:
        try:
            r = bm.evaluate(positions, prices, {'region': region, 'horizon': horizon,
                                                'target_vol': bm.TARGET_VOL[prof]},
                            system_currency, db_path, bond_loader=_bond_returns_cached)
        except Exception:
            logger.warning('what-if: bond proposal %s failed', prof, exc_info=True)
            r = {}
        if r.get('ok'):
            out[prof] = {'bond': float(r['bond_share']), 'split': r['split'], 'ok': True}
        else:
            out[prof] = {'bond': _FALLBACK_BOND[prof], 'split': {'short': 1.0}, 'ok': False}
    return out


def _label(name: str, own: str = '') -> str:
    if name in (wi.DEPOT, wi.MARKET):
        return t(f'wi.mix.{name}')
    lab = t(f'risk.name_{name}')
    return lab + (f" ({t('wi.yours')})" if name == own else '')


def _pct(v, d: int = 1, sign: bool = False) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return '–'
    if not np.isfinite(v):
        return '–'
    return f'{v * 100:{"+" if sign else ""}.{d}f} %'


def _allocation_editor(props: dict, own: str, commodity: str = 'gold') -> dict:
    """Editable stock/bond/commodity shares per profile; returns {profile: shares}."""
    none = commodity == 'none'
    rows = []
    for p in wi.PROFILES:
        sh = wi.default_shares(props[p]['bond'], 0.0 if none else wi.COMMODITY_SHARE[p])
        rows.append({'profile': _label(p, own), 'stock': round(sh['stock'] * 100),
                     'bond': round(sh['bond'] * 100), 'commodity': round(sh['commodity'] * 100)})
    num = st.column_config.NumberColumn
    df = st.data_editor(
        # own key per mode: the edits of one mode must not leak into the other
        pd.DataFrame(rows), hide_index=True, use_container_width=True,
        key='wi_alloc_none' if none else 'wi_alloc',
        disabled=['profile', 'stock', 'commodity'] if none else ['profile', 'stock'],
        column_config={'profile': st.column_config.TextColumn(t('wi.col_profile')),
                       'stock': num(t('wi.col_stock'), format='%d %%', help=t('wi.col_stock_help')),
                       'bond': num(t('wi.col_bond'), min_value=0, max_value=100, step=5,
                                   format='%d %%', help=t('wi.col_bond_help')),
                       'commodity': num(t('wi.col_commodity'), min_value=0, max_value=50, step=5,
                                        format='%d %%', help=t('wi.col_commodity_help'))})
    out = {}
    for p, (_, r) in zip(wi.PROFILES, df.iterrows()):
        b = min(max(float(r['bond'] or 0), 0), 100) / 100
        c = 0.0 if none else min(max(float(r['commodity'] or 0), 0), 100 - b * 100) / 100
        out[p] = {'stock': 1 - b - c, 'bond': b, 'commodity': c}
    return out


def _chart(paths: dict, amount: float, own: str, cur: str, drawdown: bool = False) -> go.Figure:
    fig = go.Figure()
    for name, p in paths.items():
        y = (p / p.cummax() - 1) * 100 if drawdown else p * amount
        fig.add_trace(go.Scatter(
            x=p.index, y=y, name=_label(name, own), mode='lines',
            line=dict(color=COLORS.get(name), width=2.5 if name in (wi.DEPOT, own) else 2,
                      dash=DASH.get(name, 'solid')),
            hovertemplate=('%{y:.1f} %' if drawdown else f'%{{y:,.0f}} {cur}') + '<extra>%{fullData.name}</extra>'))
    fig.update_layout(height=300 if drawdown else 450, margin=dict(l=10, r=10, t=70, b=10),
                      hovermode='x unified',
                      legend=dict(orientation='h', y=1.0, yanchor='bottom', x=0),
                      title=dict(text=t('wi.chart_dd' if drawdown else 'wi.chart_value'),
                                 font=dict(size=14), y=0.97, yanchor='top'))
    fig.update_yaxes(ticksuffix=' %' if drawdown else '', gridcolor='rgba(128,128,128,0.15)',
                     zeroline=drawdown)
    fig.update_xaxes(showgrid=False)
    return fig


def _table(h: int, res: dict, alloc: dict, amount: float, own: str, cur: str) -> pd.DataFrame:
    rows = []
    for name, m in res['metrics'].items():
        sh = alloc.get(name)
        rows.append({
            'mix': _label(name, own),
            'shares': (f"{sh['stock'] * 100:.0f} / {sh['bond'] * 100:.0f} / {sh['commodity'] * 100:.0f}"
                       if sh else t('wi.shares_depot') if name == wi.DEPOT else t('wi.shares_market')),
            'end': m['multiple'] * amount, 'cagr': m['cagr'] * 100, 'vol': m['vol'] * 100,
            'max_dd': m['max_dd'] * 100,
            'worst': f"{m['worst_year'] * 100:.1f} % ({m['worst_year_label']})",
            'recovery': m['recovery_months'],
            'ratio': m['cagr'] / m['vol'] if m['vol'] > 0 else np.nan,
        })
    return pd.DataFrame(rows)


def _overview(out: dict, own: str, key: str, scale: float = 100) -> pd.DataFrame:
    names = []
    for h in wi.HORIZONS:
        names += [n for n in out[h]['metrics'] if n not in names]
    rows = []
    for n in names:
        row = {'mix': _label(n, own)}
        for h in wi.HORIZONS:
            m = out[h]['metrics'].get(n)
            row[f'h{h}'] = m[key] * scale if m else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def _money(v: float, cur: str) -> str:
    return f'{v:,.0f} {cur}'.replace(',', '.') if t('wi.thousands') == '.' else f'{v:,.0f} {cur}'


def _pp(v: float) -> str:
    return f'{v * 100:.1f}'


def _interpretation(out: dict, h: int, own: str, amount: float, cur: str,
                    commodity: str = 'gold') -> list[str]:
    """Plain-language reading of the replay, built from the computed numbers only."""
    prof = own if own in wi.PROFILES else 'balanced'
    facts = wi.interpret(out, h, prof, bm.TARGET_VOL.get(prof))
    parts = t('wi.int.parts_bonds' if commodity == 'none' else 'wi.int.parts_both')
    lines = []
    for f in facts:
        k = f['key']
        name = t(f"risk.name_{f['profile']}") if 'profile' in f else ''
        if k in ('wi.int.tradeoff', 'wi.int.tradeoff_better'):
            lines.append(t(k, profile=name, gap=_pp(f['gap']), cagr_p=_pct(f['cagr_p']),
                           cagr_d=_pct(f['cagr_d']), dd_p=_pct(f['dd_p'], 0), dd_d=_pct(f['dd_d'], 0),
                           amount=_money(amount, cur), end_p=_money(f['mult_p'] * amount, cur),
                           end_d=_money(f['mult_d'] * amount, cur)))
        elif k.startswith('wi.int.pick_'):
            lines.append(t(k, gap=_pp(abs(f['gap'])), cagr_d=_pct(f['cagr_d']),
                           cagr_m=_pct(f['cagr_m'])))
        elif k.startswith('wi.int.ratio'):
            best = t(f"risk.name_{f['best']}") if f['best'] in wi.PROFILES else _label(f['best'], own)
            lines.append(t(k, best=best, parts=parts, ratio_best=f"{f['ratio_best']:.2f}",
                           ratio_d=f"{f['ratio_d']:.2f}"))
        elif k.startswith('wi.int.target_'):
            lines.append(t(k, profile=name, vol=_pct(f['vol']), target=_pct(f['target'], 0)))
        elif k == 'wi.int.crises':
            items = [t('wi.int.crisis_item', name=t(f"bm.sc.{c['scenario']}"), depot=_pct(c['depot'], 0),
                       profile=name, ret=_pct(c['profile_ret'], 0), caught=_pct(c['caught'], 0))
                     for c in f['items']]
            lines.append(t(k) + ' ' + '; '.join(items) + '.')
        elif k == 'wi.int.rates_note':
            lines.append(t(k, caught_rates=_pct(f['caught_rates'], 0),
                           caught_other=_pct(f['caught_other'], 0)))
        elif k.startswith('wi.int.recovery'):
            lines.append(t(k, profile=name, months_d=f"{f['months_d']:.0f}",
                           months_p=f"{f['months_p']:.0f}"))
        elif k == 'wi.int.horizons':
            lines.append(t(k, profile=name, n=f['n'], more=f['more'], deeper=f['deeper']))
    return lines


def render(username: str = '', db_path: str = 'database', system_currency: str = 'EUR') -> None:
    st.markdown(f"### {t('wi.title')}")
    st.caption(t('wi.caption'))
    try:
        positions = _positions(username, db_path, system_currency)
    except Exception as exc:
        logger.warning('what-if: positions failed', exc_info=True)
        st.error(t('pr.load_error', err=exc))
        return
    if positions.empty:
        st.info(t('pr.empty'))
        return
    try:
        from tradinglib import risk_profile as rp
        own = rp.resolve(username).get('name', '')
    except Exception:
        own = ''
    opts = bm.settings(username, own)
    total = float(pd.to_numeric(positions['positionValue'], errors='coerce').fillna(0).sum())

    c1, c2, c3 = st.columns(3)
    commodity = c1.selectbox(t('wi.commodity'), wi.COMMODITIES, key='wi_commodity',
                             format_func=lambda c: t(f'wi.commodity.{c}'), help=t('wi.commodity_help'))
    rebalance = c2.selectbox(t('wi.rebalance'), wi.REBALANCE, key='wi_rebalance',
                             format_func=lambda r: t(f'wi.rebalance.{r}'), help=t('wi.rebalance_help'))
    amount = c3.number_input(t('wi.amount', cur=system_currency), min_value=1000.0, step=1000.0,
                             value=float(max(round(total, -3), 1000)), key='wi_amount',
                             help=t('wi.amount_help'))
    st.caption(t('wi.bond_source', region=t(f"bm.region.{opts['region']}"),
                 horizon=f"{opts['horizon']:.0f}"))

    with st.spinner(t('wi.loading')):
        try:
            props = _proposals(positions, opts['region'], float(opts['horizon']),
                               system_currency, db_path)
            inputs = _inputs(positions, system_currency, db_path, opts['region'], commodity)
        except Exception as exc:
            logger.warning('what-if: loading failed', exc_info=True)
            st.error(t('wi.error', err=exc))
            return
    if inputs['stocks'].empty or inputs['bonds'].empty or             (commodity != 'none' and inputs['commodities'].empty):
        st.warning(t('wi.no_data'))
        return
    _payment_note(inputs, db_path)

    st.markdown(f"**{t('wi.alloc_head')}**")
    alloc = _allocation_editor(props, own, commodity)
    if not all(p['ok'] for p in props.values()):
        st.caption(t('wi.alloc_fallback'))
    splits = {p: props[p]['split'] for p in wi.PROFILES}
    out = wi.build(inputs, alloc, splits, rebalance)

    labels = {h: t('wi.h_label', n=h) for h in wi.HORIZONS}
    h = st.radio(t('wi.horizon'), wi.HORIZONS, index=1, horizontal=True, key='wi_h',
                 format_func=lambda x: labels[x])
    res = out[h]
    if not res['paths']:
        st.info(t('wi.too_short', n=h))
        return
    start = res['start']
    if start - res['start_req'] > pd.Timedelta(days=10):
        st.caption(t('wi.start_moved', req=res['start_req'].strftime('%m/%Y'),
                     start=start.strftime('%m/%Y')))
    st.plotly_chart(_chart(res['paths'], amount, own, system_currency), use_container_width=True)
    st.plotly_chart(_chart(res['paths'], amount, own, system_currency, drawdown=True),
                    use_container_width=True)

    num = st.column_config.NumberColumn
    cfg = {'mix': st.column_config.TextColumn(t('wi.col_mix')),
           'shares': st.column_config.TextColumn(t('wi.col_shares'), help=t('wi.col_shares_help')),
           'end': num(t('wi.col_end', cur=system_currency), format='%.0f'),
           'cagr': num(t('wi.col_cagr'), format='%.1f %%'),
           'vol': num(t('wi.col_vol'), format='%.1f %%'),
           'max_dd': num(t('wi.col_dd'), format='%.1f %%'),
           'worst': st.column_config.TextColumn(t('wi.col_worst')),
           'recovery': num(t('wi.col_recovery'), format='%.0f', help=t('wi.col_recovery_help')),
           'ratio': num(t('wi.col_ratio'), format='%.2f', help=t('wi.col_ratio_help'))}
    st.dataframe(_table(h, res, alloc, amount, own, system_currency), hide_index=True,
                 use_container_width=True, column_config=cfg)
    cov = res.get('coverage')
    if cov is not None and np.isfinite(cov):
        st.caption(t('wi.coverage', pct=f'{cov * 100:.0f}', date=start.strftime('%m/%Y')))

    lines = _interpretation(out, h, own, amount, system_currency, commodity)
    if lines:
        st.markdown(f"**{t('wi.int.head', n=h)}**")
        st.info('\n'.join(f'- {x}' for x in lines), icon='🔎')
        st.caption(t('wi.int.note'))

    st.markdown(f"**{t('wi.all_head')}**")
    hcfg = {f'h{x}': num(labels[x], format='%.1f %%') for x in wi.HORIZONS}
    hcfg['mix'] = st.column_config.TextColumn(t('wi.col_mix'))
    a, b = st.columns(2)
    a.caption(t('wi.all_cagr'))
    a.dataframe(_overview(out, own, 'cagr'), hide_index=True, use_container_width=True,
                column_config=hcfg)
    b.caption(t('wi.all_dd'))
    b.dataframe(_overview(out, own, 'max_dd'), hide_index=True, use_container_width=True,
                column_config=hcfg)

    with st.expander(t('wi.how_head')):
        st.markdown(t('wi.how_md', comm_cons=f"{wi.COMMODITY_SHARE['conservative'] * 100:.0f}",
                      comm_off=f"{wi.COMMODITY_SHARE['offensive'] * 100:.0f}"))
    st.caption(t('wi.disclaimer'))

    _render_weightings(inputs, positions, h, rebalance, amount, system_currency, db_path)


# ---------------------------------------------------------------------------
# weightings compared
# ---------------------------------------------------------------------------

# fixed per rule (never by rank)
W_COLORS = {'depot': '#2a78d6', 'equal': '#d6457a', 'invvol': '#1baf7a', 'erc': '#eda100',
            'minvar': '#6250d6', 'hrp': '#eb6834', 'evo': '#0f8b8d', wi.MARKET: '#8a8984', 'cost': '#2a78d6'}
W_DASH = {wi.MARKET: 'dot', 'cost': 'dash'}


def _w_label(m: str) -> str:
    return t('wi.mix.market') if m == wi.MARKET else t(f'wi.w.m.{m}')


def _w_chart(paths: dict, amount: float, cur: str, drawdown: bool = False) -> go.Figure:
    fig = go.Figure()
    for m, p in paths.items():
        y = (p / p.cummax() - 1) * 100 if drawdown else p * amount
        fig.add_trace(go.Scatter(
            x=p.index, y=y, name=_w_label(m), mode='lines',
            line=dict(color=W_COLORS.get(m), width=2.5 if m == 'depot' else 2,
                      dash=W_DASH.get(m, 'solid')),
            hovertemplate=('%{y:.1f} %' if drawdown else f'%{{y:,.0f}} {cur}') + '<extra>%{fullData.name}</extra>'))
    fig.update_layout(height=300 if drawdown else 450, margin=dict(l=10, r=10, t=70, b=10),
                      hovermode='x unified',
                      legend=dict(orientation='h', y=1.0, yanchor='bottom', x=0),
                      title=dict(text=t('wi.chart_dd' if drawdown else 'wi.chart_value'),
                                 font=dict(size=14), y=0.97, yanchor='top'))
    fig.update_yaxes(ticksuffix=' %' if drawdown else '', gridcolor='rgba(128,128,128,0.15)',
                     zeroline=drawdown)
    fig.update_xaxes(showgrid=False)
    return fig


def _w_table(res: dict, amount: float) -> pd.DataFrame:
    paid = res.get('paid') or {}
    rows = []
    for m, x in res['metrics'].items():
        to = res['turnover'].get(m)
        rows.append({'rule': _w_label(m), 'end': x['multiple'] * amount, 'cagr': x['cagr'] * 100,
                     'vol': x['vol'] * 100, 'max_dd': x['max_dd'] * 100,
                     'worst': f"{x['worst_year'] * 100:.1f} % ({x['worst_year_label']})",
                     'recovery': x['recovery_months'],
                     'ratio': x['cagr'] / x['vol'] if x['vol'] > 0 else np.nan,
                     'turnover': to * 100 if to is not None and np.isfinite(to) else np.nan})
        if paid:
            p = paid.get(m)
            rows[-1]['fee'] = p['fee'] * amount if p else np.nan
            rows[-1]['tax'] = p['tax'] * amount if p else np.nan
    return pd.DataFrame(rows)


def _w_now(now: dict, positions: pd.DataFrame) -> pd.DataFrame:
    names = dict(zip(positions['ticker'], positions.get('longName', positions['ticker'])))
    df = pd.DataFrame({m: w * 100 for m, w in now.items()})
    df.insert(0, 'pos', [f"{names.get(tk) or tk} ({tk})" for tk in df.index])
    return df.sort_values('depot', ascending=False).reset_index(drop=True)


def _payment_note(inputs: dict, db_path: str) -> None:
    """Say so when the data source delivered no dividends: the returns are then too low."""
    from tradinglib import depot_evolution as de
    held = list(inputs['stocks'].columns)
    if not any(len(inputs['dividends'].get(tk, ())) for tk in held):
        st.info(t('wi.pay_none'), icon='ℹ️')
        return
    missing = de.missing_payments(inputs['dividends'], held, db_path)
    if missing:
        more = f' (+{len(missing) - 8})' if len(missing) > 8 else ''
        st.info(t('wi.pay_missing', names=', '.join(missing[:8]) + more), icon='ℹ️')


@st.cache_data(ttl=_TTL, show_spinner=False)
def _payouts(_dividends: dict, tickers: tuple, system_currency: str, db_path: str) -> pd.DataFrame:
    from tradinglib import depot_evolution as de
    return de.load_payouts(_dividends, tickers, system_currency, db_path)


def _evolution_options(inputs: dict, amount: float, cur: str, db_path: str) -> tuple[dict, dict | None, dict | None]:
    """The add-on switches (all off by default): (inputs, evo, costs) for ``dw.run``."""
    from tradinglib import depot_evolution as de
    c1, c2 = st.columns(2)
    use_evo = c1.toggle(t('wi.e.rule'), key='wi_e_rule', help=t('wi.e.rule_help'))
    use_cost = c2.toggle(t('wi.e.cost'), key='wi_e_cost', help=t('wi.e.cost_help'))
    evo = costs = None
    if use_evo:
        nonpayers = c1.selectbox(t('wi.e.nonpayers'), de.NONPAYERS, key='wi_e_nonpayers',
                                 format_func=lambda x: t(f'wi.e.nonpayers.{x}'), help=t('wi.e.nonpayers_help'))
        held = tuple(inputs['weights'].index)
        payouts = _payouts(inputs['dividends'], held, cur, db_path)
        if payouts.empty:
            st.warning(t('wi.e.no_payers'))
        else:
            evo = {'payouts': payouts, 'nonpayers': nonpayers,
                   'first': {tk: inputs['stocks'][tk].first_valid_index()
                             if tk in inputs['stocks'] else None for tk in held}}
            c1.caption(t('wi.e.payers', n=len(payouts.columns), total=len(held)))
    if use_cost:
        fee = c2.number_input(t('wi.e.fee'), 0.0, 2.0, 0.1, 0.05, format='%.2f', key='wi_e_fee')
        tax = c2.number_input(t('wi.e.tax'), 0.0, 60.0, 26.375, 0.5, format='%.3f', key='wi_e_tax') / 100
        free = c2.number_input(t('wi.e.allowance', cur=cur), 0.0, 100_000.0, 1000.0, 100.0, key='wi_e_allowance')
        costs = {'fee': fee / 100, 'tax': tax, 'allowance': free / amount}
        inputs = de.tax_dividends(inputs, tax)
    return inputs, evo, costs


def _render_weightings(inputs: dict, positions: pd.DataFrame, h: int, rebalance: str,
                       amount: float, cur: str, db_path: str = 'database') -> None:
    from tradinglib import depot_weighting as dw
    st.divider()
    st.markdown(f"### {t('wi.w.head')}")
    st.caption(t('wi.w.caption'))
    cap = st.selectbox(t('wi.w.cap'), dw.CAPS, index=dw.CAPS.index(dw.DEFAULT_CAP), key='wi_w_cap',
                       format_func=lambda c: t('wi.w.cap_none') if c <= 0 else f'{c * 100:.0f} %',
                       help=t('wi.w.cap_help'))
    inputs, evo, costs = _evolution_options(inputs, amount, cur, db_path)
    with st.spinner(t('wi.w.loading')):
        try:
            rets = dw.position_returns(inputs)
            out = dw.run(rets, inputs['weights'], horizons=(h,), rebalance=rebalance, cap=cap,
                         benchmark=dw.market_mix(inputs),
                         cost_w=dw.cost_weights(positions, inputs['weights'].index),
                         evo=evo, costs=costs)
        except Exception as exc:
            logger.warning('what-if: weightings failed', exc_info=True)
            st.error(t('wi.w.error', err=exc))
            return
    res = out[h]
    if not res['paths']:
        st.info(t('wi.too_short', n=h))
        return
    if res['start'] - res['start_req'] > pd.Timedelta(days=10):
        st.caption(t('wi.w.start_moved', req=res['start_req'].strftime('%m/%Y'),
                     start=res['start'].strftime('%m/%Y')))
    st.plotly_chart(_w_chart(res['paths'], amount, cur), use_container_width=True)
    st.plotly_chart(_w_chart(res['paths'], amount, cur, drawdown=True), use_container_width=True)

    num = st.column_config.NumberColumn
    st.dataframe(_w_table(res, amount), hide_index=True, use_container_width=True, column_config={
        'rule': st.column_config.TextColumn(t('wi.w.col_rule')),
        'end': num(t('wi.col_end', cur=cur), format='%.0f'),
        'cagr': num(t('wi.col_cagr'), format='%.1f %%'),
        'vol': num(t('wi.col_vol'), format='%.1f %%'),
        'max_dd': num(t('wi.col_dd'), format='%.1f %%'),
        'worst': st.column_config.TextColumn(t('wi.col_worst')),
        'recovery': num(t('wi.col_recovery'), format='%.0f', help=t('wi.col_recovery_help')),
        'ratio': num(t('wi.col_ratio'), format='%.2f', help=t('wi.col_ratio_help')),
        'turnover': num(t('wi.w.col_turnover'), format='%.0f %%', help=t('wi.w.col_turnover_help')),
        'fee': num(t('wi.e.col_fee', cur=cur), format='%.0f'),
        'tax': num(t('wi.e.col_tax', cur=cur), format='%.0f', help=t('wi.e.col_tax_help'))})

    ratios = {m: x['cagr'] / x['vol'] for m, x in res['metrics'].items()
              if x.get('vol', 0) > 0 and m != wi.MARKET}
    if ratios and 'depot' in ratios:
        best = max(ratios, key=ratios.get)
        if best == 'depot':
            st.markdown(t('wi.w.best_depot', n=h, ratio_d=f"{ratios['depot']:.2f}"))
        else:
            st.markdown(t('wi.w.best', n=h, best=t(f'wi.w.m.{best}'),
                          ratio_best=f'{ratios[best]:.2f}', ratio_d=f"{ratios['depot']:.2f}"))

    with st.expander(t('wi.w.now_head')):
        st.caption(t('wi.w.now_caption'))
        cfg = {m: num(t(f'wi.w.m.{m}'), format='%.1f') for m in (*dw.METHODS, dw.COST, 'evo')}
        cfg['pos'] = st.column_config.TextColumn(t('wi.w.col_pos'))
        st.dataframe(_w_now(out['now'], positions), hide_index=True, use_container_width=True,
                     column_config=cfg)
    with st.expander(t('wi.how_head')):
        st.markdown(t('wi.w.how_md'))
        st.markdown(t('wi.e.how_md'))
    st.caption(t('wi.w.note') if costs is None else t('wi.e.note'))
