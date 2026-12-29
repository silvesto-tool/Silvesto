"""The setup wizard (first_run.py) speaks the language chosen at its top."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_APP = '''
import streamlit as st
from tradinglib import first_run
if first_run.maybe_show_setup():
    st.stop()
st.write("APP")
'''


def test_every_setup_key_exists_in_both_languages():
    src = (ROOT / 'tradinglib' / 'first_run.py').read_text(encoding='utf-8')
    keys = set(re.findall(r'"(setup\.\w+)"', src))
    assert len(keys) > 25
    for lang in ('de', 'en'):
        texts = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert keys <= set(texts), (lang, sorted(keys - set(texts)))


def test_no_german_left_in_the_module():
    src = (ROOT / 'tradinglib' / 'first_run.py').read_text(encoding='utf-8')
    assert not re.search(r'[äöüÄÖÜß]', src)


def _run(tmp_path, monkeypatch, lang=None):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))      # no yf_tickers.db -> wizard
    app = tmp_path / 'app.py'
    app.write_text(_APP, encoding='utf-8')
    at = AppTest.from_file(str(app), default_timeout=60)
    if lang:
        at.session_state['_i18n_lang'] = lang
    at.run()
    assert not at.exception
    return at


@pytest.mark.parametrize('lang, title, button', [
    ('de', 'Willkommen bei Silvesto', '▶ Einrichtung starten'),
    ('en', 'Welcome to Silvesto', '▶ Start setup'),
])
def test_wizard_in_both_languages(lang, title, button, tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch, lang)
    assert title in at.title[0].value
    start = [b for b in at.button if b.label == button]
    assert start and start[0].disabled                  # disclaimer not accepted yet
    assert not any(m.value == 'APP' for m in at.markdown)


def test_language_switch_and_accept(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch, 'en')
    at.radio(key='_setup_lang').set_value('de').run()
    assert 'Willkommen' in at.title[0].value
    assert at.session_state['_i18n_lang'] == 'de'        # kept for the app after setup
    at.checkbox(key='_disclaimer_accepted').check().run()
    assert not [b for b in at.button if b.label == '▶ Einrichtung starten'][0].disabled
