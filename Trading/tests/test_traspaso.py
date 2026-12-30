"""Traspaso bookings: FIFO lots by acquisition date, carried cost and dates, storage, views."""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest

from tradinglib import traspaso as tr

ROOT = Path(__file__).resolve().parent.parent

# Made-up funds and amounts.
A, B, C = 'FUNDA.F', 'FUNDB.F', 'FUNDC.F'


def _trade(ts, action, ticker, shares, value, **kw):
    return {'timestamp': ts, 'action': action, 'ticker': ticker, 'shares': shares,
            'price': value / shares, 'value': value, 'broker': 'MyBank', **kw}


def _frame(*rows):
    return pd.DataFrame(list(rows))


def _base():
    return _frame(_trade('2020-03-02 12:00:00', 'buy', A, 100, 1000),
                  _trade('2022-05-02 12:00:00', 'buy', A, 50, 800),
                  _trade('2023-01-10 12:00:00', 'sell', A, 30, 450))


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    return tmp_path


# ── lots ─────────────────────────────────────────────────────────────────────

def test_open_lots_fifo_by_acquisition_date():
    lots = tr.open_lots(_base(), A)
    assert [lot['shares'] for lot in lots] == [70, 50]
    assert lots[0]['cost'] == pytest.approx(700)          # 30 of the 2020 units sold
    assert lots[1]['cost'] == pytest.approx(800)
    assert tr.held(_base(), A, until='2022-12-31') == 150  # before the sell
    assert tr.held(_base(), A, until='2019-12-31') == 0


def test_tax_cost_prefers_carried_cost():
    df = pd.DataFrame({'value': [-500.0, 200.0, 300.0], 'cost_basis': [None, 150.0, float('nan')]})
    assert tr.tax_cost(df).tolist() == [500.0, 150.0, 300.0]
    assert tr.tax_cost(df.drop(columns='cost_basis')).tolist() == [500.0, 200.0, 300.0]


# ── plan ─────────────────────────────────────────────────────────────────────

def test_full_traspaso_carries_cost_and_dates():
    rows = tr.plan(_base(), src=A, dst=B, shares_out=120, shares_in=60, amount=2400,
                   date_out='2026-03-02', date_in='2026-03-04', broker='MyBank',
                   dst_meta={'isin': 'ES0138792033', 'name': 'Fund B'})
    out, ins = rows[0], rows[1:]
    tid = out['traspaso_id']
    assert out['action'] == 'sell' and out['ticker'] == A and out['shares'] == 120
    assert out['value'] == 2400 and out['price'] == pytest.approx(20)
    assert out['cost_basis'] == pytest.approx(1500)       # 700 + 800, the gain stays deferred
    assert out['timestamp'] == '2026-03-02 12:00:00'
    assert [r['action'] for r in ins] == ['buy', 'buy'] and {r['traspaso_id'] for r in ins} == {tid}
    assert [r['acq_date'][:10] for r in ins] == ['2020-03-02', '2022-05-02']
    assert [r['cost_basis'] for r in ins] == [pytest.approx(700), pytest.approx(800)]
    assert sum(r['shares'] for r in ins) == pytest.approx(60)
    assert sum(r['value'] for r in ins) == pytest.approx(2400)
    assert all(r['price'] == pytest.approx(40) for r in ins)
    assert ins[0]['timestamp'] == '2026-03-04 12:00:00' and ins[0]['isin'] == 'ES0138792033'
    assert all(r['broker'] == 'MyBank' for r in rows)


def test_partial_traspaso_takes_oldest_units_first():
    rows = tr.plan(_base(), src=A, dst=B, shares_out=80, shares_in=40, amount=1600,
                   date_out='2026-03-02')
    ins = rows[1:]
    assert [r['acq_date'][:10] for r in ins] == ['2020-03-02', '2022-05-02']
    assert [r['shares'] for r in ins] == [pytest.approx(35), pytest.approx(5)]   # 70 + 10 of 80
    assert rows[0]['cost_basis'] == pytest.approx(700 + 160)
    after = pd.concat([_base(), pd.DataFrame(rows)], ignore_index=True)
    left = tr.open_lots(after, A)
    assert [lot['shares'] for lot in left] == [pytest.approx(40)]
    assert left[0]['cost'] == pytest.approx(640) and str(left[0]['acq_date'])[:10] == '2022-05-02'


