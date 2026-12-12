"""Scheduler jobs through silvesto.py: same call, recognised by sim_repair, safe switch."""
import shlex
import sqlite3
from pathlib import Path

import pytest

import silvesto
from tradinglib import scheduler_paths as sp, sim_repair

ROOT = Path(__file__).resolve().parent.parent
PY = '"C:\\X\\.venv\\Scripts\\python.exe"'


def _job(script, args):
    return f'{PY} "{ROOT / script}" {args}'


CASES = [
    ('get_asset_data.py', '"1m:2d"  "/group:^GDAXI,^MDAXI"', 'prices'),
    ('get_asset_data.py', '"1d:1mo" /select:\'WHERE Ticker IN ("TLT","HYG")\'', 'prices'),
    ('asset_perf2.py', '"true" "/add_current" "/silent"', 'simulate'),
    ('morning_briefing.py', '/user:alex /weekly', 'briefing'),
    ('warm_rotation.py', '', 'warm-rotation'),
]


@pytest.mark.parametrize('script, args, command', CASES)
def test_the_started_call_stays_the_same(script, args, command):
    """What silvesto.py starts must be exactly what the scheduler started before."""
    old = _job(script, args)
    new = sp.to_cli(old)
    old_argv, new_argv = shlex.split(old), shlex.split(new)
    assert new_argv[:3] == [old_argv[0], str(ROOT / 'silvesto.py'), command]
    started = silvesto.command_line(command, new_argv[3:], silvesto.commands())
    assert started[1:] == old_argv[1:]
    assert sp.to_cli(new) is None                       # a second run changes nothing


@pytest.mark.parametrize('command', [
    '"C:\\Windows\\System32\\shutdown.exe" /h', None, '',
    '"C:\\Windows\\powershell.exe" -File "C:\\X\\catchup.ps1" -Scope daily',
    f'{PY} "{ROOT / "unknown_script.py"}" /x',
    f'{PY} "C:\\other\\folder\\get_asset_data.py" 1d:1mo'])       # no silvesto.py there
def test_other_jobs_are_left_alone(command):
    assert sp.to_cli(command) is None


def test_sim_repair_still_sees_the_simulation_jobs(tmp_path):
    old = _job('asset_perf2.py', 'true /all')
    with sqlite3.connect(tmp_path / 'scheduler.db') as con:
        con.execute('CREATE TABLE jobs (time, frequency, command, enabled)')
        con.executemany('INSERT INTO jobs VALUES (?,?,?,1)', [
            ('19:52', 'monday', old), ('22:00', 'monday', sp.to_cli(old)),
            ('08:00', 'monday', sp.to_cli(_job('get_asset_data.py', '1d:1mo')))])
    assert [t for t, _ in sim_repair._perf_jobs(str(tmp_path))] == ['19:52', '22:00']


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    con = sqlite3.connect(tmp_path / 'scheduler.db')
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, job_name, command)')
    con.execute('INSERT INTO jobs (job_name, command) VALUES (?, ?)', ('P', _job('get_asset_data.py', '1d:1mo')))
    con.commit()
    yield con                 # stays open: the rows are still in the -wal file
    con.close()


def _command(path):
    con = sqlite3.connect(path)
    try:
        return con.execute('SELECT command FROM jobs').fetchone()[0]
    finally:
        con.close()


def test_preview_and_running_scheduler_change_nothing(db, tmp_path, monkeypatch, capsys):
    before = _command(tmp_path / 'scheduler.db')
    assert sp.main([]) == 0
    monkeypatch.setattr(sp, 'daemon_pids', lambda: [42])
    assert sp.main(['/apply']) == 1
    assert _command(tmp_path / 'scheduler.db') == before
    assert list(tmp_path.glob('*.bak-*')) == []


def test_apply_with_a_complete_backup(db, tmp_path, monkeypatch):
    before = _command(tmp_path / 'scheduler.db')
    monkeypatch.setattr(sp, 'daemon_pids', lambda: [])
    assert sp.main(['/apply']) == 0
    assert ' prices 1d:1mo' in _command(tmp_path / 'scheduler.db')
    assert _command(next(tmp_path.glob('*.bak-*'))) == before
