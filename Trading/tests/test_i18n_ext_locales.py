"""Extension texts are merged over the public locale files when tradinglib/ext/locales exists."""
import json
from pathlib import Path

from tradinglib import i18n


def test_extension_texts_are_merged(tmp_path, monkeypatch):
    base, ext = tmp_path / 'locales', tmp_path / 'ext'
    base.mkdir()
    ext.mkdir()
    (base / 'de.json').write_text(json.dumps({'a': 'A', 'b': 'B'}), encoding='utf-8')
    (ext / 'de.json').write_text(json.dumps({'x': 'X'}), encoding='utf-8')
    monkeypatch.setattr(i18n, '_locales_dir', lambda: base)
    monkeypatch.setattr(i18n, '_ext_locales_dir', lambda: ext)
    assert i18n._load('de') == {'a': 'A', 'b': 'B', 'x': 'X'}


def test_without_extension_only_public_texts(tmp_path, monkeypatch):
    base = tmp_path / 'locales'
    base.mkdir()
    (base / 'de.json').write_text(json.dumps({'a': 'A'}), encoding='utf-8')
    monkeypatch.setattr(i18n, '_locales_dir', lambda: base)
    monkeypatch.setattr(i18n, '_ext_locales_dir', lambda: tmp_path / 'missing')
    assert i18n._load('de') == {'a': 'A'}


# Public keys that may name the Strategy Finder: drawn only by the extension or
# behind ext_availability.STRATEGY_ENGINE_AVAILABLE.
ONLY_WITH_EXTENSION = {
    'nav.strategy_finder', 'cfg.sf_builder', 'fref.c.buySell', 'tp.set_strat_refs',
    'msx.ref_how', 'msx.not_transferred',
    'cbt.to_strategy_finder', 'cbt.to_strategy_finder_help', 'cbt.to_strategy_finder_done',
}


def test_public_texts_do_not_point_to_the_strategy_finder():
    """Texts shown without the extension must not name a page that is not there;
    the extension overrides the same keys with the version that does."""
    root = Path(__file__).resolve().parent.parent
    for lang in ('de', 'en'):
        base = json.loads((root / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        named = {k for k, v in base.items() if 'strategy finder' in str(v).lower()}
        assert named <= ONLY_WITH_EXTENSION, (lang, named - ONLY_WITH_EXTENSION)
        ext = root / 'tradinglib' / 'ext' / 'locales' / f'{lang}.json'
        if ext.exists():
            texts = json.loads(ext.read_text(encoding='utf-8'))
            for key in ('cbt.limits_md', 'cfg.sf_sidebar_width', 'cfg.signal_window_help',
                        'fps.integration_header', 'fps.integration_md', 'risk.expression',
                        'risk.sizing_help', 'admin.idx_follow_live'):
                assert 'Strategy Finder' in texts[key], (lang, key)
