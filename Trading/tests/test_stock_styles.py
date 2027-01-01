"""Selection rules of the stock part, amounts, rebalancing and the backtest. All values invented."""
import datetime as dt
import sqlite3

import numpy as np
import pandas as pd
import pytest

from tradinglib import risk_profile as rp, stock_styles as ss

N = 420                                   # trading days: one year of signals plus a little


def _panel(divs=None, shares=None, n=N):
    """Six stocks in two sectors with fixed daily drifts and volatilities."""
    days = pd.bdate_range('2024-01-01', periods=n)
    rng = np.random.default_rng(3)
    drift = {'UP': 0.002, 'FLAT': 0.0, 'DOWN': -0.001, 'CALM': 0.0003, 'WILD': 0.0005, 'PAY': 0.0001}
    noise = {'UP': 0.01, 'FLAT': 0.01, 'DOWN': 0.01, 'CALM': 0.002, 'WILD': 0.04, 'PAY': 0.008}
    close = pd.DataFrame({tk: 100 * np.exp(np.cumsum(drift[tk] + noise[tk] * rng.standard_normal(n)))
                          for tk in drift}, index=days)
    panel = {'close': close, 'atr': pd.DataFrame(0.02, index=days, columns=close.columns),
             'first': {tk: days[0] for tk in close}, 'has_dividends': divs is not None}
    div = pd.DataFrame(0.0, index=days, columns=close.columns)
    payouts = pd.DataFrame()
    if divs:
        for tk, amount in divs.items():
            div.loc[days[::63], tk] = amount
        payouts = div[div.sum(axis=1) > 0] * pd.Series(shares or {}, dtype=float).reindex(close.columns).fillna(1)
        payouts = payouts.loc[:, (payouts > 0).any()]
    panel['div'], panel['payouts'] = div, payouts
    return ss.prepare(panel)


META = pd.DataFrame({'sector': ['A', 'A', 'A', 'B', 'B', 'B'],
                     'name': ['Up AG', 'Flat AG', 'Down AG', 'Calm AG', 'Wild AG', 'Pay AG']},
                    index=['UP', 'FLAT', 'DOWN', 'CALM', 'WILD', 'PAY'])


def test_signals_use_only_the_past():
    full = _panel()
    short = ss.prepare({'close': full['close'].iloc[:300], 'atr': full['atr'].iloc[:300],
                        'div': full['div'].iloc[:300], 'payouts': full['payouts'], 'first': full['first'],
                        'has_dividends': False})
    day = full['close'].index[299]
    a, b = ss.signals(full, day), ss.signals(short, day)
    pd.testing.assert_frame_equal(a.drop(columns='evo'), b.drop(columns='evo'))
    assert ss.signals(full, full['close'].index[100]).empty          # not a year of history yet


def test_rules_rank_as_described():
    sig = ss.signals(_panel(), _panel()['close'].index[-1])
    assert ss.score(sig, 'momentum').idxmax() == 'UP'
    assert ss.score(sig, 'lowvol').idxmax() == 'CALM'
    assert ss.score(sig, 'trend').reindex(['DOWN']).isna().all()     # below its averages
    assert ss.select(sig, 'momentum', META, 1)[0] == 'UP'
    assert len(ss.select(sig, 'lowvol', META, 2)) == 4 and len(ss.select(sig, 'lowvol', META, 9)) == 6


def test_one_listing_per_company_and_risk_cut():
    meta = META.assign(name=['Same AG', 'Same AG', 'Down AG', 'Calm AG', 'Wild AG', 'Pay AG'])
    sig = ss.signals(_panel(), _panel()['close'].index[-1])
    got = ss.select(sig, 'momentum', meta, 3)
    assert not {'UP', 'FLAT'} <= set(got)
    sig = sig.assign(atr=np.where(sig.index == 'WILD', 0.08, 0.01))
    assert 'WILD' not in ss.select(sig, 'lowvol', META, 3, max_atr=0.03)


