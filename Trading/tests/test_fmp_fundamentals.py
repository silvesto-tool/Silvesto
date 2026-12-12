"""FMP /stable answers mapped onto the field names the app stores (no network)."""
import datetime as dt

import pandas as pd
import pytest

from tradinglib.providers import fmp_fundamentals as ff
from tradinglib.providers import fmp_provider as fp

PROFILE = [{'symbol': 'AAPL', 'price': 200.0, 'marketCap': 3.0e12, 'beta': 1.1, 'lastDividend': 1.04,
            'companyName': 'Apple Inc.', 'currency': 'USD', 'isin': 'US0378331005',
            'exchangeFullName': 'NASDAQ Global Select', 'exchange': 'NASDAQ', 'industry': 'Consumer Electronics',
            'sector': 'Technology', 'country': 'US', 'description': 'Phones.', 'fullTimeEmployees': '150000',
            'averageVolume': 5e7, 'isEtf': False, 'isFund': False}]
QUOTE = [{'symbol': 'AAPL', 'price': 200.0, 'previousClose': 198.0, 'yearHigh': 260.0, 'yearLow': 160.0,
          'priceAvg50': 210.0, 'priceAvg200': 220.0, 'marketCap': 3.0e12, 'volume': 4e7}]
RATIOS = [{'priceToEarningsRatioTTM': 25.0, 'priceToBookRatioTTM': 40.0, 'debtToEquityRatioTTM': 1.5,
           'dividendYieldTTM': 0.005, 'operatingProfitMarginTTM': 0.3, 'grossProfitMarginTTM': 0.45,
           'netProfitMarginTTM': 0.25, 'ebitdaMarginTTM': 0.35, 'currentRatioTTM': 0.9,
           'priceToEarningsGrowthRatioTTM': 2.0, 'revenuePerShareTTM': 26.0, 'netIncomePerShareTTM': 6.5,
           'operatingCashFlowPerShareTTM': 7.0, 'freeCashFlowPerShareTTM': 6.0, 'cashPerShareTTM': 4.0,
           'interestDebtPerShareTTM': 6.5, 'bookValuePerShareTTM': 5.0, 'dividendPayoutRatioTTM': 0.15}]
METRICS = [{'returnOnEquityTTM': 1.5, 'returnOnAssetsTTM': 0.3, 'enterpriseValueTTM': 3.1e12,
            'evToEBITDATTM': 23.0, 'stockBasedCompensationToRevenueTTM': 0.03}]


def test_info_uses_the_stored_key_names_and_units():
    i = ff.info_dict(PROFILE, QUOTE, RATIOS, METRICS)
    assert i['longName'] == 'Apple Inc.' and i['exchange'] == 'NMS' and i['quoteType'] == 'EQUITY'
    assert i['debtToEquity'] == pytest.approx(150.0)          # percent, like the stored data
    assert i['dividendYield'] == pytest.approx(0.5)           # percent
    assert i['operatingMargins'] == 0.3 and i['returnOnEquity'] == 1.5   # fractions
    assert i['sharesOutstanding'] == pytest.approx(1.5e10)
    assert i['totalRevenue'] == pytest.approx(26.0 * 1.5e10)
    assert i['freeCashflow'] == pytest.approx(6.0 * 1.5e10)
    assert i['ebitda'] == pytest.approx(0.35 * 26.0 * 1.5e10)
    assert i['stockBasedCompensation'] == pytest.approx(0.03 * 26.0 * 1.5e10)
    assert i['trailingEps'] == pytest.approx(8.0) and i['fiftyTwoWeekHigh'] == 260.0


def test_info_without_profile_and_quote_is_empty():
    assert ff.info_dict([], [], RATIOS, METRICS) == {}
    etf = ff.info_dict([dict(PROFILE[0], isEtf=True)])
    assert etf['quoteType'] == 'ETF' and 'trailingPE' not in etf


