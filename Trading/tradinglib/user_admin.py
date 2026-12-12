"""User editor for the admin area (Admin -> System -> Users).

The app's user accounts live in config.yaml under ``credentials.usernames``
(streamlit-authenticator). Admin rights are a plain ``admin: true`` flag on
the user record, read on every rerun in asset_analyzer. Before this module the
flag could only be set by editing the file by hand.

All writes go through tradinglib.auth_config_io under its process-wide lock,
as read-modify-write of the file on disk: the authenticator rewrites the
whole credentials mapping on every cookie login, so a write based on a stale
in-memory copy could silently undo another change. After the write the live
authenticator model of the current session is synced as well.

Password hashes are never shown or returned by the listing helpers.
"""
from __future__ import annotations

import logging
import os
import re

import pandas as pd
import streamlit as st

from tradinglib import auth_config_io as aci
from tradinglib import tools
from tradinglib.i18n import t
from tradinglib.tools import open_db

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class UserAdminError(ValueError):
    """A user change that is refused; ``code`` is an i18n key suffix."""

    def __init__(self, code: str, **kwargs):
        super().__init__(code)
        self.code = code
        self.kwargs = kwargs


# ── Pure helpers (tested) ─────────────────────────────────────────────────────

def _usernames(config: dict) -> dict:
    return ((config or {}).get('credentials') or {}).get('usernames') or {}


def display_name(record: dict) -> str:
    """Full name as the authenticator shows it (first + last, else legacy 'name')."""
    name = f"{record.get('first_name') or ''} {record.get('last_name') or ''}".strip()
    return name or (record.get('name') or '')


def list_users(config: dict) -> list[dict]:
    """One row per user, without password data, sorted by username."""
    rows = []
    for username, rec in sorted(_usernames(config).items()):
        rec = rec or {}
        rows.append({
            'username': username,
            'name': display_name(rec),
            'email': rec.get('email') or '',
            'admin': bool(rec.get('admin', False)),
            'logged_in': bool(rec.get('logged_in', False)),
            'failed_logins': int(rec.get('failed_login_attempts') or 0),
        })
    return rows


def check_change(config: dict, username: str, *, email: str | None = None,
                 admin: bool | None = None, acting_user: str | None = None) -> None:
    """Raise UserAdminError if the change must not be made."""
    users = _usernames(config)
    if username not in users:
        raise UserAdminError('unknown_user', user=username)
    if email is not None:
        email = email.strip()
        if not _EMAIL_RE.match(email):
            raise UserAdminError('bad_email')
        for other, rec in users.items():
            if other != username and (rec or {}).get('email', '').strip().lower() == email.lower():
                raise UserAdminError('email_taken', user=other)
    if admin is False and bool((users[username] or {}).get('admin', False)):
        if acting_user and username == acting_user:
            # Taking away one's own rights ends in a locked-out admin page.
            raise UserAdminError('own_admin')
        others = [u for u, rec in users.items() if u != username and (rec or {}).get('admin')]
        if not others:
            raise UserAdminError('last_admin')


def apply_change(config: dict, username: str, *, first_name: str | None = None,
                 last_name: str | None = None, email: str | None = None,
                 admin: bool | None = None, acting_user: str | None = None) -> dict:
    """Validate and apply the change to *config* in place; return the new record."""
    check_change(config, username, email=email, admin=admin, acting_user=acting_user)
    rec = _usernames(config)[username]
    if first_name is not None:
        rec['first_name'] = first_name.strip()
    if last_name is not None:
        rec['last_name'] = last_name.strip()
    if email is not None:
        rec['email'] = email.strip()
    if admin is not None:
        if admin:
            rec['admin'] = True
        else:
            rec.pop('admin', None)
    return rec


def update_user(path: str, username: str, acting_user: str | None = None, **changes) -> dict:
    """Read config.yaml, apply *changes* to one user and write it back atomically."""
    with aci._LOCK:
        config = aci.read_config(path)
        rec = apply_change(config, username, acting_user=acting_user, **changes)
        aci.write_config(path, config)
    logger.info("user_admin: %s changed user %s: %s", acting_user or '?', username,
                sorted(changes))
    return dict(rec)


# ── Streamlit UI ──────────────────────────────────────────────────────────────

def _model(authenticator):
    try:
        return authenticator.authentication_controller.authentication_model
    except AttributeError:
        return None