def test_cash_flow_follows_the_largest_payers_and_mix_takes_turns():
    p = _panel(divs={'PAY': 1.0, 'CALM': 0.5, 'FLAT': 2.0}, shares={'PAY': 10, 'CALM': 1, 'FLAT': 1})
    sig = ss.signals(p, p['close'].index[-1])
    assert sig['evo'].idxmax() == 'PAY' and sig['evo'].sum() == pytest.approx(1)
    assert ss.select(sig, 'cashflow', META, 1) == ['FLAT', 'PAY']
    mixed = ss.select(sig, 'mix', META, 2)
    assert {'FLAT', 'UP'} <= set(mixed) and {'PAY'} <= set(mixed)    # cash flow first, momentum second
    assert sig.loc['PAY', 'yield'] > 0 and sig.loc['UP', 'yield'] == 0


def test_weights_and_cap():
    sig = pd.DataFrame({'evo': [0.9, 0.1, 0.0], 'vol': [0.1, 0.2, 0.4], 'price': 10.0}, index=list('abc'))
    assert ss.weigh('abc', sig).tolist() == pytest.approx([1 / 3] * 3)
    evo = ss.weigh('abc', sig, 'evo', cap=0.0)
    assert evo.tolist() == pytest.approx([0.9, 0.1, 0.0])
    capped = ss.weigh('ab', sig, 'evo', cap=0.6)
    assert capped['a'] == pytest.approx(0.6)
    inv = ss.weigh('abc', sig, 'invvol', cap=0.0)
    assert inv['a'] > inv['b'] > inv['c'] and inv.sum() == pytest.approx(1)
    assert ss.weigh('c', sig, 'evo').tolist() == [1.0]                # no payer: equal


def test_order_whole_shares_and_rest():
    o = ss.order(1000.0, pd.Series({'a': 0.5, 'b': 0.5}), pd.Series({'a': 30.0, 'b': 700.0}))
    assert o.loc['a', 'shares'] == 16 and o.loc['b', 'shares'] == 0
    assert o.attrs['rest'] == pytest.approx(1000 - 480)
    blind = ss.order(1000.0, pd.Series({'a': 1.0}), pd.Series({'a': np.nan}))
    assert np.isnan(blind.loc['a', 'shares']) and blind.attrs['rest'] == 1000
    f = ss.order(1000.0, pd.Series({'a': 1.0}), pd.Series({'a': 30.0}), fractional=True)
    assert f.attrs['rest'] == pytest.approx(0)


def test_rebalance_plan_5_25():
    now = pd.Series({'a': 500.0, 'b': 300.0, 'old': 200.0})
    plan = ss.rebalance_plan(now, pd.Series({'a': 0.5, 'b': 0.3, 'c': 0.2}))
    assert plan.loc['a', 'action'] == 'hold' and plan.loc['b', 'action'] == 'hold'
    assert plan.loc['old', 'action'] == 'sell_all' and plan.loc['c', 'action'] == 'new'
    assert plan['target'].sum() == pytest.approx(1000)
    plan = ss.rebalance_plan(pd.Series({'a': 560.0, 'b': 440.0}), pd.Series({'a': 0.5, 'b': 0.5}))
    assert set(plan['action']) == {'sell', 'buy'}                     # 6 points off: both move
    plan = ss.rebalance_plan(pd.Series({'a': 520.0, 'b': 480.0}), pd.Series({'a': 0.5, 'b': 0.5}))
    assert set(plan['action']) == {'hold'}


def test_backtest_is_point_in_time_and_compares():
    p = _panel(divs={'PAY': 1.0}, shares={'PAY': 1})
    curve, turn = ss.backtest(p, META, 'momentum', per_sector=1, years=1)
    assert curve.iloc[0] == 1 and len(curve) > 200 and turn > 0
    days = ss.rebalance_days(p['close'].index, 1)
    assert days[-1] == p['close'].index[-1] and all(a < b for a, b in zip(days, days[1:]))
    k = len(p['close']) - 40
    short = ss.prepare({'close': p['close'].iloc[:k], 'atr': p['atr'].iloc[:k], 'div': p['div'].iloc[:k],
                        'payouts': p['payouts'], 'first': p['first'], 'has_dividends': True})
    end = p['close'].index[k - 1]
    a, _ = ss.backtest(p, META, 'momentum', per_sector=1, years=1, end=end)
    b, _ = ss.backtest(short, META, 'momentum', per_sector=1, years=1, end=end)
    pd.testing.assert_series_equal(a, b)                              # later prices change nothing
    table, curves = ss.compare(p, META, 'equal', 1, 1, 'quarterly')
    assert {ss.BENCH, ss.EVO_MARKET, 'momentum', 'cashflow'} <= set(table.index)
    assert 'ahead' in table and np.isnan(table.loc[ss.BENCH, 'ahead'])
    no_div = ss.compare(_panel(), META, 'equal', 1, 1)[0]
    assert 'cashflow' not in no_div.index and 'momentum' in no_div.index