def test_statement_frame_rows_and_columns():
    recs = [{'date': '2025-09-27', 'revenue': 400.0, 'operatingIncome': 120.0, 'epsDiluted': 6.0},
            {'date': '2026-09-26', 'revenue': 450.0, 'operatingIncome': 140.0, 'epsDiluted': 7.0}]
    f = ff.statement_frame(recs, ff.INCOME_ROWS)
    assert list(f.columns) == [pd.Timestamp('2026-09-26'), pd.Timestamp('2025-09-27')]   # newest first
    assert f.loc['Total Revenue'].tolist() == [450.0, 400.0]
    assert f.loc['Operating Revenue'].iloc[0] == 450.0 and f.loc['Diluted EPS'].iloc[0] == 7.0
    assert 'EBITDA' not in f.index                            # missing field: no row
    assert ff.statement_frame([], ff.INCOME_ROWS).empty


def test_cashflow_aliases():
    f = ff.statement_frame([{'date': '2026-09-26', 'netCashProvidedByOperatingActivities': 100.0,
                             'investmentsInPropertyPlantAndEquipment': -10.0, 'freeCashFlow': 90.0,
                             'netDividendsPaid': -15.0}], ff.CASHFLOW_ROWS)
    assert f.loc['Operating Cash Flow'].iloc[0] == 100.0
    assert f.loc['Capital Expenditure'].iloc[0] == -10.0 and f.loc['Cash Dividends Paid'].iloc[0] == -15.0


def test_earnings_frame():
    f = ff.earnings_frame([{'date': '2027-02-04', 'epsActual': None, 'epsEstimated': 2.9},
                           {'date': '2026-11-02', 'epsActual': 2.1, 'epsEstimated': 2.0}])
    assert f.index.name == 'Earnings Date' and f.index[0] == pd.Timestamp('2027-02-04')
    assert pd.isna(f['Reported EPS'].iloc[0])
    assert f['Surprise(%)'].iloc[1] == pytest.approx(5.0)
    assert len(ff.earnings_frame([{'date': '2026-01-01'}, {'date': '2026-04-01'}], limit=1)) == 1


def test_revenue_estimate_picks_current_and_next_fiscal_year():
    recs = [{'date': '2027-09-26', 'revenueAvg': 110.0, 'numAnalystsRevenue': 20},
            {'date': '2028-09-26', 'revenueAvg': 121.0, 'numAnalystsRevenue': 18},
            {'date': '2026-09-26', 'revenueAvg': 100.0, 'numAnalystsRevenue': 25}]
    f = ff.revenue_estimate_frame(recs, today=dt.date(2026, 12, 12))
    assert list(f.index) == ['0y', '+1y']
    assert f.at['0y', 'growth'] == pytest.approx(0.10) and f.at['+1y', 'growth'] == pytest.approx(0.10)
    assert f.at['0y', 'numberOfAnalysts'] == 20


def test_splits_dividends_news_search():
    s = ff.splits_series([{'date': '2020-08-31', 'numerator': 4, 'denominator': 1}])
    assert s.iloc[0] == 4.0
    d = ff.dividends_series([{'date': '2026-11-12', 'adjDividend': 0.27, 'dividend': 0.27}])
    assert d.iloc[0] == 0.27
    assert ff.news_items([{'title': 'T', 'url': 'u', 'publishedDate': '2026-12-01'}])[0]['link'] == 'u'
    assert ff.search_quotes([{'symbol': 'SAP', 'name': 'SAP SE'}])[0]['quoteType'] == 'EQUITY'


class _Resp:
    def __init__(self, status, payload=None, text=''):
        self.status_code, self._payload, self.text = status, payload, text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture
