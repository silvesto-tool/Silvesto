"""Asset allocation: settings, risk barometer, plan, candidates, page. All values invented."""
import datetime as dt
import json
import re
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tradinglib import asset_allocation as al, asset_allocation_candidates as ac, bond_maturity as mat

ROOT = Path(__file__).resolve().parent.parent
DAY = pd.Timestamp('2026-06-17')


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """The page loads yields by itself; no test may ask the network for them."""
    def refuse(*a, **k):
        raise ConnectionError('offline')
    monkeypatch.setattr(mat.requests, 'get', refuse)


def _series(loans=0.0, spread=2.0, nfci=-0.5, trend=1.0):
    """Calm market up to DAY; *trend* is the factor on the closes of the last months."""
    months = pd.date_range('1988-01-01', '2026-05-01', freq='MS')
    days = pd.bdate_range('1988-01-01', DAY)
    close = pd.Series(1000.0, index=days)
    close['2026-04-15':] = 1000.0 * trend
    weeks = pd.date_range('1988-01-01', DAY, freq='W-FRI')
    return {'loans': pd.Series(loans, index=pd.date_range('1988-01-01', '2026-04-01', freq='QS')),
            'spread': pd.Series(spread, index=days), 'financial': pd.Series(nfci, index=weeks),
            'inflation': pd.Series(100 * 1.02 ** (np.arange(len(months)) / 12), index=months), 'trend': close}


# ------------------------------------------------------------------ settings

def test_settings_are_always_usable():
    assert al.clean(None) == al.DEFAULTS
    good = al.clean({'mode': 'variable', 'stocks': 60, 'bonds': 30, 'commodities': 10, 'band': 8, 'shift': 5})
    assert (good['mode'], good['stocks'], good['band'], good['shift']) == ('variable', 60, 8, 5)
    for bad in ({'stocks': 60, 'bonds': 60, 'commodities': 10}, {'stocks': 95, 'bonds': 5, 'commodities': 0},
                {'stocks': 'x', 'bonds': 40, 'commodities': 10}, {'mode': 'wild'}, {'band': 'x'}):
        assert al.clean(bad) == al.DEFAULTS
    assert al.problem({'stocks': 60, 'bonds': 60, 'commodities': 10}) == 'sum'
    assert al.problem({'stocks': 95, 'bonds': 5, 'commodities': 0}) == 'max'
    assert al.problem({'stocks': 90, 'bonds': 0, 'commodities': 10}) == ''      # stocks plus gold only
    gold = al.clean({'mode': 'variable', 'stocks': 90, 'bonds': 0, 'commodities': 10})
    assert al.target(gold, True) == {'stocks': 80, 'bonds': 10, 'commodities': 10}
    assert al.problem(al.DEFAULTS) == ''


def test_target_moves_only_when_variable_and_alert():
    opt = al.clean({'mode': 'variable'})
    assert al.target(opt, True) == {'stocks': 40, 'bonds': 50, 'commodities': 10}
    assert al.target(opt, False)['stocks'] == 50 and al.target(opt, None)['stocks'] == 50
    assert al.target(al.DEFAULTS, True)['stocks'] == 50
    full = al.clean({'mode': 'variable', 'stocks': 20, 'bonds': 75, 'commodities': 5, 'shift': 20})
    assert al.target(full, True) == {'stocks': 5, 'bonds': 90, 'commodities': 5}       # capped at MAX_CLASS


# ------------------------------------------------------------------ barometer

def test_calm_market_has_no_warning():
    c = al.counts(al.monthly(_series(), DAY))
    assert c['warnings'].iloc[-1] == 0 and c['readable'].iloc[-1] == 5 and c['alert'].iloc[-1] == 0


def test_each_sign_and_the_alert():
    t = al.monthly(_series(loans=12.0, nfci=0.1, trend=0.8), DAY)
    assert [t[n]['warn'].iloc[-1] for n in al.SIGNALS] == [1, 0, 1, 0, 1]
    assert al.decision(t) == {'day': dt.date(2026, 5, 31), 'warnings': 3, 'readable': 5, 'alert': True}
    s = _series()
    s['spread']['2026-05-01':] = 2.3
    assert al.monthly(s, DAY)['spread']['warn'].iloc[-1] == 1
    s['inflation']['2026-01-01':] *= 1.03
    assert al.monthly(s, DAY)['inflation']['warn'].iloc[-1] == 1


