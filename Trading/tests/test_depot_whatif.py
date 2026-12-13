"""What-if replay of the own depot: simulation, metrics, proxies, page."""
import json
import pathlib
import re

import numpy as np
import pandas as pd
import pytest

from tradinglib import depot_whatif as wi

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _bdays(start='2004-01-01', end='2026-12-08'):
    return pd.bdate_range(start, end)


def _rets(idx, mu, sd, seed):
    rng = np.random.default_rng(seed)
    return pd.Series(rng.normal(mu, sd, len(idx)), index=idx)


def test_simulate_yearly_rebalance_resets_weights():
    idx = pd.bdate_range('2020-01-01', '2021-12-31')
    r = pd.DataFrame({'a': 0.001, 'b': 0.0}, index=idx)
    w = pd.Series({'a': 0.5, 'b': 0.5})
    hold = wi.simulate(r, w, 'none')
    yearly = wi.simulate(r, w, 'yearly')
    # buy and hold: a grows, its weight drifts up -> more growth than yearly reset
    assert hold.iloc[-1] > yearly.iloc[-1] > 1
    # year 1 identical, after the reset they part
    y1 = idx[idx.year == 2020][-1]
    assert hold[y1] == pytest.approx(yearly[y1])
    # yearly = product of the two calendar-year results with 50/50 each year
    g = [(1 + r.loc[str(y), 'a']).prod() * 0.5 + 0.5 for y in (2020, 2021)]
    assert yearly.iloc[-1] == pytest.approx(g[0] * g[1])


def test_simulate_constant_returns_match_closed_form():
    idx = pd.bdate_range('2020-01-01', periods=300)
    r = pd.DataFrame({'a': 0.0005}, index=idx)
    p = wi.simulate(r, pd.Series({'a': 1.0}))
    assert p.iloc[0] == 1.0 and p.iloc[-1] == pytest.approx(1.0005 ** 300)


def test_metrics_drawdown_worst_year_recovery():
    idx = pd.date_range('2019-12-31', periods=5, freq='180D')
    p = pd.Series([1.0, 1.2, 0.9, 1.0, 1.3], index=idx)
    m = wi.metrics(p)
    assert m['max_dd'] == pytest.approx(0.9 / 1.2 - 1)
    assert m['multiple'] == pytest.approx(1.3)
    # under water from the 1.2 high (day 180) until 1.3 (day 720) = 540 days
    assert m['recovery_months'] == pytest.approx(540 / 30.44)
    assert m['worst_year'] < 0


def test_metrics_open_drawdown_counts_until_today():
    idx = pd.date_range('2020-01-01', periods=4, freq='365D')
    m = wi.metrics(pd.Series([1.0, 2.0, 1.5, 1.8], index=idx))
    assert m['recovery_months'] == pytest.approx(730 / 30.44)


def test_fill_with_proxies_and_coverage():
    idx = pd.bdate_range('2010-01-01', '2012-12-31')
    young = pd.Series(np.nan, index=idx)
    young[idx >= '2012-01-02'] = 0.002
    stocks = pd.DataFrame({'OLD': 0.001, 'YNG': young}, index=idx)
    proxy = pd.Series(-0.001, index=idx)
    filled, first = wi.fill_with_proxies(stocks, {'YNG': proxy})
    assert filled.loc['2011-06-01', 'YNG'] == -0.001       # proxy before its listing
    assert filled.loc['2012-06-01', 'YNG'] == 0.002        # own prices after
    w = pd.Series({'OLD': 0.75, 'YNG': 0.25})
    assert wi.coverage(w, first, pd.Timestamp('2010-01-04')) == pytest.approx(0.75)
    assert wi.coverage(w, first, pd.Timestamp('2012-03-01')) == pytest.approx(1.0)