def test_dividends_convert_and_drop_errors(tmp_path):
    days = pd.bdate_range('2024-01-01', periods=10)
    close = pd.DataFrame({'X.L': 50.0}, index=days)                   # EUR
    local = pd.DataFrame({'X.L': 4000.0}, index=days)                 # pence
    d = pd.Series([40.0, 3000.0], index=[days[3], days[6]])           # 3000 p = 75 % of the price: error
    div, payouts = ss._dividends({'X.L': d}, close, local, str(tmp_path))
    assert div.loc[days[3], 'X.L'] == pytest.approx(0.5) and div.loc[days[6], 'X.L'] == 0
    assert payouts.empty                                              # no share count in this database


def test_yearly_and_stats():
    idx = pd.to_datetime(['2024-01-02', '2024-12-31', '2025-12-31'])
    c = pd.Series([1.0, 1.1, 0.99], index=idx)
    y = ss.yearly(c)
    assert y.loc[2024] == pytest.approx(10) and y.loc[2025] == pytest.approx(-10)
    late = pd.Series([1.0, 1.1, 1.21], index=pd.to_datetime(['2024-12-30', '2025-12-30', '2026-06-30']))
    assert ss.yearly(late).index.tolist() == [2025, 2026]          # a start on 30 Dec is no year
    s = ss.stats(c, pd.Series([1.0, 1.0, 1.0], index=idx))
    assert s['ahead'] == 1 and s['years'] == 2 and s['dd'] == pytest.approx(-10)


def test_payout_today(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / 'asset_info.db') as con:
        pd.DataFrame({'ticker': ['A', 'B', 'F', 'J'], 'quoteType': ['EQUITY', 'EQUITY', 'ETF', 'EQUITY'],
                      'marketCap': [100e9, 10e9, 5e9, 1e9], 'dividendYield': [2.0, 4.0, 3.0, 40.0],
                      'currency': 'EUR'}).to_sql('asset_info', con, index=False)
    out = ss.payout_today(['A', 'B', 'F', 'J'], str(tmp_path))
    assert out.to_dict() == pytest.approx({'A': 2e9, 'B': 0.4e9})       # funds and 40 % yields out


