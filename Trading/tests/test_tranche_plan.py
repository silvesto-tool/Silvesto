"""Tranche plan: rules, simulation, today's state, rest hint and the page (synthetic prices)."""
import datetime as dt
import sqlite3

import numpy as np
import pandas as pd
import pytest

import tradinglib.tranche_plan as tp


def _close(values, end='2026-12-23'):
    days = pd.bdate_range(end=end, periods=len(values))
    return pd.Series(np.asarray(values, dtype=float), index=days)


def _frame(values, rate=0.0, end='2026-12-23'):
    return tp.frame(_close(values, end), 0.0, rate)


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def test_clean_limits_and_defaults():
    p = tp.clean({'months': 99, 'total': -5, 'index': 'XYZ', 'levels': [[20, 100], [10, 50], [0, 10], ['a', 1]],
                  'done': [{'date': '2026-01-05', 'amount': 100, 'kind': 'weird'}, {'date': 'bad'}]})
    assert p['months'] == tp.MONTHS[1] and p['total'] == 0.0 and p['index'] == '^SPX'
    assert p['levels'] == [[10.0, 50.0], [20.0, 100.0]]
    assert p['done'] == [{'date': '2026-01-05', 'amount': 100.0, 'kind': 'tranche'}]
    assert tp.clean(None)['levels'] == [[10.0, 50.0], [20.0, 100.0]]


# ---------------------------------------------------------------------------
# simulation
# ---------------------------------------------------------------------------

def _arrays(f):
    return {c: f[c].to_numpy(dtype=float) for c in f}


def test_flat_market_equal_tranches_keep_the_sum():
    f = _frame(np.full(700, 100.0))
    ms = tp.month_starts(f.index)
    w = tp.simulate(_arrays(f), ms, 12, {'months': 12, 'levels': [], 'crash': False, 'bear_end': False}, ms[30])
    assert w[0] == pytest.approx(1.0) and w[-1] == pytest.approx(1.0)


def test_interest_on_waiting_money():
    f = _frame(np.full(700, 100.0), rate=5.0)
    ms = tp.month_starts(f.index)
    once = tp.simulate(_arrays(f), ms, 12, {'months': 1, 'levels': [], 'crash': False, 'bear_end': False}, ms[24])
    slow = tp.simulate(_arrays(f), ms, 12, {'months': 12, 'levels': [], 'crash': False, 'bear_end': False}, ms[24])
    assert once[-1] == pytest.approx(1.0)
    assert 1.0 < slow[-1] < 1.05                    # waiting earned interest, flat stocks did not


def test_crash_level_invests_early_and_wins_in_a_v():
    v = np.r_[np.full(300, 100.0), np.linspace(100, 70, 40), np.linspace(70, 130, 200), np.full(300, 130.0)]
    f = _frame(v)
    ms = tp.month_starts(f.index)
    j0 = int(np.searchsorted(ms, 300))
    base = {'months': 12, 'levels': [[10.0, 50.0], [20.0, 100.0]], 'bear_end': False}
    plain = tp.simulate(_arrays(f), ms, j0, {**base, 'crash': False}, ms[j0 + 24])
    crash = tp.simulate(_arrays(f), ms, j0, {**base, 'crash': True}, ms[j0 + 24])
    assert crash[-1] > plain[-1]
    trig = tp.triggers(f['close'].to_numpy(), f['sma'].to_numpy(), f['high'].to_numpy(), ms[j0], ms[j0 + 12],
                       {**base, 'crash': True})
    assert [k for _, k, _ in trig] == ['crash10', 'crash20']


def test_bear_end_needs_a_bear_market_first():
    up = np.linspace(100, 140, 800)
    f = _frame(up)
    ms = tp.month_starts(f.index)
    plan = {'months': 12, 'levels': [], 'crash': False, 'bear_end': True}
    assert tp.triggers(f['close'].to_numpy(), f['sma'].to_numpy(), f['high'].to_numpy(), ms[20], ms[32], plan) == []
    bear = np.r_[np.linspace(100, 140, 400), np.linspace(140, 95, 80), np.linspace(95, 150, 300)]
    f = _frame(bear)
    ms = tp.month_starts(f.index)
    j0 = int(np.searchsorted(ms, 395))
    trig = tp.triggers(f['close'].to_numpy(), f['sma'].to_numpy(), f['high'].to_numpy(), ms[j0], ms[j0 + 12], plan)
    assert len(trig) == 1 and trig[0][1] == 'bear' and trig[0][2] == 1.0
    day = trig[0][0]
    assert f['close'].iloc[day] > f['sma'].iloc[day] and f['close'].iloc[day - 1] <= f['sma'].iloc[day - 1]


