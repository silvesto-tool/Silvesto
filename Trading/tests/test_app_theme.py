"""Light theme right after a server start (tradinglib/app_theme.py)."""

import sqlite3
import time

import pytest

from tradinglib import app_theme


class _Rerun(Exception):
    """Stands in for Streamlit's control-flow exception."""


@pytest.fixture
def server(monkeypatch, tmp_path):
    """A freshly started server: file palette (dark), empty config database."""
    from streamlit import config
    options = {'theme.backgroundColor': '#0f172a'}
    monkeypatch.setattr(config, 'get_option', options.get)
    monkeypatch.setattr(config, 'set_option', options.__setitem__)
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(app_theme, '_restored', False)
    monkeypatch.setattr(app_theme, '_changed_at', None)

    def _rerun():
        raise _Rerun
    monkeypatch.setattr(app_theme.st, 'rerun', _rerun)
    monkeypatch.setattr(app_theme.st, 'session_state', {})
    return options


def _new_session(monkeypatch):
    monkeypatch.setattr(app_theme.st, 'session_state', {})


def _is_light(options):
    return options['theme.backgroundColor'] == '#ffffff'


def test_without_a_memory_nothing_happens(server):
    app_theme.restore_last(time.perf_counter())
    assert not _is_light(server)


def test_the_last_theme_is_back_before_the_first_page(server):
    app_theme.remember('light')
    with pytest.raises(_Rerun):
        app_theme.restore_last(time.perf_counter())
    assert _is_light(server)
    # The run that was started over goes on, and the login needs no second one.
    app_theme.restore_last(time.perf_counter())
    app_theme.sync_session('light', time.perf_counter())


def test_a_user_with_another_theme_starts_over_once_more(server):
    app_theme.remember('light')
    with pytest.raises(_Rerun):
        app_theme.restore_last(time.perf_counter())
    app_theme.restore_last(time.perf_counter())
    with pytest.raises(_Rerun):
        app_theme.sync_session('dark', time.perf_counter())
    assert not _is_light(server)
    app_theme.sync_session('dark', time.perf_counter())


def test_every_tab_that_was_opened_dark_starts_over(server, monkeypatch):
    app_theme.remember('light')
    opened = time.perf_counter()
    with pytest.raises(_Rerun):
        app_theme.restore_last(opened)
    _new_session(monkeypatch)
    with pytest.raises(_Rerun):                  # second tab, opened at the same moment
        app_theme.restore_last(opened)
    _new_session(monkeypatch)
    app_theme.restore_last(opened + 60)          # a later visitor got the right colours


def test_a_tick_request_is_not_interrupted(server):
    app_theme.remember('light')
    app_theme.restore_last(time.perf_counter(), rerun=False)
    assert _is_light(server)


def test_the_first_login_shows_the_own_theme_and_remembers_it(server):
    with pytest.raises(_Rerun):
        app_theme.sync_session('light', time.perf_counter())
    assert _is_light(server)
    assert app_theme.read_last() == 'light'


def test_later_runs_never_start_over(server):
    """A rerun in the middle of a session would swallow a button click."""
    app_theme.sync_session('dark', time.perf_counter())
    app_theme.apply('light')                     # another user
    app_theme.sync_session('dark', time.perf_counter())
    assert not _is_light(server)


def test_unknown_values_mean_dark(server, tmp_path):
    assert app_theme.normalise(None) == app_theme.normalise('blue') == 'dark'
    app_theme.remember('dark')
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute("UPDATE config SET value = 'broken'")
    assert app_theme.read_last() is None
