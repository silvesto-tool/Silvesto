"""Keep the depot: held stocks take their places, new money only buys. Invented tickers and figures."""
import pandas as pd
import pytest

from tradinglib import currency_mix as cm, stock_styles as ss
from tests.test_currency_mix import MIX, _frame, _panel, _rated


def test_buy_plan_never_sells_and_closes_gaps_in_proportion():
    now = pd.Series({'A': 600.0, 'B': 100.0})
    w = pd.Series({'A': 0.25, 'B': 0.25, 'C': 0.5})
    plan = ss.buy_plan(now, w, 300.0, pd.Series({'A': 10.0, 'B': 10.0, 'C': 7.0}))
    assert (plan['buy'] >= 0).all() and plan.at['A', 'buy'] == 0                  # A is above its target
    assert plan.at['A', 'action'] == 'keep' and plan.at['B', 'action'] == 'top_up' and plan.at['C', 'action'] == 'new'
    assert plan['buy'].sum() == pytest.approx(300)
    gap = plan['target'] - plan['now']                                            # B 150, C 500
    assert plan.at['B', 'buy'] / plan.at['C', 'buy'] == pytest.approx(150 / 500)
    assert plan.at['C', 'shares'] == plan.at['C', 'buy'] // 7
    assert plan.attrs['rest'] == pytest.approx(300 - plan['value'].sum())
    rich = ss.buy_plan(pd.Series({'A': 100.0}), pd.Series({'A': 0.5, 'B': 0.5}), 100.0)
    assert rich['buy'].tolist() == pytest.approx([0, 100]) and rich['target'].tolist() == pytest.approx([100, 100])
    assert rich['shares'].isna().all()                                            # no prices given
    none = ss.buy_plan(now, w, 0.0)
    assert none['buy'].sum() == 0 and (none['action'] == 'keep').sum() == 2
    assert gap.notna().all()


def test_pick_counts_held_stocks_against_places_and_regions():
    spec = {f'U{k}': ('ABCDE'[k % 5], 'USD', 100 - k) for k in range(20)}
    spec.update({f'E{k}': ('ABCDE'[k % 5], 'EUR', 50 - k) for k in range(20)})
    spec.update({f'W{k}': ('ABCDE'[k % 5], 'JPY', 30 - k) for k in range(10)})
    spec.update({'H1': ('A', 'USD', 0), 'H2': ('B', 'USD', 0), 'H3': ('C', 'USD', 0), 'H4': ('D', 'USD', 0)})
    df = _frame(spec)
    order = [[tk for tk in df.sort_values('score', ascending=False).index if not tk.startswith('H')]]
    region = cm.region_of(df['currency'])
    held = ['H1', 'H2', 'H3', 'H4']
    new = cm.pick(order, region, df['sector'], df['name'], 10, MIX, 2, taken=held)
    assert not set(new) & set(held)
    assert region[new].value_counts().to_dict() == {'EUR': 4, 'world': 2}       # USD quota 4 is taken
    plain = cm.pick(order, region, df['sector'], df['name'], 10, MIX, 2)
    assert (region[plain] == 'USD').sum() == 4


def test_style_select_keeps_held_stocks():
    p, meta = _panel()
    sig = ss.signals(p, p['close'].index[-1])
    plain = ss.select(sig, 'momentum', meta, 2)
    held = plain[:2]
    new = ss.select(sig, 'momentum', meta, 2, taken=held)
    assert not set(new) & set(held) and len(new) + len(held) == len(plain)
    assert set(new) | set(held) == set(plain)                                    # same list, nothing doubled
    outside = meta.loc[['U0']].rename(index={'U0': 'XX'}).assign(name='Firma XX')
    both = pd.concat([meta, outside])
    new = ss.select(sig, 'momentum', both, 2, taken=['XX'])
    assert len(new) == len(plain) - 1                                            # XX fills a place of its sector
    mix = {'USD': 50, 'EUR': 50, 'world': 0}
    held = [tk for tk in meta.index if tk.startswith('U')][:3]
    new = ss.select(sig, 'momentum', meta, 2, shares=mix, taken=held)
    assert set(cm.region_of(meta['currency'])[new]) == {'EUR'}                  # dollars are full