def _config_path(authenticator) -> str | None:
    model = _model(authenticator)
    path = getattr(model, 'path', None) if model else None
    return path or tools.Tools().get_path('', 'config.yaml')


def _sync_model(authenticator, username: str, record: dict) -> None:
    """Mirror a written record into this session's authenticator model."""
    model = _model(authenticator)
    creds = getattr(model, 'credentials', None) if model else None
    if creds and username in creds.get('usernames', {}):
        creds['usernames'][username].update(record)
        if 'admin' not in record:
            creds['usernames'][username].pop('admin', None)


def _error_text(err: UserAdminError) -> str:
    return t(f'users.err_{err.code}', **err.kwargs)


def render(authenticator, acting_user: str, db_path: str = 'database', spin=None) -> None:
    """The Users area: overview plus one tab per action."""
    flash = st.session_state.pop('_users_flash', None)
    if flash:
        st.success(flash)
    path = _config_path(authenticator)
    try:
        config = aci.read_config(path)
    except Exception as exc:
        logger.exception("user_admin: config.yaml not readable")
        st.error(t('users.err_read', err=exc))
        return

    rows = list_users(config)
    if rows:
        st.dataframe(
            pd.DataFrame(rows).rename(columns={
                'username': t('users.col_username'), 'name': t('users.col_name'),
                'email': t('users.col_email'), 'admin': t('users.col_admin'),
                'logged_in': t('users.col_logged_in'),
                'failed_logins': t('users.col_failed')}),
            hide_index=True, use_container_width=True)
    else:
        st.info(t('users.none'))

    tab_edit, tab_new, tab_pw, tab_copy = st.tabs([
        t('users.tab_edit'), t('users.tab_new'), t('users.tab_password'), t('users.tab_copy')])
    with tab_edit:
        _render_edit(authenticator, acting_user, path, config)
    with tab_new:
        _render_register(authenticator)
    with tab_pw:
        _render_password(authenticator)
    with tab_copy:
        _render_copy_config(db_path)
    if spin is not None:
        spin.empty()


def _render_edit(authenticator, acting_user: str, path: str, config: dict) -> None:
    users = _usernames(config)
    if not users:
        st.info(t('users.none'))
        return
    names = sorted(users)
    default = names.index(acting_user) if acting_user in names else 0
    user = st.selectbox(t('users.col_username'), names, index=default, key='users_edit_user')
    rec = users[user] or {}
    # Widget keys carry the username so switching users shows that user's values.
    c1, c2 = st.columns(2)
    first = c1.text_input(t('users.first_name'),
                          value=rec.get('first_name') or rec.get('name') or '',
                          key=f'users_first_{user}')
    last = c2.text_input(t('users.last_name'), value=rec.get('last_name') or '',
                         key=f'users_last_{user}')
    email = st.text_input(t('users.col_email'), value=rec.get('email') or '',
                          key=f'users_email_{user}')
    own = user == acting_user
    admin = st.toggle(t('users.admin_toggle'), value=bool(rec.get('admin', False)),
                      key=f'users_admin_{user}', disabled=own,
                      help=t('users.admin_own_hint') if own else t('users.admin_hint'))
    if st.button(t('users.save'), type='primary', key='users_save_btn'):
        changes = {}
        if first != (rec.get('first_name') or rec.get('name') or ''):
            changes['first_name'] = first
        if last != (rec.get('last_name') or ''):
            changes['last_name'] = last
        if email.strip() != (rec.get('email') or ''):
            changes['email'] = email
        if not own and admin != bool(rec.get('admin', False)):
            changes['admin'] = admin
        if not changes:
            st.info(t('users.no_change'))
            return
        try:
            new_rec = update_user(path, user, acting_user=acting_user, **changes)
        except UserAdminError as err:
            st.error(_error_text(err))
            return
        except Exception as exc:
            logger.exception("user_admin: saving %s failed", user)
            st.error(t('users.err_write', err=exc))
            return
        _sync_model(authenticator, user, new_rec)
        st.session_state['_users_flash'] = t('users.saved', user=user)
        st.rerun()


def _render_register(authenticator) -> None:
    if authenticator is None:
        st.info(t('users.no_authenticator'))
        return
    st.caption(t('users.new_hint'))
    try:
        email, username, name = authenticator.register_user(location='main', captcha=False)
        if email:
            st.success(t('users.registered', user=username, name=name, email=email))
    except Exception as exc:
        logger.exception("User registration failed")
        st.error(exc)


