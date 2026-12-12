"""EmptyAnswerGuard: stop a Yahoo info run when most answers come back empty."""
from tradinglib.fetch_guard import EmptyAnswerGuard

FULL = {'ticker': 'SAP.DE', 'quoteType': 'EQUITY', 'currency': 'EUR'}
EMPTY = {'ticker': 'LLOY.L', 'incomeSheet': '{}'}      # throttled: sheets only


def test_is_empty():
    assert EmptyAnswerGuard.is_empty(None)
    assert EmptyAnswerGuard.is_empty(EMPTY)
    assert not EmptyAnswerGuard.is_empty(FULL)


def test_normal_run_never_stops():
    guard = EmptyAnswerGuard(window=200, max_share=0.75)
    # about 1 % empty, as on normal Sundays
    assert not any(guard.add(EMPTY if i % 100 == 0 else FULL) for i in range(9000))
    assert guard.seen == 9000 and guard.empty == 90


def test_scattered_failures_stop_the_run():
    guard = EmptyAnswerGuard(window=200, max_share=0.75)
    # 2,000 good answers, then 4 of 5 empty, interleaved (like 2026-12-06)
    answers = [FULL] * 2000 + [FULL if i % 5 == 0 else EMPTY for i in range(1000)]
    stop_at = next(i for i, a in enumerate(answers) if guard.add(a))
    assert 2000 + 150 <= stop_at < 2000 + 260


def test_no_stop_before_the_window_is_full():
    guard = EmptyAnswerGuard(window=200, max_share=0.75)
    assert not any(guard.add(EMPTY) for _ in range(199))
    assert guard.add(EMPTY)
