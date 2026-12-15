"""The scheduler's "Pending job@" line names the job(s) that are due next."""
import os
import sys
from datetime import datetime

import schedule

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tradinglib.scheduler import Scheduler


def _run_task(**kwargs):
    pass


def _plan(s, at, **kw):
    """A daily job due on a fixed day, so the result does not depend on the time of the test run."""
    job = s.every().day.at(at).do(_run_task, **kw)
    job.next_run = datetime.strptime(f'2030-01-07 {at}', '%Y-%m-%d %H:%M')


def test_naechster_job_mit_namen():
    s = schedule.Scheduler()
    _plan(s, '22:00', command='x', job_name='ASSET_PERFORMANCE_ETP')
    _plan(s, '18:30', command='y', job_name='YAHOO_D_DATA_ETP')
    label = Scheduler.next_job_label(s.jobs)
    assert label.endswith(' YAHOO_D_DATA_ETP') and '18:30' in label


def test_gleichzeitige_jobs_werden_zusammen_genannt():
    s = schedule.Scheduler()
    _plan(s, '22:00', job_name='ASSET_PERFORMANCE_2')
    _plan(s, '22:00', job_name='ASSET_PERFORMANCE_ETP')
    _plan(s, '22:35', job_name='CORRELATION_INDEX')
    assert Scheduler.next_job_label(s.jobs).endswith('22:00 ASSET_PERFORMANCE_2, ASSET_PERFORMANCE_ETP')


def test_ohne_jobs_leer():
    assert Scheduler.next_job_label([]) == ''
