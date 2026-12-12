"""Guards for long Yahoo download runs."""
from collections import deque


class EmptyAnswerGuard:
    """Stops a run once Yahoo mostly answers with an empty ``.info``.

    A throttled Yahoo still serves the financial statements but returns ``.info``
    without its fields (no quoteType). On 2026-12-06 that hit 4,893 of 8,877
    tickers, spread over the whole run rather than in one block -- so the rule is
    a share over a sliding window, not a count in a row. Normal Sundays have about
    1 % empty answers. Rows already collected are still written; the rest keeps
    its stored values until the next run.
    """

    def __init__(self, window: int = 200, max_share: float = 0.75):
        self.window = window
        self.max_share = max_share
        self.recent = deque(maxlen=window)
        self.empty = 0
        self.seen = 0

    @staticmethod
    def is_empty(row_map) -> bool:
        return not row_map or not row_map.get('quoteType')

    def add(self, row_map) -> bool:
        """Count one answer; True when the run should stop."""
        empty = self.is_empty(row_map)
        self.recent.append(empty)
        self.empty += empty
        self.seen += 1
        return (len(self.recent) == self.window
                and sum(self.recent) >= self.max_share * self.window)
