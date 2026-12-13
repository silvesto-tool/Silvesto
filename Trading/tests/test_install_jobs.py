"""Job plan the installers write into scheduler.db, and the /loaded selection it uses."""
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import silvesto

# [:] keeps the export from reading this line as a marker itself
PRIVATE = re.compile(r'^[ \t]*# private[:]start.*?^[ \t]*# private[:]end[^\n]*\n', re.S | re.M)


def _seed_code(name):
    text = (ROOT / name).read_text(encoding='utf-8')
    start, end = (("$seedPy = @'\n", "\n'@") if name.endswith('.ps1')
                  else ("- <<'PYEOF'\nimport os, sys, sqlite3", '\nPYEOF'))
    i = text.index(start) + (len(start) if name.endswith('.ps1') else len("- <<'PYEOF'\n"))
    return text[i:text.index(end, i)]


@pytest.mark.parametrize('name', ['install.ps1', 'install.sh'])
def test_public_plan_is_one_daily_price_job(name, tmp_path):
    code = PRIVATE.sub('', _seed_code(name))
    subprocess.run([sys.executable, '-c', code], cwd=tmp_path, check=True, capture_output=True)
    with sqlite3.connect(tmp_path / 'database' / 'scheduler.db') as con:
        rows = con.execute('SELECT time, command, frequency, job_name, enabled FROM jobs').fetchall()
    assert [r[3] for r in rows] == ['PRICES_DAILY']
    time, command, days, _, enabled = rows[0]
    assert time == '08:00' and enabled == 1 and 'saturday' in days and 'monday' not in days
    assert command.endswith('silvesto.py" prices 1d:1mo /loaded')


@pytest.mark.parametrize('name', ['install.ps1', 'install.sh'])
def test_every_seeded_job_calls_a_known_command(name, tmp_path):
    subprocess.run([sys.executable, '-c', _seed_code(name)], cwd=tmp_path, check=True, capture_output=True)
    with sqlite3.connect(tmp_path / 'database' / 'scheduler.db') as con:
        rows = con.execute('SELECT job_name, command FROM jobs').fetchall()
    assert rows
    known = {**silvesto.COMMANDS, **silvesto.commands()}
    for job, command in rows:
        if '.py' not in command:          # standby and the PowerShell catch-up runs
            continue
        call = re.search(r'silvesto\.py" (\S+)', command)
        assert call and call[1] in known, (job, command)


def test_loaded_updates_only_tickers_with_local_prices(tmp_path):
    """Dry check in a subprocess: the provider is replaced, so nothing goes online."""
    for t in ('AAPL', '^GDAXI', 'SAP.DE'):
        sqlite3.connect(tmp_path / f'yf_{t}.db').close()
    with sqlite3.connect(tmp_path / 'yf_tickers.db') as con:
        con.execute('CREATE TABLE stocks (id INTEGER PRIMARY KEY, Ticker TEXT)')
        con.executemany('INSERT INTO stocks (Ticker) VALUES (?)', [('AAPL',), ('MSFT',)])
    code = (
        "import sys, runpy\n"
        "from tradinglib import asset_status\n"
        "def stop(tickers, context=''):\n"
        "    print('LIST', sorted(tickers)); sys.exit(0)\n"
        "asset_status.filter_active = stop\n"
        "sys.argv = ['get_asset_data.py', '1d:1mo', '/loaded']\n"
        "runpy.run_path('get_asset_data.py', run_name='__main__')\n")
    out = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True,
                         env={**os.environ, 'TradingDB': str(tmp_path)}, timeout=120)
    assert "LIST ['AAPL', 'SAP.DE', '^GDAXI']" in out.stdout, out.stderr[-800:]
