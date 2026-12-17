"""Maturity of the bond part: yields, estimate, fitting duration, contradiction. Yields invented."""
import datetime as dt

import pytest

from tradinglib import bond_maturity as mat, bond_mix as bm

ECB_CSV = 'KEY,TIME_PERIOD,OBS_VALUE\n' + ''.join(
    f'YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_{y}Y,{day},{v}\n'
    for day, add in (('2026-06-15', 0.0), ('2026-06-16', 0.1))
    for y, v in ((30, 3.2 + add), (2, 2.0 + add), (7, 2.2 + add), (10, 2.4 + add), (20, 3.0 + add)))
US_HEAD = 'Date,"1 Yr","2 Yr","7 Yr","10 Yr","20 Yr","30 Yr"\n'
US_CSV = US_HEAD + '06/16/2026,3.9,4.0,,4.4,5.0,5.2\n06/15/2026,3.9,4.0,4.2,4.4,5.0,5.2\n'


@pytest.fixture
def source(tmp_path, monkeypatch):
    """Both sources answer from the texts above; returns the list of requested addresses."""
    monkeypatch.setenv('TradingDB', str(tmp_path))
    asked = []

    class Answer:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            pass

    def get(url, **kw):
        asked.append(url)
        this_year = f'/{dt.date.today().year}/' in url
        return Answer(ECB_CSV if 'ecb.europa' in url else US_HEAD if this_year else US_CSV)
    monkeypatch.setattr(mat.requests, 'get', get)
    return asked


def test_last_complete_day_of_each_currency(source):
    assert mat.ensure_fresh('EUR') and mat.ensure_fresh('USD')
    now, day = mat.yields('EUR', '2026-06-18')
    assert str(day.date()) == '2026-06-16'
    assert now == pytest.approx({'short': 2.1, 'mid': 2.4, 'long': 3.2})
    now, day = mat.yields('USD', '2026-06-18')
    assert str(day.date()) == '2026-06-15' and now['mid'] == pytest.approx(4.3)      # gap on the 16th
    assert len(source) == 3                               # new year: this year's file is still empty


def test_asks_once_a_day_and_only_for_known_currencies(source):
    assert mat.ensure_fresh('EUR') and not mat.ensure_fresh('EUR') and len(source) == 1
    assert not mat.ensure_fresh('CHF') and len(source) == 1
    assert mat.yields('CHF') == ({}, None)


def test_old_yields_are_not_shown_as_today(source):
    mat.ensure_fresh('EUR')
    assert mat.yields('EUR', '2026-09-01') == ({}, None)


def test_failure_keeps_the_stored_curve_and_waits(source, monkeypatch):
    mat.ensure_fresh('EUR')
    monkeypatch.setattr(mat, 'REFRESH_HOURS', 0)
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise ConnectionError('offline')
    monkeypatch.setattr(mat.requests, 'get', broken)
    assert not mat.ensure_fresh('EUR') and mat.yields('EUR', dt.date(2026, 6, 18))[0]
    monkeypatch.setattr(mat, 'REFRESH_HOURS', 20)
    assert not mat.ensure_fresh('EUR') and len(calls) == 1


def test_longer_bonds_swing_more():
    df = mat.table({'short': 2.0, 'mid': 2.3, 'long': 3.1}, {'short': 2.0, 'mid': 8.0, 'long': 16.0})
    assert df['up'].tolist() == pytest.approx([2 - 1.98, 2.3 - 7.69, 3.1 - 14.79], abs=0.01)
    assert df['down'].is_monotonic_increasing and df['up'].is_monotonic_decreasing
    assert mat.advantage(df) == pytest.approx((0.3, 0.05))


def test_fitting_duration_follows_the_rule_of_the_review():
    dur = mat.durations('EUR')
    assert mat.fitting(5, dur) == (1.5, 4.0, {'short': 1.0, 'mid': 0.0, 'long': 0.0})
    for horizon in range(bm.HORIZON_RANGE[0], bm.HORIZON_RANGE[1] + 1):
        lo, hi, split = mat.fitting(horizon, dur)
        assert lo - 1e-9 <= bm.sleeve_duration(split.values(), dur) <= hi + 1e-9
        assert sum(split.values()) == pytest.approx(1)


@pytest.mark.parametrize('stocks, vol, nearest', [
    (50, 0.12, 'balanced'), (50, 0.08, None), (50, 0.10, None), (80, 0.12, None), (75, 0.06, 'offensive'),
    (10, 0.06, None), (0, 0.03, None), (30, 0.09, 'conservative')])
def test_contradiction_between_split_and_profile(stocks, vol, nearest):
    gap = mat.profile_gap(stocks, vol)
    assert (gap or {}).get('nearest') == nearest
    assert set(mat.PROFILE_STOCKS) == set(bm.TARGET_VOL)
