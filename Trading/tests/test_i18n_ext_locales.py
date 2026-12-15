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


def test_public_texts_do_not_point_to_the_strategy_finder():
    """Texts shown without the extension must not name a page that is not there;
    the extension overrides the same keys with the version that does."""
    root = Path(__file__).resolve().parent.parent
    for lang in ('de', 'en'):
        base = json.loads((root / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        # cbt.to_strategy_finder*: button drawn only with the extension.
        shown = [k for k in base if k.startswith('cbt.') and not k.startswith('cbt.to_strategy_finder')]
        shown += ['cfg.sf_sidebar_width', 'cfg.sf_sidebar_width_help']
        assert not [k for k in shown if 'Strategy Finder' in base[k]], lang
        ext = root / 'tradinglib' / 'ext' / 'locales' / f'{lang}.json'
        if ext.exists():
            texts = json.loads(ext.read_text(encoding='utf-8'))
            for key in ('cbt.limits_md', 'cfg.sf_sidebar_width'):
                assert 'Strategy Finder' in texts[key], (lang, key)
