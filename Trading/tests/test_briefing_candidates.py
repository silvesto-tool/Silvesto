"""Briefing: candidate-funnel block is opt-in, Multi depot needs the strategy extension."""
import json
import sqlite3
from pathlib import Path

import pytest

from tradinglib import briefing as b

LANG = json.loads((Path(__file__).resolve().parent.parent / 'locales' / 'de.json').read_text(encoding='utf-8'))


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    return tmp_path


def _quiet_blocks(monkeypatch, calls):
    for name in ('trails_block', 'market_block', 'sectors_block', 'events_block', 'news_block'):
        monkeypatch.setattr(b, name, lambda *a, **k: {})
    monkeypatch.setattr(b, 'indices_block', lambda *a, **k: [])
    monkeypatch.setattr(b, 'depot_block', lambda src, *a, **k: {'source': src, 'n': 0})
    monkeypatch.setattr(b, 'trend_block', lambda user, db, top=10: calls.append(top)
                        or {'rows': [{'ticker': 'AAA'}], 'n': 1})


def test_candidates_off_by_default(dbdir, monkeypatch):
    calls = []
    _quiet_blocks(monkeypatch, calls)
    assert b.candidate_settings('admin', str(dbdir)) == {'enabled': False, 'top': 10}
    p = b.collect('admin', str(dbdir), '2026-12-11', news=False)
    assert 'trend' not in p and calls == []          # the funnel is not even run


def test_candidates_switched_on_uses_saved_top(dbdir, monkeypatch):
    calls = []
    _quiet_blocks(monkeypatch, calls)
    b.save_candidate_settings('admin', {'enabled': True, 'top': 99}, str(dbdir))
    cs = b.candidate_settings('admin', str(dbdir))
    assert cs == {'enabled': True, 'top': b.CANDIDATE_MAX_TOP}     # clamped
    p = b.collect('admin', str(dbdir), '2026-12-11', news=False)
    assert p['trend']['rows'][0]['ticker'] == 'AAA' and calls == [b.CANDIDATE_MAX_TOP]


def test_push_names_first_hits_and_count():
    rows = [{'ticker': f'T{i}'} for i in range(8)]
    rep = {'kind': 'daily', 'date': '2026-12-11', 'ai_text': '',
           'payload': {'currency': 'EUR', 'trend': {'rows': rows, 'n': 12}, 'attention': None}}
    _, text = b.build_push(rep, LANG)
    assert 'Kandidaten-Filter: T0, T1, T2, T3, T4 (+7)' in text
    rep['payload'].pop('trend')
    _, text = b.build_push(rep, LANG)
    assert 'Kandidaten-Filter' not in text


def test_multi_depot_only_with_strategy_extension(monkeypatch):
    from tradinglib import ext_availability
    monkeypatch.setattr(b, 'owner', lambda *a, **k: b.ADMIN_OWNER)
    monkeypatch.setattr(ext_availability, 'STRATEGY_ENGINE_AVAILABLE', True)
    assert b.sources_for('admin') == b.SOURCES
    monkeypatch.setattr(ext_availability, 'STRATEGY_ENGINE_AVAILABLE', False)
    assert b.sources_for('admin') == ('own',)


def test_page_switch_saves_for_the_archive_owner(dbdir, monkeypatch):
    import textwrap
    from streamlit.testing.v1 import AppTest
    from tradinglib import depot
    # the page script replaces depot._admins in this process; restore it afterwards
    monkeypatch.setattr(depot, '_admins', depot._admins)
    script = dbdir / 'app.py'
    script.write_text(textwrap.dedent("""        from tradinglib import i18n, briefing_page, depot
        depot._admins = lambda: {"karl"}
        i18n.load_language("de")
        briefing_page.render("silvesto", "database", is_admin=False)
        """), encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, at.exception
    box = next(c for c in at.checkbox if c.form_id == 'brief_cand')
    assert box.value is False                                   # off by default
    box.check()
    next(n for n in at.number_input if n.form_id == 'brief_cand').set_value(3)
    next(x for x in at.button if x.form_id == 'brief_cand').click().run()
    assert not at.exception, at.exception
    assert b.candidate_settings('silvesto', str(dbdir)) == {'enabled': True, 'top': 3}
