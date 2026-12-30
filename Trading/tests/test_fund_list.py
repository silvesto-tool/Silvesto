"""Fund list (ISIN search, storage, group FUNDS, key figures) and the depot field of manual bookings."""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd
import pytest

from tradinglib import data_jobs, depot
from tradinglib import fund_list as fl

ROOT = Path(__file__).resolve().parent.parent

# Made-up listings; only the ISIN format and check digit are real rules.
ISIN_A = 'ES0138792033'
ISIN_B = 'IE00B03HD191'


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    return tmp_path


def _prices(n=5):
    return pd.DataFrame({'Close': np.linspace(10, 11, n)},
                        index=pd.date_range('2026-11-01', periods=n, freq='B'))


def _members(dbdir, group=fl.GROUP):
    with sqlite3.connect(dbdir / fl.TICKERS_DB) as con:
        return sorted(r[0] for r in con.execute(
            'SELECT s.Ticker FROM stocks s JOIN stock_indices si ON si.stock_id = s.id '
            'JOIN indices i ON i.id = si.index_id WHERE i.name = ?', (group,)))


# ── ISIN input ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('isin', [ISIN_A, ISIN_B, 'US0378331005', 'LU0996182563', 'DE0006231004'])
def test_isin_check_digit_accepts_real_isins(isin):
    assert fl.isin_valid(isin)


@pytest.mark.parametrize('isin', ['ES0138792034', 'ES013879203', 'XX', '', '0P00000PAL.F'])
def test_isin_check_digit_rejects_wrong_ones(isin):
    assert not fl.isin_valid(isin)


def test_parse_isins_splits_dedupes_and_reports_rejects():
    valid, rejected = fl.parse_isins(f' {ISIN_A.lower()}\n{ISIN_B}, {ISIN_A};  FOO ')
    assert valid == [ISIN_A, ISIN_B]
    assert rejected == ['FOO']


# ── finding the listing ─────────────────────────────────────────────────────

def test_find_takes_first_fund_listing_with_prices():
    quotes = [{'symbol': 'ABC', 'quoteType': 'EQUITY', 'longname': 'Some share'},
              {'symbol': f'{ISIN_B}.SG', 'quoteType': 'MUTUALFUND'},
              {'symbol': '0p0000test.f', 'quoteType': 'MUTUALFUND', 'longname': 'Test Index Fund'}]
    asked = []

    def history(sym):
        asked.append(sym)
        return _prices() if sym == '0P0000TEST.F' else pd.DataFrame()

    rec = fl.find(ISIN_B, search=lambda i: quotes, history=history,
                  info=lambda s: {'currency': 'EUR'})
    assert rec == {'isin': ISIN_B, 'ticker': '0P0000TEST.F', 'name': 'Test Index Fund', 'currency': 'EUR'}
    # fund listings first: the share was never asked for prices
    assert asked == [f'{ISIN_B}.SG', '0P0000TEST.F']


def test_find_returns_none_without_prices():
    quotes = [{'symbol': 'X.F', 'quoteType': 'MUTUALFUND'}]
    assert fl.find(ISIN_A, search=lambda i: quotes, history=lambda s: pd.DataFrame(),
                   info=lambda s: {}) is None
    assert fl.find(ISIN_A, search=lambda i: [], history=lambda s: _prices(), info=lambda s: {}) is None


def test_find_fills_name_and_currency_from_master_data():
    rec = fl.find(ISIN_A, search=lambda i: [{'symbol': 'Y.F', 'quoteType': 'MUTUALFUND'}],
                  history=lambda s: _prices(), info=lambda s: {'longName': 'Fund Y', 'currency': 'usd'})
    assert rec['name'] == 'Fund Y' and rec['currency'] == 'USD'


def test_find_survives_a_failing_search():
    def boom(_):
        raise RuntimeError('offline')
    assert fl.find(ISIN_A, search=boom, history=lambda s: _prices(), info=lambda s: {}) is None


# ── storage ──────────────────────────────────────────────────────────────────