def test_backtest_summary_shape_and_reference():
    rng = np.random.default_rng(3)
    f = _frame(100 * np.exp(np.cumsum(0.0003 + 0.01 * rng.standard_normal(2500))))
    df = tp.backtest(f, {'months': 6, 'levels': [[10.0, 50.0]], 'crash': True, 'bear_end': True})
    assert set(df['variant']) == {'once', 'equal', 'rules'}
    assert (df.loc[df['variant'] == 'once', 'vs'].abs() < 1e-9).all()
    sm = tp.summary(df)
    assert set(sm['h']) == {12, 36}
    assert sm.loc[sm['variant'] != 'once', 'ahead'].between(0, 100).all()
    assert (sm['worst_min'] <= 0).all()


def test_backtest_is_causal():
    rng = np.random.default_rng(4)
    close = 100 * np.exp(np.cumsum(0.01 * rng.standard_normal(2200)))
    full = tp.backtest(_frame(close), {'months': 6, 'levels': [[10.0, 50.0]], 'crash': True, 'bear_end': True})
    short = tp.backtest(_frame(close[:1800], end=_close(close).index[1799]),
                        {'months': 6, 'levels': [[10.0, 50.0]], 'crash': True, 'bear_end': True})
    key = ['start', 'h', 'variant']
    m = short.merge(full, on=key, suffixes=('_s', '_f'))
    assert len(m) == len(short) > 0
    assert np.allclose(m['w_s'], m['w_f']) and np.allclose(m['worst_s'], m['worst_f'])


# ---------------------------------------------------------------------------
# today's state
# ---------------------------------------------------------------------------

def _plan(**kw):
    return tp.clean({'active': True, 'total': 12000, 'months': 12, 'start': '2026-10-01', **kw})


def test_status_due_tranches_and_record():
    f = _frame(np.full(400, 100.0))
    today = dt.date(2026, 12, 23)
    s = tp.status(_plan(), f, today)
    assert s['month'] == 3 and s['due_tranches'] == 3 and s['reason'] == 'tranche'
    assert s['due'] == pytest.approx(3000)
    p = tp.clean({**_plan(), 'done': [{'date': '2026-10-01', 'amount': 1000, 'kind': 'tranche'},
                                {'date': '2026-11-01', 'amount': 1000, 'kind': 'tranche'},
                                {'date': '2026-12-01', 'amount': 1000, 'kind': 'tranche'}]})
    s = tp.status(p, f, today)
    assert s['reason'] == 'wait' and s['due'] == 0 and s['rest'] == pytest.approx(9000)
    s = tp.status(p, f, dt.date(2027, 9, 2))
    assert s['month'] == 12 and s['reason'] == 'tranche' and s['due'] == pytest.approx(9000)


def test_status_crash_levels_one_after_another():
    v = np.r_[np.full(300, 100.0), np.linspace(100, 78, 30), np.full(70, 78.0)]
    f = _frame(v)
    start = f.index[300].date().isoformat()
    p = _plan(start=start, crash=True)
    today = f.index[-1].date()
    s = tp.status(p, f, today)
    assert s['reason'] == 'crash10' and s['due'] == pytest.approx(6000)
    assert s['levels'][10.0] and s['levels'][20.0]
    p = tp.record(p, s['due'], 'crash', today)
    s = tp.status(p, f, today)
    assert s['reason'] == 'crash20' and s['due'] == pytest.approx(6000)
    p = tp.record(p, s['due'], 'crash', today)
    assert tp.status(p, f, today)['reason'] == 'done'


def test_status_manual_rest_finishes_the_plan():
    f = _frame(np.full(400, 100.0))
    p = tp.record(_plan(), 12000, 'manual', dt.date(2026, 10, 2))
    s = tp.status(p, f, dt.date(2026, 12, 23))
    assert s['reason'] == 'done' and s['rest'] == 0


def test_status_before_start_waits():
    f = _frame(np.full(400, 100.0))
    s = tp.status(_plan(start='2027-02-01'), f, dt.date(2026, 12, 23))
    assert s['reason'] == 'wait' and s['due'] == 0


def test_schedule_dates():
    sch = tp.schedule(_plan(start='2026-11-15', months=3))
    assert list(sch['date']) == [dt.date(2026, 11, 15), dt.date(2026, 12, 1), dt.date(2027, 1, 1)]
    assert sch['amount'].sum() == pytest.approx(12000)


