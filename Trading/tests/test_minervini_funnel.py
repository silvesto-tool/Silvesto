"""Minervini im Kandidaten-Trichter, im Briefing und als Kurs-Overlay."""
import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tradinglib import candidates as cand
from tradinglib import minervini as mv


# ── Trichter ─────────────────────────────────────────────────────────────────

# ticker, mtt_pass, mtt_rs, mtt_score, sma50, sma200
_ROWS = (
    ('A', 1, 85.0, 7, 110.0, 100.0),   # Template + starkes RS
    ('B', 1, 50.0, 7, 110.0, 100.0),   # Template, RS zu schwach
    ('C', 0, 90.0, 5, 110.0, 100.0),   # starkes RS, Template verfehlt
    ('D', 1, 0.0, 7, 110.0, 100.0),    # Template, kein Rating berechnet
    ('E', 0, 10.0, 1, 90.0, 100.0),    # Abwaertstrend
)


def _make_db(path):
    day = pd.Timestamp.today().normalize().strftime('%Y-%m-%d 00:00:00')
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE asset_simulation (ticker TEXT, Date TEXT, close REAL, '
                'relvol_ratio REAL, sortino REAL, mtt_pass REAL, mtt_rs REAL, '
                'mtt_score REAL, sma50 REAL, sma200 REAL)')
    con.executemany('INSERT INTO asset_simulation VALUES (?,?,?,?,?,?,?,?,?,?)',
                    [(t, day, 100.0, 1.0, 1.0, p, rs, sc, a, b)
                     for t, p, rs, sc, a, b in _ROWS])
    con.commit()
    con.close()
    info = sqlite3.connect(path.parent / 'asset_info.db')
    info.execute('CREATE TABLE asset_info (ticker TEXT, longName TEXT, shortName TEXT, '
                 'sector TEXT, currency TEXT)')
    info.executemany('INSERT INTO asset_info VALUES (?,?,?,?,?)',
                     [(t, t, t, 'Tech', 'USD') for t, *_ in _ROWS])
    info.commit()
    info.close()
    tick = sqlite3.connect(path.parent / 'yf_tickers.db')
    tick.execute('CREATE TABLE stocks (Ticker TEXT, ISIN TEXT)')
    tick.commit()
    tick.close()


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(cand, 'settings', lambda username: {})
    _make_db(tmp_path / 'asset_simulation_all.db')
    return tmp_path


def _find(**kw):
    base = dict(prefilter='', prefilter_window=1, retest=False, use_rotation=False,
                use_rsc=False, with_signal=False, max_per_sector=0, top_n=50,
                universe=[], trend_mode='mtt')
    base.update(kw)
    return cand.find('tester', 'database', **base)


def _trend_step(steps):
    return next(s for s in steps if s['key'] == 'trend')


def test_mtt_modus_verlangt_template_und_rs(db):
    frame, steps = _find(mtt_rs_min=70)
    assert sorted(frame['ticker']) == ['A']
    step = _trend_step(steps)
    assert step['note_key'] == 'note_trend_mtt' and step['note_args'] == {'rs': 70}


def test_mtt_ohne_rs_schwelle_nur_template(db):
    frame, _ = _find(mtt_rs_min=0)
    assert sorted(frame['ticker']) == ['A', 'B', 'D']


def test_mtt_short_faellt_auf_struktur_zurueck(db):
    frame, steps = _find(direction='short')
    assert sorted(frame['ticker']) == ['E']
    assert _trend_step(steps)['note_key'] == 'note_no_short_mtt'


def test_vorsortierung_nach_rs_rating(db):
    frame, steps = _find(mtt_rs_min=0, rank_col='mtt_rs')
    assert frame['ticker'].tolist()[0] == 'A'
    assert any(s.get('note_args', {}).get('col') == 'mtt_rs' for s in steps)


def test_strategie_vorlage_ueberlagert_nur_ihre_schluessel():
    mine = dict(cand.DEFAULTS, universe=['^GDAXI'], top_n=7, risk_profile='user')
    out = cand.apply_strategy('minervini', mine)
    assert out['trend_mode'] == 'mtt' and out['retest'] is False
    assert out['rank_col'] == 'mtt_rs' and out['mtt_rs_min'] == 70
    assert out['universe'] == ['^GDAXI'] and out['top_n'] == 7
    assert out['risk_profile'] == 'user'
    assert cand.apply_strategy('gibtsnicht', mine) == mine
    # Jede Vorlage spricht nur bekannte Einstellungen an (sonst verwirft
    # save_settings sie still) und nur gueltige Auswahlwerte.
    for preset in cand.STRATEGIES.values():
        assert set(preset) <= set(cand.DEFAULTS)
        assert preset['trend_mode'] in cand.TREND_MODES
        assert preset['rank_col'] in cand.RANK_COLUMNS


def test_uebersetzungen_vorhanden():
    import json
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    keys = ['cand.trend_mtt', 'cand.note_trend_mtt', 'cand.note_no_short_mtt',
            'cand.mtt_rs_min', 'cand.rank_mtt_rs', 'cand.col_mtt_rs',
            'cand.col_mtt_score', 'cand.strategy', 'cand.strategy_load',
            'cand.strategy_loaded', 'cand.strategy_none'] + \
           [f'cand.strategy_{n}' for n in cand.STRATEGIES]
    for lang in ('de', 'en'):
        with open(os.path.join(root, 'locales', f'{lang}.json'), encoding='utf-8') as fh:
            data = json.load(fh)
        assert not [k for k in keys if k not in data], lang


