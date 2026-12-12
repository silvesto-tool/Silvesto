"""silvesto.py: one entry point for the command line tools."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

import silvesto as s
from tradinglib import sim_repair

ROOT = Path(__file__).resolve().parent.parent
EXT = s._json(ROOT / 'tradinglib' / 'ext' / 'commands.json')


@pytest.fixture
def started(monkeypatch):
    """Record what would be started instead of starting it."""
    calls = []

    class _Proc:
        def __init__(self, cmd, cwd=None):
            calls.append((cmd, cwd))

        def wait(self):
            return 7
    monkeypatch.setattr(s.subprocess, 'Popen', _Proc)
    return calls


def test_every_command_has_a_target_and_a_text():
    table = {**s.COMMANDS, **EXT}
    assert {k for k in table if not s.target_path(table[k][1]).exists()} == set()
    assert {g for g, _ in table.values()} <= set(s.GROUPS)
    for lang in ('de', 'en'):
        tx = s.texts(lang)
        assert [k for k in table if not tx.get(f'cmd.{k}')] == []
        assert [g for g in s.GROUPS if not tx.get(f'cmd._group_{g}')] == []


def test_every_script_is_reachable():
    """A new script in the program folder needs a command, or a reason not to have one."""
    no_command = {'silvesto.py', 'launcher.py', 'make_sample_depot.py', '_bench.py'}
    # git, not the folder: working copies hold untracked leftovers of old scripts
    git = subprocess.run(['git', 'ls-files', '*.py'], cwd=ROOT, capture_output=True, text=True)
    tracked = {f for f in git.stdout.split() if '/' not in f}
    if git.returncode or not tracked:
        pytest.skip('not a git checkout')
    targets = {t for _, t in {**s.COMMANDS, **EXT}.values()}
    assert tracked - targets - no_command == set()


def test_arguments_and_exit_code_pass_through(started):
    assert s.main(['prices', '1d:1mo', '/index:^GDAXI', '/select:WHERE a = "b"']) == 7
    cmd, cwd = started[0]
    assert cmd[1:] == [str(ROOT / 'get_asset_data.py'), '1d:1mo', '/index:^GDAXI',
                       '/select:WHERE a = "b"']
    assert cwd == ROOT


@pytest.mark.parametrize('name', ['simulate', 'asset_perf2', 'asset_perf2.py', 'SIMULATE'])
def test_script_name_stays_on_the_command_line(started, name):
    """sim_repair.running_perf finds a running simulation by this argument."""
    s.main([name, 'init'])
    assert Path(started[0][0][1]).name == sim_repair.PERF_SCRIPT


def test_module_and_app_commands(started):
    s.main(['quality', '/show:AAPL'])
    s.main(['app'])
    assert started[0][0][1:] == ['-m', 'tradinglib.quality_score', '/show:AAPL']
    assert started[1][0][1:] == ['-m', 'streamlit', 'run', 'asset_analyzer.py']


@pytest.mark.parametrize('argv', [
    ['help', 'refill'], ['refill', '/help'], ['refill', '--help'], ['refill', '-h'],
    ['refill', '/?'], ['refill', 'C:/Program Files/Git/help']])
def test_help_never_starts_anything(started, capsys, argv):
    assert s.main(argv) == 0
    assert started == [] and 'refill_recent.py' in capsys.readouterr().out


def test_help_reads_every_command(started, capsys):
    for cmd in s.commands():
        assert s.main(['help', cmd]) == 0
    assert started == []


def test_overview_and_unknown_command(started, capsys):
    assert s.main([]) == 0
    assert 'prices' in capsys.readouterr().out
    assert s.main(['price']) == 2
    assert 'prices' in capsys.readouterr().err
    assert started == []


def test_missing_extension_hides_its_commands(tmp_path, monkeypatch):
    (tmp_path / 'get_asset_data.py').write_text('', encoding='utf-8')
    monkeypatch.setattr(s, 'ROOT', tmp_path)
    assert list(s.commands()) == ['prices']


def test_runs_without_the_project_environment(tmp_path):
    """Only the standard library: -S keeps site-packages out."""
    out = subprocess.run([sys.executable, '-S', str(ROOT / 'silvesto.py')], cwd=tmp_path,
                         capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert out.returncode == 0 and 'get' not in out.stderr and 'simulate' in out.stdout


def test_exit_code_of_a_real_command():
    out = subprocess.run([sys.executable, str(ROOT / 'silvesto.py'), 'keyring'],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 2 and '/to_keyring' in out.stdout      # usage, nothing changed


@pytest.mark.parametrize('lang, suffix', [('de', ''), ('en', '_en')])
def test_help_page_lists_the_commands(lang, suffix):
    page = (ROOT / 'HELP' / f'silvesto{suffix}.html').read_text(encoding='utf-8')
    tx = s.texts(lang)
    rows = dict(re.findall(r'<tr><td><code>([\w-]+)</code></td><td>([^<]*)</td><td>', page))
    assert rows == {n: tx[f'cmd.{n}'] for n in s.COMMANDS}