# ---------------------------------------------------------------------------
# rest hint
# ---------------------------------------------------------------------------

def test_rest_hint_states():
    calm = _frame(np.linspace(100, 130, 600))
    assert tp.rest_hint(calm)['state'] == 'none'
    v = np.r_[np.linspace(100, 140, 400), np.linspace(140, 95, 80), np.linspace(95, 100, 20)]
    h = tp.rest_hint(_frame(v))
    assert h['state'] == 'bear' and h['from_high'] < -20 and h['to_sma'] < 0
    v = np.r_[np.linspace(100, 140, 400), np.linspace(140, 95, 80), np.linspace(95, 150, 150)]
    h = tp.rest_hint(_frame(v))
    assert h['state'] == 'ended' and h['since'] is not None and h['to_sma'] > 0
    assert tp.rest_hint(None)['state'] == 'none'


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------

def _index_db(tmp_path):
    rng = np.random.default_rng(6)
    days = pd.bdate_range(end=dt.date.today(), periods=3000)
    c = 1000 * np.exp(np.cumsum(0.0003 + 0.01 * rng.standard_normal(len(days))))
    with sqlite3.connect(tmp_path / 'yf_^SPX.db') as con:
        pd.DataFrame({'Date': days.strftime('%Y-%m-%d 00:00:00'), 'Close': c}).to_sql('day_data', con, index=False)
    return tmp_path


def _app(db):
    from streamlit.testing.v1 import AppTest
    code = ('import tradinglib.tranche_page as p\n'
            'p._frame.clear(); p._backtest.clear()\n'
            f'p.render("alex", {str(db)!r}, "EUR", {{"stocks": 50.0, "bonds": 40.0, "commodities": 10.0}}, 20000.0)\n')
    return AppTest.from_string(code, default_timeout=120).run()


def test_page_plan_record_and_backtest(tmp_path, monkeypatch):
    from tradinglib.i18n import t
    db = _index_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    at = _app(db)
    assert not at.exception
    assert at.dataframe                                             # backtest without a plan
    at.number_input[0].set_value(12000.0)
    at.checkbox[0].check()
    at.checkbox[1].check()
    next(b for b in at.button if b.label == t('tr.save')).click().run()
    assert not at.exception
    plan = tp.settings('alex')
    assert plan['active'] and plan['crash'] and plan['bear_end'] and plan['total'] == 12000
    assert len(at.metric) == 4
    rest = next(b for b in at.button if b.label.startswith(t('tr.record_rest').split('(')[0].strip()))
    rest.click().run()
    assert not at.exception
    plan = tp.settings('alex')
    assert plan['done'][-1]['kind'] == 'manual' and plan['done'][-1]['amount'] == pytest.approx(12000)
    assert any(t('tr.reason_done').strip('*').split(':')[0].strip('*') in m.value for m in at.markdown)
    next(b for b in at.button if b.label == t('tr.undo')).click().run()
    assert tp.settings('alex')['done'] == []