def test_weighting_survives_the_profile_form(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    assert rp.settings('alex')['weighting'] == 'equal'
    rp.save_settings('alex', {'profile': 'dynamic', 'weighting': 'evo'})
    rp.save_settings('alex', {'profile': 'conservative', 'custom': {}, 'sizing': True})   # the profile form
    got = rp.settings('alex')
    assert (got['profile'], got['weighting'], got['sizing']) == ('conservative', 'evo', True)
    rp.save_settings('alex', {**got, 'weighting': 'wild'})
    assert rp.settings('alex')['weighting'] == 'evo'


# ------------------------------------------------------------------ pages

def _prices_db(tmp_path):
    """Two sectors with four stocks each, a price history and master data."""
    days = pd.bdate_range(end=dt.date.today(), periods=N)
    rng = np.random.default_rng(5)
    tickers = [f'S{k}' for k in range(8)]
    with sqlite3.connect(tmp_path / 'yf_tickers.db') as con:
        con.execute('CREATE TABLE indices (id INTEGER, name TEXT)')
        con.execute("INSERT INTO indices VALUES (1, '^GDAXI')")
        con.execute('CREATE TABLE stocks (id INTEGER, Ticker TEXT)')
        con.execute('CREATE TABLE stock_indices (stock_id INTEGER, index_id INTEGER)')
        con.executemany('INSERT INTO stocks VALUES (?,?)', list(enumerate(tickers)))
        con.executemany('INSERT INTO stock_indices VALUES (?,1)', [(k,) for k in range(8)])
    with sqlite3.connect(tmp_path / 'asset_info.db') as con:
        pd.DataFrame({'ticker': tickers, 'longName': [f'Muster {t} AG' for t in tickers], 'shortName': None,
                      'sector': ['A'] * 4 + ['B'] * 4, 'industry': [f'I{k}' for k in range(8)],
                      'quoteType': 'EQUITY', 'currency': 'EUR', 'financialCurrency': 'EUR', 'marketCap': 20e9,
                      'forwardPE': 12.0, 'enterpriseToEbitda': 8.0, 'priceToBook': 1.5, 'timestamp': '2026-06-14',
                      'returnOnEquity': 0.2, 'returnOnAssets': 0.1, 'operatingMargins': 0.2, 'dividendYield': 3.0,
                      'payoutRatio': 0.5, 'fiveYearAvgDividendYield': 3.0}).to_sql('asset_info', con, index=False)
    for k, tk in enumerate(tickers):
        c = 50 * np.exp(np.cumsum(0.0004 * (k - 3) + 0.01 * rng.standard_normal(N)))
        with sqlite3.connect(tmp_path / f'yf_{tk}.db') as con:
            pd.DataFrame({'Date': days.strftime('%Y-%m-%d'), 'Close': c, 'High': c * 1.01, 'Low': c * 0.99,
                          'Volume': 1e5}).to_sql('day_data', con, index=False)
    return tmp_path


def _candidates_app(db, positions=(), etf='pd.Series(dtype=float)'):
    from streamlit.testing.v1 import AppTest
    code = ('import pandas as pd\n'
            'import tradinglib.asset_allocation_page as p\n'
            f'p.al.positions = lambda *a: pd.DataFrame({list(positions)!r}, columns=["ticker", "name", "value", "cls"])\n'
            'p._rated.clear(); p._funds.clear(); p._positions.clear(); p._panel.clear()\n'
            'p._dividends = lambda tickers, day: {}\n'
            f'p._etf_level = lambda *a: {etf}\n'
            f'p._candidates("alex", {str(db)!r}, "EUR", {{"stocks": 50.0, "bonds": 40.0, "commodities": 10.0}})\n')
    return AppTest.from_string(code, default_timeout=120).run()


def test_page_style_amount_rebalance_and_backtest(tmp_path, monkeypatch):
    from tradinglib import asset_allocation_candidates as ac
    from tradinglib.i18n import t
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2})
    at = _candidates_app(db, [('S7', 'Muster S7 AG', 900.0, 'stocks'), ('OLD', 'Muster Alt AG', 2000.0, 'stocks')])
    assert not at.exception
    table = at.dataframe[0].value
    assert len(table) == 4 and {'mom', 'weight', 'target', 'shares'} <= set(table.columns)
    assert table['target'].sum() == pytest.approx(5000)                 # half of 10,000 goes into stocks
    assert any(t('al.style_note').split('{')[0][:8] in c.value for c in at.caption)
    plan = at.dataframe[1].value
    assert t('al.reb_sell_all') in plan['action'].tolist()             # OLD is not in the list
    assert at.warning                                                  # most of the depot is outside the list
    next(b for b in at.button if b.label == t('al.bt_run')).click().run()
    assert not at.exception
    rules = at.dataframe[2].value['rule'].tolist()
    assert any(r.endswith('◀') for r in rules) and t('al.bt_bench') in rules
    assert not any('{' in c.value or 'al.' in c.value for c in at.caption)


def test_page_quality_backtest_says_why(tmp_path, monkeypatch):
    from tradinglib.i18n import t
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    at = _candidates_app(db)
    assert not at.exception and at.radio[0].value == 'quality'
    next(b for b in at.button if b.label == t('al.bt_run')).click().run()
    assert not at.exception and any(t('al.bt_quality')[:30] in i.value for i in at.info)


