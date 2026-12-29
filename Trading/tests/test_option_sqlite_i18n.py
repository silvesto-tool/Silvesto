"""Option calculator and SQLite editor speak the active language."""
import json
import re
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize('module, prefix', [('option_calculator', 'optcalc'),
                                            ('sqlite_editor', 'sqled')])
def test_keys_exist_in_both_languages(module, prefix):
    src = (ROOT / 'tradinglib' / f'{module}.py').read_text(encoding='utf-8')
    keys = set(re.findall(r'"(%s\.\w+)"' % prefix, src))
    assert len(keys) > 5
    assert not re.search(r'[äöüÄÖÜß]', src)
    for lang in ('de', 'en'):
        texts = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert keys <= set(texts), (lang, sorted(keys - set(texts)))


_OPT = '''
from tradinglib import i18n, option_calculator
i18n.load_language({lang!r})
option_calculator.OptionCalculator()
'''


@pytest.mark.parametrize('lang, title, button, result', [
    ('de', 'Optionsschein-Rechner', 'Berechnen', 'Der Put-Preis beträgt'),
    ('en', 'Warrant calculator', 'Calculate', 'The Put price is'),
])
def test_option_calculator(lang, title, button, result, tmp_path):
    from streamlit.testing.v1 import AppTest
    app = tmp_path / 'app.py'
    app.write_text(_OPT.format(lang=lang), encoding='utf-8')
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    assert not at.exception
    assert title in at.title[0].value
    at.button[0].click().run()
    assert at.button[0].label == button
    assert at.success[0].value.startswith(result)


_SQL = '''
from tradinglib import i18n, sqlite_editor
i18n.load_language({lang!r})
ed = sqlite_editor.SQLiteEditor({db!r})
ed.render_editor()
'''


@pytest.mark.parametrize('lang, label, run, result', [('de', 'SQL-Abfrage:', 'Ausführen', 'Ergebnis:'),
                                                      ('en', 'SQL query:', 'Run', 'Result:')])
def test_sqlite_editor(lang, label, run, result, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    db = tmp_path / 'demo.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE demo (ticker TEXT, value REAL)')
        conn.execute("INSERT INTO demo VALUES ('DEMO', 1.5)")
    app = tmp_path / 'app.py'
    app.write_text(_SQL.format(lang=lang, db=str(db)), encoding='utf-8')
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    assert not at.exception
    assert at.text_area[0].label == label
    [b for b in at.button if b.label == run][0].click().run()
    assert not at.exception
    assert any(m.value == result for m in at.markdown)                # result shown


def test_template_names_follow_the_language():
    from tradinglib import i18n, sqlite_editor
    ed = object.__new__(sqlite_editor.SQLiteEditor)
    schemas = {'yf_tickers': {'stock_indices': [], 'indices': []}, 'asset_info': {'asset_info': []}}
    attached = {'yf_tickers': 'x', 'asset_info': 'y'}
    try:
        i18n.load_language('en')
        names = set(ed._query_templates('demo', attached, schemas))
        assert {'Ticker + company info', 'Filter tickers by index', 'Full view (info + market)'} <= names
        i18n.load_language('de')
        names = set(ed._query_templates('demo', attached, schemas))
        assert 'Vollständige Ansicht (Info + Markt)' in names
    finally:
        i18n.load_language('en')


def test_top_template_ranks_by_an_existing_column(tmp_path):
    """The simulation tables have no 'score' column; the template ranks by sortino."""
    from tradinglib import i18n, sqlite_editor
    ed = object.__new__(sqlite_editor.SQLiteEditor)
    attached = {'asset_info': 'a', 'asset_simulation_': 'b'}
    schemas = {'asset_info': {'asset_info': []}, 'asset_simulation_': {'asset_simulation': []}}
    i18n.load_language('en')
    tpl = ed._query_templates('asset_simulation', attached, schemas)
    sql = tpl['Top Sortino [asset_simulation_.asset_simulation] + company info']
    with sqlite3.connect(':memory:') as conn:
        conn.execute("ATTACH ':memory:' AS asset_info")
        conn.execute("ATTACH ':memory:' AS asset_simulation_")
        conn.execute('CREATE TABLE asset_info.asset_info (ticker, longName, sector)')
        conn.execute('CREATE TABLE asset_simulation_.asset_simulation '
                     '(ticker, Date, sortino, ewo, rsi, adx)')
        conn.execute("INSERT INTO asset_info.asset_info VALUES ('DEMO', 'Demo AG', 'Tech')")
        conn.execute("INSERT INTO asset_simulation_.asset_simulation "
                     "VALUES ('DEMO', '2026-01-02', 1.5, 0, 50, 20)")
        rows = conn.execute(sql).fetchall()
    assert rows == [('DEMO', '2026-01-02', 'Demo AG', 'Tech', 1.5, 0, 50, 20)]


def test_compare_template_uses_the_latest_row_per_ticker(tmp_path):
    from tradinglib import i18n, sqlite_editor
    ed = object.__new__(sqlite_editor.SQLiteEditor)
    attached = {'sim_a': 'a', 'sim_b': 'b'}
    schemas = {'sim_a': {'asset_simulation': []}, 'sim_b': {'asset_simulation': []}}
    i18n.load_language('en')
    tpl = ed._query_templates('asset_simulation', attached, schemas)
    name = [k for k in tpl if k.startswith('Sortino comparison')][0]
    first, second = re.findall(r'\[(\w+)\]', name)
    paths = {}
    for alias, rows in (('sim_a', [('2026-01-02', 1.0), ('2026-01-05', 3.0)]),
                        ('sim_b', [('2025-12-30', 2.0), ('2025-12-31', 0.5)])):
        paths[alias] = tmp_path / f'{alias}.db'
        with sqlite3.connect(paths[alias]) as conn:
            conn.execute('CREATE TABLE asset_simulation (ticker, Date, sortino)')
            conn.executemany("INSERT INTO asset_simulation VALUES ('DEMO', ?, ?)", rows)
    ed.db_path = str(paths['sim_a'])
    df = ed.execute_query(tpl[name], {a: str(p) for a, p in paths.items()})   # WITH -> result
    latest = {'sim_a': 3.0, 'sim_b': 0.5}
    assert df['diff'].tolist() == [latest[first] - latest[second]]
