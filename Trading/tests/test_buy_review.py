"""buy_review: FIFO lots, index comparison, summaries, page."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tradinglib import buy_review as br

ROOT = Path(__file__).resolve().parents[1]


def _trades():
    return pd.DataFrame([
        ('2026-01-05 10:00', 'buy', 'AAA.DE', 'Alpha', 10, 100.0),
        ('2026-02-02 10:00', 'buy', 'AAA.DE', 'Alpha', 10, 110.0),
        ('2026-03-02 10:00', 'sell', 'AAA.DE', 'Alpha', 15, 120.0),
        ('2026-02-02 11:00', 'buy', 'BBB.MC', 'Beta', 5, 50.0),
        ('2026-02-03 11:00', 'dividend', 'BBB.MC', 'Beta', 0, 0.0),
    ], columns=['timestamp', 'action', 'ticker', 'longName', 'shares', 'price'])


def _series(start, values):
    idx = pd.bdate_range(start, periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


def test_fifo_splits_partly_sold_buy():
    lots = br.fifo_lots(_trades())
    a = lots[lots['ticker'] == 'AAA.DE'].reset_index(drop=True)
    # sell 15: whole first lot (10) + 5 of the second, 5 stay open
    assert list(a['shares']) == [10, 5, 5]
    assert list(a['buy_price']) == [100, 110, 110]
    assert a['sell_price'].iloc[0] == 120 and a['sell_price'].iloc[1] == 120
    assert pd.isna(a['sell_date'].iloc[2])
    assert len(lots[lots['ticker'] == 'BBB.MC']) == 1, 'dividend rows are ignored'


def test_bench_for_prefers_membership_then_suffix():
    mem = {'X.DE': {'^SDAXI', '^GDAXI'}, 'Y.DE': {'^MDAXI'}}
    assert br.bench_for('X.DE', mem) == '^GDAXI'
    assert br.bench_for('Y.DE', mem) == '^MDAXI'
    assert br.bench_for('Z.MC', mem) == '^IBEX'
    assert br.bench_for('Z.L', mem) == '^FTSE'
    assert br.bench_for('QGEN', mem) == '^SPX'


def test_evaluate_sold_uses_trade_prices_open_uses_closes():
    stock = _series('2025-01-01', np.linspace(80, 130, 320))
    index = _series('2025-01-01', np.linspace(1000, 1100, 320))
    closes = {'AAA.DE': stock, '^GDAXI': index, 'BBB.MC': stock * 0.5, '^IBEX': index}
    lots = br.fifo_lots(_trades())
    res = br.evaluate(lots, closes.get, {}, today='2026-03-20')
    sold = res[(res['ticker'] == 'AAA.DE') & (res['status'] == 'sold')]
    assert sold['own'].iloc[0] == pytest.approx(0.2)            # 120 / 100
    held = res[(res['ticker'] == 'AAA.DE') & (res['status'] == 'open')].iloc[0]
    c0 = stock.loc[:'2026-02-02'].iloc[-1]
    c1 = stock.loc[:'2026-03-20'].iloc[-1]
    assert held['own'] == pytest.approx(c1 / c0 - 1)
    i0, i1 = index.loc[:'2026-02-02'].iloc[-1], index.loc[:'2026-03-20'].iloc[-1]
    assert held['index'] == pytest.approx(i1 / i0 - 1)
    assert held['diff'] == pytest.approx(held['own'] - held['index'])
    # steadily rising series: the buy day is the 52-week high
    assert held['below_high'] == pytest.approx(0.0)


def test_below_high_is_causal():
    """A later, higher price must not change how far below the high a past buy was."""
    s = _series('2025-01-01', [100.0] * 200 + [70.0] * 60 + [200.0] * 20)
    buy_day = s.index[230]
    lots = pd.DataFrame({'ticker': ['T'], 'name': ['T'], 'buy_date': [buy_day], 'sell_date': [pd.NaT],
                         'shares': [1.0], 'buy_price': [70.0], 'sell_price': [np.nan]})
    full = br.evaluate(lots, lambda tk: s, {}, today=s.index[-1])
    cut = br.evaluate(lots, lambda tk: s.loc[:buy_day], {}, today=buy_day)
    assert full['below_high'].iloc[0] == pytest.approx(-0.3)
    assert cut['below_high'].iloc[0] == pytest.approx(full['below_high'].iloc[0])


def test_summary_and_groupings():
    res = pd.DataFrame({
        'ticker': ['A', 'A', 'B', 'C'], 'name': ['A', 'A', 'B', 'C'],
        'invested': [100.0, 100.0, 200.0, 100.0],
        'own': [0.10, 0.30, -0.10, np.nan], 'index': [0.05, 0.05, 0.0, 0.02],
        'below_high': [-0.5, -0.05, -0.3, -0.1]})
    res['diff'] = res['own'] - res['index']
    s = br.summary(res)
    assert s['n'] == 3 and s['missing'] == 1
    assert s['own'] == pytest.approx((10 + 30 - 20) / 400)
    assert s['index'] == pytest.approx((5 + 5 + 0) / 400)
    assert s['ahead_n'] == 2 and s['ahead_money'] == pytest.approx(0.5)
    pos = br.by_position(res)
    assert list(pos['ticker']) == ['B', 'A']
    assert pos.set_index('ticker').loc['A', 'own'] == pytest.approx(0.2)
    dd = br.by_drawdown(res)
    assert list(dd['n']) == [1, 1, 1]


def test_page_keys_exist_in_both_languages():
    src = (ROOT / 'tradinglib' / 'buy_review_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\('((?:br|own_trades)\.[a-z_.]+)'", src)) | {'own_trades.tab_buys'}
    assert len(keys) > 30
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in loc)
        assert not missing, (lang, missing)


def test_page_renders(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    script = tmp_path / 'app.py'
    script.write_text(
        'import numpy as np, pandas as pd\n'
        'from tradinglib import i18n, buy_review as br, buy_review_page as pg\n'
        'from tests.test_buy_review import _trades, _series\n'
        'i18n.load_language("de")\n'
        'stock = _series("2025-01-01", np.linspace(80, 130, 320))\n'
        'index = _series("2025-01-01", np.linspace(1000, 1100, 320))\n'
        'closes = {"AAA.DE": stock, "^GDAXI": index, "BBB.MC": stock * 0.5, "^IBEX": index}\n'
        'pg._run = lambda *a: br.evaluate(br.fifo_lots(_trades()), closes.get, {}, today="2026-03-20")\n'
        'pg.render("u", "database", "EUR")\n',
        encoding='utf-8')
    monkeypatch.syspath_prepend(str(ROOT))
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, at.exception
    assert len(at.metric) == 4
    # by reason, reason editor, by holding, by drawdown, all lots
    assert len(at.dataframe) == 5
    assert set(at.dataframe[2].value['ticker']) == {'AAA.DE', 'BBB.MC'}
    assert list(at.dataframe[0].value['source']) == ['Noch nicht eingetragen']
    assert any('52-Wochen-Hoch' in c.value for c in at.caption)


# --------------------------------------------------------------- buy reasons

def _lots():
    return pd.DataFrame({
        'ticker': ['AAA.DE', 'BBB', 'CCC.MC', 'DDD.L'], 'name': list('ABCD'),
        'buy_date': pd.to_datetime(['2026-03-10', '2026-03-10', '2026-04-01', '2026-05-04']),
        'buy_key': ['k1', 'k2', 'k3', 'k4'], 'isin': ['XX0000000001', '', '', ''],
        'sell_date': pd.NaT, 'shares': 1.0, 'buy_price': 1.0, 'sell_price': np.nan})


def test_buy_key_prefers_broker_reference():
    df = pd.DataFrame([('2026-01-05 10:00', 'buy', 'AAA.DE', 'Alpha', 10, 100.0, 'R-1', 'XX0000000001'),
                       ('2026-01-06 10:00', 'buy', 'AAA.DE', 'Alpha', 10, 100.0, None, '')],
                      columns=['timestamp', 'action', 'ticker', 'longName', 'shares', 'price',
                               'ext_id', 'isin'])
    lots = br.fifo_lots(df)
    assert list(lots['buy_key']) == ['ext:R-1', 'ts:2026-01-06 10:00:00|AAA.DE']
    assert list(lots['isin']) == ['XX0000000001', '']


def test_suggest_signal_by_isin_then_ticker_tip_and_plan():
    signals = pd.DataFrame({
        # ISIN match although listed under another ticker, 2 days before the buy
        'ticker': ['AAA', 'BBB', 'BBB'], 'isin': ['XX0000000001', '', ''],
        'date': ['2026-03-08', '2026-02-01', '2026-03-10'],
        'strategy': ['Trend', 'Old', 'Dip'], 'ret': [0.12, 0.5, -0.03],
        'status': ['sold', 'sold', 'open']})
    tips = pd.DataFrame({'ticker': ['CCC.MC'], 'date': ['2026-03-28']})
    sug = br.suggest(_lots(), signals, tips, plan_days=['2026-05-04'])
    assert list(sug['suggested']) == ['signal', 'signal', 'tip', 'plan']
    assert list(sug['strategy'][:2]) == ['Trend', 'Dip']        # BBB: the signal in the window
    assert sug['sys_ret'].iloc[0] == pytest.approx(0.12)
    # a signal after the buy or older than the window is not a reason
    late = signals.assign(date=['2026-03-11', '2026-02-01', '2026-02-20'])
    assert list(br.suggest(_lots(), late)['suggested'][:2]) == ['', '']


def test_reasons_roundtrip_and_reset(tmp_path):
    db = str(tmp_path / 'trades.db')
    assert br.load_reasons(db) == {}
    assert br.save_reasons(db, {'k1': {'source': 'own', 'note': 'chart'},
                                'k2': {'source': 'tip'}}) == 2
    assert br.load_reasons(db) == {'k1': {'source': 'own', 'note': 'chart'},
                                   'k2': {'source': 'tip', 'note': ''}}
    br.save_reasons(db, {'k1': {'source': '', 'note': ''}})       # back to the suggestion
    assert set(br.load_reasons(db)) == {'k2'}
    with pytest.raises(ValueError):
        br.save_reasons(db, {'k3': {'source': 'gut feeling'}})


def test_with_reasons_by_source_and_adherence():
    res = _lots().assign(invested=[100.0, 300.0, 100.0, 100.0], own=[0.10, 0.02, -0.05, 0.04],
                         index=[0.03, 0.03, 0.01, 0.0])
    res['diff'] = res['own'] - res['index']
    sug = pd.DataFrame({'buy_key': ['k1', 'k2', 'k3', 'k4'], 'suggested': ['signal', 'signal', '', ''],
                        'strategy': ['T', 'D', '', ''], 'sys_ret': [0.20, 0.0, np.nan, np.nan],
                        'sys_status': ['sold', 'open', '', '']})
    out = br.with_reasons(res, {'k2': {'source': 'own', 'note': 'n'}, 'k4': {'source': 'plan'}}, sug)
    assert list(out['source']) == ['signal', 'own', '', 'plan']   # stored beats suggested
    assert list(out['auto']) == [True, False, False, False]
    src = br.by_source(out)
    assert list(src['source']) == ['signal', 'plan', 'own', '']    # order of SOURCES, unknown last
    assert src.set_index('source').loc['own', 'diff'] == pytest.approx(-0.01)
    adh = br.adherence(out)
    assert adh['n'] == 1 and adh['gap'] == pytest.approx(-0.10) and adh['better'] == 0


def test_load_signals_and_tips(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv('TradingDB', str(tmp_path))
    con = sqlite3.connect(tmp_path / 'trades2026.db')
    pd.DataFrame({'ticker': ['AAA', 'BBB'], 'isin': ['XX0000000001', None],
                  'buyDate': ['2026-03-08 00:00:00', '2026-04-01'], 'Strategy': ['Trend', 'Dip'],
                  'buyPrice': [10.0, 20.0], 'sellPrice': [12.0, 19.0],
                  'sellVolume': [5.0, 0.0]}).to_sql('trades', con, index=False)
    con.close()
    con = sqlite3.connect(tmp_path / 'banner_notes.db')
    con.execute('CREATE TABLE banner_notes (ticker TEXT, text TEXT, buyDate TEXT)')
    con.execute("INSERT INTO banner_notes VALUES ('CCC', 'x', '2026-03-01')")
    con.commit()
    con.close()
    sig = br.load_signals('database', [2025, 2026])
    assert list(sig['ticker']) == ['AAA', 'BBB']
    assert list(sig['status']) == ['sold', 'open'] and list(sig['isin']) == ['XX0000000001', '']
    assert sig['ret'].iloc[0] == pytest.approx(0.2)
    assert list(br.load_tips('database')['ticker']) == ['CCC']
