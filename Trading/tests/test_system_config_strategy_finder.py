"""The settings dialog offers the Strategy Finder's sidebar style only where that page exists."""
import pytest

pytest.importorskip('streamlit.testing.v1')
from streamlit.testing.v1 import AppTest


def _dialog(available):
    from tradinglib import ext_availability, system_config
    before = ext_availability.STRATEGY_ENGINE_AVAILABLE
    ext_availability.STRATEGY_ENGINE_AVAILABLE = available
    try:
        system_config.SystemConfig(username='tester', is_admin=True).render()
    finally:
        ext_availability.STRATEGY_ENGINE_AVAILABLE = before


@pytest.mark.parametrize('available', [True, False])
def test_builder_selection_follows_the_extension(tmp_path, monkeypatch, available):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    from tradinglib import i18n, system_config
    system_config.SystemConfig(username='tester', bare_mode=True).set_value('sf_builder', 'classic')

    at = AppTest.from_function(_dialog, args=(available,), default_timeout=120).run()

    assert not at.exception
    labels = [s.label for s in at.selectbox]
    assert (i18n.t('cfg.sf_builder') in labels) is available
    # The width setting stays: SQL editor and file explorer use it as well.
    assert i18n.t('cfg.sf_sidebar_width') in [s.label for s in at.slider]
    # A hidden selection must not overwrite the stored choice.
    stored = system_config.SystemConfig(username='tester', bare_mode=True).get_value('sf_builder')
    assert stored == 'classic'
