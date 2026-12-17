"""Weekly briefing section "Run hot". Invented values."""
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from tradinglib import asset_filters as af, briefing as b, briefing_export, briefing_hype as bh

ROOT = Path(__file__).resolve().parent.parent
LANG = {c: json.loads((ROOT / 'locales' / f'{c}.json').read_text(encoding='utf-8')) for c in ('de', 'en')}
DAYS = pd.bdate_range(end='2026-06-12', periods=25)                     # a Friday


def _t(key, **kw):
    return LANG['de'][key].format(**kw)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """H* are hot all the time, NEW since three days, CRACK fell; COIN also has weekend rows."""
    monkeypatch.setenv('TradingDB', str(tmp_path))
    rows, info = [], []

    def add(tk, closes, sector='Technology', cap=5e9, kind='EQUITY', days=DAYS, **cols):
        info.append({'ticker': tk, 'longName': f'Muster {tk}', 'shortName': tk, 'exchange': 'X', 'currency': 'EUR',
                     'sector': sector, 'quoteType': kind, 'marketCap': cap, 'forwardPE': 20.0})
        for d, c in zip(days, closes):
            rows.append({'ticker': tk, 'Date': f'{d:%Y-%m-%d} 00:00:00', 'close': c, 'sma200': 100.0, 'sma50': 100.0,
                         'mtt_rs': 99.0, 'mtt_high52': 200.0, 'mtt_low52': 60.0, 'sortino': 1.0, **cols})
    for k in range(3):
        add(f'H{k}', [160.0] * 25)
    add('NEW', [110.0] * 22 + [170.0] * 3, cap=9e9)
    add('TINY', [160.0] * 25, cap=1e8)
    add('CRACK', [95.0] * 25, 'Energy')
    for k in range(12):
        add(f'N{k}', [100.0] * 25, 'Energy')
    add('COIN', [160.0] * 5, None, kind='CRYPTOCURRENCY', days=pd.date_range('2026-06-10', '2026-06-14'))
    with sqlite3.connect(tmp_path / bh.SIM_DB) as con:
        pd.DataFrame(rows).to_sql('asset_simulation', con, index=False)
    with sqlite3.connect(tmp_path / 'asset_info.db') as con:
        pd.DataFrame(info).to_sql('asset_info', con, index=False)
    return str(tmp_path)


def test_new_names_sectors_and_positions(db):
    h = bh.build(['H1', 'TINY', 'CRACK', 'N1', 'GONE', 'COIN'], db, 'EUR')
    assert (h['n'], h['n_before'], h['n_new'], h['as_of']) == (4, 3, 1, '2026-06-12')       # no crypto, no weekend
    assert [(r['ticker'], r['over'], r['cap']) for r in h['new']] == [('NEW', 70.0, 9.0)]
    assert [s['sector'] for s in h['sectors']] == ['Technology']
    assert {(r['ticker'], r['kind']) for r in h['held']} == {('H1', 'hot'), ('TINY', 'hot'), ('CRACK', 'crack')}
    assert h['no_data'] == ['GONE']
    assert json.loads(json.dumps(h)) == h


def test_texts_for_page_push_and_prompt(db):
    h = bh.build(['H1', 'CRACK'], db, 'EUR')
    v = bh.view(h, _t, 'EUR')
    assert 'Vor einer Woche waren es 3.' in v['lines'][0] and 'Technology (4' in v['lines'][1]
    assert [x[0] for x in v['held']] == ['H1', 'CRACK'] and 'unter dem Jahreshoch' in v['held'][1][2]
    assert len(v['columns']) == len(v['rows'][0]) and not v['held_none']
    assert bh.push_line(h, LANG['de']) == 'Heiß gelaufen: im Depot H1; neu NEW'
    assert any('NEW' in x for x in bh.prompt_lines(h))
    quiet = bh.build([], db, 'EUR') | {'new': [], 'n_new': 0}
    assert bh.push_line(quiet, LANG['de']) is None and bh.view(quiet, _t, 'EUR')['held_none']
    assert bh.view(None, _t, 'EUR') is None and bh.view({}, _t, 'EUR') is None and bh.prompt_lines({}) == []


def test_only_in_the_weekly_report(db, monkeypatch):
    monkeypatch.setattr(b, 'collect', lambda *a, **k: {'currency': 'EUR', 'errors': {}, 'depots': {
        'own': {'n': 1, 'total': 1.0, 'positions': [{'ticker': 'H1'}], 'findings': []}}})
    reps = {k: b.run('admin', db, k, '2026-06-13', notify=False, ai=False, news=False) for k in b.KINDS}
    assert 'hype' not in reps['daily']['payload']
    weekly = reps['weekly']
    assert weekly['payload']['hype']['held'][0]['ticker'] == 'H1' and 'hype' not in weekly['payload']['errors']
    assert 'NEW' in weekly['push_text']
    title = {LANG[c]['brief.hype_title'] for c in LANG}
    assert any(x in briefing_export.to_html(weekly) for x in title)
    assert not any(x in briefing_export.to_html(reps['daily']) for x in title)


def test_page_shows_the_section(db):
    from streamlit.testing.v1 import AppTest

    def page(h):
        from tradinglib import briefing_page
        briefing_page._hype(h, 'EUR')
    at = AppTest.from_function(page, args=(bh.build(['H1'], db, 'EUR'),), default_timeout=30).run()
    assert not at.exception and len(at.dataframe[0].value) == 1 and any('H1' in m.value for m in at.markdown)


def test_texts_exist_in_both_languages():
    import re
    code = ''.join((ROOT / 'tradinglib' / f).read_text(encoding='utf-8') for f in
                   ('briefing_hype.py', 'briefing_page.py', 'briefing_export.py'))
    keys = set(re.findall(r"'(brief\.(?:push_)?hype\w*)'", code)) | {
        f'brief.hype_col_{c}' for c in ('ticker', 'name', 'sector', 'over', 'cap', 'pe')} | {
        'brief.hype_held_hot', 'brief.hype_held_crack'}
    for text in LANG.values():
        assert not keys - set(text) and not {k for k in text if 'hype' in k and k.startswith('brief.')} - keys
    assert {'hot', 'crack'} <= set(af.BUILTIN)