def test_risk_page_rule_saves_weighting(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tradinglib.i18n import t
    monkeypatch.setenv('TradingDB', str(tmp_path))
    at = AppTest.from_string(
        'import pandas as pd\n'
        'import tradinglib.risk_profile_page as p\n'
        'import tradinglib.risk_profile as rp\n'
        'rp.universe_snapshot = lambda *a, **k: pd.DataFrame()\n'
        f'p.RiskProfilePage("alex", {str(tmp_path)!r}).render()\n', default_timeout=60).run()
    assert not at.exception
    radio = next(r for r in at.radio if r.label == t('risk.rule'))
    radio.set_value('evo')
    next(b for b in at.button if b.label == t('risk.rule_save')).click().run()
    assert not at.exception and rp.settings('alex')['weighting'] == 'evo'


def test_holiday_on_the_last_day_keeps_the_stock(tmp_path):
    """Xetra closed on 24 Dec while other exchanges traded: the German stock must not drop out."""
    days = pd.bdate_range(end='2026-12-24', periods=300)
    for tk, cut in (('HOME', 1), ('AWAY', 0), ('GONE', 8)):
        c = np.linspace(50, 60, len(days))
        rows = len(days) - cut
        with sqlite3.connect(tmp_path / f'yf_{tk}.db') as con:
            pd.DataFrame({'Date': days[:rows].strftime('%Y-%m-%d'), 'Close': c[:rows], 'High': c[:rows] * 1.01,
                          'Low': c[:rows] * 0.99, 'Volume': 1e5}).to_sql('day_data', con, index=False)
    p = ss.load_panel(['HOME', 'AWAY', 'GONE'], {'HOME': 'EUR', 'AWAY': 'EUR', 'GONE': 'EUR'}, str(tmp_path), 'EUR')
    sig = ss.signals(p, p['close'].index[-1])
    assert {'HOME', 'AWAY'} <= set(sig.index)
    assert sig.at['HOME', 'price'] == pytest.approx(p['close']['HOME'].iloc[-2])      # last price carried on
    assert 'GONE' not in sig.index                                                    # ended 8 days before


def test_backtest_key_names_every_line(tmp_path, monkeypatch):
    """The key above the replay chart lists each drawn line with what it is made of."""
    from tradinglib import asset_allocation_candidates as ac
    from tradinglib.i18n import t
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2})
    at = _candidates_app(db, [])
    next(b for b in at.button if b.label == t('al.bt_run')).click().run()
    assert not at.exception
    key = next(m.value for m in at.markdown if m.value.startswith('<table'))
    assert t('al.bt_bench') in key and t('al.bt_key_chosen', rule=t('al.style_momentum')) in key
    assert t('al.bt_key_rule_stocks', per=2) in key and 'dotted' not in key     # no currency split
    assert any(t('al.bt_key_tag_all') in c.value for c in at.caption)


def test_backtest_draws_the_benchmark_etf(tmp_path, monkeypatch):
    """The ETF line joins the chart, the key and the table on the grey line's scale."""
    from tradinglib import asset_allocation_candidates as ac
    from tradinglib.i18n import t
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2})
    level = ('pd.Series(1.0002 ** pd.Series(range(6000)).to_numpy(), '
             'index=pd.bdate_range("2004-01-01", periods=6000))')
    at = _candidates_app(db, [], etf=level)
    next(b for b in at.button if b.label == t('al.bt_run')).click().run()
    assert not at.exception
    name = t('al.bt_etf', ticker='SPYI.DE', index='MSCI ACWI IMI')
    rules = next(d.value for d in at.dataframe if 'rule' in d.value.columns)['rule'].tolist()
    assert name in rules and rules.index(name) < rules.index(t('al.style_momentum') + '  ◀')
    key = next(m.value for m in at.markdown if m.value.startswith('<table'))
    assert name in key and 'dashed' in key
    assert any(t('al.bt_etf_note', ticker='SPYI.DE')[:30] in c.value for c in at.caption)


def test_etf_curve_starts_on_the_bench_scale():
    import pandas as pd
    import tradinglib.asset_allocation_page as p
    idx = pd.bdate_range('2020-01-01', periods=300)
    bench = pd.Series(range(100, 400), index=idx, dtype=float) / 100
    late = pd.Series(2.0, index=idx[50:])
    line = p.etf_curve(late, bench)
    assert line.index[0] == idx[50] and line.iloc[0] == bench.iloc[50]
    full = p.etf_curve(pd.Series(5.0, index=pd.bdate_range('2019-01-01', periods=600)), bench)
    assert full.iloc[0] == 1.0 and full.index[-1] == idx[-1]
    assert p.etf_curve(pd.Series(dtype=float), bench).empty
