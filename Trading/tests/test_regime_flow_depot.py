"""Regime Flow with a depot as ticker source (stubbed regimes, no DB)."""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

SCRIPT = '''
import numpy as np, pandas as pd
from tradinglib import i18n, regime_flow_page as rf
i18n.load_language("de")
days = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=300)
rows = []
for tk, reg in (("A", 1), ("B", 2), ("C", 0)):
    for d in days:
        rows.append({"ticker": tk, "Date": d, "regime": reg, "relvol_ratio": 1.0, "ewo": 1.0})
rf.compute_regimes = lambda tickers, days_: pd.DataFrame([r for r in rows if r["ticker"] in tickers])
rf.compute_breadth_stress = lambda tickers: {}
rf.load_sector_map = lambda: pd.DataFrame({"ticker": ["A", "B", "C"], "longName": ["Alpha", "Beta", "Gamma"],
                                           "sector_group": ["Tech", "Tech", "Energy"]})
page = rf.RegimeFlowPage(username="u", sys_config=None, portfolio_sources=["own"])
page._portfolio = lambda source: pd.DataFrame({"ticker": ["A", "B", "C", "X"],
                                              "positionValue": [6000.0, 2000.0, 1000.0, 1000.0]})
page.render()
'''


def _run(tmp_path, monkeypatch, choose=None):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    script = tmp_path / 'app.py'
    script.write_text(SCRIPT, encoding='utf-8')
    monkeypatch.syspath_prepend(str(ROOT))
    at = AppTest.from_file(str(script), default_timeout=60).run()
    if choose:
        at.radio(key='rf_source').set_value(choose).run()
    return at


def test_depot_is_offered_as_source(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch)
    assert not at.exception, at.exception
    assert at.radio(key='rf_source').options == ['Monitored Assets', 'Index', 'Eigene Transaktionen']


def test_depot_source_weights_by_value(tmp_path, monkeypatch):
    at = _run(tmp_path, monkeypatch, choose='pf:own')
    assert not at.exception, at.exception
    caps = [c.value for c in at.caption]
    # X has no prices: 10 % of the depot value is reported missing
    assert any('X' in c and '10 %' in c for c in caps), caps
    # of the covered 90 %: A 6/9 bull, B 2/9 bear, C 1/9 sideways
    assert any('Bull 67 %' in c and 'Bear 22 %' in c and 'Seitwärts 11 %' in c for c in caps), caps
    tbl = at.dataframe[0].value
    assert 'Anteil Depot' in tbl.columns
    assert tbl.set_index('Ticker').loc['A', 'Anteil Depot'] == 60.0


def test_locale_keys_in_both_languages():
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        for k in ('flow.pf_weighted', 'flow.pf_missing', 'flow.pf_col_weight',
                  'mm.src_own', 'mm.src_paper', 'mm.src_multi'):
            assert k in loc, (lang, k)
