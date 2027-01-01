"""Smallest position of the asset allocation: no stock and no top-up below the minimum.
Invented tickers and figures."""
import pandas as pd
import pytest

from tradinglib import asset_allocation_candidates as ac, currency_mix as cm, stock_styles as ss
import tradinglib.asset_allocation_page as p


def _sig(evo):
    return pd.DataFrame({'evo': evo, 'vol': 0.2, 'price': 10.0})


def test_weigh_leaves_out_small_stocks_smallest_first():
    sig = _sig({'A': 0.50, 'B': 0.30, 'C': 0.15, 'D': 0.04, 'E': 0.01})
    plain = ss.weigh(list(sig.index), sig, 'evo', cap=0.0)
    assert plain['E'] == pytest.approx(0.01)
    w = ss.weigh(list(sig.index), sig, 'evo', cap=0.0, min_weight=0.05)
    assert list(w.index) == ['A', 'B', 'C']                            # D lifted to 4.2 % stays too small
    assert w.sum() == pytest.approx(1) and (w >= 0.05).all()
    lifted = ss.weigh(list(sig.index), sig, 'evo', cap=0.0, min_weight=0.0101)
    assert list(lifted.index) == ['A', 'B', 'C', 'D']                  # without E, D clears 1.01 %
    equal = ss.weigh(list(sig.index), sig, 'equal', min_weight=0.05)
    assert len(equal) == 5                                             # 20 % each: nothing to drop
    assert len(ss.weigh(['A', 'B'], sig, 'equal', min_weight=0.9)) == 1   # one stock always stays


def test_weigh_minimum_keeps_currency_shares():
    region = pd.Series({'U1': 'USD', 'U2': 'USD', 'U3': 'USD', 'E1': 'EUR', 'E2': 'EUR'})
    sig = _sig({'U1': 0.6, 'U2': 0.3, 'U3': 0.02, 'E1': 0.5, 'E2': 0.5})
    shares = {'USD': 50, 'EUR': 50, 'world': 0}
    w = ss.weigh(list(region.index), sig, 'evo', cap=0.0, region=region, shares=shares, min_weight=0.05)
    assert 'U3' not in w.index
    assert w[['U1', 'U2']].sum() == pytest.approx(0.5) and w[['E1', 'E2']].sum() == pytest.approx(0.5)


def test_buy_plan_drops_small_purchases_and_passes_their_money_on():
    now = pd.Series({'A': 800.0, 'B': 500.0})
    w = pd.Series({'A': 0.25, 'B': 0.25, 'C': 0.25, 'D': 0.25})
    plain = ss.buy_plan(now, w, 2000.0)
    assert plain.at['A', 'buy'] == pytest.approx(25)                   # target 825: a tiny top-up
    plan = ss.buy_plan(now, w, 2000.0, min_buy=100.0)
    assert plan.at['A', 'buy'] == 0 and plan.at['A', 'action'] == 'keep'
    assert plan['buy'].sum() == pytest.approx(2000)                    # the money went to B, C and D
    assert ((plan['buy'] == 0) | (plan['buy'] >= 100)).all()
    assert plan.attrs['small'] == ['A'] and not plain.attrs['small']


def test_buy_plan_minimum_stays_inside_the_region():
    now = pd.Series({'U1': 1000.0})
    w = pd.Series({'U1': 0.3, 'U2': 0.3, 'E1': 0.4})
    region = pd.Series({'U1': 'USD', 'U2': 'USD', 'E1': 'EUR'})
    plan = ss.buy_plan(now, w, 1000.0, group=region, min_buy=300.0)
    assert plan.at['U2', 'action'] == 'small' and plan.at['U2', 'buy'] == 0    # USD needs only 200 more
    assert plan.at['E1', 'buy'] == pytest.approx(800)                          # EUR does not take it
    assert plan['buy'].sum() == pytest.approx(800)