def test_texts_exist_in_both_languages():
    import json
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    src = (root / 'tradinglib' / 'tranche_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\('(tr\.[a-z_0-9]+)'", src))
    keys |= {f'tr.reason_{r}' for r in ('crash', 'bear', 'tranche', 'done', 'wait')}
    keys |= {f'tr.kind_{k}' for k in tp.KINDS}
    keys |= {f'tr.sel_{k}' for k in tp.SELECTIONS}
    keys |= {f'tr.act_{k}' for k in ('new', 'top_up', 'keep', 'none', 'small')}
    for lang in ('de', 'en'):
        data = json.loads((root / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(data), (lang, keys - set(data))


# ---------------------------------------------------------------------------
# buy list per tranche
# ---------------------------------------------------------------------------

def _targets(weights, now=None, price=None, region=None, min_buy=0.0):
    w = pd.Series(weights, dtype=float)
    return {'weights': w / w.sum(), 'price': pd.Series(price or {tk: 10.0 for tk in w.index}, dtype=float),
            'region': region, 'names': {tk: f'Muster {tk} AG' for tk in w.index},
            'now': pd.Series(now or {}, dtype=float), 'min_buy': min_buy, 'day': '2026-12-26'}


def test_stock_buys_fill_the_largest_gaps_first():
    plan = tp.clean({'selection': 'fresh'})
    tg = _targets({'A': 1, 'B': 1, 'C': 1, 'D': 1}, now={'A': 1000.0, 'B': 1000.0}, min_buy=500.0)
    book = tp.stock_buys(plan, tg, 1000.0)
    buys = book[book['buy'] > 0]
    assert set(buys.index) == {'C', 'D'} and buys['buy'].sum() == pytest.approx(1000.0)
    assert set(buys['action']) == {'new'} and buys.loc['C', 'name'] == 'Muster C AG'


def test_stock_buys_frozen_list_ignores_todays_list():
    fz = tp.freeze(_targets({'A': 1, 'B': 1}))
    plan = tp.clean({'selection': 'frozen', 'frozen': fz})
    assert plan['frozen']['weights'] == {'A': 0.5, 'B': 0.5}
    tg = _targets({'C': 1, 'D': 1}, now={'A': 300.0, 'X': 5000.0}, price={'A': 10.0, 'B': 20.0, 'C': 1.0, 'D': 1.0})
    book = tp.stock_buys(plan, tg, 700.0)
    assert set(book.index) == {'A', 'B'}                       # X (outside the list) does not count
    assert book.loc['A', 'buy'] == pytest.approx(200.0) and book.loc['B', 'buy'] == pytest.approx(500.0)
    assert book.loc['B', 'shares'] == 25
    assert tp.stock_buys(tp.clean({'selection': 'fresh', 'frozen': fz}), tg, 700.0).index.isin(['C', 'D']).any()


def test_freeze_and_clean_reject_bad_lists():
    assert tp.freeze({'weights': pd.Series(dtype=float)}) is None
    assert tp.clean({'frozen': {'weights': {'A': 0, 'B': 'x'}}})['frozen'] is None
    assert tp.clean({'selection': 'weird'})['selection'] == 'fresh'


def test_stock_targets_match_the_candidates_list(tmp_path, monkeypatch):
    import tradinglib.asset_allocation_candidates as ac
    import tradinglib.asset_allocation_page as aap
    from tradinglib import risk_profile as rp
    from tests.test_stock_styles import _candidates_app, _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 10000, 'balanced': 2, 'min_position': 0})
    table = _candidates_app(db, []).dataframe[0].value
    monkeypatch.setattr(aap.al, 'positions', lambda *a: pd.DataFrame(columns=['ticker', 'name', 'value', 'cls']))
    aap._rated.clear(); aap._panel.clear(); aap._positions.clear()
    tg = aap.stock_targets('alex', str(db), 'EUR', 5000.0)
    mine = tg['weights'].sort_index()
    assert len(mine) == len(table)
    assert set(mine.index) == set(table.index)
    assert np.allclose(sorted(mine.to_numpy() * 100), sorted(table['weight'].to_numpy()))
    assert tg['price'].reindex(mine.index).notna().all() and tg['now'].empty


def _buy_app(db, targets):
    from streamlit.testing.v1 import AppTest
    code = ('import pandas as pd\n'
            'import tradinglib.tranche_page as p\n'
            'import tradinglib.asset_allocation_page as aap\n'
            f'w = pd.Series({targets!r}, dtype=float)\n'
            'aap.stock_targets = lambda *a, **k: {"weights": w / w.sum(), "price": pd.Series(10.0, index=w.index),'
            ' "region": None, "names": {}, "now": pd.Series(dtype=float), "min_buy": 0.0, "day": "2026-12-26"}\n'
            'p._frame.clear(); p._backtest.clear()\n'
            f'p.render("alex", {str(db)!r}, "EUR", {{"stocks": 50.0, "bonds": 40.0, "commodities": 10.0}}, 20000.0)\n')
    return AppTest.from_string(code, default_timeout=120).run()


def test_page_buy_list_and_frozen_selection(tmp_path, monkeypatch):
    from tradinglib.i18n import t
    db = _index_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    tp.save_settings('alex', {'active': True, 'total': 12000, 'months': 12,
                              'start': (dt.date.today() - dt.timedelta(days=1)).isoformat()})
    at = _buy_app(db, {'A': 1.0, 'B': 1.0})
    assert not at.exception
    buys = next(d.value for d in at.dataframe if 'buy' in d.value.columns)
    assert set(buys['ticker']) == {'A', 'B'} and buys['buy'].sum() == pytest.approx(500.0)   # half of 1,000
    at.radio[0].set_value('frozen')
    next(b for b in at.button if b.label == t('tr.save')).click().run()
    assert not at.exception
    assert tp.settings('alex')['frozen']['weights'] == {'A': 0.5, 'B': 0.5}
    at = _buy_app(db, {'C': 1.0})                                  # today's list changed
    buys = next(d.value for d in at.dataframe if 'buy' in d.value.columns)
    assert set(buys['ticker']) == {'A', 'B'}
