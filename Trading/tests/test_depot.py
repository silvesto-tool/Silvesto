"""Own sample depots for non-admin users (tradinglib.depot / depot_sample)."""
import os
import sqlite3

import numpy as np
import pandas as pd
import pytest

from tradinglib import depot, depot_sample

CONFIG = """credentials:
  usernames:
    karl:
      name: Karl
      admin: true
    silvesto:
      name: Video
      admin: false
    guest:
      name: Guest
"""


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Scratch TradingDB with a config.yaml and synthetic price DBs."""
    monkeypatch.setenv('TradingDB', str(tmp_path))
    (tmp_path / 'config.yaml').write_text(CONFIG, encoding='utf-8')
    depot._admin_cache.update(key=None, admins=None)
    days = pd.bdate_range('2024-12-02', '2026-12-04')
    for i, ticker in enumerate(depot_sample.ASSETS):
        close = 50.0 + 10 * i + np.arange(len(days)) * 0.05
        con = sqlite3.connect(tmp_path / f'yf_{ticker}.db')
        pd.DataFrame({'Date': days.strftime('%Y-%m-%d'), 'Close': close}).to_sql(
            'day_data', con, index=False)
        con.close()
    # USD -> EUR for the US stocks: patch the FX lookup to a flat 0.9.
    from tradinglib import fx_history
    monkeypatch.setattr(fx_history, 'per_unit',
                        lambda cur, to, db_path='database': pd.Series(0.9, index=days))
    yield tmp_path
    depot._admin_cache.update(key=None, admins=None)


def _final_state():
    """(closed, open) tickers after replaying depot_sample.TRADES."""
    last = {}
    for _day, action, ticker, _amount in depot_sample.TRADES:
        if action in ('buy', 'sell'):
            last[ticker] = action
    return ({t for t, a in last.items() if a == 'sell'},
            {t for t, a in last.items() if a == 'buy'})


def test_generated_trades_are_consistent():
    days = [d for d, *_ in depot_sample.TRADES]
    assert days == sorted(days)
    assert {t for _d, _a, t, _x in depot_sample.TRADES} <= set(depot_sample.ASSETS)
    closed, open_ = _final_state()
    assert closed and 'EUNL.DE' in open_
    # never more than 8 stock positions at once
    held = set()
    for _day, action, ticker, _amount in depot_sample.TRADES:
        if ticker == 'EUNL.DE' or action == 'dividend':
            continue
        (held.add if action == 'buy' else held.discard)(ticker)
        assert len(held) <= 8


def test_db_name_rules(db):
    assert depot.db_name('karl') == 'trades.db'
    assert depot.db_name('silvesto') == 'trades_silvesto.db'
    assert depot.db_name('guest') == 'trades_guest.db'          # no admin flag
    assert depot.db_name('stranger') == 'trades_stranger.db'    # unknown -> own
    assert depot.db_name('') == 'trades.db'                     # jobs
    assert depot.db_name(None) == 'trades.db'
    assert depot.db_name('admin') == 'trades.db'                # job default name
    assert depot.db_name('silvesto', is_admin=True) == 'trades.db'
    assert depot.db_name('../evil name') == 'trades____evil_name.db'
    assert depot.basket_db_name('karl') == 'scalable_orders.db'
    assert depot.basket_db_name('silvesto') == 'scalable_orders_silvesto.db'


def test_no_config_means_single_user(db):
    os.remove(db / 'config.yaml')
    depot._admin_cache.update(key=None, admins=None)
    assert depot.db_name('anyone') == 'trades.db'


def test_sample_rows(db):
    rows = depot_sample.build_rows(str(db))
    actions = {r['action'] for r in rows}
    assert actions == {'buy', 'sell', 'dividend'}
    assert all(r['currency'] == 'EUR' and r['broker'] == depot_sample.BROKER for r in rows)
    # Positions never go negative and closed ones are fully sold.
    held = {}
    for r in sorted(rows, key=lambda r: r['timestamp']):
        sign = {'buy': 1, 'sell': -1}.get(r['action'], 0)
        held[r['ticker']] = held.get(r['ticker'], 0) + sign * r['shares']
        assert held[r['ticker']] >= 0
    closed, open_ = _final_state()
    assert all(held[t] == 0 for t in closed)
    assert all(held[t] > 0 for t in open_)
    assert sum(r['value'] for r in rows if r['action'] == 'buy') > 40000


def test_ensure_and_reset(db):
    assert depot.ensure('silvesto') is True
    path = db / 'trades_silvesto.db'
    assert path.exists()
    assert depot.ensure('silvesto') is False                    # already there
    con = sqlite3.connect(path)
    n = con.execute('SELECT COUNT(*) FROM trades').fetchone()[0]
    con.execute("DELETE FROM trades WHERE action='buy'")
    con.commit()
    con.close()
    (db / 'scalable_orders_silvesto.db').write_bytes(b'')
    assert depot.reset('silvesto') == n
    con = sqlite3.connect(path)
    assert con.execute('SELECT COUNT(*) FROM trades').fetchone()[0] == n
    con.close()
    assert not (db / 'scalable_orders_silvesto.db').exists()
    assert not (db / 'trades.db').exists()                      # admin depot untouched


def test_ensure_fills_empty_file(db):
    # A reader may have created an empty file before the first login.
    sqlite3.connect(db / 'trades_silvesto.db').close()
    assert depot.ensure('silvesto') is True


def test_admin_depot_is_never_written(db):
    assert depot.ensure('karl') is False
    assert depot.ensure('') is False
    with pytest.raises(PermissionError):
        depot.reset('karl')
    with pytest.raises(PermissionError):
        depot.reset('admin')
    assert not (db / 'trades.db').exists()


def test_readers_use_the_users_depot(db):
    depot.ensure('silvesto')
    from tradinglib import portfolio_map as pm, summary_sources as ss
    from tradinglib.scalable_signals import held_positions

    closed, open_ = _final_state()
    tickers = ss.own_trade_tickers(username='silvesto')
    assert 'EUNL.DE' in tickers and not (closed & set(tickers))
    assert ss.own_trade_tickers(username='karl') == []          # no trades.db here
    orders = pytest.importorskip('tradinglib.ext.scalable_orders')      # extension
    assert orders.isin_map_from_trades(str(db), depot.db_name('silvesto'))['SAP.DE'] == 'DE0007164600'
    assert {p['ticker'] for p in held_positions(str(db), 'trades_silvesto.db')} >= open_
    trades = pm._own_trades(str(db), depot.db_name('silvesto'))
    assert not trades.empty
    assert not (db / 'trades.db').exists()