def test_run_moves_start_until_bonds_and_commodities_exist():
    idx = _bdays('2001-01-01')
    bond = _rets(idx, 0.0001, 0.002, 1)
    bond[idx < '2008-01-02'] = np.nan
    r = pd.DataFrame({'s': _rets(idx, 0.0003, 0.01, 2), 'bond_short': bond})
    mixes = {'depot': pd.Series({'s': 1.0}), 'p': pd.Series({'s': 0.5, 'bond_short': 0.5})}
    out = wi.run(r, mixes, (5, 20), required=['bond_short'], today=pd.Timestamp('2026-12-08'))
    assert out[5]['start'] >= pd.Timestamp('2021-12-08')
    assert out[20]['start'] >= pd.Timestamp('2008-01-02')
    assert out[20]['start_req'] == pd.Timestamp('2006-12-08')
    # every mix starts on the same day
    assert len({p.index[0] for p in out[20]['paths'].values()}) == 1


def test_profile_weights_sum_to_one():
    w = wi.profile_weights(pd.Series({'A': 3.0, 'B': 1.0}), {'short': 0.9, 'long': 0.1},
                           {'short': 'bs', 'mid': 'bm', 'long': 'bl'}, ['g'],
                           {'stock': 0.5, 'bond': 0.4, 'commodity': 0.1})
    assert w.sum() == pytest.approx(1.0)
    assert w['A'] == pytest.approx(0.375) and w['bs'] == pytest.approx(0.36)
    assert 'bm' not in w and w['g'] == pytest.approx(0.1)
    sh = wi.default_shares(0.5, 0.1)
    assert sum(sh.values()) == pytest.approx(1.0) and sh['commodity'] == 0.1


def test_clean_returns_and_proxy_for():
    r, n = wi.clean_returns(pd.Series([0.01, 3.3, -0.8, -0.5]))
    assert n == 2 and list(r) == [0.01, 0.0, 0.0, -0.5]
    assert wi.proxy_for('SAP.DE')[0] == '^GDAXI'
    assert wi.proxy_for('SLR.MC')[0] == '^IBEX'
    assert wi.proxy_for('QGEN')[0] == 'SPY'
    assert wi.proxy_for('XYZ.HK')[0] == wi.DEFAULT_PROXY[0]


def _inputs():
    idx = _bdays()
    young = _rets(idx, 0.0008, 0.02, 3)
    young[idx < '2020-01-02'] = np.nan
    bonds = pd.DataFrame({m: _rets(idx, 0.0001, 0.003, 10 + i) for i, m in
                          enumerate(('short', 'mid', 'long'))})
    bonds[bonds.index < '2008-01-02'] = np.nan
    return {
        'stocks': pd.DataFrame({'OLD': _rets(idx, 0.0004, 0.012, 4), 'YNG': young}),
        'proxies': {'OLD': _rets(idx, 0.0003, 0.01, 5), 'YNG': _rets(idx, 0.0003, 0.01, 5)},
        'proxy_names': {'OLD': '^GDAXI', 'YNG': '^GDAXI'},
        'bonds': bonds.dropna(how='all'),
        'bond_info': {}, 'durations': {'short': 1.9, 'mid': 7.8, 'long': 16.0},
        'commodities': pd.DataFrame({'GLD': _rets(idx, 0.0003, 0.01, 6)}),
        'weights': pd.Series({'OLD': 0.7, 'YNG': 0.3}),
        'bond_flags': {'OLD': False, 'YNG': False},
        'closes': {}, 'dividends': {},
    }


def test_build_rows_and_risk_order():
    alloc = {p: wi.default_shares(b, 0.1) for p, b in
             zip(wi.PROFILES, (0.65, 0.5, 0.35, 0.2))}
    splits = {p: {'short': 1.0} for p in wi.PROFILES}
    out = wi.build(_inputs(), alloc, splits, 'yearly', today=pd.Timestamp('2026-12-08'))
    assert set(out) == set(wi.HORIZONS)
    for h in wi.HORIZONS:
        assert set(out[h]['metrics']) == {wi.DEPOT, wi.MARKET, *wi.PROFILES}
    m = out[10]['metrics']
    vols = [m[p]['vol'] for p in wi.PROFILES]
    assert vols == sorted(vols), 'more bonds must mean less volatility here'
    assert m['conservative']['vol'] < m[wi.DEPOT]['vol']
    # YNG has no own prices before 2020 -> 10 years cover only OLD's weight
    assert out[10]['coverage'] == pytest.approx(0.7)
    assert out[5]['coverage'] == pytest.approx(1.0)
    assert out[20]['start'] >= pd.Timestamp('2008-01-02')


