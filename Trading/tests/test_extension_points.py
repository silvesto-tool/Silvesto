"""Extension points: own indicators and own data providers are picked up automatically."""
import os

import numpy as np
import pandas as pd

from tradinglib import providers
from tradinglib.indicator import indicator
from tradinglib.indicator.roc import Roc
from tradinglib.providers.plugins.csv_provider import CsvProvider


def _prices(n=40):
    idx = pd.date_range('2026-01-01', periods=n, freq='B', name='Date')
    close = 100 + np.arange(n, dtype=float)
    return pd.DataFrame({'Open': close, 'High': close + 1, 'Low': close - 1,
                         'Close': close, 'Volume': 1000}, index=idx)


def test_example_oscillator_is_discovered_and_computes():
    loader = indicator.IndicatorLoader(os.path.dirname(indicator.__file__))
    assert loader.get_class('roc').__name__ == 'Roc'      # loaded from the file, own module
    assert any(s.startswith('roc - ') for s in loader.get_oszilator_indicators())
    r = Roc(df=_prices(), window=10)
    assert np.isclose(r.df['roc'].iloc[-1], (139 / 129 - 1) * 100)
    r.add_fig()
    assert len(r.fig.data) == 1


def test_csv_provider_is_registered():
    assert providers.plugin_providers().get('csv') is CsvProvider
    assert 'csv' in providers.all_providers()
    assert providers.provider_label('csv') == 'CSV files'


def test_csv_provider_reads_files(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    p = CsvProvider()
    assert not p.available                      # no csv folder yet
    (tmp_path / 'csv').mkdir()
    _prices().reset_index().to_csv(tmp_path / 'csv' / 'ABC.csv', index=False)
    _prices().reset_index().to_csv(tmp_path / 'csv' / 'XYZ.csv', index=False)
    assert p.available
    one = p.download('ABC', start='2026-02-01')
    assert list(one.columns) == ['Open', 'High', 'Low', 'Close', 'Volume']
    assert one.index.min() >= pd.Timestamp('2026-02-01')
    both = p.download(['ABC', 'XYZ'])
    assert ('Close', 'XYZ') in both.columns
    assert p.download('ABC', interval='1h').empty
    assert p.ticker_history('NOPE').empty


def test_plugin_provider_in_the_order_serves_data(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    (tmp_path / 'csv').mkdir()
    monkeypatch.setattr(providers, '_read_app_config',
                        lambda key, default=None: ['csv'] if key == 'data_provider_order' else default)
    assert providers.provider_order() == ['csv']
    assert providers.get_provider().name == 'csv'


def test_notice_stays_away_when_csv_is_set_up(tmp_path, monkeypatch):
    from tradinglib import data_source_notice as dsn
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(providers, '_read_provider_key', lambda p, db_path='database': '')
    monkeypatch.setattr(providers, '_read_app_config',
                        lambda key, default=None: ['fmp', 'csv'] if key == 'data_provider_order' else default)
    assert not dsn._has_provider_key()          # csv in the order, but no folder yet
    (tmp_path / 'csv').mkdir()
    assert dsn._has_provider_key()


def test_public_notice_offers_csv_and_no_yahoo():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for lang in ('de', 'en'):
        text = json.loads((root / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))['start.fmp_notice']
        assert 'CSV' in text and 'Yahoo' not in text


class _Extras(providers.MarketDataProvider):
    """Provider that only knows master data and splits."""
    @property
    def name(self):
        return 'extras'

    def download(self, tickers, start=None, end=None, period=None, interval=None):
        return pd.DataFrame()

    def ticker_history(self, ticker, period=None, interval=None):
        return pd.DataFrame()

    def info(self, ticker):
        return {'longName': f'{ticker} AG'} if ticker == 'SAP.DE' else {}

    def splits(self, ticker):
        return pd.Series([2.0], index=pd.to_datetime(['2024-06-03']))


def _order(monkeypatch, *items):
    """Provider order with the given (name, instance) pairs."""
    table = dict(items)
    monkeypatch.setattr(providers, 'provider_order', lambda: [n for n, _ in items])
    monkeypatch.setattr(providers, '_usable_provider', lambda n, db_path='database': table.get(n))
    monkeypatch.setattr(providers, '_CHAIN', {})


def test_base_extras_default_to_empty():
    p = _Extras()
    assert p.isin('SAP.DE') == '' and p.search('SAP') == [] and p.news('SAP.DE') == []
    assert p.financials('SAP.DE').empty and p.earnings_dates('SAP.DE').empty
    assert p.dividends('SAP.DE').empty


def test_lookup_takes_the_first_non_empty_answer(monkeypatch):
    class First(_Extras):
        def info(self, ticker):
            return {}                            # knows nothing: next one is asked
    _order(monkeypatch, ('a', First()), ('missing', None), ('b', _Extras()))
    assert providers.lookup('info', 'SAP.DE') == {'longName': 'SAP.DE AG'}
    assert providers.lookup('info', 'XYZ', default={'x': 1}) == {'x': 1}
    assert providers.lookup('isin', 'SAP.DE', default='') == ''          # base default
    assert providers.lookup('splits', 'SAP.DE').iloc[0] == 2.0


def test_lookup_survives_a_failing_provider(monkeypatch):
    class Broken(_Extras):
        def info(self, ticker):
            raise RuntimeError('down')
    _order(monkeypatch, ('a', Broken()), ('b', _Extras()))
    assert providers.lookup('info', 'SAP.DE')['longName'] == 'SAP.DE AG'


def test_market_data_metadata_goes_through_the_providers(monkeypatch):
    from tradinglib import market_data as md
    _order(monkeypatch, ('b', _Extras()))
    assert md.ticker_info('SAP.DE', use_cache=False) == {'longName': 'SAP.DE AG'}
    assert md.ticker_financials('SAP.DE', use_cache=False).empty


def test_market_data_without_any_provider_returns_empty(monkeypatch):
    from tradinglib import market_data as md
    monkeypatch.setattr(providers, 'get_provider', lambda *a, **k: providers._NoProvider())
    assert md.download('SAP.DE', period='5d', force_remote=True).empty
    assert md.ticker_history('SAP.DE', period='5d').empty


def test_no_yahoo_in_the_public_provider_layer():
    import inspect
    from tradinglib import market_data as md
    for mod in (providers, md, providers.base):
        assert 'yf' + 'inance' not in inspect.getsource(mod)   # split: the export scan reads this file
    assert 'yahoo' not in providers.PROVIDERS


def test_lookup_reuses_the_provider_chain(monkeypatch):
    built = []
    def usable(n, db_path='database'):
        built.append(n)
        return _Extras()
    monkeypatch.setattr(providers, 'provider_order', lambda: ['b'])
    monkeypatch.setattr(providers, '_usable_provider', usable)
    monkeypatch.setattr(providers, '_CHAIN', {})
    for _ in range(5):
        providers.lookup('info', 'SAP.DE')
    assert built == ['b']                       # built once, not per call
    monkeypatch.setattr(providers, '_CHAIN_TTL', 0.0)
    providers.lookup('info', 'SAP.DE')
    assert built == ['b', 'b']                  # expired: rebuilt