def test_add_load_and_group_membership(dbdir):
    fl.add({'isin': ISIN_A, 'ticker': '0P0000AAA.F', 'name': 'Fund A', 'currency': 'EUR'})
    fl.add({'isin': ISIN_B, 'ticker': '0P0000BBB.F', 'name': 'Fund B', 'currency': 'EUR'})
    df = fl.load()
    assert df['isin'].tolist() == [ISIN_A, ISIN_B]
    assert _members(dbdir) == ['0P0000AAA.F', '0P0000BBB.F']
    with sqlite3.connect(dbdir / fl.TICKERS_DB) as con:
        assert con.execute('SELECT ISIN FROM stocks WHERE Ticker = ?', ('0P0000AAA.F',)).fetchone()[0] == ISIN_A


def test_existing_ticker_row_is_reused_and_isin_kept(dbdir):
    with sqlite3.connect(dbdir / fl.TICKERS_DB) as con:
        con.execute('CREATE TABLE stocks (id INTEGER PRIMARY KEY AUTOINCREMENT, Ticker TEXT, '
                    'Date TEXT, INVESTED REAL, ISIN TEXT)')
        con.execute("INSERT INTO stocks (Ticker, ISIN) VALUES ('0P0000AAA.F', 'XX0000000000')")
    fl.add({'isin': ISIN_A, 'ticker': '0P0000AAA.F', 'name': 'Fund A', 'currency': 'EUR'})
    with sqlite3.connect(dbdir / fl.TICKERS_DB) as con:
        rows = con.execute('SELECT ISIN FROM stocks WHERE Ticker = ?', ('0P0000AAA.F',)).fetchall()
    assert rows == [('XX0000000000',)]   # one row, a stored ISIN is not overwritten
    fl.add({'isin': ISIN_A, 'ticker': '0P0000AAA.F', 'name': 'Fund A', 'currency': 'EUR'})
    assert _members(dbdir) == ['0P0000AAA.F']   # no second link


def test_user_fields_survive_a_new_search_and_ticker_change_moves_group(dbdir):
    fl.add({'isin': ISIN_A, 'ticker': 'OLD.F', 'name': 'Fund A', 'currency': 'EUR'})
    assert fl.update([{'isin': ISIN_A, 'name': 'My name', 'ter': '0.35', 'benchmark': 'Euro Stoxx 50',
                       'traspaso': True, 'note': '  '}]) == 1
    fl.add({'isin': ISIN_A, 'ticker': 'NEW.F', 'name': 'Search name', 'currency': 'EUR'})
    rec = fl.by_isin(ISIN_A)
    assert rec['ticker'] == 'NEW.F' and rec['name'] == 'My name'
    assert rec['ter'] == pytest.approx(0.35) and rec['benchmark'] == 'Euro Stoxx 50'
    assert rec['traspaso'] == 1 and rec['note'] is None
    assert _members(dbdir) == ['NEW.F']
    assert fl.by_ticker('new.f')['isin'] == ISIN_A


def test_remove_drops_list_entry_and_group_link_only(dbdir):
    fl.add({'isin': ISIN_A, 'ticker': 'A.F', 'name': 'A', 'currency': 'EUR'})
    fl.add({'isin': ISIN_B, 'ticker': 'B.F', 'name': 'B', 'currency': 'EUR'})
    assert fl.remove([ISIN_A, 'XX0000000000']) == 1
    assert fl.load()['isin'].tolist() == [ISIN_B]
    assert _members(dbdir) == ['B.F']
    with sqlite3.connect(dbdir / fl.TICKERS_DB) as con:   # the ticker row stays
        assert con.execute("SELECT COUNT(*) FROM stocks WHERE Ticker = 'A.F'").fetchone()[0] == 1


def test_load_without_database_is_empty(dbdir):
    assert fl.load().empty
    assert fl.by_isin(ISIN_A) is None
    assert fl.remove([ISIN_A]) == 0


# ── key figures ──────────────────────────────────────────────────────────────

