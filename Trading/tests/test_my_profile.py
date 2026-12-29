"""My profile: menu level, snapshot, writers, the "calculated with" line and the page. All values invented."""
import json
import re
from pathlib import Path

import pytest

import tradinglib.my_profile as mf

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _own_db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))


def _cfg(user):
    from tradinglib.system_config import SystemConfig
    return SystemConfig(username=user)


def test_menu_default_keeps_existing_users_and_is_stored_once():
    assert mf.default_menu_mode(True, False) == mf.WORKSHOP
    assert mf.default_menu_mode(False, True) == mf.WORKSHOP
    assert mf.default_menu_mode(False, False) == mf.SIMPLE
    assert mf.menu_mode('alex') == mf.SIMPLE
    _cfg('alex').set_value('start_page', 'dashboard')          # a later start page does not flip it
    assert mf.menu_mode('alex') == mf.SIMPLE
    _cfg('sam').set_value('start_page', 'asset')
    assert mf.menu_mode('sam') == mf.WORKSHOP
    mf.save_menu_mode('sam', mf.SIMPLE)
    assert mf.menu_mode('sam') == mf.SIMPLE
    mf.save_menu_mode('sam', 'nonsense')
    assert mf.menu_mode('sam') == mf.SIMPLE


def test_simple_menu_items():
    from tradinglib import system_config
    assert mf.SIMPLE_ITEMS <= set(system_config.DEFAULT_SIDEBAR_ITEMS)
    assert mf.visible_in(mf.WORKSHOP, 'four_ps') and not mf.visible_in(mf.SIMPLE, 'four_ps')
    assert all(mf.visible_in(mf.SIMPLE, k) for k in ('my_plan', 'my_profile', 'crisis_plan', 'asset_allocation'))


def test_household_inputs_and_gap():
    wd = {'hh': 'couple', 'p0_age': 66, 'p1_age': 63, 'p0_pension': 1200, 'p1_pension': 800, 'spend': 3500}
    h = mf.household_inputs(wd)
    assert h == {'household': 'couple', 'ages': [66.0, 63.0], 'pensions': [1200.0, 800.0], 'spend': 3500.0}
    assert mf.monthly_gap(h) == 1500
    single = mf.household_inputs({'hh': 'single', 'p0_age': 70, 'p1_age': 60, 'spend': 1000, 'p0_pension': 1500})
    assert single['ages'] == [70.0] and mf.monthly_gap(single) == 0
    assert mf.monthly_gap(mf.household_inputs({})) is None


def test_writers_use_the_owning_pages_keys():
    from tradinglib import asset_allocation as al, risk_profile as rp, tax_trades as tx
    from tradinglib.my_plan import lifetime_step
    rp.save_settings('alex', {'profile': 'balanced', 'custom': {'stop_loss_pct': 9.0}, 'sizing': True})
    mf.save_profile('alex', 'balanced')
    assert rp.settings('alex')['custom'] == {'stop_loss_pct': 9.0}      # same preset: kept
    mf.save_profile('alex', 'dynamic')
    st_ = rp.settings('alex')
    assert st_['profile'] == 'dynamic' and st_['custom'] == {} and not st_['sizing']

    assert mf.save_split('alex', 60, 30, 20, 5) == 'sum'
    assert mf.save_split('alex', 60, 30, 10, 7) == ''
    assert al.settings('alex')['stocks'] == 60 and al.settings('alex')['band'] == 7

    _cfg('alex').set_value('wd_settings', {'spend': 2000, 'tax': 'de'})
    assert mf.save_tax('alex', 'es', 'couple', True, True) == {'tax': 'es', 'hh': 'couple'}
    setup = tx.setup_of('alex')
    assert setup['regime'] == 'es' and setup['persons'] == 2 and setup['joint']
    assert _cfg('alex').get_value('wd_settings')['spend'] == 2000         # the rest stays
    assert lifetime_step({'tax': 'es', 'hh': 'couple'}, 0).state == 'todo'


def test_snapshot_defaults():
    snap = mf.snapshot('nobody')
    assert not snap['profile_saved'] and not snap['split_saved'] and snap['cash'] == 0
    assert snap['household'] is None and snap['gap'] is None and snap['tax']['regime'] == 'de'


def test_basis_text():
    import tradinglib.my_profile_page as page
    snap = mf.snapshot('nobody')
    text = page.basis_text(snap, ('profile', 'split', 'tax', 'cash', 'household'), 'EUR')
    assert text.count(' · ') == 3                                   # no household line without one
    _cfg('kim').set_value('wd_banks', [{'bank': 'Bank A', 'amount': 5000}])
    _cfg('kim').set_value('wd_settings', {'hh': 'single', 'p0_age': 64})
    text = page.basis_text(mf.snapshot('kim'), ('cash', 'household'), 'EUR')
    assert '5' in text and '64' in text


