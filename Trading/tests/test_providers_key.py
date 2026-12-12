"""Provider API key lookup: password field first, then the "User / API Key" field."""
from tradinglib.providers import key_from_creds
from tradinglib.admin import _mask_secret


def test_password_field_wins():
    assert key_from_creds({'user': 'u', 'password': 'pw'}) == 'pw'


def test_user_field_is_fallback():
    assert key_from_creds({'user': 'abc123', 'password': ''}) == 'abc123'
    assert key_from_creds({'user': ' abc123 ', 'password': None}) == 'abc123'


def test_missing_entry():
    assert key_from_creds(None) == ''
    assert key_from_creds({}) == ''


def test_mask_secret():
    assert _mask_secret('') == ''
    assert _mask_secret('short') == '••••'
    assert _mask_secret('abcdefghijkl') == '••••ijkl'