def test_page_keys_exist_in_both_languages():
    src = (ROOT / 'tradinglib' / 'depot_whatif_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\('((?:wi|bm|pr|risk|own_trades)\.[a-z_.]+)'", src))
    keys |= {f'wi.commodity.{c}' for c in wi.COMMODITIES} | {f'wi.rebalance.{r}' for r in wi.REBALANCE}
    keys |= {f'wi.mix.{m}' for m in (wi.DEPOT, wi.MARKET)} | {'own_trades.tab_whatif'}
    from tradinglib import depot_weighting as dw
    keys |= {f'wi.w.m.{m}' for m in dw.METHODS}
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in loc)
        assert not missing, (lang, missing)


def test_page_renders(tmp_path, monkeypatch):
    """The tab with stubbed loaders (no network, no DB)."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    script = tmp_path / 'app.py'
    script.write_text(
        'import pandas as pd\n'
        'from tradinglib import i18n, depot_whatif as wi, depot_whatif_page as pg\n'
        'from tests.test_depot_whatif import _inputs\n'
        'i18n.load_language("de")\n'
        'pos = pd.DataFrame({"ticker": ["OLD", "YNG"], "longName": ["Old AG", "Young AG"],\n'
        '                    "currency": ["EUR", "EUR"], "positionValue": [7000.0, 3000.0]})\n'
        'pg._positions = lambda u, d, c: pos\n'
        'pg._inputs = lambda *a: _inputs()\n'
        'pg._proposals = lambda *a: {p: {"bond": b, "split": {"short": 1.0}, "ok": True}\n'
        '    for p, b in zip(wi.PROFILES, (0.65, 0.5, 0.35, 0.2))}\n'
        'pg.render("u", "database", "EUR")\n',
        encoding='utf-8')
    monkeypatch.syspath_prepend(str(ROOT))
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, at.exception
    assert any('keinen deiner Titel' in i.value for i in at.info), 'note: source without dividends'
    # allocation editor, horizon table, two overview tables, weightings + weights today
    assert len(at.dataframe) == 6
    rules = list(at.dataframe[4].value['rule'])
    assert rules[0] == 'Depot heute' and 'Minimum-Varianz' in rules
    assert rules[-1] == 'Depot-Märkte (Indizes)'
    assert rules[1] == 'Depot zum Einstand'
    assert any('Rendite je Schwankung' in m.value for m in at.markdown)
    assert at.radio[0].value == 10
    at.radio[0].set_value(20).run()
    assert not at.exception, at.exception
    assert any('statt' in c.value for c in at.caption), 'start moved to the bond history'
    assert any('Ausgewogen' in i.value for i in at.info), 'interpretation shown'
    # "none": no commodity prices needed, commodity column fixed at 0
    at.selectbox(key='wi_commodity').set_value('none').run()
    assert not at.exception, at.exception
    editor = at.dataframe[0].value
    assert (editor['commodity'] == 0).all()
    assert not at.warning, 'no missing-data warning without commodities'


INT_KEYS = {'wi.int.' + k for k in (
    'head', 'tradeoff', 'tradeoff_better', 'pick_plus', 'pick_minus', 'pick_flat', 'ratio',
    'ratio_market', 'ratio_depot', 'ratio_tie', 'target_ok', 'target_high', 'target_low', 'crises',
    'crisis_item', 'rates_note', 'recovery', 'recovery_same', 'horizons', 'note',
    'parts_both', 'parts_bonds')} | {'wi.thousands'}


def test_interpretation_keys_in_both_languages():
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not sorted(k for k in INT_KEYS if k not in loc), lang


def _path(points: dict) -> pd.Series:
    """Business-day path through the given {date: value} anchors (linear)."""
    s = pd.Series(points, dtype=float)
    s.index = pd.to_datetime(s.index)
    idx = pd.bdate_range(s.index[0], s.index[-1])
    return s.reindex(idx.union(s.index)).interpolate().reindex(idx)


def _out():
    depot = _path({'2008-01-04': 1, '2009-03-09': 0.5, '2020-02-19': 2.0, '2020-03-23': 1.4,
                   '2021-12-31': 3.0, '2022-10-14': 2.1, '2026-12-08': 4.0})
    prof = _path({'2008-01-04': 1, '2009-03-09': 0.8, '2020-02-19': 1.6, '2020-03-23': 1.4,
                  '2021-12-31': 2.0, '2022-10-14': 1.6, '2026-12-08': 2.4})
    market = depot * 0.9
    paths = {wi.DEPOT: depot, wi.MARKET: market, 'balanced': prof}
    m = {n: wi.metrics(p) for n, p in paths.items()}
    m[wi.MARKET]['cagr'] = m[wi.DEPOT]['cagr'] - 0.02
    return {20: {'paths': paths, 'metrics': m},
            10: {'paths': {}, 'metrics': {wi.DEPOT: m[wi.DEPOT], 'balanced': m['balanced']}}}


def test_interpret_facts():
    facts = {f['key']: f for f in wi.interpret(_out(), 20, 'balanced', target_vol=0.08)}
    assert 'wi.int.tradeoff' in facts and facts['wi.int.tradeoff']['gap'] > 0
    assert 'wi.int.pick_plus' in facts
    cr = {c['scenario']: c for c in facts['wi.int.crises']['items']}
    # the path starts 2 days after the window: still counted
    assert set(cr) == {'gfc', 'covid', 'rates'}
    assert cr['gfc']['depot'] == pytest.approx(-0.5) and cr['gfc']['profile_ret'] == pytest.approx(-0.2)
    assert cr['gfc']['caught'] == pytest.approx(0.6)
    # 2022: depot -30 %, profile -20 % -> caught 1/3, well below gfc/covid
    assert 'wi.int.rates_note' in facts
    assert facts['wi.int.horizons']['n'] == 2 and facts['wi.int.horizons']['more'] == 2
    assert any(k.startswith('wi.int.target_') for k in facts)


def test_interpret_falls_back_to_balanced_and_handles_empty():
    assert wi.interpret({}, 10, 'balanced') == []
    facts = wi.interpret(_out(), 20, 'offensive')
    assert facts[0]['profile'] == 'balanced'


def test_none_commodity_weights_and_build():
    w = wi.profile_weights(pd.Series({'A': 1.0}), {'short': 1.0},
                           {'short': 'bs', 'mid': 'bm', 'long': 'bl'}, [],
                           {'stock': 0.5, 'bond': 0.4, 'commodity': 0.1})
    # a leftover commodity share stays with the stocks
    assert w.sum() == pytest.approx(1.0) and w['A'] == pytest.approx(0.6)
    inp = _inputs()
    inp['commodities'] = pd.DataFrame()
    alloc = {p: wi.default_shares(b, 0.0) for p, b in zip(wi.PROFILES, (0.65, 0.5, 0.35, 0.2))}
    out = wi.build(inp, alloc, {p: {'short': 1.0} for p in wi.PROFILES}, 'yearly',
                   today=pd.Timestamp('2026-12-08'))
    assert set(out[10]['metrics']) == {wi.DEPOT, wi.MARKET, *wi.PROFILES}
    assert out[20]['start'] >= pd.Timestamp('2008-01-02')
    assert 'none' in wi.COMMODITIES and wi.COMMODITY_TICKERS['none'] == []


def test_ratio_tie_is_not_called_a_win():
    out = _out()
    m = out[20]['metrics']
    m['balanced']['vol'] = m['balanced']['cagr'] / (m[wi.DEPOT]['cagr'] / m[wi.DEPOT]['vol'] + 0.01)
    m[wi.MARKET]['vol'] = 10.0
    keys = [f['key'] for f in wi.interpret(out, 20, 'balanced')]
    assert 'wi.int.ratio_tie' in keys and 'wi.int.ratio' not in keys