def _app(user='alex'):
    from streamlit.testing.v1 import AppTest
    code = ('import tradinglib.my_profile_page as p\n'
            f'p.render({user!r}, "EUR", is_admin=False)\n')
    return AppTest.from_string(code, default_timeout=60).run()


def test_page_saves_menu_and_split():
    at = _app()
    assert not at.exception
    assert at.radio[-1].value == mf.SIMPLE
    at.radio[-1].set_value(mf.WORKSHOP)
    at.number_input[0].set_value(60)
    at.number_input[1].set_value(30)
    at.button[0].click().run()                       # the form's save button
    assert not at.exception
    from tradinglib import asset_allocation as al
    assert mf.menu_mode('alex') == mf.WORKSHOP and al.settings('alex')['stocks'] == 60
    assert at.success


def test_page_rejects_a_wrong_split():
    at = _app('sam')
    at.number_input[0].set_value(80)
    at.button[0].click().run()
    assert not at.exception and at.error


def test_texts_and_wiring():
    keys = set()
    for f in ('my_profile_page.py', 'crisis_plan_page.py', 'my_plan_page.py'):
        src = (ROOT / 'tradinglib' / f).read_text(encoding='utf-8')
        keys |= set(re.findall(r"""['"](prof\.[a-z0-9_]+)['"]""", src))
    analyzer = (ROOT / 'asset_analyzer.py').read_text(encoding='utf-8')
    keys |= set(re.findall(r"""['"](prof\.[a-z0-9_]+)['"]""", analyzer))
    keys |= {f'prof.menu_{m}' for m in mf.MENU_MODES} | {f'prof.menu_switch_{m}' for m in mf.MENU_MODES}
    keys |= {f'prof.basis_hh_{h}' for h in mf.HOUSEHOLDS}
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(d), (lang, keys - set(d))
        assert not {k for k in d if k.startswith('prof.')} - keys, lang
        for k in ('my_profile', 'crisis_plan'):
            assert {f'nav.{k}', f'page.{k}', f'error.load_{k}', f'cfg.start_page_opt.{k}'} <= set(d)
        assert {f'wd.tax.{k}' for k in mf.TAX_KEYS} <= set(d)
    from tradinglib import app_edition, navigation, system_config
    for k in ('my_profile', 'crisis_plan'):
        assert system_config.DEFAULT_SIDEBAR_ITEMS[k] and k in system_config.SIDEBAR_ITEM_LABEL_KEYS
        assert k in navigation.ROUTE_KEYS and app_edition.active_route({k: 'true'}) == k
        assert f"elif parms.get('{k}')" in analyzer
        for f in (f'{k}_page.html', f'{k}_page_en.html'):
            assert (ROOT / 'HELP' / f).exists()
    assert 'visible_in(_mf.SIMPLE, page.key)' in analyzer


def test_nav_items_follow_the_menu_level():
    import asset_analyzer as aa
    from tradinglib import navigation as nav

    def keys(user, admin):
        app = aa.TradingApp.__new__(aa.TradingApp)
        app.username, app.is_admin = user, admin
        vis, hid = app._nav_items()
        return [p.key for p in vis], {p.key for p in hid}, [p for p in vis if p.section == nav.ADMIN]

    vis, hid, admin_pages = keys('alex', False)                   # new user: simple
    assert set(vis) <= mf.SIMPLE_ITEMS and {'my_plan', 'my_profile', 'crisis_plan'} <= set(vis)
    assert 'four_ps' in hid and not admin_pages                   # hidden, but still routable
    mf.save_menu_mode('alex', mf.WORKSHOP)
    assert 'four_ps' in keys('alex', False)[0]
    vis, _, admin_pages = keys('root', True)                       # admins keep everything ...
    assert 'four_ps' in vis and admin_pages
    mf.save_menu_mode('root', mf.SIMPLE)
    vis, _, admin_pages = keys('root', True)                       # ... and the admin pages in simple mode
    assert 'four_ps' not in vis and admin_pages


_TOOLBAR_APP = '''
import asset_analyzer as aa
from tradinglib.system_config import SystemConfig
app = aa.TradingApp.__new__(aa.TradingApp)
app.username, app.is_admin = {user!r}, False
app.sys_config = SystemConfig(username={user!r})
app._render_toolbar({{'my_plan': 'true'}})
'''


def test_simple_menu_offers_all_pages_in_the_toolbar(tmp_path):
    from streamlit.testing.v1 import AppTest
    script = tmp_path / 'toolbar.py'
    script.write_text(_TOOLBAR_APP.format(user='alex'), encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60)
    at.run()
    assert not at.exception
    btn = [b for b in at.button if b.key == '_nav_all_pages']
    assert btn                                                     # new user: simple menu
    btn[0].click().run()
    assert mf.menu_mode('alex') == mf.WORKSHOP
    assert not [b for b in at.button if b.key == '_nav_all_pages']