def test_chained_traspaso_keeps_the_original_dates():
    first = tr.plan(_base(), src=A, dst=B, shares_out=120, shares_in=60, amount=2400,
                    date_out='2026-03-02')
    df = pd.concat([_base(), pd.DataFrame(first)], ignore_index=True)
    # a direct purchase of B after the first traspaso, but acquired later than the carried lots
    df = pd.concat([df, _frame(_trade('2026-04-01 12:00:00', 'buy', B, 10, 450))], ignore_index=True)
    second = tr.plan(df, src=B, dst=C, shares_out=30, shares_in=15, amount=1500, date_out='2026-06-01')
    ins = second[1:]
    assert ins[0]['acq_date'][:10] == '2020-03-02'        # 30 of the 35 units from 2020
    assert len(ins) == 1 and ins[0]['cost_basis'] == pytest.approx(600)


def test_plan_on_the_day_of_a_purchase_sees_it():
    df = _frame(_trade('2026-03-02 09:30:00', 'buy', A, 10, 100))
    rows = tr.plan(df, src=A, dst=B, shares_out=10, shares_in=5, amount=100, date_out='2026-03-02')
    assert rows[0]['cost_basis'] == pytest.approx(100)


@pytest.mark.parametrize('kw, code', [
    ({'dst': A}, 'same_fund'),
    ({'dst': ''}, 'same_fund'),
    ({'date_in': '2026-02-27'}, 'date_order'),
    ({'shares_out': 0}, 'shares'),
    ({'shares_in': 0}, 'shares'),
    ({'amount': 0}, 'amount'),
    ({'src': C}, 'not_held'),
    ({'shares_out': 121}, 'too_many'),
    ({'date_out': '2019-06-01', 'date_in': '2019-06-01'}, 'not_held'),
])
def test_plan_rejects_invalid_input(kw, code):
    args = dict(src=A, dst=B, shares_out=120, shares_in=60, amount=2400, date_out='2026-03-02')
    args.update(kw)
    with pytest.raises(tr.TraspasoError) as e:
        tr.plan(_base(), **args)
    assert e.value.code == code


def test_rounding_noise_counts_as_whole_holding():
    rows = tr.plan(_base(), src=A, dst=B, shares_out=120.0000004, shares_in=60, amount=2400,
                   date_out='2026-03-02')
    assert rows[0]['shares'] == 120


# ── storage ──────────────────────────────────────────────────────────────────

def _old_table(dbdir):
    with sqlite3.connect(dbdir / 'trades.db') as con:
        con.execute('CREATE TABLE trades (timestamp TEXT, action TEXT, ticker TEXT, price REAL, '
                    'value REAL, longName TEXT, isin TEXT, shares REAL, currency TEXT, uuid TEXT, '
                    'fee REAL, tax REAL, broker TEXT)')
        for r in _base().to_dict('records'):
            con.execute('INSERT INTO trades (timestamp, action, ticker, price, value, shares, broker) '
                        'VALUES (?,?,?,?,?,?,?)', (r['timestamp'], r['action'], r['ticker'],
                                                    r['price'], r['value'], r['shares'], r['broker']))


