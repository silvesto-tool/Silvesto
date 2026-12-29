"""Runs started from a page pop-up (tradinglib.data_jobs, run_dialog)."""
import json
import os
import sqlite3
import time

import psutil
import pytest

from tradinglib import data_jobs, scheduler


@pytest.fixture
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    return tmp_path


def _wait(job, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        s = data_jobs.status(job)
        if s['state'] != 'running' and s['finished']:
            return s
        time.sleep(0.3)
    raise AssertionError(f'job did not finish: {data_jobs.status(job)}')


# ── Signatures of real scheduler command lines ───────────────────────────────

WIN = r'"C:\App\.venv\Scripts\python.exe" "C:\App\silvesto.py" '


@pytest.mark.parametrize('command, expected', [
    (WIN + 'correlation', 'correlation'),
    (WIN + 'fear-greed /quiet', 'fear-greed'),
    (WIN + 'prices "60m:2d" "1d:1mo" /index', 'prices'),
    (WIN + 'simulate "true" "/add_current"', 'simulate'),
    ('/opt/app/.venv/bin/python /opt/app/silvesto.py risk-barometer /quiet', 'risk-barometer'),
    ('python asset_perf2.py /index:^SDAXI /fill', 'simulate'),
    ('python get_asset_info.py', 'info'),
    ('python -m tradinglib.market_context /build', 'tradinglib.market_context'),
    (r'"C:\Windows\System32\shutdown.exe" /h', ''),
])
def test_signature_of_scheduler_commands(command, expected):
    assert data_jobs.signature(command) == expected


def test_jobs_are_fixed_and_show_their_command_line():
    job = data_jobs.market_prices()
    assert job.id == data_jobs.market_prices().id
    assert job.command_lines()[0].endswith('silvesto.py prices /group:INDEX,CURRENCIES 1d:max')
    assert data_jobs.breadth_build().command_lines()[0].endswith('-m tradinglib.market_context /build')
    # characters a shell would interpret are quoted
    assert data_jobs.ticker_prices('^GDAXI').command_lines()[0].endswith('prices "/tickers:^GDAXI" 1d:max')


def test_first_data_takes_only_the_missing_steps():
    job = data_jobs.first_data('^GDAXI', ['info', 'sim'])
    assert job.steps == (('info', '/group:^GDAXI'), ('simulate', 'init', '/group:^GDAXI'))
    assert data_jobs.first_data('^GDAXI', ['sim'], 'asset_simulation_all.db').steps == \
        (('simulate', 'init', '/group:^GDAXI', '/all'),)
    # past years and the ETP database stay with the command line
    assert data_jobs.first_data('^GDAXI', ['sim'], 'asset_simulation_2024.db') is None
    assert data_jobs.first_data('^GDAXI', []) is None


def test_admin_hint_becomes_the_same_silvesto_command():
    job = data_jobs.from_script_command('python asset_perf2.py /index:^SDAXI /fill /silent')
    assert job.steps == (('simulate', '/index:^SDAXI', '/fill', '/silent'),)
    assert data_jobs.from_script_command('python unknown_script.py') is None


def test_default_index_needs_members(dbdir):
    con = sqlite3.connect(dbdir / 'yf_tickers.db')
    con.executescript('CREATE TABLE indices (id INTEGER PRIMARY KEY, name TEXT);'
                      'CREATE TABLE stock_indices (stock_id INTEGER, index_id INTEGER);'
                      "INSERT INTO indices VALUES (1, '^GDAXI'), (2, '^SPX');"
                      'INSERT INTO stock_indices VALUES (10, 2), (11, 2);')
    con.commit()
    con.close()
    assert data_jobs.index_members('^SPX') == 2
    assert data_jobs.default_index('nobody') == ('^SPX', 2)     # ^GDAXI has no members


# ── Running ──────────────────────────────────────────────────────────────────

def test_run_writes_log_and_state(dbdir):
    job = data_jobs.Job((('-m', 'platform'),))
    assert data_jobs.status(job)['state'] == 'idle'
    assert data_jobs.start(job) == []
    s = _wait(job)
    assert s['state'] == 'done' and s['code'] == 0
    assert s['log'][0].startswith('$ ') and len(s['log']) >= 2


def test_failed_step_stops_the_run(dbdir):
    job = data_jobs.Job((('-m', 'no_such_module_xyz'), ('-m', 'platform')))
    data_jobs.start(job)
    s = _wait(job)
    assert s['state'] == 'failed' and s['code'] != 0
    assert s['step'] == 1                              # the second step never ran


def test_skipped_simulation_is_reported(dbdir):
    job = data_jobs.Job((('-m', 'platform'),))
    os.makedirs(data_jobs._dir(), exist_ok=True)
    data_jobs._write_state(job.id, {'steps': [], 'started': 1, 'finished': 2, 'code': 0})
    with open(data_jobs._path(job.id, 'log'), 'w', encoding='utf-8') as fh:
        fh.write('Another asset_perf2 run is writing asset_simulation_.db -- skipping this run.\n')
    assert data_jobs.status(job)['state'] == 'skipped'


def test_dead_worker_counts_as_interrupted(dbdir):
    job = data_jobs.correlation()
    os.makedirs(data_jobs._dir(), exist_ok=True)
    data_jobs._write_state(job.id, {'steps': [['correlation']], 'started': 1, 'finished': None,
                                    'code': None, 'pid': 999_999_999, 'created': 0})
    s = data_jobs.status(job)
    assert s['state'] == 'failed' and s['interrupted']


# ── Not twice at once ────────────────────────────────────────────────────────

def _pretend_page_run(job):
    os.makedirs(data_jobs._dir(), exist_ok=True)
    me = psutil.Process()
    data_jobs._write_state(job.id, {'steps': [list(s) for s in job.steps], 'started': time.time(),
                                    'finished': None, 'code': None, 'pid': me.pid,
                                    'created': me.create_time()})


def test_scheduler_skips_a_command_running_from_the_page(dbdir):
    _pretend_page_run(data_jobs.correlation())
    assert data_jobs.running_exclusive() == {'correlation'}
    assert scheduler.Scheduler._started_from_page(WIN + 'correlation')
    # prices are not exclusive: price jobs run side by side all day
    assert not scheduler.Scheduler._started_from_page(WIN + 'prices "1m:2d" /index')
    assert not scheduler.Scheduler._started_from_page(WIN + 'fear-greed /quiet')


def test_prices_never_count_as_exclusive(dbdir):
    _pretend_page_run(data_jobs.market_prices())
    assert data_jobs.running_exclusive() == set()


def test_page_waits_for_the_same_scheduler_job(dbdir):
    con = sqlite3.connect(dbdir / 'scheduler.db')
    con.executescript('CREATE TABLE jobs (id INTEGER PRIMARY KEY, job_name TEXT, command TEXT);'
                      'CREATE TABLE processes (id INTEGER PRIMARY KEY, task_id INTEGER, pid INTEGER, job_name TEXT);')
    con.execute('INSERT INTO jobs VALUES (1, ?, ?)', ('CORRELATION_INDEX', WIN + 'correlation'))
    con.execute('INSERT INTO jobs VALUES (2, ?, ?)', ('PRICES', WIN + 'prices 1d:1mo'))
    con.execute('INSERT INTO processes VALUES (1, 1, ?, ?)', (os.getpid(), 'CORRELATION_INDEX'))
    con.execute('INSERT INTO processes VALUES (2, 2, ?, ?)', (os.getpid(), 'PRICES'))
    con.commit()
    con.close()
    assert data_jobs.conflicts(data_jobs.correlation()) == [('scheduler', 'CORRELATION_INDEX')]
    assert data_jobs.conflicts(data_jobs.market_prices()) == []
    assert data_jobs.start(data_jobs.correlation()) == [('scheduler', 'CORRELATION_INDEX')]
    assert data_jobs.status(data_jobs.correlation())['state'] == 'idle'


def test_state_file_is_plain_json(dbdir):
    job = data_jobs.risk_barometer()
    _pretend_page_run(job)
    with open(data_jobs._path(job.id, 'json'), encoding='utf-8') as fh:
        assert json.load(fh)['steps'] == [['risk-barometer']]


# ── Pop-up ───────────────────────────────────────────────────────────────────

_APP = '''
import streamlit as st
from tradinglib import data_jobs, run_dialog
st.session_state.setdefault('is_admin', {admin})
run_dialog.offer(data_jobs.Job((('-m', 'platform'),)), label='Load', key='t')
'''


def _app(tmp_path, admin):
    from streamlit.testing.v1 import AppTest
    path = tmp_path / 'app.py'
    path.write_text(_APP.format(admin=admin), encoding='utf-8')
    at = AppTest.from_file(str(path), default_timeout=60)
    at.run()
    return at


def test_others_only_see_the_command(dbdir):
    at = _app(dbdir, admin=False)
    assert not at.exception and not at.button
    assert at.code[0].value.endswith('-m platform')


def test_admin_runs_the_job_in_the_pop_up(dbdir):
    at = _app(dbdir, admin=True)
    at.button(key='_run_btn_t').click().run()
    start = [b for b in at.button if (b.key or '').startswith('_run_start_')]
    assert len(start) == 1 and not at.exception
    start[0].click().run()
    for _ in range(120):
        if at.success:
            break
        time.sleep(0.5)
        at.run()
    assert at.success and not at.exception
    assert any(c.value.startswith('$ ') for c in at.code)          # live output
    close = [b for b in at.button if (b.key or '').startswith('_run_close_')]
    close[0].click().run()
    assert 'run_dialog_open' not in ''.join(at.session_state.filtered_state)
    assert not [b for b in at.button if (b.key or '').startswith('_run_start_')]


def test_admin_follow_ups_have_their_run():
    from tradinglib import admin
    assert admin.followup_job('admin.idx_follow_no_prices', {}, 'NEW.DE') == data_jobs.ticker_prices('NEW.DE')
    assert admin.followup_job('admin.idx_follow_no_sim', {'cmd': 'python asset_perf2.py /index:^SDAXI /fill /silent'},
                              'NEW.DE').steps == (('simulate', '/index:^SDAXI', '/fill', '/silent'),)
    assert admin.followup_job('admin.idx_follow_breadth', {}, 'NEW.DE') == data_jobs.breadth_build()
    # one run does not keep a group-only ticker up to date: no button there
    assert admin.followup_job('admin.idx_follow_not_daily', {'cmd': 'x'}, 'NEW.DE') is None