def test_quality_lists_keep_held_stocks(monkeypatch):
    from tradinglib import asset_allocation_candidates as ac
    monkeypatch.setattr(ac, 'reasons', lambda df, opt: pd.Series('', index=df.index))
    spec = {f'U{k}': ('ABCD'[k % 4], 'USD', 100 - k) for k in range(16)}
    spec.update({f'E{k}': ('ABCD'[k % 4], 'EUR', 60 - k) for k in range(8)})
    spec.update({f'W{k}': ('ABCD'[k % 4], 'GBp', 40 - k) for k in range(8)})
    rated = _rated(spec)
    held = pd.DataFrame({'name': ['Firma U0', 'Andere AG'], 'sector': ['A', 'A'], 'industry': ['', ''],
                         'currency': ['USD', 'USD']}, index=['U0', 'ZZ'])
    opt = ac.clean({'count': 10, 'per_sector': 3, 'min_home': 0})
    new, _, _ = ac.pick_stocks(rated, opt, 'EUR', held)
    assert len(new) == 8 and 'U0' not in new.index                               # two places are held
    assert (new['sector'] == 'A').sum() == 1                                     # A has 2 held of 3
    mixed = ac.pick_stocks(rated, {**opt, 'region_mix': True, 'regions': MIX}, 'EUR', held)[0]
    assert cm.region_of(mixed['currency']).value_counts().to_dict() == {'EUR': 4, 'USD': 2, 'world': 2}
    bal = ac.pick_stocks(rated, {**opt, 'balanced': 2}, 'EUR', held)[0]
    assert len(bal) == 6 and (bal['sector'] == 'A').sum() == 0                   # A is full with the two held
    balmix = ac.pick_stocks(rated, {**opt, 'balanced': 2, 'region_mix': True, 'regions': MIX}, 'EUR', held)[0]
    reg = cm.region_of(balmix['currency']).value_counts().to_dict()
    assert reg == {'EUR': 3, 'world': 2, 'USD': 1} and 'U0' not in balmix.index  # 8 places, 2 held dollars
    assert ac.clean({'keep_depot': 1})['keep_depot'] is True and ac.clean(None)['keep_depot'] is False


def test_page_keeps_the_depot(tmp_path, monkeypatch):
    from tradinglib import asset_allocation_candidates as ac, risk_profile as rp
    from tradinglib.i18n import t
    from tests.test_stock_styles import _candidates_app, _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2, 'keep_depot': True})
    at = _candidates_app(db, [('S7', 'Muster S7 AG', 900.0, 'stocks'), ('OLD', 'Muster Alt AG', 2000.0, 'stocks')])
    assert not at.exception
    table = at.dataframe[0].value
    assert {'now', 'buy', 'target', 'shares'} <= set(table.columns)
    assert len(table) == 5                                                       # 4 places + OLD outside the indices
    assert table['now'].sum() == pytest.approx(2900)
    assert table['buy'].sum() == pytest.approx(5000 - 2900)                      # half of 10,000 minus the depot
    assert (table['buy'] >= 0).all()
    assert any(t('al.keep_line').split('{')[0] in c.value for c in at.caption)
    assert not any(t('al.reb_head').split('{')[0] in e.label for e in at.expander)  # no selling plan
    assert not any('{' in c.value or 'al.' in c.value for c in at.caption)
    ac.save_settings('alex', {'style': 'quality', 'amount': 4000, 'keep_depot': True})
    at = _candidates_app(db, [('S7', 'Muster S7 AG', 900.0, 'stocks'), ('OLD', 'Muster Alt AG', 2000.0, 'stocks')])
    assert not at.exception
    assert any(t('al.keep_full').split('{')[0] in c.value for c in at.caption)   # 2,000 < 2,900: nothing to buy
    assert at.dataframe[0].value['buy'].sum() == 0


def test_buy_plan_fills_regions_before_stocks():
    now = pd.Series({'U1': 900.0, 'E1': 100.0})
    w = pd.Series({'U1': 0.25, 'U2': 0.25, 'E1': 0.25, 'E2': 0.25})
    region = pd.Series({'U1': 'USD', 'U2': 'USD', 'E1': 'EUR', 'E2': 'EUR'})
    flat = ss.buy_plan(now, w, 1000.0)
    assert flat.at['U2', 'buy'] > 0                                   # a stock gap in a full region
    plan = ss.buy_plan(now, w, 600.0, group=region)
    assert plan.at['U2', 'buy'] == 0 and plan.at['U2', 'action'] == 'none'   # dollars: 900 of a target of 800
    assert plan['buy'].sum() == pytest.approx(600)
    assert plan.at['E1', 'buy'] / plan.at['E2', 'buy'] == pytest.approx(300 / 400)


def test_page_keeps_the_depot_with_a_currency_split(tmp_path, monkeypatch):
    from tradinglib import asset_allocation_candidates as ac, risk_profile as rp
    from tradinglib.i18n import t
    from tests.test_stock_styles import _candidates_app, _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    for style in ('momentum', 'quality'):
        ac.save_settings('alex', {'style': style, 'amount': 20000, 'balanced': 2, 'keep_depot': True,
                                  'region_mix': True, 'regions': {'USD': 0, 'EUR': 80, 'world': 20}})
        at = _candidates_app(db, [('S7', 'Muster S7 AG', 900.0, 'stocks')])
        assert not at.exception, style
        table = at.dataframe[0].value
        assert table['buy'].sum() == pytest.approx(10000 - 900) and 'region' in table.columns
        assert any(t('al.region_line').split('{')[0] in c.value for c in at.caption)
        assert not any('{' in c.value or 'al.' in c.value for c in at.caption)