def test_book_list_and_delete(dbdir):
    _old_table(dbdir)
    rows = tr.plan(tr.load_trades(), src=A, dst=B, shares_out=120, shares_in=60, amount=2400,
                   date_out='2026-03-02', date_in='2026-03-04', broker='MyBank')
    assert tr.book(rows) == 3
    with sqlite3.connect(dbdir / 'trades.db') as con:
        types = {r[1]: r[2] for r in con.execute("PRAGMA table_info('trades')")}
        assert types['acq_date'] == 'TEXT' and types['traspaso_id'] == 'TEXT'
        assert types['cost_basis'] == 'REAL'
        assert con.execute('SELECT COUNT(*) FROM trades').fetchone()[0] == 6
    df = tr.load_trades()
    assert tr.held(df, A) == 0 and tr.held(df, B) == pytest.approx(60)
    bk = tr.bookings(df)
    assert len(bk) == 1
    b = bk.iloc[0]
    assert (b.src, b.dst, b.lots, b.broker) == (A, B, 2, 'MyBank')
    assert b.amount == 2400 and b.cost_basis == pytest.approx(1500)
    assert b.shares_out == 120 and b.shares_in == pytest.approx(60)
    assert str(b.date_out.date()) == '2026-03-02' and str(b.date_in.date()) == '2026-03-04'
    assert tr.delete(b.traspaso_id) == 3
    df = tr.load_trades()
    assert len(df) == 3 and tr.held(df, A) == 120 and tr.bookings(df).empty


def test_book_heals_a_timestamp_primary_key(dbdir):
    with sqlite3.connect(dbdir / 'trades.db') as con:
        con.execute('CREATE TABLE trades (timestamp TEXT PRIMARY KEY, action TEXT, ticker TEXT, '
                    'price REAL, value REAL, shares REAL)')
        con.execute("INSERT INTO trades VALUES ('2020-03-02 12:00:00','buy','FUNDA.F',10,1000,100)")
        con.execute("INSERT INTO trades VALUES ('2021-03-02 12:00:00','buy','FUNDA.F',10,500,50)")
    rows = tr.plan(tr.load_trades(), src=A, dst=B, shares_out=150, shares_in=50, amount=2000,
                   date_out='2026-03-02')
    assert len(rows) == 3          # both buy rows share the timestamp of the subscription
    tr.book(rows)
    assert len(tr.load_trades()) == 5


def test_bookings_and_load_without_data(dbdir):
    assert tr.load_trades().empty
    assert tr.bookings(pd.DataFrame()).empty
    assert tr.bookings(_base()).empty
    assert tr.delete('nope') == 0


# ── views read the carried cost ──────────────────────────────────────────────

def test_open_positions_use_carried_cost(monkeypatch):
    from tradinglib import scalable_import as si
    rows = tr.plan(_base(), src=A, dst=B, shares_out=120, shares_in=60, amount=2400,
                   date_out='2026-03-02')
    df = pd.concat([_base(), pd.DataFrame(rows)], ignore_index=True)
    df = df.rename(columns={'value': 'amount'}).assign(longname='', currency='EUR',
                                                       timestamp=pd.to_datetime(df['timestamp']))
    monkeypatch.setattr(si, '_fetch_close_series_for_portfolio', lambda t, p: pd.Series([45.0]))
    monkeypatch.setattr(si, '_lookup_asset_info', lambda t, p: {})
    pos = si._compute_open_positions(df, 'database')
    assert pos['ticker'].tolist() == [B]
    p = pos.iloc[0]
    assert p['avg_price'] == pytest.approx(1500 / 60)       # carried cost, not 2400 / 60
    assert p['unrealized_pnl'] == pytest.approx(60 * 45 - 1500)


# ── texts ────────────────────────────────────────────────────────────────────

def test_every_used_locale_key_exists_in_both_languages():
    used = set(re.findall(r"\bt\('(traspaso\.[a-z_]+)'",
                          (ROOT / 'tradinglib/traspaso_page.py').read_text(encoding='utf-8')))
    codes = set(re.findall(r"TraspasoError\('([a-z_]+)'",
                           (ROOT / 'tradinglib/traspaso.py').read_text(encoding='utf-8')))
    used |= {f'traspaso.err_{c}' for c in codes}
    used |= set(re.findall(r"_t\('(ota\.(?:col_)?traspaso[a-z_]*)'",
                           (ROOT / 'tradinglib/portfolio_analysis.py').read_text(encoding='utf-8')))
    assert len(used) > 40 and len(codes) == 6
    for lang in ('de', 'en'):
        d = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in used if not d.get(k))
        assert not missing, f'{lang}: {missing}'