def _write_prices(dbdir, ticker, s):
    with sqlite3.connect(dbdir / f'yf_{ticker}.db') as con:
        pd.DataFrame({'Date': s.index.strftime('%Y-%m-%d 00:00:00'), 'Open': s, 'High': s,
                      'Low': s, 'Close': s, 'Volume': 0}).to_sql('day_data', con, index=False)


def test_stats_from_local_prices(dbdir):
    idx = pd.date_range('2022-12-30', '2026-12-30', freq='D')
    s = pd.Series(100.0, index=idx)
    s[s.index > pd.Timestamp('2023-12-30')] = 110.0
    s[s.index > pd.Timestamp('2025-12-30')] = 121.0
    _write_prices(dbdir, 'F.F', s)
    k = fl.stats('F.F')
    assert k['price'] == 121.0 and str(k['price_date']) == '2026-12-30' and str(k['since']) == '2022-12-30'
    assert k['ret_1y'] == pytest.approx(10.0)                     # 110 -> 121
    assert k['ret_3y_pa'] == pytest.approx((1.21 ** (1 / 3) - 1) * 100)


def test_stats_short_or_missing_history(dbdir):
    assert fl.stats('NONE.F')['price'] is None
    _write_prices(dbdir, 'S.F', pd.Series([1.0, 2.0], index=pd.date_range('2026-12-01', periods=2)))
    k = fl.stats('S.F')
    assert k['price'] == 2.0 and k['ret_1y'] is None and k['ret_3y_pa'] is None


def test_table_frame_keeps_numeric_columns_numeric(dbdir):
    fl.add({'isin': ISIN_A, 'ticker': 'A.F', 'name': 'A', 'currency': 'EUR'})
    from tradinglib.fund_list_page import table_frame
    df = table_frame(fl.load())
    # empty cells must be NaN in a float column, never None in an object column
    for c in ('ter', 'price', 'ret_1y', 'ret_3y_pa'):
        assert df[c].dtype == 'float64'
    assert df.loc[0, 'traspaso'] is False or df.loc[0, 'traspaso'] == False  # noqa: E712


def test_fund_prices_job_loads_group_funds():
    lines = data_jobs.fund_prices().command_lines()
    assert len(lines) == 1 and '/group:FUNDS' in lines[0] and '1d:max' in lines[0]


# ── manual bookings: depot and ISIN ─────────────────────────────────────────

def test_entry_brokers_never_offer_an_import_depot():
    opts = depot.entry_brokers(['ScalableCapital', None, 'nan', 'MyBank', 'CaixaBank'])
    assert opts == ['', 'CaixaBank', 'MyBank']
    assert 'ScalableCapital' in depot.IMPORT_BROKERS


def test_broker_key_and_label():
    assert depot.broker_key(None) == depot.broker_key('None') == depot.broker_key(' ') == ''
    assert depot.broker_label('ScalableCapital') == 'Scalable Capital'
    assert depot.broker_label('CaixaBank') == 'CaixaBank'
    assert depot.broker_label(None)          # locale text, not empty


def test_resolve_entry_from_fund_list(dbdir):
    from tradinglib.own_trades_analysis import resolve_entry
    fl.add({'isin': ISIN_A, 'ticker': '0P0000AAA.F', 'name': 'Fund A', 'currency': 'EUR'})
    never = lambda *a: pytest.fail('resolver must not run')   # noqa: E731
    assert resolve_entry('', ISIN_A.lower(), '', resolver=never) == ('0P0000AAA.F', ISIN_A, 'Fund A')
    # a ticker of the list brings ISIN and name; own input wins
    assert resolve_entry('0p0000aaa.f', '', 'Own name', resolver=never) == ('0P0000AAA.F', ISIN_A, 'Own name')


def test_resolve_entry_falls_back_to_isin_resolution(dbdir):
    from tradinglib.own_trades_analysis import resolve_entry
    assert resolve_entry('', ISIN_B, '', resolver=lambda i, p: 'abc.de') == ('ABC.DE', ISIN_B, '')
    # the resolver gives the ISIN back when it knows nothing -> no ticker
    assert resolve_entry('', ISIN_B, '', resolver=lambda i, p: i) == ('', ISIN_B, '')
    assert resolve_entry('', '', '', resolver=lambda i, p: 'X') == ('', '', '')