def test_a_value_counts_only_once_published():
    s = _series()
    s['loans']['2026-04-01'] = 50.0                     # published 40 days later
    assert al.monthly(s, '2026-05-10')['loans']['warn'].iloc[-1] == 0
    assert al.monthly(s, '2026-05-11')['loans']['warn'].iloc[-1] == 1


def test_the_past_does_not_change_with_later_data():
    rng = np.random.default_rng(3)
    s = {k: v * (1 + rng.normal(0, 0.05, len(v))) for k, v in _series().items()}
    full, cut = al.monthly(s, DAY), al.monthly(s, '2020-03-31')
    pd.testing.assert_frame_equal(full.loc[cut.index], cut, check_freq=False)


def test_missing_month_does_not_shift_the_inflation():
    s = _series()
    want = al.monthly(s, DAY)['inflation']['value'].iloc[-1]
    s['inflation'] = s['inflation'].drop(pd.Timestamp('2025-10-01'))
    assert al.monthly(s, DAY)['inflation']['value'].iloc[-1] == pytest.approx(want)


def test_old_or_missing_series_give_no_verdict():
    s = _series(loans=12.0, nfci=0.1, trend=0.8)
    s['financial'] = s['financial'][:'2026-01-01']
    t = al.monthly(s, DAY)
    assert pd.isna(t['financial']['warn'].iloc[-1]) and al.decision(t)['readable'] == 4
    s['loans'] = pd.Series(dtype=float)
    assert al.decision(al.monthly(s, DAY))['alert'] is None
    nothing = al.monthly({}, DAY)
    assert al.counts(nothing)['readable'].max() == 0 and al.decision(nothing)['alert'] is None


def test_month_end_decides_not_today():
    s = _series(loans=12.0, nfci=0.1)
    s['trend']['2026-06-01':] = 700.0                   # third warning only in the running month
    t = al.monthly(s, DAY)
    assert al.counts(t)['alert'].iloc[-1] == 1 and al.decision(t)['alert'] is False
    assert al.decision(al.monthly(s, '2026-05-31'))['day'] == dt.date(2026, 5, 31)


