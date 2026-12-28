"""The verdict box at the top of the simple-menu pages (invented numbers only)."""
import datetime as dt
import json
import re
from pathlib import Path

import pytest

from tradinglib import i18n
from tradinglib import my_plan as mp
from tradinglib import page_verdict as pv

ROOT = Path(__file__).resolve().parents[1]
WANT = {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}


@pytest.fixture(autouse=True)
def _german(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    i18n.load_language('de')
    yield


def _split(state='done', due=(), gap=None, compared=True, band=5.0):
    return mp.Step('split', state, {'want': dict(WANT), 'band': band, 'mode': 'fixed', 'due': list(due),
                                    'gap': gap, 'compared': compared})


def _risk(state='done', profile='balanced'):
    return mp.Step('risk', state, {'profile': profile, 'target_vol': 0.08, 'stocks': 45.0})


def _routine(last=None, age=None, crisis='done'):
    return mp.Step('routine', mp.DONE, {'band': 5.0, 'split_saved': True, 'last': last, 'age': age,
                                        'count': 1 if last else 0, 'crisis': crisis, 'crisis_date': None})


def test_worst():
    assert pv.worst([pv.GREEN, pv.YELLOW]) == pv.YELLOW
    assert pv.worst([pv.NONE, pv.RED, pv.GREEN]) == pv.RED
    assert pv.worst([]) == pv.NONE


def test_allocation_colours():
    assert pv.allocation(_split('todo')).color == pv.YELLOW
    assert pv.allocation(_split(compared=False)).color == pv.NONE
    assert pv.allocation(_split()).color == pv.GREEN
    v = pv.allocation(_split(due=[('stocks', 43.0, 50.0), ('bonds', 47.0, 40.0)]))
    assert v.color == pv.YELLOW and '43 % statt 50 %' in v.head
    assert v.notes and v.notes[0][1] == 'crisis_plan'          # the crisis rule is a hint, not a step
    assert pv.allocation(_split(due=[('stocks', 40.0, 50.0)])).color == pv.RED   # 2 band widths away
    gap = pv.allocation(_split(gap={'expected': 70.0, 'nearest': 'dynamic'}))
    assert gap.color == pv.YELLOW and gap.steps[0][1] == 'risk_profile'


def test_risk_colours():
    assert pv.risk(_risk('todo'), _split()).color == pv.YELLOW
    v = pv.risk(_risk(), _split('todo'))
    assert v.color == pv.GREEN and v.steps[0][1] == 'asset_allocation'
    v = pv.risk(_risk(), _split(gap={'expected': 70.0, 'nearest': 'dynamic'}))
    assert v.color == pv.YELLOW and '70 %' in v.head
    assert pv.risk(_risk(), _split()).color == pv.GREEN


def test_lifetime_against_own_limit():
    assert pv.lifetime(None, 0.05).color == pv.NONE
    assert pv.lifetime(0.05, 0.05).color == pv.GREEN               # at the limit is still inside
    assert pv.lifetime(0.07, 0.05).color == pv.YELLOW
    assert pv.lifetime(0.12, 0.05).color == pv.RED
    v = pv.lifetime(0.031, 0.05, 'Heute')
    assert 'Heute' in v.head and '3,1 %' in v.head and '5 %' in v.head


def test_routine_lists_what_is_due():
    today = dt.date(2026, 3, 10)
    ok = pv.routine(_routine(last=today, age=0), _split())
    assert ok.color == pv.GREEN and not ok.notes
    v = pv.routine(_routine(last=today - dt.timedelta(days=20), age=20, crisis='stale'),
                   _split(due=[('stocks', 40.0, 50.0)]))
    assert v.color == pv.RED and len(v.notes) == 3
    assert [page for _, page in v.notes] == ['asset_allocation', 'crisis_plan', None]
    none = pv.routine(_routine(crisis='todo'), _split('todo'))
    assert none.color == pv.YELLOW and len(none.notes) == 2     # no plan, no briefing; split not judged


def test_review_colours():
    assert pv.review(0, 0, 0).color == pv.GREEN
    assert pv.review(0, 3, 0).color == pv.YELLOW
    assert pv.review(0, 0, 2).color == pv.YELLOW
    v = pv.review(2, 3, 1)
    assert v.color == pv.RED and len(v.steps) == 1 and len(v.notes) == 2


def test_render_draws_head_steps_and_buttons():
    from streamlit.testing.v1 import AppTest

    def app():
        from tradinglib import i18n as i, page_verdict as p
        i.load_language('de')
        p.render(p.Verdict(p.RED, 'Kopf', [('Tun', None)], [('Hinweis', 'crisis_plan')]), 'x')

    at = AppTest.from_function(app, default_timeout=60).run()
    assert not at.exception
    texts = [m.value for m in at.markdown]
    assert texts[0] == '#### 🔴 Kopf' and texts[1] == '- Hinweis' and texts[2].endswith('Tun')
    assert len(at.button) == 1
    at.button[0].click().run()
    assert at.session_state['_nav_params'] == {'crisis_plan': 'true'}


def test_pages_draw_the_verdict():
    for name in ('asset_allocation_page', 'risk_profile_page', 'withdrawal_simulation_page',
                 'portfolio_review_page', 'briefing_page'):
        src = (ROOT / 'tradinglib' / f'{name}.py').read_text(encoding='utf-8')
        assert 'page_verdict' in src and 'pv.render(' in src, name


def test_texts_exist_in_both_languages():
    src = (ROOT / 'tradinglib' / 'page_verdict.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\('(verdict\.[a-z_]+)'", src))
    keys |= {f'verdict.split_due_{c}' for c in ('yellow', 'red')}
    keys |= {f'verdict.routine_crisis_{c}' for c in ('todo', 'stale')}
    keys |= set(pv.NAV.values())
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in loc)
        assert not missing, (lang, missing)
    unused = {k for k in json.loads((ROOT / 'locales' / 'de.json').read_text(encoding='utf-8'))
              if k.startswith('verdict.')} - keys
    assert not unused
