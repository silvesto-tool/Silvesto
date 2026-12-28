"""My plan: step rules, reading the stored settings, page, texts and wiring. All values invented."""
import datetime as dt
import json
import re
from pathlib import Path

import pandas as pd
import pytest

import tradinglib.my_plan as mp

ROOT = Path(__file__).resolve().parent.parent
TODAY = dt.date(2026, 6, 17)


@pytest.fixture(autouse=True)
def _own_db(tmp_path, monkeypatch):
    """Settings are read from config.db: never the real one."""
    monkeypatch.setenv('TradingDB', str(tmp_path))


def _pos(rows):
    return pd.DataFrame(rows, columns=['ticker', 'name', 'value', 'cls'])


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------

def test_wealth_counts_depot_and_deposits():
    pos = _pos([('AAA', 'Alpha', 6000, 'stocks'), ('BBB', 'Bond', 2000, 'bonds'), ('ZZZ', 'Gone', 0, 'stocks')])
    s = mp.wealth_step(pos, 2000)
    assert s.state == mp.DONE
    assert s.facts['wealth'] == 10000 and s.facts['depot'] == 8000 and s.facts['positions'] == 2
    assert s.facts['shares'] == {'stocks': 60.0, 'bonds': 20.0, 'cash': 20.0}


def test_wealth_open_without_anything():
    assert mp.wealth_step(_pos([]), 0).state == mp.TODO
    assert mp.wealth_step(_pos([]), 500).state == mp.DONE      # deposits alone are a starting point


def test_risk_needs_a_saved_profile():
    assert mp.risk_step(None, 'balanced', 0.08, 45).state == mp.TODO
    assert mp.risk_step({'profile': 'dynamic'}, 'dynamic', 0.10, 60).state == mp.DONE


def test_split_states():
    want = {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}
    opt = {'band': 5, 'mode': 'fixed'}
    plan = pd.DataFrame({'share': [62.0, 30.0, 8.0], 'target': [50.0, 40.0, 10.0],
                         'gap': [12.0, -10.0, -2.0]}, index=['stocks', 'bonds', 'commodities'])
    assert mp.split_step(None, opt, want, plan, True, None).state == mp.TODO
    due = mp.split_step({'stocks': 50}, opt, want, plan, True, None)
    assert due.state == mp.CHECK and [c for c, *_ in due.facts['due']] == ['stocks', 'bonds']
    assert mp.split_step({'stocks': 50}, opt, want, plan, False, None).state == mp.DONE
    gap = mp.split_step({'stocks': 50}, opt, want, plan, False, {'expected': 25.0, 'nearest': 'balanced'})
    assert gap.state == mp.CHECK and not gap.facts['due']
    assert mp.split_step({'stocks': 50}, opt, want, None, False, None).facts['compared'] is False


def test_lifetime_needs_saved_inputs():
    assert mp.lifetime_step(None, 0).state == mp.TODO
    assert mp.lifetime_step({}, 2).state == mp.TODO
    assert mp.lifetime_step({'age': 60}, 1).state == mp.DONE


def test_routine_age_and_rule():
    arch = pd.DataFrame({'date': ['2026-06-15', '2026-06-01'], 'kind': ['daily', 'weekly']})
    assert mp.routine_step(None, 5, True, TODAY).state == mp.TODO
    fresh = mp.routine_step(arch, 5, True, TODAY)
    assert fresh.state == mp.DONE and fresh.facts['age'] == 2 and fresh.facts['count'] == 2
    assert mp.routine_step(arch, 5, False, TODAY).state == mp.CHECK            # no band = no crisis rule
    old = pd.DataFrame({'date': ['2026-05-01']})
    assert mp.routine_step(old, 5, True, TODAY).state == mp.CHECK
    # the crisis plan has to be confirmed for the current split
    assert mp.routine_step(arch, 5, True, TODAY, crisis='todo').state == mp.CHECK
    assert mp.routine_step(arch, 5, True, TODAY, crisis='stale').state == mp.CHECK
    done = mp.routine_step(arch, 5, True, TODAY, crisis='done', crisis_date='2026-06-10')
    assert done.state == mp.DONE and done.facts['crisis_date'] == '2026-06-10'


