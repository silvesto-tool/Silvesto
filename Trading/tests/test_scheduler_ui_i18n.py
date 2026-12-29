"""The scheduler admin UI renders in German and English, with texts from the locales."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = Path(__file__).resolve().parent.parent

_APP = '''
import sys
sys.path.insert(0, {root!r})
from tradinglib import i18n
i18n.load_language({lang!r})
from tradinglib.scheduler import Scheduler
s = Scheduler(database="scheduler_ui_test.db", run_in_browser=True)
s.conn.execute("INSERT INTO jobs (time, command, frequency, job_name, end_time, time_range, "
               "allowed_days, enabled, last_run) VALUES ('08:00', 'python x.py', 'daily', "
               "'DEMO_JOB', '', '', '', 1, '')")
s.conn.commit()
s.render_tabs()
'''


def test_every_scheduler_key_exists_in_both_languages():
    src = (ROOT / 'tradinglib' / 'scheduler.py').read_text(encoding='utf-8')
    used = set(re.findall(r"t\('(sched\.[a-z_]+)'", src))
    assert len(used) > 30
    for lang in ('de', 'en'):
        texts = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert used <= set(texts), (lang, sorted(used - set(texts)))


@pytest.mark.parametrize('lang, tab, toggle', [
    ('de', 'Zeitpläne', 'Web-Scheduler aktiv'),
    ('en', 'Schedules', 'Web scheduler active'),
])
def test_scheduler_ui_renders(lang, tab, toggle, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    app = tmp_path / 'app.py'
    app.write_text(_APP.format(root=str(ROOT), lang=lang), encoding='utf-8')
    at = AppTest.from_file(str(app), default_timeout=60)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert [x.label for x in at.toggle] == [toggle]
    assert tab in [x.label for x in at.tabs]
    labels = [b.label for b in at.button]
    assert any(lbl.startswith('▶') for lbl in labels)
    # Nothing is chosen, so the start button is disabled.
    start = next(b for b in at.button if b.label.startswith('▶'))
    assert start.disabled
    assert 'DEMO_JOB' in at.selectbox[0].options
