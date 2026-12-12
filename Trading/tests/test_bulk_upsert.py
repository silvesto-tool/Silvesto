"""DataUtils.bulk_upsert_dicts: a row only writes the keys it carries."""
import sqlite3

from tradinglib.utils import DataUtils


def _table(conn):
    DataUtils.bulk_upsert_dicts(conn, 'asset_info', [
        {'ticker': 'LLOY.L', 'currency': 'GBp', 'longName': 'Lloyds', 'incomeSheet': 'old'},
        {'ticker': 'SAP.DE', 'currency': 'EUR', 'longName': 'SAP SE', 'incomeSheet': 'old'},
    ])


def test_missing_keys_keep_their_values_within_a_mixed_batch():
    conn = sqlite3.connect(':memory:')
    _table(conn)
    # Throttled run: SAP.DE comes back complete, LLOY.L only with its sheet.
    DataUtils.bulk_upsert_dicts(conn, 'asset_info', [
        {'ticker': 'SAP.DE', 'currency': 'EUR', 'longName': 'SAP SE (new)', 'incomeSheet': 'new'},
        {'ticker': 'LLOY.L', 'incomeSheet': 'new'},
    ])
    rows = dict((t, (c, n, s)) for t, c, n, s in conn.execute(
        'SELECT ticker, currency, longName, incomeSheet FROM asset_info'))
    assert rows['LLOY.L'] == ('GBp', 'Lloyds', 'new')
    assert rows['SAP.DE'] == ('EUR', 'SAP SE (new)', 'new')


def test_new_rows_and_new_columns():
    conn = sqlite3.connect(':memory:')
    _table(conn)
    DataUtils.bulk_upsert_dicts(conn, 'asset_info', [
        {'ticker': 'VOD.L', 'currency': 'GBp', 'sector': 'Telecom', 'tags': ['a', 'b']},
    ])
    row = conn.execute("SELECT currency, sector, tags, longName FROM asset_info "
                       "WHERE ticker='VOD.L'").fetchone()
    assert row == ('GBp', 'Telecom', '["a", "b"]', None)
    assert conn.execute('SELECT COUNT(*) FROM asset_info').fetchone()[0] == 3


def test_explicit_none_still_clears():
    conn = sqlite3.connect(':memory:')
    _table(conn)
    DataUtils.bulk_upsert_dicts(conn, 'asset_info', [{'ticker': 'SAP.DE', 'longName': None}])
    assert conn.execute("SELECT longName, currency FROM asset_info "
                        "WHERE ticker='SAP.DE'").fetchone() == (None, 'EUR')
