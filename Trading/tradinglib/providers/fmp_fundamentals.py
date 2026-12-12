"""Map FMP /stable responses onto the field names the app stores.

The app keeps master data under the key names of ``asset_info`` (``longName``,
``marketCap``, ``debtToEquity`` ...) and statements as frames with one row per
line item (``Total Revenue``, ``Total Assets`` ...) and one column per period
end, newest first. These pure functions turn FMP's JSON into exactly that, so
every consumer (fundamentals tab, quality score, quarterly table) works with
FMP data unchanged. No I/O here; FMPProvider does the requests.

Conventions kept on purpose:
* ``debtToEquity`` and ``dividendYield`` in percent (3.58 = 3.58 %), ratios
  such as margins and returns as fractions (0.25 = 25 %).
* ``Surprise(%)`` in percent, splits as new shares per old share (4:1 -> 4.0).
"""
from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional

import pandas as pd

# FMP exchange code -> exchange code used by the market calendars (graph_tools).
EXCHANGE_CODES = {
    'NASDAQ': 'NMS', 'NYSE': 'NYQ', 'AMEX': 'ASE', 'XETRA': 'GER', 'LSE': 'LSE',
    'EURONEXT': 'PAR', 'SIX': 'ZRH', 'HKSE': 'HKG', 'JPX': 'JPX', 'ASX': 'ASX',
}

INCOME_ROWS = {
    'Total Revenue': 'revenue',
    'Operating Revenue': 'revenue',
    'Cost Of Revenue': 'costOfRevenue',
    'Gross Profit': 'grossProfit',
    'Research And Development': 'researchAndDevelopmentExpenses',
    'Selling General And Administration': 'sellingGeneralAndAdministrativeExpenses',
    'Operating Expense': 'operatingExpenses',
    'Operating Income': 'operatingIncome',
    'EBITDA': 'ebitda',
    'Normalized EBITDA': 'ebitda',
    'EBIT': 'ebit',
    'Interest Income': 'interestIncome',
    'Interest Expense': 'interestExpense',
    'Pretax Income': 'incomeBeforeTax',
    'Tax Provision': 'incomeTaxExpense',
    'Net Income': 'netIncome',
    'Net Income Common Stockholders': 'netIncome',
    'Net Income From Continuing Operation Net Minority Interest': 'netIncomeFromContinuingOperations',
    'Reconciled Depreciation': 'depreciationAndAmortization',
    'Basic EPS': 'eps',
    'Diluted EPS': 'epsDiluted',
    'Basic Average Shares': 'weightedAverageShsOut',
    'Diluted Average Shares': 'weightedAverageShsOutDil',
}

BALANCE_ROWS = {
    'Total Assets': 'totalAssets',
    'Current Assets': 'totalCurrentAssets',
    'Current Liabilities': 'totalCurrentLiabilities',
    'Total Liabilities Net Minority Interest': 'totalLiabilities',
    'Stockholders Equity': 'totalStockholdersEquity',
    'Common Stock Equity': 'totalStockholdersEquity',
    'Total Equity Gross Minority Interest': 'totalEquity',
    'Total Debt': 'totalDebt',
    'Net Debt': 'netDebt',
    'Long Term Debt': 'longTermDebt',
    'Cash And Cash Equivalents': 'cashAndCashEquivalents',
    'Cash Cash Equivalents And Short Term Investments': 'cashAndShortTermInvestments',
    'Net PPE': 'propertyPlantEquipmentNet',
    'Goodwill': 'goodwill',
    'Retained Earnings': 'retainedEarnings',
    'Inventory': 'inventory',
    'Accounts Receivable': 'netReceivables',
    'Accounts Payable': 'accountPayables',
}

CASHFLOW_ROWS = {
    'Operating Cash Flow': 'operatingCashFlow',
    'Capital Expenditure': 'capitalExpenditure',
    'Free Cash Flow': 'freeCashFlow',
    'Stock Based Compensation': 'stockBasedCompensation',
    'Depreciation And Amortization': 'depreciationAndAmortization',
    'Cash Dividends Paid': 'commonDividendsPaid',
    'Repurchase Of Capital Stock': 'commonStockRepurchased',
    'Net Income From Continuing Operations': 'netIncome',
}

# FMP reports the same quantity under different names depending on the endpoint.
_FIELD_ALIASES = {
    'operatingCashFlow': ('operatingCashFlow', 'netCashProvidedByOperatingActivities'),
    'capitalExpenditure': ('capitalExpenditure', 'investmentsInPropertyPlantAndEquipment'),
    'commonDividendsPaid': ('commonDividendsPaid', 'netDividendsPaid', 'dividendsPaid'),
    'accountPayables': ('accountPayables', 'totalPayables'),
}


