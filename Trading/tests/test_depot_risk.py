"""depot_risk: crisis replay in money, deposits, clusters."""
import numpy as np
import pandas as pd
import pytest

from tradinglib import depot_risk as dr


def _prices(values, start='2007-06-01'):
    idx = pd.bdate_range(start, periods=len(values))
    return pd.DataFrame({'Close': values}, index=idx)


def test_replay_includes_bond_funds_and_reports_money():
    n = 4200          # 2007-06 .. 2023
    up = np.linspace(100, 300, n)
    crash = up.copy()
    gfc = pd.bdate_range('2007-06-01', periods=n)
    mask = (gfc >= '2008-01-02') & (gfc <= '2009-03-09')
    crash[mask] = np.linspace(up[mask][0], up[mask][0] * 0.5, mask.sum())   # -50 % in the window
    after = gfc > '2009-03-09'
    crash[after] = crash[mask][-1] * up[after] / up[after][0]
    positions = pd.DataFrame({'ticker': ['STK', 'BND'], 'longName': ['Stock AG', 'Euro Govt Bond ETF'],
                              'positionValue': [6000.0, 4000.0], 'currency': ['EUR', 'EUR']})
    prices = {'STK': _prices(crash), 'BND': _prices(up)}
    dep, per = dr.all_position_returns(positions, prices, 'EUR')
    assert set(per.columns) == {'STK', 'BND'}          # the bond fund is in the replay
    sc = {s['scenario']: s for s in dr.scenarios(dep, per, 10000.0)}
    g = sc['gfc']
    assert g['coverage'] == pytest.approx(1.0)
    assert -0.32 < g['dd'] < -0.26                    # 60 % of a 50 % fall, bonds rising a bit
    assert g['loss'] == pytest.approx(g['dd'] * 10000.0)


def test_low_coverage_leaves_the_row_empty():
    late = _prices(np.linspace(100, 120, 600), start='2019-06-03')     # no prices in 2008
    early = _prices(np.linspace(100, 90, 4200))
    positions = pd.DataFrame({'ticker': ['NEW', 'OLD'], 'longName': ['', ''],
                              'positionValue': [8000.0, 2000.0], 'currency': ['EUR', 'EUR']})
    dep, per = dr.all_position_returns(positions, {'NEW': late, 'OLD': early}, 'EUR')
    sc = {s['scenario']: s for s in dr.scenarios(dep, per, 10000.0)}
    assert sc['gfc']['coverage'] == pytest.approx(0.2) and np.isnan(sc['gfc']['loss'])


def test_overview_and_clusters():
    scen = [{'scenario': 'gfc', 'loss': -3000.0, 'dd': -0.3, 'total': -0.2, 'coverage': 1.0},
            {'scenario': 'covid', 'loss': -2000.0, 'dd': -0.2, 'total': -0.1, 'coverage': 1.0},
            {'scenario': 'rates', 'loss': np.nan, 'dd': np.nan, 'total': np.nan, 'coverage': 0.3}]
    clus = dr.clusters(pd.Series({'EUR': 50.0, 'USD': 35.0, 'GBP': 15.0}),
                       pd.Series({'Technology': 40.0, 'Energy': 10.0}), 'EUR')
    assert clus == {'currency': 'USD', 'currency_pct': 35.0, 'sector': 'Technology',
                    'sector_pct': 40.0}
    ov = dr.overview(10000.0, 30000.0, 0.16, scen, clus)
    assert ov['wealth'] == 40000 and ov['depot_share'] == pytest.approx(0.25)
    assert ov['vol_total'] == pytest.approx(0.04)
    assert ov['worst']['scenario'] == 'gfc' and ov['worst_of_wealth'] == pytest.approx(-0.075)
    empty = dr.overview(0.0, 0.0, None, [], dr.clusters(None, None, 'EUR'))
    assert empty['worst'] is None and np.isnan(empty['vol_total'])


def test_cash_total_reads_deposits(monkeypatch):
    import tradinglib.system_config as sc

    class Cfg:
        def __init__(self, username=None):
            pass

        def get_value(self, key, default=None):
            assert key == 'wd_banks'
            return [{'bank': 'A', 'amount': 25000.0, 'rate': 2.0}, {'bank': 'B', 'amount': '5000'},
                    {'bank': 'C', 'amount': None}]
    monkeypatch.setattr(sc, 'SystemConfig', Cfg)
    assert dr.cash_total('u') == pytest.approx(30000.0)


def test_review_block_renders(tmp_path, monkeypatch):
    """Whole-wealth block of the depot review with synthetic prices and no deposits."""
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    script = tmp_path / 'app.py'
    script.write_text(
        'import types, numpy as np, pandas as pd\n'
        'from tradinglib import i18n, portfolio_review_page as prp\n'
        'i18n.load_language("de")\n'
        'idx = pd.bdate_range("2007-06-01", periods=4200)\n'
        'prices = {"A": pd.DataFrame({"Close": np.linspace(100, 300, 4200)}, index=idx)}\n'
        'pos = pd.DataFrame({"ticker": ["A"], "longName": ["Alpha AG"], "currency": ["USD"],\n'
        '                    "positionValue": [10000.0]})\n'
        'rv = types.SimpleNamespace(metrics={"total": 10000.0, "depot_vol": 0.2},\n'
        '    currencies=pd.Series({"USD": 100.0}), sectors=pd.Series({"Energy": 100.0}))\n'
        'prp._total_risk(rv, pos, prices, "u", "database", "EUR")\n',
        encoding='utf-8')
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception, at.exception
    assert len(at.metric) == 4 and len(at.dataframe) == 1
    assert any('USD 100 %' in c.value for c in at.caption)
    assert any('Kein Fest- oder Tagesgeld' in c.value for c in at.caption)
