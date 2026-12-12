"""User editor: admin flag, profile fields, guards and the config.yaml write."""
import json
import re
from pathlib import Path

import pytest
import yaml

from tradinglib import auth_config_io as aci
from tradinglib import user_admin as ua

ROOT = Path(__file__).resolve().parents[1]


def _config():
    return {
        'credentials': {'usernames': {
            'karl': {'email': 'karl@example.org', 'first_name': 'Karl', 'last_name': 'K',
                     'password': '$2b$12$hash-karl', 'admin': True, 'logged_in': True},
            'anna': {'email': 'anna@example.org', 'name': 'Anna Legacy',
                     'password': '$2b$12$hash-anna', 'failed_login_attempts': 2},
        }},
        'cookie': {'name': 'c', 'key': 'k', 'expiry_days': 30},
    }


def _file(tmp_path, config=None):
    path = tmp_path / 'config.yaml'
    path.write_text(yaml.dump(config or _config()), encoding='utf-8')
    return str(path)


def test_list_users_has_no_password_and_reads_legacy_name():
    rows = ua.list_users(_config())
    assert [r['username'] for r in rows] == ['anna', 'karl']
    assert all('password' not in r for r in rows)
    assert 'hash' not in json.dumps(rows)
    anna, karl = rows
    assert anna['name'] == 'Anna Legacy' and anna['admin'] is False and anna['failed_logins'] == 2
    assert karl['name'] == 'Karl K' and karl['admin'] is True and karl['logged_in'] is True


def test_grant_and_revoke_admin():
    cfg = _config()
    rec = ua.apply_change(cfg, 'anna', admin=True, acting_user='karl')
    assert rec['admin'] is True
    # karl may now lose admin rights through someone else, anna stays admin
    ua.apply_change(cfg, 'karl', admin=False, acting_user='anna')
    assert 'admin' not in cfg['credentials']['usernames']['karl']


def test_own_admin_and_last_admin_are_refused():
    cfg = _config()
    with pytest.raises(ua.UserAdminError) as own:
        ua.apply_change(cfg, 'karl', admin=False, acting_user='karl')
    assert own.value.code == 'own_admin'
    with pytest.raises(ua.UserAdminError) as last:
        ua.apply_change(cfg, 'karl', admin=False, acting_user='someone')
    assert last.value.code == 'last_admin'
    assert cfg['credentials']['usernames']['karl']['admin'] is True


def test_email_checks_and_unknown_user():
    cfg = _config()
    with pytest.raises(ua.UserAdminError) as bad:
        ua.apply_change(cfg, 'anna', email='no-at-sign')
    assert bad.value.code == 'bad_email'
    with pytest.raises(ua.UserAdminError) as taken:
        ua.apply_change(cfg, 'anna', email='KARL@example.org')
    assert taken.value.code == 'email_taken' and taken.value.kwargs == {'user': 'karl'}
    with pytest.raises(ua.UserAdminError) as unknown:
        ua.apply_change(cfg, 'bob', admin=True)
    assert unknown.value.code == 'unknown_user'


def test_update_user_writes_file_and_keeps_everything_else(tmp_path):
    path = _file(tmp_path)
    rec = ua.update_user(path, 'anna', acting_user='karl', admin=True,
                         first_name=' Anna ', last_name='Neu', email='anna@new.org')
    assert rec['admin'] is True and rec['first_name'] == 'Anna'
    cfg = aci.read_config(path)
    anna = cfg['credentials']['usernames']['anna']
    assert anna['password'] == '$2b$12$hash-anna'          # hash untouched
    assert anna['email'] == 'anna@new.org' and anna['last_name'] == 'Neu'
    assert cfg['credentials']['usernames']['karl']['password'] == '$2b$12$hash-karl'
    assert cfg['cookie'] == {'name': 'c', 'key': 'k', 'expiry_days': 30}
    assert [p.name for p in tmp_path.iterdir()] == ['config.yaml']


def test_refused_update_leaves_file_unchanged(tmp_path):
    path = _file(tmp_path)
    before = Path(path).read_bytes()
    with pytest.raises(ua.UserAdminError):
        ua.update_user(path, 'karl', acting_user='karl', admin=False)
    assert Path(path).read_bytes() == before


def test_sync_model_mirrors_written_record():
    class Model:
        credentials = _config()['credentials']

    class Ctrl:
        authentication_model = Model()

    class Auth:
        authentication_controller = Ctrl()

    auth = Auth()
    ua._sync_model(auth, 'anna', {'email': 'a@b.cd', 'admin': True})
    assert Model.credentials['usernames']['anna']['admin'] is True
    ua._sync_model(auth, 'karl', {'email': 'karl@example.org'})
    assert 'admin' not in Model.credentials['usernames']['karl']


def test_every_used_locale_key_exists_in_both_languages():
    src = (ROOT / 'tradinglib' / 'user_admin.py').read_text(encoding='utf-8')
    src += (ROOT / 'tradinglib' / 'admin.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\(\s*'(users\.[a-z_]+)'", src))
    keys |= {f'users.err_{code}' for code in
             ('unknown_user', 'bad_email', 'email_taken', 'own_admin', 'last_admin')}
    assert len(keys) > 30
    for lang in ('de', 'en'):
        table = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in table)
        assert not missing, (lang, missing)