def _num(value) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return None if f != f else f          # NaN -> None


def _field(rec: dict, name: str) -> Optional[float]:
    for key in _FIELD_ALIASES.get(name, (name,)):
        v = _num(rec.get(key))
        if v is not None:
            return v
    return None


def _first(records) -> dict:
    if isinstance(records, list) and records and isinstance(records[0], dict):
        return records[0]
    return {}


def statement_frame(records: Iterable[dict], rows: dict) -> pd.DataFrame:
    """Rows = line items (app names), columns = period ends, newest first."""
    data = {}
    for rec in records or []:
        if not isinstance(rec, dict) or not rec.get('date'):
            continue
        end = pd.Timestamp(rec['date'])
        col = {}
        for label, name in rows.items():
            v = _field(rec, name)
            if v is not None:
                col[label] = v
        if col:
            data[end] = col
    if not data:
        return pd.DataFrame()
    frame = pd.DataFrame(data)
    frame = frame[sorted(frame.columns, reverse=True)]
    return frame.reindex([r for r in rows if r in frame.index])


def info_dict(profile, quote=None, ratios=None, metrics=None) -> dict:
    """Master data in the key names of ``asset_info``; missing parts are left out."""
    p, q, r, m = _first(profile), _first(quote), _first(ratios), _first(metrics)
    if not p and not q:
        return {}
    out: dict = {}

    def put(key, value):
        if value is None or value == '':
            return
        out[key] = value

    name = p.get('companyName') or q.get('name')
    put('symbol', p.get('symbol') or q.get('symbol'))
    put('longName', name)
    put('shortName', name)
    put('currency', p.get('currency'))
    exchange = p.get('exchange') or q.get('exchange')
    put('exchange', EXCHANGE_CODES.get(str(exchange or '').upper(), exchange))
    put('fullExchangeName', p.get('exchangeFullName'))
    put('sector', p.get('sector'))
    put('industry', p.get('industry'))
    put('country', p.get('country'))
    put('website', p.get('website'))
    put('longBusinessSummary', p.get('description'))
    put('fullTimeEmployees', _num(p.get('fullTimeEmployees')))
    put('isin', (p.get('isin') or '').strip().upper() or None)
    put('quoteType', 'ETF' if p.get('isEtf') else 'MUTUALFUND' if p.get('isFund') else
        ('EQUITY' if p else None))
    put('beta', _num(p.get('beta')))
    put('dividendRate', _num(p.get('lastDividend')))
    put('averageVolume', _num(p.get('averageVolume')))

    price = _num(q.get('price')) or _num(p.get('price'))
    put('currentPrice', price)
    put('regularMarketPrice', price)
    put('previousClose', _num(q.get('previousClose')))
    put('open', _num(q.get('open')))
    put('dayLow', _num(q.get('dayLow')))
    put('dayHigh', _num(q.get('dayHigh')))
    put('fiftyTwoWeekHigh', _num(q.get('yearHigh')))
    put('fiftyTwoWeekLow', _num(q.get('yearLow')))
    put('fiftyDayAverage', _num(q.get('priceAvg50')))
    put('twoHundredDayAverage', _num(q.get('priceAvg200')))
    put('volume', _num(q.get('volume')))
    cap = _num(q.get('marketCap')) or _num(p.get('marketCap')) or _num(m.get('marketCap'))
    put('marketCap', cap)
    if cap and price:
        put('sharesOutstanding', cap / price)

    pe = _num(r.get('priceToEarningsRatioTTM'))
    put('trailingPE', pe)
    if pe and price and pe > 0:
        put('trailingEps', price / pe)
    put('priceToBook', _num(r.get('priceToBookRatioTTM')))
    put('priceToSalesTrailing12Months', _num(r.get('priceToSalesRatioTTM')))
    put('trailingPegRatio', _num(r.get('priceToEarningsGrowthRatioTTM')))
    put('currentRatio', _num(r.get('currentRatioTTM')) or _num(m.get('currentRatioTTM')))
    put('quickRatio', _num(r.get('quickRatioTTM')))
    d2e = _num(r.get('debtToEquityRatioTTM'))
    put('debtToEquity', d2e * 100 if d2e is not None else None)
    put('grossMargins', _num(r.get('grossProfitMarginTTM')))
    put('operatingMargins', _num(r.get('operatingProfitMarginTTM')))
    put('profitMargins', _num(r.get('netProfitMarginTTM')))
    put('ebitdaMargins', _num(r.get('ebitdaMarginTTM')))
    put('payoutRatio', _num(r.get('dividendPayoutRatioTTM')))
    dy = _num(r.get('dividendYieldTTM'))
    put('dividendYield', dy * 100 if dy is not None else None)
    put('bookValue', _num(r.get('bookValuePerShareTTM')))

    # TTM totals from the per-share figures (the keys Yahoo-style master data carry).
    shares = out.get('sharesOutstanding')

    def total(per_share_key):
        v = _num(r.get(per_share_key))
        return v * shares if v is not None and shares else None

    revenue = total('revenuePerShareTTM')
    put('totalRevenue', revenue)
    put('netIncomeToCommon', total('netIncomePerShareTTM'))
    put('operatingCashflow', total('operatingCashFlowPerShareTTM'))
    put('freeCashflow', total('freeCashFlowPerShareTTM'))
    put('totalCash', total('cashPerShareTTM'))
    put('totalDebt', total('interestDebtPerShareTTM'))
    ebitda_margin = _num(r.get('ebitdaMarginTTM'))
    put('ebitda', ebitda_margin * revenue if ebitda_margin is not None and revenue else None)
    sbc_share = _num(m.get('stockBasedCompensationToRevenueTTM'))
    put('stockBasedCompensation', sbc_share * revenue if sbc_share is not None and revenue else None)

    put('returnOnAssets', _num(m.get('returnOnAssetsTTM')))
    put('returnOnEquity', _num(m.get('returnOnEquityTTM')))
    put('enterpriseValue', _num(m.get('enterpriseValueTTM')) or _num(r.get('enterpriseValueTTM')))
    put('enterpriseToEbitda', _num(m.get('evToEBITDATTM')))
    put('enterpriseToRevenue', _num(m.get('evToSalesTTM')))
    return out


