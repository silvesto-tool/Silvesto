"""Split of the stock part by trading currency (USD / EUR / world). Invented tickers and figures."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import currency_mix as cm, stock_styles as ss

MIX = {'USD': 40, 'EUR': 40, 'world': 20}


def _frame(spec):
    """spec: ticker -> (sector, currency, score)."""
    df = pd.DataFrame(spec, index=['sector', 'currency', 'score']).T
    df['score'] = df['score'].astype(float)
    df['name'] = [f'Firma {tk}' for tk in df.index]
    return df


def test_region_clean_and_quotas():
    cur = pd.Series(['USD', 'EUR', 'GBp', 'CHF', None, 'usd'], index=list('abcdef'))
    assert cm.region_of(cur).tolist() == ['USD', 'EUR', 'world', 'world', 'world', 'USD']
    assert cm.clean({'USD': 30, 'EUR': 50, 'world': 20}) == {'USD': 30, 'EUR': 50, 'world': 20}
    assert cm.clean({'USD': 30, 'EUR': 50, 'world': 30}) is None            # 110 %
    assert cm.clean({'USD': -10, 'EUR': 90, 'world': 20}) is None
    assert cm.clean('40/40/20') is None
    assert cm.quotas(22, MIX) == {'USD': 9, 'EUR': 9, 'world': 4}
    assert sum(cm.quotas(7, MIX).values()) == 7
    assert cm.quotas(10, {'USD': 95, 'EUR': 5, 'world': 0}) == {'USD': 9, 'EUR': 1, 'world': 0}
    assert cm.quotas(2, {'USD': 98, 'EUR': 1, 'world': 1})['USD'] == 2  # too few places for all three


def test_spread_takes_sectors_in_turn_and_one_listing_per_company():
    df = _frame({'U1': ('A', 'USD', 9), 'U2': ('A', 'USD', 8), 'U3': ('A', 'USD', 7),
                 'U4': ('B', 'USD', 6), 'U5': ('C', 'USD', 1)})
    df.loc['U2', 'name'] = df.at['U1', 'name']                              # second listing of U1
    order = list(df.sort_values('score', ascending=False).index)
    got = cm.spread([order], df['sector'], df['name'], 3, 2)
    assert got == ['U1', 'U4', 'U5']                                         # one per sector first
    assert cm.spread([order], df['sector'], df['name'], 4, 2) == ['U1', 'U4', 'U5', 'U3']
    ind = pd.Series({'U1': 'x', 'U2': 'x', 'U3': 'x', 'U4': 'y', 'U5': 'z'})
    df2 = _frame({'A1': ('A', 'EUR', 9), 'A2': ('A', 'EUR', 8), 'A3': ('A', 'EUR', 7)})
    ind2 = pd.Series({'A1': 'x', 'A2': 'x', 'A3': 'y'})
    assert cm.spread([list(df2.index)], df2['sector'], df2['name'], 2, 2, industry=ind2) == ['A1', 'A3']
    assert ind is not None


def test_pick_follows_the_shares_and_fills_short_regions():
    spec = {f'U{k}': ('ABCDE'[k % 5], 'USD', 100 - k) for k in range(20)}
    spec.update({f'E{k}': ('ABCDE'[k % 5], 'EUR', 50 - k) for k in range(20)})
    spec.update({'W0': ('A', 'GBP', 10), 'W1': ('B', 'CHF', 9)})            # only two outside USD/EUR
    df = _frame(spec)
    order = [list(df.sort_values('score', ascending=False).index)]
    region = cm.region_of(df['currency'])
    got = cm.pick(order, region, df['sector'], df['name'], 10, MIX, 2)
    reg = region[got]
    assert (reg == 'USD').sum() == 4 and (reg == 'EUR').sum() == 4 and (reg == 'world').sum() == 2
    got = cm.pick(order, region, df['sector'], df['name'], 20, MIX, 4)
    reg = region[got]
    assert len(got) == 20 and (reg == 'world').sum() == 2                    # world short: 2 instead of 4
    assert (reg == 'USD').sum() == 10                                        # free places went to the best
    none = cm.pick(order, region, df['sector'], df['name'], 10, {'USD': 0, 'EUR': 100, 'world': 0}, 2)
    assert set(region[none]) == {'EUR'}


def test_scale_holds_the_shares_and_the_cap():
    names = ['U1', 'U2', 'U3', 'U4', 'U5', 'E1', 'E2', 'W1']
    region = pd.Series(['USD'] * 5 + ['EUR'] * 2 + ['world'], index=names)
    w = cm.scale(pd.Series(1.0, index=names), region, MIX, cap=0.2)
    got = cm.summary(w, region)
    assert got['weight'].tolist() == pytest.approx([40, 40, 20])
    assert w.sum() == pytest.approx(1) and w.max() == pytest.approx(0.2)
    w = cm.scale(pd.Series([5, 1, 1, 1, 1, 1, 1, 1.0], index=names), region, MIX, cap=0.1)
    assert w[region == 'USD'].max() == pytest.approx(0.1)                    # capped inside the region
    assert w[region == 'USD'].sum() == pytest.approx(0.4)
    no_world = region[region != 'world']
    w = cm.scale(pd.Series(1.0, index=no_world.index), no_world, MIX)
    assert cm.summary(w, no_world)['weight'].tolist() == pytest.approx([50, 50, 0])


def _panel(n=420):
    days = pd.bdate_range('2024-01-01', periods=n)
    rng = np.random.default_rng(7)
    tickers = [f'U{k}' for k in range(6)] + [f'E{k}' for k in range(6)] + [f'W{k}' for k in range(6)]
    close = pd.DataFrame({tk: 100 * np.exp(np.cumsum(0.0005 * (k % 6 - 2) + 0.01 * rng.standard_normal(n)))
                          for k, tk in enumerate(tickers)}, index=days)
    panel = {'close': close, 'atr': pd.DataFrame(0.02, index=days, columns=close.columns),
             'first': {tk: days[0] for tk in close}, 'has_dividends': False,
             'div': pd.DataFrame(0.0, index=days, columns=close.columns), 'payouts': pd.DataFrame()}
    meta = pd.DataFrame({'sector': ['A', 'B', 'C'] * 6, 'name': [f'Firma {tk}' for tk in tickers],
                         'currency': ['USD'] * 6 + ['EUR'] * 6 + ['JPY'] * 6}, index=tickers)
    return ss.prepare(panel), meta


def test_style_select_weigh_and_backtest_follow_the_split():
    p, meta = _panel()
    sig = ss.signals(p, p['close'].index[-1])
    plain = ss.select(sig, 'momentum', meta, 2)
    mix = {'USD': 50, 'EUR': 30, 'world': 20}
    names = ss.select(sig, 'momentum', meta, 2, shares=mix)
    region = cm.region_of(meta['currency'])
    assert len(names) == len(plain) == 6
    assert region[names].value_counts().to_dict() == {'USD': 3, 'EUR': 2, 'world': 1}
    w = ss.weigh(names, sig, 'equal', region=region, shares=mix)
    assert cm.summary(w, region)['weight'].tolist() == pytest.approx([50, 30, 20])
    assert ss.weigh(names, sig, 'equal').tolist() == pytest.approx([1 / 6] * 6)   # without: unchanged
    table, curves = ss.compare(p, meta, 'equal', 2, 1, 'quarterly', shares=mix)
    assert ss.BENCH_MIX in table.index and 'momentum' in table.index
    assert ss.BENCH_MIX not in ss.compare(p, meta, 'equal', 2, 1, 'quarterly')[0].index
    a, _ = ss.backtest(p, meta, 'momentum', per_sector=2, years=1)
    b, _ = ss.backtest(p, meta, 'momentum', per_sector=2, years=1, shares=mix)
    assert not a.equals(b)


def _rated(spec):
    df = _frame(spec)
    df = df.assign(industry=[f'I{k}' for k in range(len(df))], market_cap=10.0, dividendYield=3.0,
                   fiveYearAvgDividendYield=3.0)
    return df


def test_quality_lists_follow_the_split(monkeypatch):
    from tradinglib import asset_allocation_candidates as ac
    monkeypatch.setattr(ac, 'reasons', lambda df, opt: pd.Series('', index=df.index))
    spec = {f'U{k}': ('ABCD'[k % 4], 'USD', 100 - k) for k in range(16)}
    spec.update({f'E{k}': ('ABCD'[k % 4], 'EUR', 60 - k) for k in range(8)})
    spec.update({f'W{k}': ('ABCD'[k % 4], 'GBp', 40 - k) for k in range(8)})
    rated = _rated(spec)
    opt = ac.clean({'count': 10, 'per_sector': 3, 'region_mix': True, 'regions': MIX})
    found, _, cut = ac.pick_stocks(rated, opt, 'EUR')
    reg = cm.region_of(found['currency']).value_counts().to_dict()
    assert reg == {'USD': 4, 'EUR': 4, 'world': 2} and cut['wanted'] == 0
    off = ac.pick_stocks(rated, {**opt, 'region_mix': False}, 'EUR')[0]
    assert (cm.region_of(off['currency']) == 'EUR').sum() == 5              # min_home 50 % as before
    bal = ac.pick_stocks(rated, {**opt, 'balanced': 2}, 'EUR')[0]
    reg = cm.region_of(bal['currency']).value_counts().to_dict()
    assert len(bal) == 8 and reg == {'USD': 3, 'EUR': 3, 'world': 2}       # 8 places: 3.2 / 3.2 / 1.6


def test_settings_keep_valid_shares_only():
    from tradinglib import asset_allocation_candidates as ac
    assert ac.clean(None)['region_mix'] is False and ac.clean(None)['regions'] == cm.DEFAULT_SHARES
    assert ac.shares(ac.clean(None)) is None
    opt = ac.clean({'region_mix': True, 'regions': {'USD': 20, 'EUR': 60, 'world': 20}})
    assert ac.shares(opt) == {'USD': 20, 'EUR': 60, 'world': 20}
    assert ac.clean({'region_mix': True, 'regions': {'USD': 90, 'EUR': 60, 'world': 20}})['regions'] \
        == cm.DEFAULT_SHARES


def test_page_shows_the_split(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tradinglib import asset_allocation_candidates as ac, risk_profile as rp
    from tradinglib.i18n import t
    from tests.test_stock_styles import _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2, 'region_mix': True,
                              'regions': {'USD': 50, 'EUR': 50, 'world': 0}})
    # every second invented stock counts as a dollar stock (restored after the test: AppTest runs in-process)
    monkeypatch.setattr(cm, 'region_of', lambda cur: cur.index.to_series().map(
        lambda tk: 'USD' if int(tk[1:]) % 2 else 'EUR').astype(object))
    code = ('import pandas as pd\n'
            'import tradinglib.asset_allocation_page as p\n'
            'p.al.positions = lambda *a: pd.DataFrame([], columns=["ticker", "name", "value", "cls"])\n'
            'p._rated.clear(); p._funds.clear(); p._positions.clear(); p._panel.clear()\n'
            'p._dividends = lambda tickers, day: {}\n'
            'p._candidates("alex", ' + repr(str(db)) + ', "EUR", '
            '{"stocks": 50.0, "bonds": 40.0, "commodities": 10.0})\n')
    at = AppTest.from_string(code, default_timeout=120).run()
    assert not at.exception
    table = at.dataframe[0].value
    assert 'region' in table.columns and len(table) == 4
    assert sorted(table['region']) == [t('al.region_name_EUR')] * 2 + [t('al.region_name_USD')] * 2
    assert table['weight'].sum() == pytest.approx(100)
    assert any(t('al.region_line').split('{')[0] in c.value for c in at.caption)
    box = next(n for n in at.number_input if n.label == t('al.region_USD'))
    box.set_value(70).run()
    next(b for b in at.button if b.label == t('al.apply')).click().run()
    assert at.warning and any('120' in w.value for w in at.warning)          # 70 + 50 + 0
    assert ac.settings('alex')['regions'] == {'USD': 50, 'EUR': 50, 'world': 0}
    next(b for b in at.button if b.label == t('al.bt_run')).click().run()
    assert not at.exception
    rules = at.dataframe[-2].value['rule'].tolist() if 'rule' in at.dataframe[-2].value else \
        at.dataframe[-1].value['rule'].tolist()
    assert t('al.bt_bench_mix') in rules
    assert not any('{' in c.value or 'al.' in c.value for c in at.caption)