def fmp(monkeypatch):
    monkeypatch.setattr(fp, '_DENIED_SYMBOLS', set())
    monkeypatch.setattr(fp, '_DENIED_ENDPOINTS', set())
    monkeypatch.setattr(fp, '_LIMIT_CAP', {})
    monkeypatch.setattr(fp, '_PAUSE', {'until': 0.0})
    calls = []

    def answer(url, params=None, timeout=None, headers=None):
        path = url.split('/stable', 1)[1]
        calls.append((path, dict(params or {})))
        sym, limit = (params or {}).get('symbol'), (params or {}).get('limit')
        if sym == 'SAP.DE':
            return _Resp(402, text="'Special Endpoint : This value set for 'symbol' is not available")
        if path.startswith('/historical-chart'):
            return _Resp(402, text='Restricted Endpoint: This endpoint is not available')
        if limit is not None and int(limit) > 5:
            return _Resp(402, text="'Special Parameters : The values for 'limit' must be between 0 and 5")
        if path == '/historical-price-eod/full':
            return _Resp(200, [{'date': '2026-12-11', 'open': 1, 'high': 2, 'low': 0.5, 'close': 1.5, 'volume': 10}])
        if path == '/income-statement':
            return _Resp(200, [{'date': '2026-09-26', 'revenue': 450.0}])
        return _Resp(200, [])

    monkeypatch.setattr(fp._requests, 'get', answer)
    return fp.FMPProvider('test-key'), calls


def test_provider_uses_the_stable_api(fmp):
    p, calls = fmp
    df = p.download('AAPL', period='5d')
    assert list(df.columns) == ['Open', 'High', 'Low', 'Close', 'Volume', 'Adj Close']
    assert calls[0][0] == '/historical-price-eod/full' and calls[0][1]['symbol'] == 'AAPL'


def test_limit_is_learnt_and_retried_once(fmp):
    p, calls = fmp
    assert p.quarterly_income_stmt('AAPL').loc['Total Revenue'].iloc[0] == 450.0
    assert [c[1]['limit'] for c in calls] == [8, 5]
    p.quarterly_income_stmt('MSFT')
    assert calls[-1][1]['limit'] == 5 and len(calls) == 3      # capped right away


def test_denied_symbol_and_endpoint_are_not_asked_again(fmp):
    p, calls = fmp
    assert p.info('SAP.DE') == {} and p.financials('SAP.DE').empty
    assert p.download('SAP.DE', period='5d').empty
    assert len(calls) == 1                                    # only the first profile request
    assert p.download('AAPL', period='5d', interval='1h').empty
    assert p.download('MSFT', period='5d', interval='1h').empty
    assert sum(c[0].startswith('/historical-chart') for c in calls) == 1


def test_rate_limit_pauses_further_requests(fmp, monkeypatch):
    p, _ = fmp
    calls = []
    monkeypatch.setattr(fp._requests, 'get',
                        lambda url, **kw: calls.append(url) or _Resp(429, text='Limit Reach'))
    assert p.download('AAPL', period='5d').empty
    assert p.download('MSFT', period='5d').empty and p.info('MSFT') == {}
    assert len(calls) == 1


@pytest.mark.parametrize('module, cls', [('fmp_provider', 'FMPProvider'), ('eodhd_provider', 'EODHDProvider')])
def test_api_key_never_reaches_the_log(module, cls, monkeypatch, caplog):
    import importlib
    mod = importlib.import_module(f'tradinglib.providers.{module}')
    if module == 'fmp_provider':
        monkeypatch.setattr(mod, '_PAUSE', {'until': 0.0})
    prov = getattr(mod, cls)('SECRET-KEY')

    class Forbidden(_Resp):
        def raise_for_status(self):
            raise RuntimeError('403 for url: https://x/?apikey=SECRET-KEY')

    def broken(url, **kw):
        raise ConnectionError('Max retries exceeded with url: /x?apikey=SECRET-KEY')

    caplog.set_level('DEBUG')
    monkeypatch.setattr(mod._requests, 'get', lambda url, **kw: Forbidden(403))
    assert prov.download('AAPL', period='5d').empty
    monkeypatch.setattr(mod._requests, 'get', broken)
    assert prov.download('AAPL', period='5d').empty
    assert caplog.text and 'SECRET-KEY' not in caplog.text