def earnings_frame(records, limit: Optional[int] = None) -> pd.DataFrame:
    """Earnings dates, newest first: ``EPS Estimate``, ``Reported EPS``, ``Surprise(%)``."""
    rows, index = [], []
    for rec in records or []:
        if not isinstance(rec, dict) or not rec.get('date'):
            continue
        est, act = _num(rec.get('epsEstimated')), _num(rec.get('epsActual'))
        surprise = (act - est) / abs(est) * 100 if act is not None and est else None
        index.append(pd.Timestamp(rec['date']))
        rows.append({'EPS Estimate': est, 'Reported EPS': act, 'Surprise(%)': surprise})
    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows, index=pd.DatetimeIndex(index, name='Earnings Date'))
    frame = frame.sort_index(ascending=False)
    return frame.head(limit) if limit else frame


def revenue_estimate_frame(records, today: Optional[dt.date] = None) -> pd.DataFrame:
    """Analyst revenue consensus: rows ``0y``/``+1y``, columns ``avg``, ``growth``, ``numberOfAnalysts``."""
    today = pd.Timestamp(today or dt.date.today())
    recs = sorted((r for r in records or [] if isinstance(r, dict) and r.get('date')),
                  key=lambda r: r['date'])
    past = [r for r in recs if pd.Timestamp(r['date']) <= today]
    future = [r for r in recs if pd.Timestamp(r['date']) > today]
    out = {}
    prev = _num(past[-1].get('revenueAvg')) if past else None
    for label, rec in zip(('0y', '+1y'), future[:2]):
        avg = _num(rec.get('revenueAvg'))
        out[label] = {'avg': avg,
                      'growth': (avg / prev - 1) if avg and prev else None,
                      'numberOfAnalysts': _num(rec.get('numAnalystsRevenue'))}
        prev = avg
    return pd.DataFrame(out).T if out else pd.DataFrame()


def splits_series(records) -> pd.Series:
    """New shares per old share by date (4:1 -> 4.0)."""
    data = {}
    for rec in records or []:
        num, den = _num(rec.get('numerator')), _num(rec.get('denominator'))
        if rec.get('date') and num and den:
            data[pd.Timestamp(rec['date'])] = num / den
    return pd.Series(data, dtype=float).sort_index()


def dividends_series(records) -> pd.Series:
    """Dividend per share by ex-date (split-adjusted where FMP provides it)."""
    data = {}
    for rec in records or []:
        v = _num(rec.get('adjDividend')) or _num(rec.get('dividend'))
        if rec.get('date') and v:
            data[pd.Timestamp(rec['date'])] = v
    return pd.Series(data, dtype=float).sort_index()


def news_items(records) -> list:
    return [{'title': r.get('title', ''), 'link': r.get('url', ''),
             'published': r.get('publishedDate')}
            for r in records or [] if isinstance(r, dict) and r.get('title')]


def search_quotes(records) -> list:
    return [{'symbol': r.get('symbol'), 'shortname': r.get('name'), 'longname': r.get('name'),
             'exchange': r.get('exchange'), 'currency': r.get('currency'), 'quoteType': 'EQUITY'}
            for r in records or [] if isinstance(r, dict) and r.get('symbol')]