def test_min_weight_needs_an_amount():
    assert ac.min_weight({'amount': 0, 'min_position': 500}, 10000) == 0
    assert ac.min_weight({'amount': 20000, 'min_position': 0}, 10000) == 0
    assert ac.min_weight({'amount': 20000, 'min_position': 500}, 10000) == pytest.approx(0.05)
    assert ac.clean({})['min_position'] == 500 and ac.clean({'min_position': -3})['min_position'] == 0
    assert ac.idle_fields(ac.clean({'amount': 0}))['min_position'] == 'amount'
    assert 'min_position' not in ac.idle_fields(ac.clean({'amount': 1000}))


def test_backtest_minimum_applies_to_rules_only():
    from tests.test_stock_styles import META, _panel
    p = _panel({'PAY': 1.0, 'CALM': 0.02, 'UP': 0.5, 'FLAT': 0.5, 'DOWN': 0.5, 'WILD': 0.5})
    sig = ss.signals(p, p['close'].index[-1])
    names = ss.select(sig, 'cashflow', META, 3)
    assert ss.weigh(names, sig, 'evo', cap=0.0).min() < 0.05
    with_min = ss.weigh(names, sig, 'evo', cap=0.0, min_weight=0.05)
    assert with_min.min() >= 0.05 and len(with_min) < len(names)
    a, _ = ss.compare(p, META, 'evo', 3, 1, 'quarterly')
    b, _ = ss.compare(p, META, 'evo', 3, 1, 'quarterly', min_weight=0.05)
    assert a.at[ss.BENCH, 'pa'] == pytest.approx(b.at[ss.BENCH, 'pa'])
    assert a.at[ss.EVO_MARKET, 'pa'] == pytest.approx(b.at[ss.EVO_MARKET, 'pa'])


def test_page_leaves_out_small_positions(tmp_path, monkeypatch):
    from tradinglib import risk_profile as rp
    from tradinglib.i18n import t
    from tests.test_stock_styles import _candidates_app, _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2, 'min_position': 0})
    at = _candidates_app(db, [])
    assert not at.exception
    full = at.dataframe[0].value
    smallest = float(full['target'].min())
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2,
                              'min_position': smallest + 1})
    at = _candidates_app(db, [])
    assert not at.exception
    table = at.dataframe[0].value
    assert len(table) < len(full) and table['target'].min() >= smallest + 1
    assert table['target'].sum() == pytest.approx(full['target'].sum())       # still half of 10,000
    out = next(d.value for d in at.dataframe if 'why' in d.value.columns)     # second table: no purchase
    assert len(out) == len(full) - len(table)
    from tradinglib.asset_allocation_page import _num
    assert set(out['why']) == {t('al.out_small', min=_num(smallest + 1, 0), cur='EUR')}
    assert any(m.value.startswith('**' + t('al.out_head', n=len(out))) for m in at.markdown)
    box = {n.label: n for n in at.number_input}
    assert not box[p._tag(t('al.opt_min_position', cur='EUR'), 'rule')].disabled


def test_stocks_without_money_get_their_reason():
    import tradinglib.asset_allocation_page as p
    names = ['A', 'B', 'C', 'D', 'H']
    weights = pd.Series({'A': 0.6, 'D': 0.4, 'H': 0.0})                   # B no dividend, C too small
    fresh = p._without_money(names, weights, None, ['C'], 'evo')
    assert fresh.to_dict() == {'B': 'nodiv', 'C': 'small', 'H': 'nodiv'}
    assert p._without_money(names, weights, None, ['C'], 'equal')['B'] == 'zero'
    book = pd.DataFrame({'now': [0, 0, 500.0], 'buy': [300.0, 0, 0], 'action': ['new', 'none', 'keep']},
                        index=['A', 'D', 'H'])
    keep = p._without_money(names, weights, book, ['C'], 'evo')
    assert keep.to_dict() == {'B': 'nodiv', 'C': 'small', 'D': 'region'}    # H is held: stays above
    unfunded = book.assign(buy=0.0)
    assert 'D' not in p._without_money(names, weights, unfunded, [], 'evo')  # no money: nothing to hide