class _Box:
    def __init__(self, choice):
        self.choice, self.options = choice, None

    def selectbox(self, label, options, key=None, format_func=None):
        self.options = list(options)
        assert all(format_func(o) for o in options)
        return self.choice


def test_depot_filter_shows_box_only_for_several_depots():
    from tradinglib.portfolio_analysis import depot_filter
    raw = pd.DataFrame({'ticker': ['A', 'B', 'C', 'D'],
                        'broker': ['ScalableCapital', 'CaixaBank', None, 'ScalableCapital']})
    box = _Box('CaixaBank')
    assert depot_filter(raw, box)['ticker'].tolist() == ['B']
    assert box.options == ['*', 'CaixaBank', 'ScalableCapital', '']   # rows without depot last
    assert depot_filter(raw, _Box(''))['ticker'].tolist() == ['C']
    assert len(depot_filter(raw, _Box('*'))) == 4
    one = raw[raw['broker'] == 'ScalableCapital']
    silent = _Box('CaixaBank')
    assert len(depot_filter(one, silent)) == 2 and silent.options is None
    assert len(depot_filter(raw.drop(columns='broker'), silent)) == 4


# ── texts and wiring ─────────────────────────────────────────────────────────

def _locales():
    return {lang: json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
            for lang in ('de', 'en')}


def test_every_used_locale_key_exists_in_both_languages():
    used = set()
    for f, pat in (('tradinglib/fund_list_page.py', r"\bt\('([a-z_.0-9]+)'"),
                   ('tradinglib/own_trades_analysis.py', r"_t\('(own_trades\.(?:entry|depot)[a-z_.0-9]*)'"),
                   ('tradinglib/portfolio_analysis.py', r"_t\('(ota\.depot[a-z_.0-9]*)'"),
                   ('tradinglib/depot.py', r"\bt\('([a-z_.0-9]+)'")):
        used |= set(re.findall(pat, (ROOT / f).read_text(encoding='utf-8')))
    used.add('own_trades.tab_funds')
    assert len(used) > 30
    for lang, d in _locales().items():
        missing = sorted(k for k in used if not d.get(k))
        assert not missing, f'{lang}: {missing}'


def test_installer_plans_the_daily_fund_job():
    for name in ('install.ps1', 'install.sh'):
        text = (ROOT / name).read_text(encoding='utf-8')
        if '# private' ':start' not in text:     # public build: no full job plan
            continue
        assert '"1d:1mo /group:FUNDS"' in text and '"YAHOO_D_DATA_FUNDS"' in text
        assert '"1d:5d /group:FUNDS"' in text and '"YAHOO_D_DATA_FUNDS_CLOSE"' in text


# ── Asset Viewer: funds without master data ──────────────────────────────────

def test_fund_ticker_from_url_resolves_exactly(tmp_path, monkeypatch):
    """A fund has no asset_info row; the URL symbol must not go to the fuzzy search."""
    import sqlite3
    from tradinglib import fund_list as fl, search as sr
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'yf_tickers.db') as con:
        con.execute('CREATE TABLE stocks (id INTEGER PRIMARY KEY, Ticker TEXT, Date TEXT, INVESTED TEXT, ISIN TEXT)')
        con.execute("INSERT INTO stocks (Ticker) VALUES ('0P0000TEST.F'), ('0P0000NONAME.F')")
    with sqlite3.connect(tmp_path / fl.DB_NAME) as con:
        con.execute('CREATE TABLE funds (isin TEXT PRIMARY KEY, ticker TEXT, name TEXT, currency TEXT, ter REAL, '
                    'benchmark TEXT, traspaso INTEGER, note TEXT, added TEXT)')
        con.execute("INSERT INTO funds (isin, ticker, name) VALUES ('XX0000000001', '0P0000TEST.F', 'Test Index Fund')")
    assert fl.names() == {'0P0000TEST.F': 'Test Index Fund'}
    assert sr.local_name('0P0000TEST.F') == 'Test Index Fund'
    assert sr.local_name('0P0000NONAME.F') == ''
    assert sr.local_name('NOT.THERE') is None
    f = sr.FullTextSearch.__new__(sr.FullTextSearch)
    f.symbol, f.ticker_selected, f.ticker_selected_longname = '0P0000TEST.F', '', ''
    f.get_full_record = lambda t: None
    f.search = lambda q: [{'ticker': 'WRONG', 'longName': 'Some other asset'}]
    f.auto_resolve()
    assert (f.ticker_selected, f.ticker_selected_longname) == ('0P0000TEST.F', 'Test Index Fund')


