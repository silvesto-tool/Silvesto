"""The settings dialog offers the Strategy Finder's options only where that page exists."""
import pytest

pytest.importorskip('streamlit.testing.v1')
from streamlit.testing.v1 import AppTest


def _dialog(available):
    from tradinglib import ext_availability, system_config
    flags = ('STRATEGY_ENGINE_AVAILABLE', 'PAPER_TRADING_AVAILABLE')
    before = {f: getattr(ext_availability, f) for f in flags}
    for f in flags:
        setattr(ext_availability, f, available)
    try:
        system_config.SystemConfig(username='tester', is_admin=True).render()
    finally:
        for f, value in before.items():
            setattr(ext_availability, f, value)


@pytest.mark.parametrize('available', [True, False])
def test_builder_selection_follows_the_extension(tmp_path, monkeypatch, available):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    from tradinglib import i18n, system_config
    conf = system_config.SystemConfig(username='tester', bare_mode=True)
    conf.set_value('sf_builder', 'classic')
    conf.set_value('require_isin', True)
    conf.set_value('trailing_stop_enabled', True)
    conf.set_value('paper_position_guard', 'stop')

    at = AppTest.from_function(_dialog, args=(available,), default_timeout=120).run()

    assert not at.exception
    labels = [s.label for s in at.selectbox]
    for key in ('cfg.sf_builder', 'cfg.require_isin', 'cfg.trailing_stop_enabled',
                'cfg.paper_position_guard'):
        assert (i18n.t(key) in labels) is available, key
    # The stop-loss stays: the Pine strategy export reads it without the extension too.
    assert i18n.t('cfg.stop_loss_pct') in [n.label for n in at.number_input]
    # The width setting is general: SQL editor and file explorer use it as well.
    assert i18n.t('cfg.sf_sidebar_width') in [s.label for s in at.tabs[0].slider]
    # A hidden selection must not overwrite the stored choice.
    conf = system_config.SystemConfig(username='tester', bare_mode=True)
    assert conf.get_value('sf_builder') == 'classic'
    assert str(conf.get_value('require_isin')) == 'True'
    assert str(conf.get_value('trailing_stop_enabled')) == 'True'
    assert conf.get_value('paper_position_guard') == 'stop'
