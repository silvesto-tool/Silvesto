"""Streamlit tab for the portfolio review (rules live in ``portfolio_review``).

Called from two places with a fixed source each:

* Own Transactions -> ``render(source='own')``
* Trading page     -> ``render(source='paper'|'live')`` following its mode switch

Nothing here sends an order. For own trades a breached stop can be staged as a
sell in the Scalable order basket (preview, sent from the basket by hand).
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import streamlit as st

from tradinglib import portfolio_review as pr
from tradinglib.i18n import t

logger = logging.getLogger(__name__)

_LEVEL_ICON = {'check': '🔴', 'note': '🟠', 'data': '🔵'}
_MACRO_ORDER = ('rate', 'cpi', 'unemp', 'gdp', 'cli')
_STOP_TAB = {'own': 'own_trades.tab_risk', 'paper': 'tp.tab_positions', 'live': 'tp.tab_positions'}


# The tab reruns on every widget change (thresholds, signal toggle); positions
# and price histories are the slow part (~3 s warm for 25 positions), so they are
# kept for a few minutes. Short on purpose: a trade should show up soon.
_CACHE_TTL = 300


@st.cache_data(ttl=_CACHE_TTL, show_spinner=False)
def _positions_cached(source: str, username: str, db_path: str, system_currency: str,
                      _broker=None):
    # _broker is not hashed (leading underscore); source already tells paper from live
    return pr.load_positions(source, username, db_path, system_currency, broker=_broker)


@st.cache_data(ttl=_CACHE_TTL, show_spinner=False)
def _prices_cached(tickers: tuple, db_path: str):
    return pr.load_prices(list(tickers), db_path)


def _profile(username: str) -> dict:
    try:
        from tradinglib import risk_profile as rp
        prof = rp.resolve(username)
        prof['label'] = t(f"risk.name_{prof['name']}")
        return prof
    except Exception:
        logger.debug('portfolio review: no risk profile', exc_info=True)
        return {}


def _signals(tickers: list, username: str, db_path: str, key: str):
    """Strategy signal per ticker, or None when switched off / no formula."""
    try:
        from tradinglib.system_config import SystemConfig
        cfg = SystemConfig(username=username)
        buy_q, sell_q = cfg.get_value('buy_query', ''), cfg.get_value('sell_query', '')
    except Exception:
        buy_q = sell_q = ''
    if not (buy_q or sell_q):
        st.caption(t('pr.signals_none'))
        return None
    if not st.toggle(t('pr.signals_toggle'), value=True, key=f'pr_signals_{key}',
                     help=t('pr.signals_help')):
        return None
    from tradinglib.portfolio_analysis import (SIGNAL_TIMEFRAMES, _compute_position_signals,
                                               signal_timeframe)
    iv, pe = SIGNAL_TIMEFRAMES[signal_timeframe(username)]
    sig, _warn = _compute_position_signals(list(tickers), buy_q, sell_q, db_path, username, iv, pe)
    if not sig:
        # e.g. a formula on a column the live chart path cannot compute
        st.caption(t('pr.signals_failed'))
        return None
    return sig


def _metrics(rv: pr.Review, system_currency: str) -> None:
    m = rv.metrics
    c = st.columns(5)
    c[0].metric(t('pr.m_total'), f"{m['total']:,.0f} {system_currency}")
    c[1].metric(t('pr.m_n'), m['n'])
    vol = m.get('depot_vol')
    c[2].metric(t('pr.m_vol'), f'{vol * 100:.1f} %' if vol is not None and np.isfinite(vol) else '–',
                help=t('pr.m_vol_help'))
    c[3].metric(t('pr.m_largest'), f"{m['largest_weight']:.1f} %", m['largest'] or None,
                delta_color='off')
    c[4].metric(t('pr.m_actions'), m['n_check'] + m['n_note'],
                t('pr.m_actions_val', check=m['n_check'], note=m['n_note']), delta_color='off')


def _total_risk(rv: pr.Review, positions: pd.DataFrame, prices: dict, username: str,
                db_path: str, system_currency: str) -> None:
    """Whole wealth: depot plus deposits, fluctuation, crisis replay in money, clusters."""
    from tradinglib import depot_risk as dr
    try:
        dep, per = dr.all_position_returns(positions, prices, system_currency, db_path)
        depot_value = float(rv.metrics.get('total') or 0)
        ov = dr.overview(depot_value, dr.cash_total(username), rv.metrics.get('depot_vol'),
                         dr.scenarios(dep, per, depot_value),
                         dr.clusters(rv.currencies, rv.sectors, system_currency))
    except Exception:
        logger.warning('portfolio review: total risk failed', exc_info=True)
        return
    cur = system_currency
    st.markdown(f"#### {t('dr.title')}")
    c = st.columns(4)
    c[0].metric(t('dr.m_wealth'), f"{ov['wealth']:,.0f} {cur}",
                t('dr.m_wealth_split', depot=f"{ov['depot_share'] * 100:.0f}"), delta_color='off',
                help=t('dr.m_wealth_help', depot=f"{ov['depot']:,.0f} {cur}",
                       cash=f"{ov['cash']:,.0f} {cur}"))
    vt = ov['vol_total']
    c[1].metric(t('dr.m_vol'), f'{vt * 100:.1f} %' if np.isfinite(vt) else '–', help=t('dr.m_vol_help'))
    w = ov['worst']
    c[2].metric(t('dr.m_worst'), f"{w['loss']:,.0f} {cur}" if w else '–',
                t(f"bm.sc.{w['scenario']}") if w else None, delta_color='off',
                help=t('dr.m_worst_help'))
    c[3].metric(t('dr.m_worst_wealth'),
                f"{ov['worst_of_wealth'] * 100:.0f} %" if np.isfinite(ov['worst_of_wealth']) else '–',
                help=t('dr.m_worst_wealth_help'))
    rows = [{'s': t(f"bm.sc.{s['scenario']}"),
             'dd': s['dd'] * 100 if np.isfinite(s['dd']) else None,
             'loss': s['loss'] if np.isfinite(s['loss']) else None,
             'cov': s['coverage'] * 100} for s in ov['scenarios']]
    if rows:
        num = st.column_config.NumberColumn
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config={
            's': st.column_config.TextColumn(t('dr.col_scenario')),
            'dd': num(t('dr.col_dd'), format='%.0f %%'),
            'loss': num(t('dr.col_loss', cur=cur), format='%,.0f'),
            'cov': num(t('dr.col_cov'), format='%.0f %%', help=t('dr.col_cov_help'))})
    bits = []
    if ov['currency']:
        bits.append(t('dr.cluster_currency', ccy=ov['currency'], pct=f"{ov['currency_pct']:.0f}"))
    if ov['sector']:
        bits.append(t('dr.cluster_sector', sector=ov['sector'], pct=f"{ov['sector_pct']:.0f}"))
    if bits:
        st.caption(t('dr.clusters', items='; '.join(bits)))
    if not ov['cash']:
        st.caption(t('dr.no_cash'))
    st.caption(t('dr.caption'))


def _findings(rv: pr.Review) -> None:
    st.markdown(f"#### {t('pr.findings_head')}")
    if not rv.findings:
        st.success(t('pr.no_findings'))
        return
    names = dict(zip(rv.positions['ticker'], rv.positions['longName']))
    lines = []
    for f in rv.findings:
        who = f"**{f.ticker}** {names.get(f.ticker, '')}".strip() if f.ticker else f"**{t('pr.depot')}**"
        lines.append(f"- {_LEVEL_ICON[f.level]} `{t('pr.lvl.' + f.level)}` {who}: {f.text()}")
    st.markdown('\n'.join(lines))


def _basket_button(rv: pr.Review, db_path: str, username: str = '') -> None:
    """Own trades only: stage breached stops as sells in the Scalable basket."""
    breached = [f for f in rv.findings if f.rule == 'stop_breached']
    if not breached:
        return
    if not st.button(t('pr.basket_btn', n=len(breached)), key='pr_basket'):
        return
    from tradinglib.ext.scalable_orders import (OrderBasket, drafts_from_position_sells,
                                            isin_map_from_trades)
    held = rv.positions.set_index('ticker')
    from tradinglib import depot
    isins = isin_map_from_trades(db_path, depot.db_name(username))
    rows = [{'ticker': f.ticker, 'isin': isins.get(str(f.ticker).upper(), ''),
             'shares': float(held.at[f.ticker, 'shares'] or 0),
             'price': float(f.params.get('price') or 0),
             'reason': t('own_trades.trail_basket_reason', stop=f.params.get('stop', 0))}
            for f in breached]
    drafts, skipped = drafts_from_position_sells(rows, allow_network=True)
    added, rejected = OrderBasket(db_path=db_path,
                                  db_name=depot.basket_db_name(username)).add_many(drafts)
    if added:
        st.success(t('own_trades.trail_basket_added', n=added))
    problems = ([f'{tk}: {why}' for tk, why in skipped]
                + [f'{d.ticker}: {"; ".join(p)}' for d, p in rejected])
    if problems:
        st.warning(t('own_trades.trail_basket_skipped', items=', '.join(problems)))


def _clusters(rv: pr.Review) -> None:
    st.markdown(f"#### {t('pr.clusters_head')}")
    c1, c2 = st.columns(2)
    for col, series, label in ((c1, rv.sectors, t('pr.by_sector')),
                               (c2, rv.currencies, t('pr.by_currency'))):
        df = series.round(1).rename('w').reset_index()
        df.columns = ['name', 'w']
        col.dataframe(df, hide_index=True, use_container_width=True, column_config={
            'name': st.column_config.TextColumn(label),
            'w': st.column_config.ProgressColumn('%', min_value=0, max_value=100, format='%.1f'),
        })


def _fmt_macro(row) -> str:
    v, ch = row['value'], row.get('change')
    if row['indicator'] == 'cli':
        s = f'{v:.1f}'
        return s + (f' ({ch:+.2f})' if pd.notna(ch) else '')
    s = f'{v:.2f}'
    return s + (f' ({ch:+.2f})' if pd.notna(ch) else '')


def _market(rv: pr.Review) -> pd.DataFrame:
    st.markdown(f"#### {t('pr.market_head')}")
    st.caption(t('pr.market_caption'))
    lat = pr.load_macro(rv.currencies)
    if lat.empty:
        st.info(t('pr.market_none'))
        return lat
    lat = lat.assign(txt=lat.apply(_fmt_macro, axis=1))
    wide = lat.pivot_table(index='ccy', columns='indicator', values='txt', aggfunc='first')
    wide = wide.reindex(columns=[c for c in _MACRO_ORDER if c in wide.columns])
    wide.insert(0, 'share', lat.groupby('ccy')['weight'].first().round(1))
    wide = wide.sort_values('share', ascending=False).reset_index()
    cfg = {'ccy': st.column_config.TextColumn(t('pr.col_ccy')),
           'share': st.column_config.NumberColumn(t('pr.col_share'), format='%.1f')}
    cfg.update({k: st.column_config.TextColumn(t(f'pr.ind.{k}')) for k in _MACRO_ORDER})
    st.dataframe(wide, hide_index=True, use_container_width=True, column_config=cfg)
    st.caption(t('pr.macro_asof', date=pd.to_datetime(lat['period']).max().strftime('%m/%Y')))
    return lat


def _positions(rv: pr.Review, system_currency: str) -> None:
    st.markdown(f"#### {t('pr.positions_head')}")
    sig_label = {'add': f"🟢 {t('ota.signal_add')}", 'reduce': f"🔴 {t('ota.signal_reduce')}",
                 'hold': f"⚪ {t('ota.signal_hold')}", 'conflict': f"🟠 {t('ota.signal_conflict')}"}
    df = rv.positions.copy()
    df['vol'] = df['vol'] * 100
    df['signal'] = df['signal'].map(lambda s: sig_label.get(s, '') if s else '')
    cols = ['ticker', 'longName', 'sector', 'currency', 'positionValue', 'gainPct', 'weight',
            'vol', 'risk_share', 'dist_stop', 'signal', 'flags']
    if not df['signal'].astype(bool).any():
        cols.remove('signal')
    num = st.column_config.NumberColumn
    st.dataframe(df[cols], hide_index=True, use_container_width=True, column_config={
        'ticker': st.column_config.TextColumn('Ticker'),
        'longName': st.column_config.TextColumn(t('pr.col_name')),
        'sector': st.column_config.TextColumn(t('pr.col_sector')),
        'currency': st.column_config.TextColumn(t('pr.col_currency')),
        'positionValue': num(f"{t('pr.col_value')} {system_currency}", format='%.0f'),
        'gainPct': num(t('pr.col_gain'), format='%.1f'),
        'weight': num(t('pr.col_weight'), format='%.1f'),
        'vol': num(t('pr.col_vol'), format='%.0f', help=t('pr.col_vol_help')),
        'risk_share': num(t('pr.col_risk'), format='%.1f', help=t('pr.col_risk_help')),
        'dist_stop': num(t('pr.col_stop'), format='%.1f'),
        'signal': st.column_config.TextColumn(t('pr.col_signal')),
        'flags': st.column_config.TextColumn(t('pr.col_flags')),
    })


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _bond_returns_cached(region: str, system_currency: str, db_path: str):
    from tradinglib import bond_mix as bm
    return bm.bond_returns(region, system_currency, db_path)


def _pct(v, d: int = 0) -> str:
    try:
        return f'{float(v) * 100:.{d}f} %'
    except (TypeError, ValueError):
        return '–'


def _bond_mix(positions: pd.DataFrame, prices: dict, profile: dict, username: str,
              db_path: str, system_currency: str) -> None:
    """Bond share for the chosen risk, with maturity split (own depot only)."""
    from tradinglib import bond_mix as bm
    st.markdown(f"#### {t('bm.head')}")
    st.caption(t('bm.caption'))
    name = profile.get('name', '')
    opts = bm.settings(username, name)
    c1, c2, c3 = st.columns(3)
    region = c1.selectbox(t('bm.region'), bm.REGIONS, index=bm.REGIONS.index(opts['region']),
                          format_func=lambda r: t(f'bm.region.{r}'), key='bm_region',
                          help=t('bm.region_help'))
    horizon = c2.slider(t('bm.horizon'), *bm.HORIZON_RANGE, value=int(round(opts['horizon'])),
                        key='bm_horizon', help=t('bm.horizon_help'))
    target = c3.number_input(t('bm.target'), min_value=2.0, max_value=25.0, step=0.5,
                             value=float(round(opts['target_vol'] * 100, 1)), key='bm_target',
                             help=t('bm.target_help', profile=profile.get('label') or '–',
                                    default=f'{bm.target_for(name) * 100:.0f}'))
    if st.button(t('bm.save'), key='bm_save'):
        tv = target / 100
        bm.save_settings(username, {'region': region, 'horizon': horizon, 'target_vol': tv,
                                    'target_from_profile': abs(tv - bm.target_for(name)) < 1e-9})
        st.success(t('pr.th_saved'))
    try:
        with st.spinner(t('bm.computing')):
            from tradinglib import depot_risk as dr
            res = bm.evaluate(positions, prices, {'region': region, 'horizon': horizon,
                                                  'target_vol': target / 100},
                              system_currency, db_path, bond_loader=_bond_returns_cached,
                              deposits=dr.cash_total(username))
    except Exception as exc:
        logger.warning('portfolio review: bond mix failed', exc_info=True)
        st.warning(t('bm.error', err=exc))
        return
    if not res.get('ok'):
        st.info(t(f"bm.why.{res.get('reason') or 'history'}"))
        return

    if res.get('deposits'):
        st.caption(t('bm.deposits_counted', amount=f"{res['deposits']:,.0f} {system_currency}"))
    m = st.columns(4)
    m[0].metric(t('bm.m_vol_now'), _pct(res['vol_now'], 1), help=t('bm.m_vol_now_help'))
    m[1].metric(t('bm.m_share'), _pct(res['bond_share'], 0),
                t('bm.m_share_delta', existing=_pct(res['existing'], 0)), delta_color='off')
    m[2].metric(t('bm.m_vol_mix'), _pct(res['vol_mix'], 1),
                f"{(res['vol_mix'] - res['vol_now']) * 100:+.1f} pp", delta_color='inverse')
    m[3].metric(t('bm.m_duration'), f"{res['duration']:.1f}",
                t('bm.m_duration_delta', target=f"{res['duration_target']:.1f}"), delta_color='off',
                help=t('bm.m_duration_help'))
    text = bm.hint_text(res, profile.get('label', ''), system_currency)
    if bm.needs_hint(res):
        st.info(text, icon='🧭')
    else:
        st.success(t('bm.no_change', share=_pct(res['bond_share'], 0),
                     existing=_pct(res['existing'], 0)))
        st.caption(text)

    corr = res.get('corr') or {}
    st.caption(t('bm.corr_line', **{f'{m_}_{w}': f'{corr.get(m_, [np.nan, np.nan])[i]:+.2f}'
                                    for m_ in bm.MATURITIES for i, w in enumerate(('1y', '3y'))}))

    sc_names = [s for s in bm.SCENARIOS if any(s in r for r in res['curve'])]
    rows = []
    for r in res['curve']:
        row = {'bond': r['bond'] * 100, 'stock': (1 - r['bond']) * 100, 'vol': r['vol'] * 100}
        row.update({s: (r.get(s) * 100 if r.get(s) is not None and np.isfinite(r.get(s)) else np.nan)
                    for s in sc_names})
        rows.append(row)
    num = st.column_config.NumberColumn
    cfg = {'bond': num(t('bm.col_bond'), format='%.0f %%'),
           'stock': num(t('bm.col_stock'), format='%.0f %%'),
           'vol': num(t('bm.col_vol'), format='%.1f %%')}
    cfg.update({s: num(t(f'bm.sc.{s}'), format='%.0f %%', help=t(f'bm.sc.{s}_help')) for s in sc_names})
    st.markdown(f"**{t('bm.curve_head')}**")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, column_config=cfg)
    cov = {r['scenario']: r.get('coverage') for r in res.get('scenarios') or []}
    low = [t(f'bm.sc.{s}') for s, c in cov.items() if c is not None and c < bm.MIN_COVERAGE]
    st.caption(t('bm.curve_caption', date=res.get('as_of', '–'))
               + (' ' + t('bm.coverage_low', items=', '.join(low)) if low else ''))
    st.caption(t('bm.disclaimer'))


def _settings(username: str, system_currency: str) -> dict:
    th = pr.settings(username)
    with st.expander(t('pr.settings')):
        st.caption(t('pr.settings_caption'))
        c = st.columns(len(pr.THRESHOLDS))
        new = {}
        for col, key in zip(c, pr.THRESHOLDS):
            step = 0.5 if key == 'risk_share_factor' else 1.0
            new[key] = col.number_input(t(f'pr.th.{key}'), min_value=0.0, max_value=100.0,
                                        value=float(th[key]), step=step, key=f'pr_th_{key}')
        new['home_currency_limit'] = st.checkbox(
            t('pr.th.home_currency_limit', currency=system_currency),
            value=bool(th['home_currency_limit']), key='pr_th_home_currency_limit',
            help=t('pr.th.home_currency_limit_help'))
        if st.button(t('pr.th_save'), key='pr_th_save'):
            pr.save_settings(username, new)
            st.success(t('pr.th_saved'))
        return new


def _ai(rv: pr.Review, lat: pd.DataFrame, source: str, username: str) -> None:
    st.markdown(f"#### {t('pr.ai_btn')}")
    st.caption(t('pr.ai_caption'))
    key = f'pr_ai_{source}'
    if st.button(t('pr.ai_btn'), key=f'{key}_btn'):
        macro_txt = ''
        if lat is not None and not lat.empty:
            try:
                from tradinglib import macro_data as md
                from tradinglib.market_overview_page import format_macro_block
                macro_txt = format_macro_block(lat.drop(columns=['weight', 'txt'], errors='ignore'),
                                               md.get_meta('last_success'))
            except Exception:
                logger.debug('portfolio review: macro block failed', exc_info=True)
        prompt = pr.build_prompt(rv, t(f'pr.src.{source}'), macro_txt)
        with st.spinner(t('pr.ai_spinner')):
            try:
                from tradinglib.ext.ai_client import AiClient
                client = AiClient(username=username)
                text = client.run_question(prompt, max_tokens=1200)
                st.session_state[key] = (text, client.provider_name, client.model_used)
            except Exception as exc:
                st.session_state.pop(key, None)
                st.error(t('pr.ai_error', err=exc))
    if key in st.session_state:
        text, prov, model = st.session_state[key]
        st.markdown(text)
        st.caption(t('pr.ai_model', provider=prov, model=model))


def render(source: str, username: str = '', db_path: str = 'database',
           system_currency: str = 'EUR', broker=None) -> None:
    """The whole tab for one source ('own', 'paper', 'live', 'multi').

    *broker*: the trading page's connected broker, reused for paper/live.
    """
    st.markdown(f"### {t('pr.title')} · {t(f'pr.src.{source}')}")
    st.caption(t('pr.caption'))
    if source == 'own':
        from tradinglib.my_profile_page import render_basis
        render_basis(username, ('profile', 'cash'), system_currency, key=f'pr_{source}')
    top = st.container()                 # the verdict, filled once the review is computed
    try:
        with st.spinner(t('pr.computing')):
            positions = _positions_cached(source, username, db_path, system_currency, broker)
    except Exception as exc:
        logger.warning('portfolio review: positions of %s failed', source, exc_info=True)
        st.error(t('pr.load_error', err=exc))
        return
    if positions.empty:
        st.info(t('pr.empty'))
        return

    thresholds = _settings(username, system_currency)
    profile = _profile(username)
    tickers = positions['ticker'].tolist()
    signals = _signals(tickers, username, db_path, source)
    with st.spinner(t('pr.computing')):
        prices = _prices_cached(tuple(tickers), db_path)
        if source == 'own':
            from tradinglib import depot
            stops = pr.own_stops(positions, db_path, system_currency,
                                 db_name=depot.db_name(username))
        elif source in pr.BROKER_OF:
            stops = pr.broker_trail_stops(prices, source, db_path)
        else:
            stops = None
        rv = pr.review(positions, prices, stops=stops,
                       stop_tab=t(_STOP_TAB[source]) if source in _STOP_TAB else '',
                       signals=signals, quality=pr.load_quality(tickers, db_path),
                       profile=profile, thresholds=thresholds, home_currency=system_currency)

    from tradinglib import page_verdict as pv
    pv.render(pv.review(int(rv.metrics.get('n_check', 0)), int(rv.metrics.get('n_note', 0)),
                        int(rv.metrics.get('n_data', 0))), f'pr_{source}', top)
    st.caption(t('pr.profile_line', profile=profile.get('label') or '–',
                 date=rv.metrics.get('price_date') or '–'))
    _metrics(rv, system_currency)
    if source == 'own':
        _total_risk(rv, positions, prices, username, db_path, system_currency)
    _findings(rv)
    if source == 'own':
        from tradinglib.ext_availability import ORDERS_AVAILABLE
        if ORDERS_AVAILABLE:
            _basket_button(rv, db_path, username)
    elif source in pr.BROKER_OF:
        st.caption(t('pr.trail_note_broker'))
    _clusters(rv)
    if source == 'own':
        _bond_mix(positions, prices, profile, username, db_path, system_currency)
    lat = _market(rv)
    _positions(rv, system_currency)
    from tradinglib.ext_availability import AI_AVAILABLE
    if AI_AVAILABLE:
        _ai(rv, lat, source, username)
