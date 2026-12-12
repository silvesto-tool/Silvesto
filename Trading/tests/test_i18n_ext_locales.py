"""Extension texts are merged over the public locale files when tradinglib/ext/locales exists."""
import json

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