# ── Briefing ─────────────────────────────────────────────────────────────────

def test_briefing_zeigt_rs_und_score(monkeypatch):
    from tradinglib import briefing
    frame = pd.DataFrame({'ticker': ['A', 'D'], 'longName': ['A', 'D'],
                          'mtt_rs': [85.4, 0.0], 'mtt_score': [7.0, 6.0]})
    monkeypatch.setattr(cand, 'find', lambda *a, **k: (frame, []))
    out = briefing.trend_block('tester', 'database')
    assert out['rows'][0]['mtt_rs'] == 85 and out['rows'][0]['mtt_score'] == 7
    assert out['rows'][1]['mtt_rs'] is None          # 0 = nicht berechnet


# ── Overlay ──────────────────────────────────────────────────────────────────

def _daily(close, volume=1_000.0):
    idx = pd.bdate_range('2023-01-02', periods=len(close))
    return pd.DataFrame({'Close': np.asarray(close, dtype=float),
                         'Volume': volume}, index=idx)


def _up_then_crash(n=320, crash_at=300):
    close = 100 * 1.002 ** np.arange(n)
    close[crash_at:] = close[crash_at - 1] * 0.75       # -25 % und seitwaerts
    return close


def test_overlay_einstieg_nach_vorlauf_und_stop_ausstieg():
    out = mv.overlay(_daily(_up_then_crash()))
    entries = out['entry'].dropna()
    exits = out['exit'].dropna()
    assert len(entries) == 1 and len(exits) == 1
    # erst wenn das Template rechnen kann (52-Wochen-Spanne + 200er-Steigung)
    assert out.index.get_loc(entries.index[0]) >= 252
    assert exits.index[0] == out.index[300]             # Stop -8 % gerissen
    assert out['stop'].loc[entries.index[0]] == pytest.approx(entries.iloc[0] * 0.92)
    assert out['stop'].iloc[301:].isna().all()           # flach: keine Stop-Linie
    assert out['stop'].iloc[:out.index.get_loc(entries.index[0])].isna().all()


def test_overlay_ist_kausal():
    daily = _daily(_up_then_crash())
    full = mv.overlay(daily)
    part = mv.overlay(daily.iloc[:290])
    pd.testing.assert_frame_equal(full.iloc[:290], part)


def test_overlay_respektiert_rs_rating():
    daily = _daily(_up_then_crash())
    weak = pd.Series(40.0, index=daily.index)
    assert mv.overlay(daily, rs=weak, rs_min=70)['entry'].dropna().empty
    assert not mv.overlay(daily, rs=weak, rs_min=0)['entry'].dropna().empty
    none = pd.Series(0.0, index=daily.index)            # nicht berechnet -> egal
    assert not mv.overlay(daily, rs=none, rs_min=70)['entry'].dropna().empty


def test_overlay_indikator_auf_tageschart(monkeypatch):
    from tradinglib import four_ps
    from tradinglib.indicator.mvo import Mvo, COLUMNS
    daily = _daily(_up_then_crash())
    monkeypatch.setattr(four_ps, 'load_daily', lambda s, *a, **k: daily)
    monkeypatch.setattr(mv, 'stored_rs', lambda *a, **k: pd.Series(dtype=float))
    chart = daily.iloc[-80:].copy()
    ind = Mvo(chart, symbol='TEST')
    assert set(COLUMNS) <= set(ind.df.columns)
    assert ind.df['mvo_exit'].notna().sum() == 1
    assert ind.df['mvo_sma200'].notna().all()            # volle Historie, nicht 80 Balken
    ind.add_fig()
    assert len(ind.fig.data) >= 6


def test_overlay_indikator_wochenchart_ordnet_ereignis_der_woche_zu(monkeypatch):
    from tradinglib import four_ps
    from tradinglib.indicator.mvo import Mvo
    daily = _daily(_up_then_crash())
    monkeypatch.setattr(four_ps, 'load_daily', lambda s, *a, **k: daily)
    monkeypatch.setattr(mv, 'stored_rs', lambda *a, **k: pd.Series(dtype=float))
    weekly = daily['Close'].resample('W-MON', label='left', closed='left').last()
    ind = Mvo(pd.DataFrame({'Close': weekly}), symbol='TEST')
    hit = ind.df.index[ind.df['mvo_exit'].notna()]
    crash_day = daily.index[300]
    assert len(hit) == 1 and hit[0] <= crash_day < hit[0] + pd.Timedelta(days=7)


def test_overlay_sma_farben_wie_mam(monkeypatch):
    from tradinglib import four_ps
    from tradinglib.indicator.mvo import Mvo
    daily = _daily(_up_then_crash())
    monkeypatch.setattr(four_ps, 'load_daily', lambda s, *a, **k: daily)
    monkeypatch.setattr(mv, 'stored_rs', lambda *a, **k: pd.Series(dtype=float))
    ind = Mvo(daily.iloc[-80:].copy(), symbol='TEST')
    ind.add_fig()
    colors = {tr.name: tr.line.color for tr in ind.fig.data if tr.name.startswith('SMA')}
    assert colors == {'SMA 50': '#000000', 'SMA 150': '#8d9194', 'SMA 200': '#ff1810'}
    ind = Mvo(daily.iloc[-80:].copy(), symbol='TEST', color_sma50='#123456')
    ind.add_fig()
    assert next(tr for tr in ind.fig.data if tr.name == 'SMA 50').line.color == '#123456'