def _render_password(authenticator) -> None:
    from streamlit_authenticator import utilities as sa_utilities

    model = _model(authenticator)
    if model is None:
        st.info(t('users.no_authenticator'))
        return
    try:
        usernames = list((model.credentials or {}).get('usernames', {}).keys())
        if not usernames:
            st.info(t('users.none'))
            return
        user = st.selectbox(t('users.col_username'), usernames, key='admin_reset_pw_user')
        manual = st.text_input(t('users.pw_manual'), type='password',
                               key='admin_reset_pw_manual', help=t('users.pw_rules'))
        if st.button(t('users.pw_reset_btn'), key='admin_reset_pw_btn'):
            if manual:
                if not sa_utilities.Validator().validate_password(manual):
                    st.error(t('users.pw_invalid'))
                else:
                    model.credentials['usernames'][user]['password'] = \
                        sa_utilities.Hasher.hash(manual)
                    if model.path:
                        sa_utilities.Helpers.update_config_file(
                            model.path, 'credentials', model.credentials)
                    st.success(t('users.pw_set', user=user))
            else:
                u, _email, new_pw = authenticator.authentication_controller.forgot_password(
                    user, captcha=False)
                if u:
                    st.success(t('users.pw_generated', user=u, pw=new_pw))
                    st.caption(t('users.pw_copy_now'))
                else:
                    st.warning(t('users.err_unknown_user', user=user))
    except Exception as exc:
        logger.exception("Password reset failed")
        st.error(exc)


def _render_copy_config(db_path: str) -> None:
    """Copy per-user app settings (config.db keys '<user>:<key>') to another user."""
    cfg_db = tools.Tools().get_path(path=db_path, file_name='config.db')
    if not os.path.exists(cfg_db):
        st.info(t('users.copy_no_db'))
        return
    try:
        with open_db(cfg_db, readonly=True) as cc:
            all_rows = cc.execute("SELECT key, value FROM config ORDER BY key").fetchall()
    except Exception as exc:
        st.error(t('users.copy_read_err', err=exc))
        return
    if not all_rows:
        st.info(t('users.copy_empty'))
        return

    user_list = sorted({rk.split(':', 1)[0] for rk, _ in all_rows})

    def label(u: str) -> str:
        return t('users.copy_anonymous') if u == '' else u

    col_src, col_dst = st.columns(2)
    with col_src:
        src = st.selectbox(t('users.copy_source'), user_list, format_func=label,
                           key='cfg_copy_src')
    with col_dst:
        dst_opts = user_list + ([''] if '' not in user_list else [])
        dst = st.selectbox(t('users.copy_target'), dst_opts, format_func=label,
                           key='cfg_copy_dst')
        dst_custom = st.text_input(t('users.copy_target_new'), value='',
                                   key='cfg_copy_dst_custom',
                                   help=t('users.copy_target_new_help')).strip()
    target = dst_custom if dst_custom else dst

    prefix = f'{src}:'
    entries = [(rk.split(':', 1)[1], rv) for rk, rv in all_rows if rk.startswith(prefix)]
    if not entries:
        st.info(t('users.copy_none_for', user=label(src)))
        return
    sel = st.multiselect(t('users.copy_keys'), options=[k for k, _ in entries], default=[],
                         key='cfg_copy_keys')
    to_copy = [(k, v) for k, v in entries if not sel or k in sel]
    st.dataframe(pd.DataFrame([
        {'key': k, 'value': v[:80] + ('…' if len(v) > 80 else '')} for k, v in to_copy]),
        use_container_width=True, hide_index=True)

    if src == target and not dst_custom:
        st.warning(t('users.copy_same'))
        return
    confirm = st.checkbox(
        t('users.copy_confirm', n=len(to_copy), src=label(src), dst=label(target)),
        key='cfg_copy_confirm')
    if st.button(t('users.copy_btn'), type='primary', key='cfg_copy_btn') and confirm:
        try:
            with open_db(cfg_db) as cc:
                for k, v in to_copy:
                    cc.execute(
                        "INSERT INTO config (key, value) VALUES (?, ?)"
                        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (f'{target}:{k}', v))
            st.session_state['_users_flash'] = t('users.copy_done', n=len(to_copy),
                                                 dst=label(target))
            st.rerun()
        except Exception as exc:
            st.error(t('users.copy_failed', err=exc))