def test_lifetime_ignores_what_my_profile_writes():
    assert mp.lifetime_step({'tax': 'es', 'hh': 'couple'}, 0).state == mp.TODO
    assert mp.lifetime_step({'tax': 'es', 'spend': 2000}, 0).state == mp.DONE


def test_progress_and_verdict():
    steps = [mp.Step('wealth', mp.DONE), mp.Step('risk', mp.CHECK), mp.Step('split', mp.TODO),
             mp.Step('lifetime', mp.TODO), mp.Step('routine', mp.DONE)]
    assert mp.progress(steps) == (3, 'split')                    # open beats "to check"
    steps[2].state = steps[3].state = mp.DONE
    assert mp.progress(steps) == (5, 'risk') and mp.verdict(steps) == 'yellow'
    steps[1].state = mp.DONE
    assert mp.progress(steps) == (5, None) and mp.verdict(steps) == 'green'


# ---------------------------------------------------------------------------
# reading the stored settings
# ---------------------------------------------------------------------------

def test_read_steps_from_stored_settings(monkeypatch):
    from tradinglib import bond_mix, briefing, depot_risk, risk_profile
    stored = {'risk_profile': {'profile': 'balanced'},
              'asset_allocation': {'mode': 'fixed', 'stocks': 50, 'bonds': 40, 'commodities': 10, 'band': 5},
              'wd_banks': [{'bank': 'Bank A', 'amount': 1000}], 'wd_settings': {'age': 60}}
    monkeypatch.setattr(mp, '_config_value', lambda user, key: stored.get(key))
    monkeypatch.setattr(depot_risk, 'cash_total', lambda user: 1000.0)
    monkeypatch.setattr(risk_profile, 'settings', lambda user: {'profile': 'balanced'})
    monkeypatch.setattr(bond_mix, 'settings', lambda user, name='': {'target_vol': 0.08})
    monkeypatch.setattr(briefing, 'owner', lambda user, admin=None: user)
    monkeypatch.setattr(briefing, 'archive', lambda db, who: pd.DataFrame({'date': [dt.date.today().isoformat()]}))
    from tradinglib import crisis_plan
    monkeypatch.setattr(crisis_plan, 'load', lambda user: {
        'confirmed': '2026-06-01', 'target': {'stocks': 50, 'bonds': 40, 'commodities': 10}, 'band': 5})
    pos = _pos([('AAA', 'Alpha', 7000, 'stocks'), ('BBB', 'Bond', 2000, 'bonds'), ('CCC', 'Coin', 500, 'other')])
    steps = mp.read_steps('alex', positions=pos)
    assert [s.key for s in steps] == list(mp.STEPS)
    by = {s.key: s for s in steps}
    assert by['wealth'].facts['wealth'] == 10500 and by['wealth'].facts['sample']
    assert by['risk'].state == mp.DONE and by['risk'].facts['stocks'] == 45
    # other (crypto) is left out of the split
    assert by['split'].state == mp.CHECK and by['split'].facts['due'][0][0] == 'stocks'
    # deposits count as bonds: 7000 of 10000 in stocks, 3000 (2000 bond fund + 1000 deposits) in bonds
    assert by['split'].facts['deposits'] == 1000
    assert {c: round(share) for c, share, _ in by['split'].facts['due']} == {'stocks': 70, 'bonds': 30, 'commodities': 0}
    assert by['lifetime'].state == mp.DONE and by['lifetime'].facts['deposits'] == 1
    assert by['routine'].state == mp.DONE


def test_read_steps_tolerates_missing_everything(monkeypatch):
    from tradinglib import briefing, depot_risk
    monkeypatch.setattr(mp, '_config_value', lambda user, key: None)
    monkeypatch.setattr(depot_risk, 'cash_total', lambda user: 0.0)

    def broken(*a, **k):
        raise OSError('no db')
    monkeypatch.setattr(briefing, 'archive', broken)
    steps = mp.read_steps('alex', positions=_pos([]), is_admin=True)
    assert [s.state for s in steps] == [mp.TODO] * 5


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------

def _app(steps_code: str):
    from streamlit.testing.v1 import AppTest
    code = ('import pandas as pd\n'
            'import tradinglib.my_plan as mp\n'
            'import tradinglib.my_plan_page as p\n'
            'mp.read_positions = lambda *a: pd.DataFrame(columns=["ticker", "name", "value", "cls"])\n'
            'p._positions.clear()\n'
            f'mp.read_steps = lambda *a, **k: {steps_code}\n'
            'p.render("alex", "database", "EUR", is_admin=False)\n')
    return AppTest.from_string(code, default_timeout=60).run()


