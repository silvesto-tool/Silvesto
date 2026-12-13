"""Optional demo user of the installers: scheduler jobs and config.yaml block."""
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tradinglib import install_demo as idm

ROOT = Path(__file__).resolve().parent.parent


def _scheduler(tmp_path):
    with sqlite3.connect(tmp_path / 'scheduler.db') as con:
        con.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, time TEXT, command TEXT, frequency TEXT, '
                    'job_name TEXT, end_time TEXT, time_range TEXT, allowed_days TEXT, enabled INTEGER, '
                    'last_run TEXT)')


def test_jobs_are_added_once_without_ai_and_push(tmp_path):
    _scheduler(tmp_path)
    assert idm.add_jobs(tmp_path, '/venv/python', root='/app') == 2
    assert idm.add_jobs(tmp_path, '/venv/python', root='/app') == 0
    with sqlite3.connect(tmp_path / 'scheduler.db') as con:
        rows = con.execute('SELECT time, command, frequency, job_name, enabled FROM jobs ORDER BY id').fetchall()
    assert [r[3] for r in rows] == ['BRIEFING_DAILY_SILVESTO', 'BRIEFING_WEEKLY_SILVESTO']
    assert rows[0][2] == idm.WEEKDAYS and rows[1][2] == 'saturday'
    for r in rows:
        assert r[1].startswith('"/venv/python" "') and 'silvesto.py" briefing /user:silvesto' in r[1]
        assert r[1].endswith('/dry /noai') and r[4] == 1
    assert '/weekly' in rows[1][1]


def test_missing_scheduler_db_is_no_error(tmp_path):
    assert idm.add_jobs(tmp_path, 'python') == 0
    assert idm.main(['x', str(tmp_path), 'python']) == 0


def test_both_installers_offer_the_same_optional_demo_user():
    ps1 = (ROOT / 'install.ps1').read_text(encoding='utf-8')
    sh = (ROOT / 'install.sh').read_text(encoding='utf-8')
    for text, user_var in ((ps1, "$demo_user = 'silvesto'"), (sh, 'DEMO_USER="silvesto"')):
        assert user_var in text
        assert 'leer = nicht anlegen' in text
        assert 'tradinglib.install_demo' in text
        block = text[text.index('failed_login_attempts', text.index('Demo-Nutzer')):]
        assert re.search(r'admin: false', block[:400])
    # the demo jobs are not in the static seed (only added when the user is created)
    assert 'SILVESTO' not in ps1.split('JOBS = [', 1)[1].split(']', 1)[0]
    assert 'SILVESTO' not in sh.split('JOBS = [', 1)[1].split(']', 1)[0]
