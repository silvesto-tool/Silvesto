"""Named filters of the pages "All assets" and "ETP assets"."""
import json
import os
import re
import sqlite3

import numpy as np
import pandas as pd
import pytest

from tradinglib import asset_filters as af

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = 'asset_simulation_all.db'
DAYS = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=8)


class Config(dict):
    def get_value(self, key, default=None):
        return self.get(key, default)

    def set_value(self, key, value):
        self[key] = json.loads(json.dumps(value))


def _columns():
    """Every stored column the suggestions use, as NULL unless a test needs it."""
    from tradinglib.tools import formula_names
    names = {n for _, f in af.BUILTIN.values() for n in formula_names(f)} - {'BETWEEN', 'AND', 'OR'}
    return sorted(names - set(af.FUNDAMENTALS) - set(af.DERIVED) - {'close', 'sma200', 'rsi'})


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    rows = []
    for tk, closes, sma in (('BIG', np.linspace(90, 160, 8), 100.0), ('SMALL', np.full(8, 80.0), 100.0),
                            ('GBX', np.full(8, 50.0), 0.0), ('OLD', np.full(8, 10.0), 5.0)):
        for d, c in zip(DAYS - pd.Timedelta(days=60 if tk == 'OLD' else 0), closes):
            rows.append({'ticker': tk, 'Date': f'{d:%Y-%m-%d} 00:00:00', 'close': c, 'sma200': sma, 'rsi': 50.0,
                         'sortino': 1.0, 'currency': 'GBp' if tk == 'GBX' else 'EUR'})
    with sqlite3.connect(tmp_path / SIM) as con:
        pd.DataFrame(rows).assign(**{c: None for c in _columns()}).to_sql('asset_simulation', con, index=False)
    info = pd.DataFrame({'ticker': ['BIG', 'SMALL', 'GBX', 'OLD'], 'longName': ['Muster Gross', None, 'Muster Pfund', 'Alt'],
                         'shortName': ['x', 'Muster Klein', 'x', 'x'], 'exchange': 'XETRA', 'open': 1.0,
                         'currency': ['EUR', 'EUR', 'GBp', 'EUR'], 'sector': ['Energy', 'Technology', None, None],
                         'marketCap': [5e9, 2e8, 3e9, 1e9]})
    with sqlite3.connect(tmp_path / 'asset_info.db') as con:
        con.execute('CREATE TABLE asset_info (ticker, longName, shortName, exchange, open, currency, sector, marketCap, '
                    'forwardPE REAL)')
        info.to_sql('asset_info', con, index=False, if_exists='append')
        con.execute("UPDATE asset_info SET forwardPE = CASE ticker WHEN 'BIG' THEN 10 WHEN 'SMALL' THEN 'Infinity' END")
        con.execute('CREATE TABLE quality_scores (ticker, quality_score, quality_flags)')
        con.execute("INSERT INTO quality_scores VALUES ('BIG', 88, '')")
    return str(tmp_path)


@pytest.fixture
def matcher(db, monkeypatch):
    monkeypatch.setattr(af.fx_history, 'per_unit', lambda c, home, path: pd.Series([1.2]) if c == 'GBP' else None)
    return af.Matcher(af.snapshot(SIM, db, 'EUR'), SIM, db)


def test_newest_row_with_fundamentals(matcher):
    df = matcher.df.set_index('ticker')
    assert sorted(df.index) == ['BIG', 'GBX', 'SMALL']                              # OLD is too old
    assert df.at['BIG', 'close'] == 160 and df.at['BIG', 'quality_score'] == 88
    assert df.at['SMALL', 'longName'] == 'Muster Klein'
    assert df['cap_bn'].to_dict() == pytest.approx({'BIG': 5.0, 'SMALL': 0.2, 'GBX': 3.6})  # pounds, not pence
    assert df.at['BIG', 'over_sma200'] == pytest.approx(60) and np.isnan(df.at['GBX', 'over_sma200'])
    assert np.isnan(df.at['SMALL', 'forwardPE'])                                    # "Infinity"


@pytest.mark.parametrize('formula, hits', [
    ('(close > sma200*1.5)\n(cap_bn >= 1)', ['BIG', 'GBX']), ('(forwardPE > 5)', ['BIG']),
    ('(rsi > 20) AND\n(rsi < 80) AND (close < 100)', ['GBX', 'SMALL']), ("(sector = 'Technology')", ['SMALL']),
    ('(close > 100) | (cap_bn < 1)', ['BIG', 'SMALL']), ('(close>1)\\n(close<60)', ['GBX']),
    ('(close > close.shift(1))\n(forwardPE < 20)', ['BIG']), ('', ['BIG', 'GBX', 'SMALL'])])
def test_formulas(matcher, formula, hits):
    assert sorted(matcher.select(formula)['ticker']) == hits