_OPEN = ("[mp.Step('wealth', mp.DONE, {'wealth': 10000.0, 'depot': 8000.0, 'cash': 2000.0, 'positions': 2, "
         "'shares': {'stocks': 60.0, 'bonds': 20.0, 'cash': 20.0}, 'sample': True}), "
         "mp.Step('risk', mp.TODO, {'profile': 'balanced', 'target_vol': 0.08, 'stocks': 45.0}), "
         "mp.Step('split', mp.TODO, {'want': {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}, 'band': 5.0, "
         "'mode': 'fixed', 'due': [], 'gap': None, 'compared': True}), "
         "mp.Step('lifetime', mp.TODO, {'deposits': 0}), "
         "mp.Step('routine', mp.TODO, {'band': 5.0, 'split_saved': False, 'last': None, 'age': None, 'count': 0})]")


def test_page_shows_progress_and_next_step():
    from tradinglib.i18n import t
    at = _app(_OPEN)
    assert not at.exception
    md = ' '.join(m.value for m in at.markdown)
    assert t('plan.head_open', done=1, total=5) in md
    assert t('plan.q_risk') in md and t('plan.next_badge') in md
    assert '10.000' in md or '10,000' in md
    assert any(c.value == t('plan.wealth_sample') for c in at.caption)
    primary = [b for b in at.button if b.proto.type == 'primary']
    assert [b.label for b in primary] == [t('nav.risk_profile')]


def test_button_switches_page():
    from tradinglib.i18n import t
    at = _app(_OPEN)
    next(b for b in at.button if b.label == t('nav.asset_allocation')).click().run()
    assert at.session_state['_nav_params'] == {'asset_allocation': 'true'}


def test_page_green_when_all_done():
    from tradinglib.i18n import t
    done = _OPEN.replace('mp.TODO', 'mp.DONE').replace("'split_saved': False, 'last': None, 'age': None",
                                                       "'split_saved': True, 'last': pd.Timestamp('2026-06-15').date(), 'age': 2")
    at = _app(done)
    assert not at.exception
    assert any(t('plan.head_green') in m.value for m in at.markdown)
    assert not [b for b in at.button if b.proto.type == 'primary']


# ---------------------------------------------------------------------------
# texts and wiring
# ---------------------------------------------------------------------------

def test_texts_and_wiring():
    src = (ROOT / 'tradinglib' / 'my_plan_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"""['"](plan\.[a-z0-9_]+)['"]""", src))
    keys |= {f'plan.q_{k}' for k in mp.STEPS} | {f'plan.why_{k}' for k in mp.STEPS}
    keys |= {'plan.head_green', 'plan.head_green_note', 'plan.risk_done', 'plan.risk_todo',
             'plan.lifetime_done', 'plan.lifetime_todo', 'plan.routine_crisis_stale', 'plan.routine_crisis_todo'}
    import tradinglib.my_plan_page as page
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(d), (lang, keys - set(d))
        assert not {k for k in d if k.startswith('plan.')} - keys, lang
        assert {'nav.my_plan', 'page.my_plan', 'error.load_my_plan', 'cfg.start_page_opt.my_plan'} <= set(d)
        assert set(page.NAV_LABELS.values()) <= set(d)
    assert set(page.NAV_LABELS) == set(mp.STEPS) == set(mp.ROUTES)
    from tradinglib import app_edition, navigation, system_config
    assert system_config.DEFAULT_SIDEBAR_ITEMS['my_plan']
    assert 'my_plan' in system_config.SIDEBAR_ITEM_LABEL_KEYS and 'my_plan' in navigation.ROUTE_KEYS
    assert app_edition.active_route({'my_plan': 'true'}) == 'my_plan'
    for route in mp.ROUTES.values():                       # every step leads to a known page
        assert set(route) <= navigation.ROUTE_KEYS
    for f in ('my_plan_page.html', 'my_plan_page_en.html'):
        assert (ROOT / 'HELP' / f).exists()
    analyzer = (ROOT / 'asset_analyzer.py').read_text(encoding='utf-8')
    assert "'my_plan':         {'my_plan': 'true'}" in analyzer and "elif parms.get('my_plan')" in analyzer
