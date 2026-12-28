"""The "Your plan" block of the briefing: band and crisis plan at report time (invented numbers)."""
import json
from pathlib import Path

import pytest

from tradinglib import briefing
from tradinglib import my_plan as mp

ROOT = Path(__file__).resolve().parents[1]
LANG = json.loads((ROOT / 'locales' / 'de.json').read_text(encoding='utf-8'))
WANT = {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))


def _plan(due=(), crisis='done', saved=True):
    return {'saved': saved, 'compared': True, 'want': dict(WANT), 'band': 5.0,
            'due': [{'cls': c, 'share': s, 'target': g} for c, s, g in due], 'far': False,
            'crisis': crisis, 'crisis_date': '2026-03-01' if crisis == 'done' else None}


OUT = [('stocks', 42.0, 50.0), ('bonds', 48.0, 40.0)]


def test_plan_block_reads_the_steps_of_my_plan(monkeypatch):
    def steps(*a, **k):
        return [mp.Step('split', mp.CHECK, {'want': dict(WANT), 'band': 5.0, 'due': list(OUT), 'compared': True}),
                mp.Step('routine', mp.CHECK, {'crisis': 'stale', 'crisis_date': None})]
    monkeypatch.setattr(mp, 'read_steps', steps)
    block = briefing.plan_block('alex', 'database', 'EUR', '2026-03-10')
    assert block['saved'] and block['band'] == 5.0 and block['crisis'] == 'stale'
    assert block['due'][0] == {'cls': 'stocks', 'share': 42.0, 'target': 50.0}
    assert not block['far']                        # 8 points off is less than two band widths
    OUT.append(('commodities', 0.0, 10.0))
    try:
        assert briefing.plan_block('alex', 'database', 'EUR', '2026-03-10')['far']
    finally:
        OUT.pop()


def test_classes_text():
    assert briefing.plan_classes(_plan(OUT)['due'], LANG) == 'Aktien 42 % statt 50 %, Anleihen 48 % statt 40 %'


def test_push_line_only_when_the_rule_asks():
    assert briefing.plan_push_line(None, None, False, LANG) is None
    assert briefing.plan_push_line(_plan(OUT, saved=False), None, False, LANG) is None
    assert briefing.plan_push_line(_plan(), _plan(), False, LANG) is None
    first = briefing.plan_push_line(_plan(OUT), _plan(), False, LANG)
    assert first.startswith('Plan: außerhalb des Bands: Aktien 42 %')
    assert briefing.plan_push_line(_plan(OUT), _plan(OUT), False, LANG) is None      # daily: no repeat
    assert 'außerhalb' in briefing.plan_push_line(_plan(OUT), _plan(OUT), True, LANG)  # weekly: again
    assert briefing.plan_push_line(_plan(), _plan(OUT), False, LANG) == 'Plan: wieder im Band'


def test_crisis_plan_only_weekly():
    assert briefing.plan_push_line(_plan(crisis='todo'), None, False, LANG) is None
    assert briefing.plan_push_line(_plan(crisis='todo'), None, True, LANG) == \
        'Plan: Krisenplan noch nicht bestätigt'
    both = briefing.plan_push_line(_plan(OUT, crisis='stale'), None, True, LANG)
    assert '; Krisenplan neu bestätigen' in both


def test_push_contains_the_plan_line():
    rep = {'kind': 'weekly', 'date': '2026-03-13', 'payload': {'plan': _plan(OUT, crisis='todo')}}
    _, text = briefing.build_push(rep, LANG)
    assert 'Plan: außerhalb des Bands' in text and 'Krisenplan noch nicht bestätigt' in text


def test_page_block():
    from streamlit.testing.v1 import AppTest

    def app():
        from tradinglib import i18n, briefing_page as bp
        i18n.load_language('de')
        plan = {'saved': True, 'compared': True, 'band': 5.0, 'far': True, 'crisis': 'stale', 'crisis_date': None,
                'due': [{'cls': 'stocks', 'share': 30.0, 'target': 50.0}]}
        bp._plan(plan)
        bp._plan({**plan, 'due': [], 'crisis': 'done', 'crisis_date': '2026-03-01'})
        bp._plan(None)

    at = AppTest.from_function(app, default_timeout=60).run()
    assert not at.exception
    assert 'Aktien 30 % statt 50 %' in at.error[0].value          # far outside: red box
    assert at.info and 'neu bestätigen' in at.info[0].value
    assert at.success and any('01.03.2026' in c.value for c in at.caption)
    assert sum(m.value == '#### Dein Plan' for m in at.markdown) == 2


def test_texts_in_both_languages():
    keys = ['brief.plan_head', 'brief.plan_unsaved', 'brief.plan_due', 'brief.plan_in_band',
            'brief.plan_crisis_done', 'brief.plan_crisis_todo', 'brief.plan_crisis_stale', 'brief.push_plan',
            'brief.push_plan_band', 'brief.push_plan_back', 'brief.push_plan_crisis_todo',
            'brief.push_plan_crisis_stale']
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not [k for k in keys if k not in loc], lang


def test_export_shows_the_block():
    from tradinglib import briefing_export, i18n
    i18n.load_language('de')
    rep = {'kind': 'daily', 'date': '2026-03-13', 'created': '2026-03-13T07:00:00',
           'payload': {'plan': {**_plan(OUT), 'far': True}}}
    html = briefing_export.to_html(rep)
    assert '<h2>Dein Plan</h2>' in html and '🔴 Außerhalb des Bands' in html and 'Aktien 42 % statt 50 %' in html
    assert 'Dein Plan' not in briefing_export.to_html({**rep, 'payload': {}})