def test_largest_first_and_counts(matcher):
    assert matcher.select('')['ticker'].tolist() == ['BIG', 'GBX', 'SMALL']
    assert matcher.counts({'a': '(close > 100)', 'b': '(unknown_col > 1)', 'c': '(close > close.shift(1))'}) == {
        'a': 1, 'b': None, 'c': None}
    with pytest.raises(Exception, match='no such column: unknown_col'):
        matcher.select('(unknown_col > 1)')


def test_every_day(db):
    h = af.history('(close > 100)', SIM, db)
    assert set(h['ticker']) == {'BIG'} and len(h) > 1 and h['Date'].is_monotonic_decreasing


def test_short_table_holds_filled_and_used_columns(matcher):
    cols = af.short_columns(matcher.df, '(rsi > 1)\n(sma200 > 0)')
    assert cols[:3] == ['ticker', 'longName', 'sector'] and cols[-2:] == ['sma200', 'Date']
    assert 'dividendYield' not in cols and 'cap_bn' in cols and cols.count('rsi') == 1
    full = af.full_columns(matcher.df)
    assert full[0] == 'ticker' and sorted(full) == sorted(matcher.df)


def test_own_filters():
    cfg = Config()
    assert af.save(cfg, ' Mein  Filter ', 'weil\nes geht', '(rsi > 1)') == 'Mein Filter'
    assert af.load(cfg) == [{'name': 'Mein Filter', 'note': 'weil es geht', 'formula': '(rsi > 1)'}]
    af.save(cfg, 'mein filter', '', '(rsi > 2)')                                   # same name: replaced
    af.save(cfg, 'Anderer', '', '(rsi > 3)')
    assert [x['formula'] for x in af.load(cfg)] == ['(rsi > 3)', '(rsi > 2)']
    assert af.save(cfg, '', '', '(rsi > 1)') is None and af.save(cfg, 'x', '', ' ') is None
    af.delete(cfg, 'Anderer')
    assert [x['name'] for x in af.load(cfg)] == ['mein filter']
    assert af.clean('broken') == [] and af.clean([1, {'name': 'a'}]) == []


def test_suggestions_run_and_have_texts(matcher):
    texts = [json.load(open(os.path.join(ROOT, 'locales', f'{x}.json'), encoding='utf-8')) for x in ('de', 'en')]
    keys = {f'af.{k}{s}' for k in af.BUILTIN for s in ('', '_short', '_note')}
    keys |= {f'af.{k}{s}' for k in ('buy', 'free') for s in ('', '_short')}
    keys |= {f'af.col_{c}' for c, _, _ in af.SHORT} | {'af.col_Date'}
    page = open(os.path.join(ROOT, 'tradinglib', 'all_assets.py'), encoding='utf-8').read()
    keys |= set(re.findall(r"t\('(af\.\w+)'", page))
    for text in texts:
        assert not keys - set(text) and not {k for k in text if k.startswith('af.')} - keys
    for key, (_, formula) in af.BUILTIN.items():
        assert matcher.count(formula) is not None, key


def _page():
    import os
    from tradinglib import all_assets, i18n
    i18n.set_language('de') if hasattr(i18n, 'set_language') else None
    all_assets.AllAssetsView(username='tester', is_admin=True)


def test_page_saves_and_selects_a_filter(db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tradinglib import all_assets, data_ready
    monkeypatch.setattr(data_ready, 'require', lambda **kw: True)
    all_assets._matcher.clear()
    at = AppTest.from_function(_page, default_timeout=60).run()
    assert not at.exception
    sel = 'aa_filter_asset_simulation_all'
    at.selectbox(key=sel).set_value('free').run()
    assert not at.exception and len(at.dataframe[0].value) == 3 and 'dividendYield' not in at.dataframe[0].value
    at.text_area(key='aa_formula_asset_simulation_all_free').set_value('(close < 100)').run()
    assert sorted(at.dataframe[0].value['ticker']) == ['GBX', 'SMALL']
    at.text_input[0].set_value('Klein')
    next(b for b in at.button if b.form_id or 'aa_save' in (b.key or '')).click().run()
    assert not at.exception and at.session_state[sel] == 'own:Klein'
    assert sorted(at.dataframe[0].value['ticker']) == ['GBX', 'SMALL']
    at.toggle(key='aa_full_asset_simulation_all').set_value(True).run()
    assert 'quality_flags' in at.dataframe[0].value
    at.toggle(key='aa_days_asset_simulation_all').set_value(True).run()
    assert not at.exception and len(at.dataframe[0].value) > 3
    at.button(key='aa_del_asset_simulation_all_own:Klein').click().run()
    assert not at.exception and at.session_state[sel] == 'buy'
    all_assets._matcher.clear()
