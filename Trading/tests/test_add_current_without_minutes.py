"""Without minute prices the daily chart stays as it is, and nothing is logged."""
import logging

import pandas as pd
import pytest

from tradinglib import fetch_data


@pytest.mark.parametrize('minutes', [None, pd.DataFrame()], ids=['none', 'empty'])
def test_no_minute_prices_is_no_warning(monkeypatch, caplog, minutes):
    loader = fetch_data.FetchData(indicators=[])
    monkeypatch.setattr(loader, 'load_price_data', lambda *a, **k: minutes)
    daily = pd.DataFrame({'Open': [1.0], 'High': [2.0], 'Low': [0.5], 'Close': [1.5], 'Volume': [10]},
                         index=['2026-01-02 00:00:00'])
    with caplog.at_level(logging.WARNING):
        out = loader.add_current_price(daily, symbol='AAA')
    pd.testing.assert_frame_equal(out, daily)
    assert not caplog.records