def test_fetch_details_loads_only_what_is_missing(monkeypatch):
    from tradinglib import fund_list as fl, on_demand_loader as odl
    monkeypatch.setattr(odl, '_info_present', lambda t, p: t == 'HAS.F')
    monkeypatch.setattr(odl, '_ohlc_present', lambda t, p: t != 'NEW.F')
    calls = {}
    res = fl.fetch_details(['HAS.F', 'NEW.F', 'NEW.F', ''],
                           info=lambda ts, p: calls.setdefault('info', ts) and 0,
                           prices=lambda t, p: calls.setdefault('px', []).append(t) or True)
    assert calls == {'info': ['NEW.F'], 'px': ['NEW.F']}
    assert res == {'info': 0, 'info_failed': 1, 'prices': 1}


def test_fetch_details_survives_a_failing_loader(monkeypatch):
    from tradinglib import fund_list as fl, on_demand_loader as odl
    monkeypatch.setattr(odl, '_info_present', lambda t, p: False)
    monkeypatch.setattr(odl, '_ohlc_present', lambda t, p: True)

    def boom(ts, p):
        raise RuntimeError('offline')
    assert fl.fetch_details(['A.F'], info=boom) == {'info': 0, 'info_failed': 1, 'prices': 0}


def test_short_history_flags_listings_without_a_price_history(tmp_path, monkeypatch):
    import sqlite3
    from tradinglib import fund_list as fl
    monkeypatch.setenv('TradingDB', str(tmp_path))
    days = pd.bdate_range('2025-01-02', periods=40)
    for tk, n in (('LONG.F', 40), ('ONE.F', 1)):
        with sqlite3.connect(tmp_path / f'yf_{tk}.db') as con:
            pd.DataFrame({'Date': days[:n].strftime('%Y-%m-%d 00:00:00'), 'Open': 1.0, 'High': 1.0,
                          'Low': 1.0, 'Close': 1.0, 'Volume': 0}).to_sql('day_data', con, index=False)
    assert fl.short_history(['LONG.F', 'ONE.F', 'MISSING.F', '']) == ['ONE.F', 'MISSING.F']
    assert fl.stats('ONE.F')['days'] == 1 and fl.stats('LONG.F')['days'] == 40


def test_key_data_header_isin(tmp_path, monkeypatch):
    import sqlite3
    from tradinglib import headlines as hl
    monkeypatch.setenv('TradingDB', str(tmp_path))
    assert hl.isin_of('ANY.F') == ''                         # no yf_tickers.db
    with sqlite3.connect(tmp_path / 'yf_tickers.db') as con:
        con.execute('CREATE TABLE stocks (id INTEGER PRIMARY KEY, Ticker TEXT, Date TEXT, INVESTED TEXT, ISIN TEXT)')
        con.execute("INSERT INTO stocks (Ticker, ISIN) VALUES ('FUND.F', 'LU0000000001'), ('NONE.F', 'None')")
    assert hl.isin_of('FUND.F', 0) == 'LU0000000001'           # missing master value arrives as 0
    assert hl.isin_of('FUND.F', 'ie0000000002') == 'IE0000000002'
    assert hl.isin_of('NONE.F') == '' and hl.isin_of('OTHER.F', 'nan') == ''
