"""❓ opens the help of the page on screen (help_text.help_for / locate)."""
import re
from pathlib import Path

import pytest

from tradinglib import app_edition, help_text

ROOT = Path(__file__).resolve().parent.parent


def _router_params() -> list[str]:
    """Route parameters in the order of the router in asset_analyzer.render."""
    src = (ROOT / 'asset_analyzer.py').read_text(encoding='utf-8')
    body = src[src.index("parms.get('admin'):"):src.index("elif parms.get('dashboard') or not parms")]
    return ['admin'] + re.findall(r"elif (?:\w+ and )?parms\.get\('(\w+)'\)", body)


def test_every_page_of_the_router_is_mapped_in_its_order():
    keys = [k for k, _ in help_text.ROUTE_HELP]
    router = _router_params()
    missing = [p for p in router if p not in keys]
    assert not missing, f'route without an entry in help_text.ROUTE_HELP: {missing}'
    assert [k for k in keys if k in router] == router
    assert set(app_edition._ROUTE_PARAMS) <= set(keys)


def test_mapped_pages_are_in_the_dialog():
    specials = {'edge', 'summary'}
    modules = {m for _, m in help_text.ROUTE_HELP if m and m not in specials}
    modules |= set(help_text.EDGE_CARD_HELP.values()) | {'regime_flow_page', 'main_page', 'banner_page', 'all_assets'}
    for module in sorted(modules):
        if not help_text.help_exists(module):
            continue                   # page of an extension that is not installed
        assert help_text.locate(module) != (None, None), module


@pytest.mark.parametrize('parms, card, expected', [
    ({}, None, 'banner_page'),
    ({'dashboard': 'true'}, None, 'banner_page'),
    ({'symbol': 'AAPL'}, None, 'main_page'),
    ({'marketmap': 'true'}, None, 'market_map'),
    ({'withdrawal': 'true'}, None, 'withdrawal_simulation'),
    ({'edge': 'true', 'card': 'cot'}, None, 'cot_page'),
    ({'edge': 'true', 'card': 'cot'}, 'macro', 'macro_page'),      # the session wins, as on the page
    ({'cot': 'true'}, None, help_text.EDGE_CARD_HELP['overview']),
    ({'summary': 'true', 'tab': 'flow'}, None, 'regime_flow_page'),
    ({'summary': 'true'}, None, None),
    ({'performance': 'true', 'tab': 'all_assets'}, None, 'all_assets'),
    ({'performance': 'true'}, None, 'performance_details'),
    ({'briefing': 'true'}, None, None),
    ({'admin': 'true', 'tab': 'x'}, None, 'admin'),
    ({'admin': 'true', 'section': 'system'}, None, 'admin'),
    ({'admin': 'true', 'section': 'scheduler'}, None, 'admin_scheduler'),
])
def test_help_for(parms, card, expected, monkeypatch):
    from tradinglib import edge_scores_page
    monkeypatch.setattr(edge_scores_page, 'DEFAULT_CARD', 'overview')
    assert help_text.help_for(parms, card) == expected


def test_locate():
    assert help_text.locate('market_map') == ('Hauptansichten', 'Market Map')
    assert help_text.locate('admin') == ('Administration', 'Übersicht')
    assert help_text.locate('admin_scheduler') == ('Administration', 'Scheduler')
    assert help_text.locate('glossary') == ('📖 Börsenlexikon', None)
    assert help_text.locate(None) == (None, None)
    assert help_text.locate('no_such_page') == (None, None)
    scalable = [('F', help_text.SCALABLE_FEATURES)]
    assert help_text.locate('market_map', scalable) == ('F', 'Market Map')
    assert help_text.locate('four_ps_page', scalable) == (None, None)


_APP = '''
from tradinglib import i18n, system_config
i18n.load_language({lang!r})
system_config.SystemConfig(username='admin').render_help({module!r})
'''


@pytest.mark.parametrize('module', ['market_map', 'admin', None, 'no_such_page'])
def test_dialog_opens_on_the_page(module, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    app = tmp_path / 'app.py'
    app.write_text(_APP.format(module=module, lang='en'), encoding='utf-8')
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    assert not at.exception
    assert len(at.tabs) > 8


@pytest.mark.parametrize('lang, expected', [
    ('de', ['Hauptansichten', 'Market Map']),
    ('en', ['Main views', 'Market Map']),
])
def test_dialog_preselects_tab_and_page(lang, expected, tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    calls, real = [], st.tabs

    def tabs(labels, **kw):
        calls.append((list(labels)[0], kw.get('default')))
        return real(labels, **kw)

    monkeypatch.setattr(st, 'tabs', tabs)
    app = tmp_path / 'app.py'
    app.write_text(_APP.format(module='market_map', lang=lang), encoding='utf-8')
    AppTest.from_file(str(app), default_timeout=60).run()
    defaults = [d for _, d in calls if d]
    assert defaults == expected


def test_scalable_dialog_opens_on_the_feature_page(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(app_edition, 'IS_SCALABLE', True)
    calls, real = [], st.tabs

    def tabs(labels, **kw):
        calls.append(kw.get('default'))
        return real(labels, **kw)

    monkeypatch.setattr(st, 'tabs', tabs)
    app = tmp_path / 'app.py'
    app.write_text(_APP.format(module='market_map', lang='en'), encoding='utf-8')
    AppTest.from_file(str(app), default_timeout=60).run()
    assert [d for d in calls if d] == ['📊 Funktionen / Features', 'Market Map']


def test_every_help_label_has_a_text_in_both_languages():
    import json
    keys = set()
    for label, pages in help_text.HELP_TABS:
        if isinstance(pages, list):
            keys.add(f"help.group.{help_text._GROUP_IDS[label]}")
            keys.update(f"help.page.{m}" for _, m in pages)
        elif isinstance(pages, str):
            keys.add(f"help.page.{pages}")
    for lang in ('de', 'en'):
        texts = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert keys <= set(texts), (lang, sorted(keys - set(texts)))


def test_german_labels_stay_as_they_were():
    """The German texts are the ids in HELP_TABS (only the legal tab drops its English half)."""
    from tradinglib import i18n
    i18n.load_language('de')
    try:
        for label, pages in help_text.HELP_TABS:
            if pages is None or pages == 'third_party_terms':
                continue
            assert help_text.display_label(label, pages) == label
            if isinstance(pages, list):
                for page_label, module in pages:
                    assert help_text.display_label(page_label, module) == page_label
    finally:
        i18n.load_language('en')


def test_toolbar_gets_the_resolved_route():
    """The route lives in the URL path (st.navigation), ?… holds only the extras:
    the ❓ must look at the params the router resolved, not at st.query_params."""
    src = (ROOT / 'asset_analyzer.py').read_text(encoding='utf-8')
    assert 'self._render_toolbar(parms)' in src
    assert help_text.help_for({'my_plan': 'true'}) == 'my_plan_page'
    assert help_text.help_for({'asset': 'true', 'symbol': 'SAP.DE'}) == 'main_page'


def test_cli_labels_take_the_script_name_from_the_id():
    """Locale files hold the name only (no unexported script names in public texts)."""
    import json
    from tradinglib import i18n
    texts = json.loads((ROOT / 'locales' / 'en.json').read_text(encoding='utf-8'))
    assert not any(k.startswith('help.page.') and v.endswith('.py)') for k, v in texts.items())
    i18n.load_language('en')
    assert help_text.display_label('Trading-Agent (run_agent.py)', 'run_agent') == 'Trading agent (run_agent.py)'
