"""Briefing: sector universe follows the market index (EU = STOXX 600), US as comparison."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pandas as pd

from tradinglib import briefing as b
from test_briefing import _payload, dbdir  # noqa: F401  (fixture)


def test_universe_follows_market_rule():
    assert b.sector_universe('^GDAXI') == 'eu' and b.sector_universe('^SPX') == 'us'
    assert b.leader_universe({'ticker': '^GDAXI'}) == 'eu'          # archived payload
    assert b.leader_universe({'sector_universe': 'us', 'ticker': '^GDAXI'}) == 'us'
    assert b.leader_universe({}, 'us') == 'us'


def test_eu_sector_mapping():
    assert b.eu_sector('Financial Services', 'Banks - Regional') == 'Banks'
    assert b.eu_sector('Financial Services', 'Insurance - Life') == 'Insurance'
    assert b.eu_sector('Financial Services', 'Asset Management') == 'Fin. Services'
    assert b.eu_sector('Consumer Cyclical', 'Auto Manufacturers') == 'Automobiles'
    assert b.eu_sector('Consumer Cyclical', 'Luxury Goods') == b.OTHER_SECTOR
    assert b.eu_sector('Basic Materials', 'Specialty Chemicals') == 'Chemicals'
    assert b.eu_sector('Basic Materials', 'Steel') == 'Basic Resources'
    assert b.eu_sector('Basic Materials', 'Building Materials') == b.OTHER_SECTOR
    assert b.eu_sector('Communication Services', 'Telecom Services') == 'Telecom'
    assert b.eu_sector('Consumer Defensive', 'Beverages - Brewers') == 'Food & Beverage'
    assert b.eu_sector('Energy', 'Oil & Gas Integrated') == 'Oil & Gas'
    assert b.eu_sector('Real Estate', 'REIT - Office') == b.OTHER_SECTOR
    assert b.eu_sector('', '') == b.OTHER_SECTOR
    # every mapped name has an ETF in the EU universe
    names = {b.eu_sector(s, i) for s, i in [
        ('Technology', ''), ('Healthcare', ''), ('Industrials', ''), ('Utilities', ''),
        ('Financial Services', 'Banks - Diversified'), ('Basic Materials', 'Gold')]}
    assert names <= set(b.sector_etfs('eu'))


def test_eu_sector_table_maps_by_industry_and_keeps_rest():
    sectors = {k: [{'sector': 'Banks', 'etf': 'EXV1.DE', 'ret': 1.0}] for k in ('1d', '1w', '1m', '3m')}
    depots = {'own': {'total': 400.0, 'positions': [
        {'ticker': 'DBK.DE', 'sector': 'Financial Services', 'value': 200.0},
        {'ticker': 'ALV.DE', 'sector': 'Financial Services', 'value': 100.0},
        {'ticker': 'MC.PA', 'sector': 'Consumer Cyclical', 'value': 100.0}]}}
    ind = {'DBK.DE': 'Banks - Regional', 'ALV.DE': 'Insurance - Diversified', 'MC.PA': 'Luxury Goods'}
    rows = b.sector_table(sectors, depots, 'eu', ind)
    by = {r['sector']: r for r in rows}
    assert by['Banks']['w_own'] == 50.0 and by['Insurance']['w_own'] == 25.0
    assert by['Banks']['etf'] == 'EXV1.DE' and by['Banks']['1m'] == 1.0
    assert rows[-1]['sector'] == b.OTHER_SECTOR and rows[-1]['w_own'] == 25.0
    assert rows[-1]['1m'] is None
    assert abs(sum(r['w_own'] for r in rows) - 100.0) < 1e-9
    assert set(by) - {b.OTHER_SECTOR} == set(b.sector_etfs('eu'))


def test_sectors_block_uses_local_and_fetches_missing(monkeypatch):
    from tradinglib import portfolio_review as pr
    idx = pd.bdate_range('2026-06-01', periods=80)
    local = {etf: pd.DataFrame({'Close': range(100, 180)}, index=idx)
             for etf in b.sector_etfs('eu').values() if etf != 'EXH9.DE'}
    monkeypatch.setattr(pr, 'load_prices', lambda tickers, db: {t: local.get(t, pd.DataFrame()) for t in tickers})
    fetched = []

    def remote(tk):
        fetched.append(tk)
        return pd.DataFrame({'Close': range(200, 280)}, index=idx)
    monkeypatch.setattr(b, '_remote_daily', remote)
    out = b.sectors_block('database', 'eu')
    assert fetched == ['EXH9.DE']
    assert {x['sector'] for x in out['1m']} == set(b.sector_etfs('eu'))
    assert set(out) == {'1d', '1w', '1m', '3m'}


def test_compare_skips_sectors_across_universes():
    cur = _payload(1000.0, sectors=('Banks', 'Telecom', 'Insurance'))
    cur['sector_universe'] = 'eu'
    prev = {'date': '2026-12-01', 'payload': _payload(1000.0, sectors=('Energy', 'Tech', 'Health'))}
    assert b.compare(cur, prev)['sectors'] == {}
    prev['payload']['sector_universe'] = 'eu'
    assert b.compare(cur, prev)['sectors']['1m']['out'] == ['Energy', 'Tech', 'Health']


def _eu_report():
    p = _payload(1000.0, sectors=('Banks', 'Telecom', 'Insurance'))
    p['sector_universe'] = 'eu'
    p['market'] = {'ticker': '^GDAXI', 'verdict': 'risk_on', 'fg_score': 33.0,
                   'sector_universe': 'eu', 'sector_leader': 'Basic Resources',
                   'sector_leader_rsc': 6.7, 'sector_laggard': 'Telecom', 'sector_laggard_rsc': -4.2}
    p['sectors_us'] = {k: [{'sector': 'Energy', 'etf': 'XLE', 'ret': 2.0}] for k in ('1d', '1w', '1m', '3m')}
    row = {'sector': 'Banks', 'etf': 'EXV1.DE', '1d': 0.1, '1w': 1.0, '1m': 2.0, '3m': 3.0,
           'w_own': 60.0, 'w_multi': None}
    p['sector_table'] = [row, {**row, 'sector': b.OTHER_SECTOR, 'etf': '', '1d': None, '1w': None,
                               '1m': None, '3m': None, 'w_own': 40.0}]
    p['sector_table_us'] = [{**row, 'sector': 'Energy', 'etf': 'XLE'}]
    return {'date': '2026-12-08', 'kind': 'daily', 'created': '2026-12-08T07:30:00', 'payload': p}


def test_export_labels_universes():
    from tradinglib import briefing_export as be
    from tradinglib import i18n
    i18n.load_language('de')
    h = be.to_html(_eu_report())
    assert 'Sektor-Führer Europa' in h and 'Basic Resources' in h and '+6.7' in h
    assert 'Sektoren Europa (STOXX 600)' in h and 'US-Sektoren zum Vergleich' in h
    assert 'Übrige (ohne STOXX-Sektor)' in h and 'US-Sektor-ETFs' in h


def test_ai_summary_names_region_and_measure():
    txt = b.build_prompt(_eu_report())
    assert 'Sektor-Fuehrer Europa (STOXX 600) nach relativer Staerke' in txt
    assert 'Sektoren Europa Monat: Banks' in txt and 'Sektoren USA (Vergleich) Monat: Energy' in txt
    assert 'Sektor other' not in txt


def test_page_renders_eu_and_us_comparison(dbdir):
    from streamlit.testing.v1 import AppTest
    b.save(_eu_report())
    script = dbdir / 'app.py'
    script.write_text(
        'from tradinglib import i18n, briefing_page\n'
        'i18n.load_language("de")\n'
        'briefing_page.render("karl", "database", date="2026-12-08", kind="daily", is_admin=True)\n',
        encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    assert any(m.label == 'Sektor-Führer Europa' and m.value == 'Basic Resources' for m in at.metric)
    assert any('relative Stärke zum Markt über 30 Wochen (+6.7)' in c.value for c in at.caption)
    md = ' '.join(x.value for x in at.markdown)
    assert 'Sektoren Europa (STOXX 600)' in md and 'US-Sektoren zum Vergleich' in md
    assert any(e.label == 'US-Sektoren zum Vergleich' for e in at.expander)


def test_eu_sector_etfs_match_fund_names():
    """Guard against the shifted list: each name must sit on its own STOXX ETF."""
    from tradinglib import asset_rotation as ar
    from tradinglib import sector_rotation as sr
    assert sr.EU_SECTOR_ETFS['Basic Resources'] == 'EXV6.DE'
    assert sr.EU_SECTOR_ETFS['Technology'] == 'EXV3.DE'
    assert sr.EU_SECTOR_ETFS['Food & Beverage'] == 'EXH3.DE'
    assert sr.EU_SECTOR_ETFS['Utilities'] == 'EXH9.DE'
    assert len(set(sr.EU_SECTOR_ETFS.values())) == len(sr.EU_SECTOR_ETFS)
    assert set(ar.EU_SECTOR_BY_YAHOO.values()) <= set(sr.EU_SECTOR_ETFS.values())


def test_assessment_cache_key_changes_with_sector_list(monkeypatch):
    from tradinglib import rotation_cache as rc
    from tradinglib import sector_rotation as sr
    k1 = rc.assessment_key('^GDAXI', 'karl', '4h')
    assert k1.startswith('assessment|^GDAXI|karl|4h|') and k1 == rc.assessment_key('^GDAXI', 'karl', '4h')
    uni = dict(sr.UNIVERSES['EU Sectors'], etfs={**sr.EU_SECTOR_ETFS, 'Technology': 'XXX.DE'})
    monkeypatch.setitem(sr.UNIVERSES, 'EU Sectors', uni)
    assert rc.assessment_key('^GDAXI', 'karl', '4h') != k1