def test_measure_stores_one_row_per_sign(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    s = _series(loans=12.0)
    by_id = {sid: s[n] for n, sid in al.FRED.items()}

    def fetch(sid):
        if sid == 'NFCI':
            raise OSError('offline')
        return by_id[sid]
    monkeypatch.setattr(al.credit, 'fetch_series', fetch)
    assert al.log().empty
    res = al.measure(str(tmp_path), DAY)
    al.measure(str(tmp_path), DAY)
    assert res['failed'] == ['financial'] and res['warnings'] == 1
    log = al.log()
    assert list(log.index) == ['2026-06-17'] and log['loans'].iloc[0] == 1
    assert pd.isna(log['financial'].iloc[0]) and pd.isna(log['trend'].iloc[0])


# ------------------------------------------------------------------ classes, plan

@pytest.mark.parametrize('ticker, qt, name, want', [
    ('AAA.DE', 'EQUITY', 'Muster AG', 'stocks'),
    ('AAB.DE', 'ETF', 'Muster MSCI World UCITS ETF', 'stocks'),
    ('AAC.DE', 'ETF', 'Muster Euro Government Bond UCITS ETF', 'bonds'),
    ('AAL.DE', 'ETF', 'Muster iBonds Dec 2030 Term € Corp UCITS ETF', 'bonds'),
    ('AAE.DE', 'ETF', 'Muster EUR Overnight Return UCITS ETF', 'bonds'),
    ('AAF.DE', 'ETF', 'Muster European Property Yield UCITS ETF', 'stocks'),
    ('AAG.DE', 'ETF', 'Muster Gold Miners UCITS ETF', 'stocks'),
    ('AAH.DE', 'EQUITY', 'Muster Physical Gold ETC', 'commodities'),
    ('AAI.DE', 'ETF', 'Muster Commodity ex-Agriculture & Livestock UCITS ETF', 'commodities'),
    ('AAJ.DE', 'EQUITY', 'Muster Physical Bitcoin ETP', 'other'),
    ('AAK', 'EQUITY', 'Muster Government Properties, Inc.', 'stocks'),
    ('GC=F', 'FUTURE', 'Gold', 'commodities'),
    ('BTC-EUR', 'CRYPTOCURRENCY', 'Bitcoin EUR', 'other')])
def test_asset_class(ticker, qt, name, want):
    assert al.asset_class(ticker, qt, name) == want


def test_plan_moves_only_outside_the_band():
    pos = pd.DataFrame({'cls': ['stocks', 'stocks', 'bonds', 'commodities'], 'value': [300.0, 240.0, 370.0, 90.0]})
    want = al.target(al.DEFAULTS, None)
    plan, due = al.plan(pos, want, 5)
    assert not due and (plan['move'] == 0).all() and plan['share'].sum() == pytest.approx(100)
    plan, due = al.plan(pos, want, 3)
    assert due and plan['move'].to_dict() == {'stocks': -40.0, 'bonds': 30.0, 'commodities': 10.0}
    plan, due = al.plan(pos[pos['cls'] == 'stocks'], want, 5)
    assert due and plan['move'].sum() == pytest.approx(0) and plan.at['bonds', 'move'] == pytest.approx(216)


# ------------------------------------------------------------------ candidates

def _stocks(n=12):
    i = np.arange(n, dtype=float)
    return pd.DataFrame({
        'name': [f'Muster {chr(65 + k)} AG' for k in range(n)], 'sector': 'Industrials', 'flags': '',
        'currency': 'EUR', 'fwd_pe': 10 + i, 'ev_ebitda': 6 + i, 'pb': 1 + i / 10, 'market_cap': 20.0,
        'returnOnEquity': 0.30 - i / 100, 'returnOnAssets': 0.15 - i / 200, 'operatingMargins': 0.25 - i / 100,
        'dividendYield': 5 - i / 5, 'payoutRatio': 0.5, 'fiveYearAvgDividendYield': 4.0},
        index=[f'T{k}' for k in range(n)])


def test_best_stock_first_and_weak_parts_out():
    ok, why, _ = ac.pick_stocks(ac.rate(_stocks()), {**ac.DEFAULTS, 'per_sector': 10})
    assert ok.index[0] == 'T0' and ok['score'].is_monotonic_decreasing
    assert why['weak_part'] >= 3 and 'T11' not in ok.index


def _balanced(size=2, **columns):
    df = ac.rate(_stocks())
    df[list(ac.PARTS)] = 50.0
    df['score'] = np.arange(90.0, 78.0, -1)
    df['currency'], df['industry'] = 'USD', [f'I{k}' for k in range(12)]
    df['sector'] = ['A'] * 6 + ['B'] * 6
    for c, v in columns.items():
        df[c] = v
    return ac.pick_stocks(df, {**ac.DEFAULTS, 'min_home': 100, 'count': 5, 'per_sector': 1, 'balanced': size})


def test_balanced_list_has_the_same_number_per_sector():
    ok, _, cut = _balanced()
    assert list(ok.index) == ['T0', 'T1', 'T6', 'T7']           # the other limits do not count
    assert cut['sector'] == 8 and not cut['short'] and (cut['main'], cut['abroad']) == ('USD', 0)
    ok, _, cut = _balanced(currency=['USD'] * 4 + ['GBp', 'EUR'] + ['USD'] * 6)
    assert list(ok.index) == ['T0', 'T4', 'T6', 'T7'] and cut['abroad'] == 1
    assert len(_balanced(3)[0]) == 6


def test_balanced_list_repeats_an_industry_only_when_it_must():
    assert list(_balanced(industry=['X', 'X', 'Y'] + ['X'] * 9)[0].index) == ['T0', 'T2', 'T6', 'T7']
    assert list(_balanced(industry='')[0].index) == ['T0', 'T1', 'T6', 'T7']


def test_balanced_list_names_short_sectors_and_counts_a_company_once():
    names = [f'Muster {x}' for x in 'ABCDEF'] + ['Muster A', 'Muster G'] + [f'Muster {x}' for x in 'HIJK']
    ok, why, cut = _balanced(name=names, sector=['A'] * 6 + ['B', 'B'] + ['C'] * 4, market_cap=[20] * 8 + [1] * 4)
    assert list(ok.index) == ['T0', 'T1', 'T7'] and cut['short'] == {'B': 1, 'C': 0}
    assert cut['double'] == 1 and why['size'] == 4


def test_debt_is_no_reason_for_utilities_in_a_balanced_list():
    df = ac.rate(_stocks())
    df['flags'] = 'leverage'
    df.loc['T1', 'flags'] = 'leverage,losses'
    df.loc['T0', 'sector'] = df.loc['T1', 'sector'] = 'Utilities'
    opt = {**ac.DEFAULTS, 'balanced': 2}
    assert ac.reasons(df, opt)[['T0', 'T1', 'T2']].tolist() == ['', 'flags', 'flags']
    assert ac.reasons(df, ac.DEFAULTS)['T0'] == 'flags'


def test_balanced_setting():
    assert [ac.clean({'balanced': v})['balanced'] for v in (0, 2, 3, 1, 'x', None, [2])] == [0, 2, 3, 0, 0, 0, 0]


@pytest.mark.parametrize('column, value, reason', [
    ('market_cap', 1.0, 'size'), ('market_cap', np.nan, 'size'), ('dividendYield', 25.0, 'implausible'),
    ('dividendYield', 1.0, 'yield'), ('dividendYield', np.nan, 'yield'), ('payoutRatio', 1.4, 'payout'),
    ('payoutRatio', 0.0, 'payout'), ('payoutRatio', np.nan, 'payout'), ('flags', 'losses,surprise', 'flags')])
def test_reasons(column, value, reason):
    df = _stocks()
    df.loc['T0', column] = value
    assert ac.reasons(ac.rate(df), ac.DEFAULTS)['T0'] == reason


def test_exceptions_to_the_rules():
    df = _stocks()
    df['sector'] = ac.REAL_ESTATE
    df['payoutRatio'] = 2.0                             # depreciation lowers the profit there
    df.loc['T0', 'flags'] = 'surprise'                  # a missed forecast is no red flag here
    ok, _, _ = ac.pick_stocks(ac.rate(df), ac.DEFAULTS)
    assert ok.index[0] == 'T0' and len(ok) == ac.DEFAULTS['per_sector']


def test_two_listings_of_a_company_count_once():
    df = _stocks()
    df.loc['T1', 'name'] = 'Muster A Aktiengesellschaft'
    ok, _, cut = ac.pick_stocks(ac.rate(df), ac.DEFAULTS)
    assert 'T0' in ok.index and 'T1' not in ok.index and cut['double'] == 1


def _pick(currencies, sectors=None, **opt):
    df = ac.rate(_stocks())
    df['currency'] = currencies
    df[list(ac.PARTS)] = 50.0                           # all of them pass, T0 stays the best
    df['score'] = np.arange(90.0, 78.0, -1)
    if sectors:
        df['sector'] = sectors
    return ac.pick_stocks(df, {**ac.DEFAULTS, 'per_sector': 12, 'count': 6, **opt})


def test_minimum_share_of_the_own_currency():
    cur = ['USD'] * 8 + ['EUR'] * 4
    ok, _, cut = _pick(cur, min_home=0)
    assert list(ok.index) == [f'T{k}' for k in range(6)] and cut['home'] == 0
    ok, _, cut = _pick(cur, min_home=50)
    assert list(ok.index) == ['T0', 'T1', 'T2', 'T8', 'T9', 'T10']          # best of each, by points
    assert (cut['home'], cut['wanted'], cut['length'], cut['sector']) == (3, 3, 6, 0)
    ok, _, cut = _pick(['EUR'] * 8 + ['USD'] * 4, min_home=50)
    assert cut['home'] == 6                             # a minimum, not a quota
    ok, _, cut = _pick(cur, min_home=100)
    assert len(ok) == 6 and (cut['home'], cut['wanted']) == (4, 6)          # filled up with others


def test_sector_limit_counts_both_currencies():
    ok, _, cut = _pick(['USD'] * 8 + ['EUR'] * 4, ['A', 'B'] * 6, per_sector=2, min_home=50)
    assert ok['sector'].value_counts().max() == 2 and len(ok) == 4
    assert cut['home'] == 3 and cut['sector'] == 8 and cut['length'] == 0


def test_price_state_marks_runs_and_crashes(tmp_path):
    days = pd.bdate_range(end=DAY, periods=300)
    paths = {'UP': np.linspace(40, 100, 300), 'FLAT': np.full(300, 50.0),
             'DOWN': np.r_[np.linspace(50, 100, 200), np.linspace(99, 55, 100)],
             'SPLIT': np.r_[np.full(200, 100.0), np.full(100, 25.0)], 'YOUNG': np.linspace(40, 100, 100),
             'OLD': np.full(300, 50.0)}
    for tk, close in paths.items():
        idx = days[-len(close):] - pd.Timedelta(days=30 if tk == 'OLD' else 0)
        with sqlite3.connect(tmp_path / f'yf_{tk}.db') as con:
            pd.DataFrame({'Date': idx.strftime('%Y-%m-%d'), 'Close': close, 'Volume': 1000.0}).to_sql(
                'day_data', con, index=False)
    s = ac.price_state([*paths, 'NONE'], str(tmp_path))
    assert s.index[s['hot']].tolist() == ['UP'] and s.index[s['fallen']].tolist() == ['DOWN']
    assert s.at['DOWN', 'from_high'] == pytest.approx(-45) and s.at['UP', 'from_high'] == 0
    assert s.loc[['SPLIT', 'OLD', 'NONE'], ['ret_12m', 'from_high']].isna().all(axis=None)
    assert np.isnan(s.at['YOUNG', 'ret_12m']) and s.at['YOUNG', 'from_high'] == 0


def test_pence_count_as_pounds():
    assert list(ac.is_home(pd.Series(['GBp', 'GBP', 'EUR', None]), 'GBP')) == [True, True, False, False]


@pytest.mark.parametrize('name, kind, euro', [
    ('Muster Euro Government Bond 7-10Y UCITS ETF', 'government', True),
    ('Muster € Govt Bond 0-1yr UCITS ETF', 'money', True),
    ('Muster $ Treasury Bond 7-10yr UCITS ETF EUR Hedged', 'government', True),
    ('Muster $ Treasury Bond 7-10yr UCITS ETF EUR (Dist)', 'government', False),
    ('Muster Global Aggregate Bond UCITS ETF USD Acc', 'aggregate', False),
    ('Muster € High Yield Corp Bond UCITS ETF', 'risky', True),
    ('Muster iBonds Dec 2030 Term € Corp UCITS ETF', 'fixed_term', True)])
def test_bond_fund_names(name, kind, euro):
    assert ac.kind_of(name, 'bonds') == kind and ac.in_currency(name, 'EUR', 'bonds') is euro


def test_funds_cheap_and_traded_first():
    df = pd.DataFrame({'name': ['Muster A Gov UCITS ETF Acc', 'Muster A Gov UCITS ETF Dist',
                                'Muster B Gov UCITS ETF', 'Muster C Gov UCITS ETF'],
                       'kind': 'government', 'cost': [0.05, 0.05, 0.2, 0.01],
                       'turnover': [9e6, 1e6, 2e6, 1e3]}, index=list('ABCD'))
    assert list(ac.pick_funds(df).index) == ['A', 'C']   # B: same fund, D: hardly traded


# ------------------------------------------------------------------ page

@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    df = _stocks()
    with sqlite3.connect(tmp_path / 'yf_tickers.db') as con:
        con.execute('CREATE TABLE indices (id INTEGER, name TEXT)')
        con.execute("INSERT INTO indices VALUES (1, '^GDAXI')")
        con.execute('CREATE TABLE stocks (id INTEGER, Ticker TEXT)')
        con.execute('CREATE TABLE stock_indices (stock_id INTEGER, index_id INTEGER)')
        con.executemany('INSERT INTO stocks VALUES (?,?)', list(enumerate(df.index)))
        con.executemany('INSERT INTO stock_indices VALUES (?,1)', [(k,) for k in range(len(df))])
    info = pd.DataFrame({
        'ticker': df.index, 'longName': df['name'], 'shortName': None, 'sector': df['sector'], 'industry': 'X',
        'quoteType': 'EQUITY', 'currency': 'EUR', 'financialCurrency': 'EUR', 'marketCap': 20e9,
        'forwardPE': df['fwd_pe'], 'enterpriseToEbitda': df['ev_ebitda'], 'priceToBook': df['pb'],
        'timestamp': '2026-06-14', 'returnOnEquity': df['returnOnEquity'], 'returnOnAssets': df['returnOnAssets'],
        'operatingMargins': df['operatingMargins'], 'dividendYield': df['dividendYield'],
        'payoutRatio': df['payoutRatio'], 'fiveYearAvgDividendYield': 4.0})
    fund = {'ticker': 'GOV.DE', 'longName': 'Muster Euro Government Bond UCITS ETF', 'quoteType': 'ETF',
            'currency': 'EUR', 'netExpenseRatio': 0.1, 'dividendYield': 2.5}
    with sqlite3.connect(tmp_path / 'asset_info.db') as con:
        pd.concat([info, pd.DataFrame([fund])]).to_sql('asset_info', con, index=False)
    days = pd.bdate_range(end=dt.date.today(), periods=300)
    for tk, vol in (('GOV.DE', 50_000), ('^SPX', 0)):
        with sqlite3.connect(tmp_path / f'yf_{tk}.db') as con:
            pd.DataFrame({'Date': days.strftime('%Y-%m-%d'), 'Close': 100.0, 'Volume': vol}).to_sql(
                'day_data', con, index=False)
    return tmp_path


def _app(db, positions, admin=True):
    from streamlit.testing.v1 import AppTest
    code = ('import pandas as pd\n'
            'import tradinglib.asset_allocation_page as p\n'
            f'p.al.positions = lambda *a: pd.DataFrame({positions!r}, columns=["ticker", "name", "value", "cls"])\n'
            'p._positions.clear(); p._table.clear(); p._rated.clear(); p._funds.clear(); p._yields.clear()\n'
            f'p.render("alex", {str(db)!r}, "EUR", is_admin={admin})\n')
    return AppTest.from_string(code, default_timeout=60).run()


def _click(at, label_key):
    from tradinglib.i18n import t
    next(b for b in at.button if b.label == t(label_key)).click().run()


def test_page_switch_and_plan(db, monkeypatch):
    monkeypatch.setattr(al, 'positions', al.positions)   # the app script replaces it
    pos = [('T0', 'Muster A AG', 900.0, 'stocks'), ('GOV.DE', 'Muster Euro Government Bond', 100.0, 'bonds'),
           ('BTC-EUR', 'Bitcoin', 500.0, 'other')]
    at = _app(db, pos)
    assert not at.exception and at.warning and at.radio[0].value == 'fixed'
    move = at.dataframe[0].value.iloc[:, -1].tolist()
    assert [re.sub(r'\D', '', m) for m in move] == ['400', '300', '100'] and move[0].startswith('-')
    at.number_input[0].set_value(60)
    _click(at, 'al.save')
    assert at.error and al.settings('alex')['stocks'] == 50          # 60 + 40 + 10
    at.number_input[1].set_value(30)
    at.radio[0].set_value('variable')
    _click(at, 'al.save')
    assert at.success and not at.exception
    stored = al.settings('alex')
    assert (stored['mode'], stored['stocks'], stored['bonds']) == ('variable', 60, 30)
    assert al.settings('someone')['mode'] == 'fixed'


def test_warning_names_only_the_classes_outside_the_band(db, monkeypatch):
    monkeypatch.setattr(al, 'positions', al.positions)
    al.save_settings('alex', {'stocks': 50, 'bonds': 48, 'commodities': 2})
    at = _app(db, [('T0', 'Muster A AG', 1000.0, 'stocks')])
    from tradinglib.i18n import t
    text = at.warning[0].value
    assert t('al.cls_stocks') in text and t('al.cls_bonds') in text
    assert t('al.cls_commodities') not in text           # 0 % instead of 2 % is within the band


def test_with_deposits_counts_as_bonds():
    pos = pd.DataFrame([('T0', 'Muster A AG', 2000.0, 'stocks')], columns=['ticker', 'name', 'value', 'cls'])
    assert al.with_deposits(pos, 0) is pos and al.with_deposits(pos, None) is pos
    both = al.with_deposits(pos, 8000, 'Festgeld')
    assert list(both['cls']) == ['stocks', 'bonds'] and both['value'].sum() == 10000
    plan, due = al.plan(both, {'stocks': 50.0, 'bonds': 40.0, 'commodities': 10.0}, 5)
    assert plan.loc['stocks', 'share'] == 20 and plan.loc['bonds', 'share'] == 80 and due
    only = al.with_deposits(pos.iloc[:0], 500, 'Festgeld')
    assert len(only) == 1 and only['cls'].iloc[0] == 'bonds'


def test_page_counts_deposits(db, monkeypatch):
    monkeypatch.setattr(al, 'positions', al.positions)
    from tradinglib.i18n import t
    from tradinglib.system_config import SystemConfig
    SystemConfig(username='alex').set_value('wd_banks', [{'bank': 'Bank A', 'amount': 9000, 'rate': 2.0}])
    at = _app(db, [('T0', 'Muster A AG', 1000.0, 'stocks')])
    assert not at.exception
    assert any(t('al.deposits_counted', amount='9.000', cur='EUR') == c.value
               or t('al.deposits_counted', amount='9,000', cur='EUR') == c.value for c in at.caption)
    shares = at.dataframe[0].value.iloc[:, 2].tolist()          # stocks 10 %, bonds 90 %
    assert [re.sub(r'[^\d]', '', s)[:2] for s in shares[:2]] == ['10', '90']


def test_page_candidates(db):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(
        'import tradinglib.asset_allocation_page as p\n'
        'p._rated.clear(); p._funds.clear(); p._positions.clear()\n'
        f'p._candidates("alex", {str(db)!r}, "EUR")\n', default_timeout=60).run()
    assert not at.exception
    stocks = at.dataframe[0].value
    assert 'symbol=T0&' in stocks['ticker'].iloc[0]
    assert stocks['high'].isna().all() and not stocks['note'].str.contains('al\\.').any()    # no prices, no note
    line = next(c.value for c in at.caption if 'EUR' in c.value and '3' in c.value)
    assert not re.search(r'[{}]|al\.cut', line)          # list, reasons and share in one line
    assert at.dataframe[1].value['name'].tolist() == ['Muster Euro Government Bond UCITS ETF']


def test_page_balanced_switch(db):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(
        'import tradinglib.asset_allocation_page as p\n'
        'p._rated.clear(); p._funds.clear(); p._positions.clear()\n'
        f'p._candidates("alex", {str(db)!r}, "EUR")\n', default_timeout=60).run()
    assert at.radio[0].value == 'quality' and at.radio[1].value == 0 and len(at.dataframe[0].value) == 3
    at.radio[1].set_value(2)
    _click(at, 'al.apply')
    assert not at.exception and ac.settings('alex')['balanced'] == 2
    assert len(at.dataframe[0].value) == 2 and not any('al.' in c.value for c in at.caption)


def test_page_without_any_data(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(al, 'positions', al.positions)
    at = _app(tmp_path, [], admin=False)
    assert not at.exception and len(at.info) == 2        # no positions, never measured


def _store_yields(day=None):
    from contextlib import closing
    day = (day or dt.date.today()).isoformat()
    with closing(al.credit._connect()) as con:
        con.executemany('INSERT INTO credit_daily VALUES (?,?,?)', [
            (f'YIELD_EUR_{y}Y', day, v) for y, v in ((2, 2.0), (7, 2.2), (10, 2.4), (20, 3.0), (30, 3.2))])
        con.commit()


def test_page_shows_maturities_and_the_contradiction(db, monkeypatch):
    from tradinglib import bond_mix as bm, risk_profile as rp
    from tradinglib.i18n import t
    monkeypatch.setattr(al, 'positions', al.positions)
    _store_yields()
    pos = [('T0', 'Muster A AG', 500.0, 'stocks'), ('GOV.DE', 'Muster Euro Government Bond', 400.0, 'bonds'),
           ('GOLD', 'Muster Gold', 100.0, 'commodities')]
    at = _app(db, pos)
    assert not at.exception and not at.warning            # balanced and 50 % stocks go together
    shown = next(d.value for d in at.dataframe if t('al.mat_yield') in d.value.columns)
    assert shown[t('al.mat_col')].tolist() == [t(f'bm.mat.{m}') for m in bm.MATURITIES]
    rp.save_settings('alex', {'profile': 'offensive'})
    bm.save_settings('alex', {'horizon': 5, 'target_from_profile': True})
    at = _app(db, pos)
    assert not at.exception and len(at.warning) == 1
    assert t('risk.name_offensive') in at.warning[0].value and t('risk.name_balanced') in at.warning[0].value
    assert any('100 %' in m.value and t('bm.mat.short') in m.value for m in at.markdown)
    assert not any(re.search(r'[{}]|al\.mat', m.value) for m in list(at.markdown) + list(at.caption))


def test_page_without_bonds_names_no_maturity(db, monkeypatch):
    from tradinglib.i18n import t
    monkeypatch.setattr(al, 'positions', al.positions)
    al.save_settings('alex', {'stocks': 80, 'bonds': 0, 'commodities': 20})
    assert t('al.mat_head') not in [s.value for s in _app(db, []).subheader]


def test_texts_and_wiring():
    src = (ROOT / 'tradinglib' / 'asset_allocation_page.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"""['"](al\.[a-z0-9_]+)['"]""", src))
    keys |= {f'al.cls_{c}' for c in al.CLASSES + (al.OTHER,)} | {f'al.mode_{m}' for m in al.MODES}
    keys |= {f'al.{p}_{n}' for p in ('sig', 'read', 'rule') for n in al.SIGNALS}
    keys |= {f'al.opt_{k}{s}' for k in ac.LIMITS for s in ('', '_help')} | {'al.problem_sum', 'al.problem_max'}
    keys |= {f'al.part_{p}{s}' for p in ac.PARTS + ('score',) for s in ('', '_help')}
    keys |= {'al.hot', 'al.fallen', 'al.yield_jump'}
    keys |= {f'al.kind_{k}' for v in ac.SAFE_KINDS.values() for k in v}
    keys |= {f'al.why_{w}' for w in ('size', 'implausible', 'yield', 'payout', 'flags', 'incomplete', 'weak_part')}
    keys |= {f'al.cut_{k}' for k in ('sector', 'length', 'double')}
    keys |= {f'al.cut_only_{k}' for k in ('sector', 'length', 'double')}
    keys |= {f'al.mat_note_{r}' for r in mat.REGION.values()}
    from tradinglib import stock_styles as ss
    keys |= {f'al.style_{s}' for s in ss.STYLES} | {f'al.bt_{r}' for r in ss.REBALANCE}
    keys |= {f'al.reb_{a}' for a in ss.REB_ORDER}
    from tradinglib import currency_mix as cm
    keys |= {f'al.region_{r}' for r in cm.REGIONS} | {f'al.region_name_{r}' for r in cm.REGIONS}
    keys |= {f'al.idle_{r}' for r in ('style', 'balanced', 'regions', 'amount')}
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not keys - set(d), (lang, keys - set(d))
        assert not {k for k in d if k.startswith('al.')} - keys, lang
        assert {'nav.asset_allocation', 'page.asset_allocation', 'error.load_asset_allocation'} <= set(d)
    from tradinglib import app_edition, navigation, system_config
    assert system_config.DEFAULT_SIDEBAR_ITEMS['asset_allocation']
    assert 'asset_allocation' in system_config.SIDEBAR_ITEM_LABEL_KEYS and 'asset_allocation' in navigation.ROUTE_KEYS
    assert app_edition.active_route({'asset_allocation': 'true'}) == 'asset_allocation'
    for f in ('asset_allocation_page.html', 'asset_allocation_page_en.html'):
        assert (ROOT / 'HELP' / f).exists()


def test_cut_text_names_one_reason_in_one_sentence():
    import tradinglib.asset_allocation_page as aap
    from tradinglib.i18n import t
    opt = {**ac.DEFAULTS, 'balanced': 5, 'count': 20}
    cut = {'sector': 63, 'length': 0, 'double': 0, 'home': 0, 'wanted': 0, 'abroad': 0, 'main': 'EUR', 'short': {}}
    text = aap._cut_text(cut, 20, opt, "EUR")
    assert t('al.cut_only_sector', n=63, max=5, count=20) in text
    assert t('al.cut_sector', n=63, max=5, count=20) not in text
    cut.update(length=4, double=2)
    text = aap._cut_text(cut, 20, opt, "EUR")
    assert t('al.cut_missing', n=69) in text and t('al.cut_sector', n=63, max=5, count=20) in text
