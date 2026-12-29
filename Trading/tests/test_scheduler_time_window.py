"""The scheduler's time window ('HH:MM-HH:MM'), including windows across midnight."""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tradinglib import scheduler as sched_mod
from tradinglib.scheduler import Scheduler


def _at(hhmm, day='2030-01-07'):          # 2030-01-07 is a Monday
    return datetime.strptime(f'{day} {hhmm}', '%Y-%m-%d %H:%M')


@pytest.mark.parametrize('window, now, expected', [
    ('08:00-19:00', '08:00', True),
    ('08:00-19:00', '19:00', True),
    ('08:00-19:00', '07:59', False),
    ('08:00-19:00', '19:01', False),
    ('22:00-08:00', '22:00', True),        # across midnight: evening part
    ('22:00-08:00', '23:59', True),
    ('22:00-08:00', '00:00', True),        # ... and morning part
    ('22:00-08:00', '08:00', True),
    ('22:00-08:00', '08:01', False),
    ('22:00-08:00', '12:00', False),
    ('22:00-08:00', '21:59', False),
    ('8:00-9:30', '08:30', True),          # unpadded hours compare as times, not text
    ('8:00-9:30', '10:00', False),
    (' 06:00 - 08:00 ', '07:00', True),
    ('', '03:00', True),
    (None, '03:00', True),
])
def test_in_time_window(window, now, expected):
    assert Scheduler.in_time_window(window, _at(now)) is expected


@pytest.mark.parametrize('window', ['08:00', '25:00-26:00', 'ab-cd', '08:00-09:00-10:00'])
def test_malformed_window_raises(window):
    with pytest.raises(ValueError):
        Scheduler.in_time_window(window, _at('08:30'))


def _scheduler_at(monkeypatch, when):
    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return when
    monkeypatch.setattr(sched_mod, 'datetime', _Fixed)
    s = Scheduler.__new__(Scheduler)
    s.messages = []
    s.write = lambda msg, stdout=False: s.messages.append(msg)
    return s


def test_should_run_now_across_midnight(monkeypatch):
    weekdays = 'monday,tuesday,wednesday,thursday,friday'
    s = _scheduler_at(monkeypatch, _at('01:30'))                    # Monday night
    assert s.should_run_now('22:00-08:00', weekdays)
    s = _scheduler_at(monkeypatch, _at('12:00'))
    assert not s.should_run_now('22:00-08:00', weekdays)


def test_allowed_days_use_the_current_day(monkeypatch):
    weekdays = 'monday,tuesday,wednesday,thursday,friday'
    s = _scheduler_at(monkeypatch, _at('01:30', day='2030-01-06'))  # Sunday night
    assert not s.should_run_now('22:00-08:00', weekdays)


def test_should_run_now_rejects_a_malformed_window(monkeypatch):
    s = _scheduler_at(monkeypatch, _at('08:30'))
    assert not s.should_run_now('ab-cd', '')
    assert s.messages
