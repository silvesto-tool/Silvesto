"""Crisis plan: band trigger, stages, reserve, confirmation and the page. All values invented."""
import json
import re
from pathlib import Path

import pandas as pd
import pytest

import tradinglib.crisis_plan as cp

ROOT = Path(__file__).resolve().parent.parent
WANT = {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}


@pytest.fixture(autouse=True)
def _own_db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))


def _pos(rows):
    return pd.DataFrame(rows, columns=['ticker', 'name', 'value', 'cls'])


def test_class_values_count_deposits_as_bonds_and_skip_other():
    pos = _pos([('A', 'Alpha', 50_000, 'stocks'), ('B', 'Bond', 20_000, 'bonds'),
                ('C', 'Coin', 3_000, 'other'), ('G', 'Gold', 10_000, 'commodities')])
    assert cp.class_values(pos, 20_000) == {'stocks': 50_000, 'bonds': 40_000, 'commodities': 10_000}
    assert cp.class_values(_pos([]), 0) == {'stocks': 0, 'bonds': 0, 'commodities': 0}


def test_band_trigger():
    vals = {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}
    # stock share falls below 45 % after 5/27.5 = 18.2 % (bonds pass 45 % only at 22.2 %)
    assert cp.band_trigger(vals, WANT, 5) == pytest.approx(100 * 5 / 27.5, abs=1e-6)
    assert cp.band_trigger({'stocks': 70.0, 'bonds': 30.0, 'commodities': 0.0}, WANT, 5) == 0.0
    assert cp.band_trigger({'stocks': 0.0, 'bonds': 90.0, 'commodities': 10.0}, WANT, 5) is None
    # a target without stocks never acts on a stock fall
    no_stocks = {'stocks': 0.0, 'bonds': 90.0, 'commodities': 10.0}
    assert cp.band_trigger({'stocks': 1.0, 'bonds': 89.0, 'commodities': 10.0}, no_stocks, 20) is None


def test_stage_moves_back_to_target():
    vals = {'stocks': 50_000.0, 'bonds': 40_000.0, 'commodities': 10_000.0}
    s = cp.stage(vals, WANT, 5, 20, depot_bonds=2_000)
    assert s['loss'] == pytest.approx(10_000) and s['loss_pct'] == pytest.approx(10)
    assert s['due'] and s['share']['stocks'] == pytest.approx(40_000 / 90_000 * 100)
    assert s['buy'] == pytest.approx(5_000)                      # 45 000 target - 40 000
    assert s['sell'] == pytest.approx({'bonds': 4_000, 'commodities': 1_000})
    assert s['from_deposits'] == pytest.approx(2_000)           # only 2 000 of the bonds are in the depot
    calm = cp.stage(vals, WANT, 5, 10)
    assert not calm['due'] and calm['buy'] == 0 and calm['sell'] == {}


def test_months_covered_and_build():
    assert cp.months_covered({'bonds': 24_000}, 1_000) == 24
    assert cp.months_covered({'bonds': 24_000}, 0) is None and cp.months_covered({'bonds': 1}, None) is None
    pos = _pos([('A', 'Alpha', 50_000, 'stocks'), ('B', 'Bond', 30_000, 'bonds'), ('G', 'Gold', 10_000, 'commodities')])
    plan = cp.build(pos, 10_000, WANT, 5, 500)
    assert plan['total'] == 100_000 and plan['months'] == 80 and len(plan['stages']) == len(cp.STAGES)
    assert plan['stages'][0]['from_deposits'] == 0                # 30 000 bonds in the depot are enough
    assert not plan['from_target']


def test_build_uses_the_target_when_outside_the_band_today():
    pos = _pos([('A', 'Alpha', 10_000, 'stocks')])
    plan = cp.build(pos, 90_000, WANT, 5, None)                   # 10 % stocks against a 50 % target
    assert plan['from_target'] and plan['share']['stocks'] == pytest.approx(10)
    assert plan['base'] == pytest.approx({'stocks': 50_000, 'bonds': 40_000, 'commodities': 10_000})
    assert plan['trigger'] == pytest.approx(100 * 5 / 27.5, abs=1e-6)
    assert plan['stages'][0]['from_deposits'] == pytest.approx(plan['stages'][0]['sell']['bonds'])


def test_status_and_confirmation_roundtrip():
    assert cp.status(None, WANT, 5) == cp.TODO
    assert cp.load('alex') is None
    cp.confirm('alex', WANT, 5, 'call Sam first')
    stored = cp.load('alex')
    assert stored['note'] == 'call Sam first' and cp.status(stored, WANT, 5) == cp.DONE
    assert cp.status(stored, {**WANT, 'stocks': 60.0, 'bonds': 30.0}, 5) == cp.STALE
    assert cp.status(stored, WANT, 7) == cp.STALE
    cp.save_note('alex', 'new note')
    assert cp.load('alex')['note'] == 'new note' and cp.load('alex')['confirmed'] == stored['confirmed']


def _app(monkeypatch, rows, cash=0.0):
    """Page with invented positions; patched through monkeypatch, so nothing leaks into other tests."""
    from streamlit.testing.v1 import AppTest
    import tradinglib.crisis_plan_page as page
    import tradinglib.depot_risk as dr
    monkeypatch.setattr(dr, 'cash_total', lambda user: cash)
    monkeypatch.setattr(page, '_positions', lambda *a: _pos(rows))
    code = ('import tradinglib.crisis_plan_page as p\n'
            'p.render("alex", "database", "EUR")\n')
    return AppTest.from_string(code, default_timeout=60).run()


def test_page_shows_stages_and_confirms(monkeypatch):
    at = _app(monkeypatch, [('A', 'Alpha', 50_000, 'stocks'), ('B', 'Bond', 30_000, 'bonds'),
                            ('G', 'Gold', 10_000, 'commodities')], cash=10_000.0)
    assert not at.exception
    assert len(at.dataframe) == 1 and len(at.dataframe[0].value) == len(cp.STAGES)
    assert any('🟡' in m.value for m in at.markdown)
    at.button[-2].click().run()                      # confirm (first submit button of the form)
    assert not at.exception and cp.load('alex')['confirmed']
    at.run()
    assert any('🟢' in m.value for m in at.markdown)


def test_page_without_anything(monkeypatch):
    at = _app(monkeypatch, [])
    assert not at.exception and at.info


def test_texts():
    src = (ROOT / 'tradinglib' / 'crisis_plan_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"""['"](crisis\.[a-z0-9_]+)['"]""", src))
    keys |= {f'crisis.rule_{i}' for i in range(1, 7)}
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(d), (lang, keys - set(d))
        assert not {k for k in d if k.startswith('crisis.')} - keys, lang
    for f in ('crisis_plan_page.html', 'crisis_plan_page_en.html'):
        assert (ROOT / 'HELP' / f).exists()
