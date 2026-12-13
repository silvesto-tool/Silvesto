"""Own depot on a fresh install: asset_info.db exists, but has no table yet."""
import sqlite3

import pandas as pd
import pytest

from tradinglib import bond_mix as bm
from tradinglib import portfolio_map as pm
from tradinglib import portfolio_review as pr


@pytest.fixture
def empty_info(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    sqlite3.connect(tmp_path / 'asset_info.db').execute('VACUUM').connection.close()
    return tmp_path


def _positions():
    return pm._frame([{'ticker': 'AAA.DE', 'longName': 'Alpha', 'strategy': '', 'shares': 3,
                       'positionValue': 300.0, 'gainPct': 5.0}])


def test_enrich_without_master_data_table(empty_info):
    out = pm.enrich(_positions(), db_path='database')
    assert out['ticker'].tolist() == ['AAA.DE']
    assert out.loc[0, 'longName'] == 'Alpha' and out.loc[0, 'sector'] == 'Other'


def test_review_positions_without_master_data_table(empty_info, monkeypatch):
    monkeypatch.setattr(pm, 'load', lambda *a, **k: _positions())
    out = pr.load_positions('own', 'someone', 'database', 'EUR')
    assert out.loc[0, 'positionValue'] == 300.0 and out.loc[0, 'currency'] == ''


def test_bond_returns_without_any_source(monkeypatch):
    monkeypatch.setattr(bm, '_remote_close', lambda *a, **k: pd.Series(dtype=float))
    for region in ('eu', 'us', 'both'):
        returns, durations, info = bm.bond_returns(region)
        assert returns.empty and durations and info


def test_parallel_first_rows_do_not_collide(empty_info):
    """Several threads store the first titles at once, each with other columns."""
    import threading

    from tradinglib.tools import open_db
    from tradinglib.utils import DataUtils

    n, errors = 8, []
    open_db(str(empty_info / 'asset_info.db')).close()      # WAL is set once, not by the threads
    barrier = threading.Barrier(n, timeout=10)

    def store(i):
        conn = sqlite3.connect(empty_info / 'asset_info.db', timeout=10)
        try:
            barrier.wait()
            row = {'ticker': f'T{i}', **{f'shared{k}': 1.0 for k in range(40)}, f'own{i}': 2.0}
            DataUtils.bulk_upsert_dicts(conn, 'asset_info', [row])
        except Exception as exc:
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=store, args=(i,), daemon=True) for i in range(n)]
    [th.start() for th in threads]
    [th.join(timeout=30) for th in threads]
    assert errors == []
    con = sqlite3.connect(empty_info / 'asset_info.db')
    for i in range(n):
        assert con.execute(f"SELECT shared39, own{i} FROM asset_info WHERE ticker = 'T{i}'").fetchone() == (1.0, 2.0)
    con.close()


def test_failed_upsert_releases_the_lock(empty_info):
    from tradinglib.utils import DataUtils
    path = empty_info / 'asset_info.db'
    con = sqlite3.connect(path)
    with pytest.raises(sqlite3.Error):
        DataUtils.bulk_upsert_dicts(con, 'asset_info', [{'ticker': 'A', 'not a column': 1}])
    other = sqlite3.connect(path, timeout=0.1)
    DataUtils.bulk_upsert_dicts(other, 'asset_info', [{'ticker': 'A', 'sector': 'X'}])
    assert other.execute('SELECT sector FROM asset_info').fetchone() == ('X',)
    other.close()
    con.close()


def test_sample_depot_without_prices(empty_info, monkeypatch):
    """No local prices: the first login leaves the depot open, a reset empties it."""
    from tradinglib import depot
    monkeypatch.setattr(depot, 'uses_own_db', lambda *a, **k: True)
    assert depot.ensure('someone') is False
    assert not (empty_info / depot.db_name('someone')).exists()      # filled once prices are there

    con = sqlite3.connect(empty_info / depot.db_name('someone'))
    con.execute('CREATE TABLE trades (ticker TEXT)')
    con.execute("INSERT INTO trades VALUES ('DE0001234567')")
    con.commit()
    con.close()
    assert depot.reset('someone') == 0
    con = sqlite3.connect(empty_info / depot.db_name('someone'))
    assert con.execute('SELECT count(*) FROM trades').fetchone() == (0,)
    con.close()
