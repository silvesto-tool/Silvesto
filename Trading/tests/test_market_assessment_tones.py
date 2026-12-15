"""Tile colours of the dashboard's market situation."""
from tradinglib import market_assessment as ma

DATA = {
    'verdict': 'risk_on',
    'fg': {'score': 41.0, 'band': 'Fear', 'index': '^GDAXI', 'delta_30d': 5.0, 'delta_days': 30},
    'rotation': {'home': {'code': 'DE', 'quadrant': 'Leading', 'rsc': 1.7, 'rsc_prev': 3.8}},
    'correlation': {'value': -0.18, 'regime': 'neutral'},
    'sector': {'universe': 'EU Sectors', 'leader': ('Basic Resources', 6.7, 8.1),
               'laggard': ('Telecom', -6.1, -5.0)},
    'stress': {'index': '^GDAXI', 'score': 27.0, 'level': 'calm', 'divergence': True,
               'bull': 48.0, 'bear': 22.0, 'recovery_level': 'none'},
}


def test_tones_of_a_typical_day():
    assert ma.tile_tones(DATA) == {'fg': 'warn', 'rot': 'good', 'corr': 'neutral',
                                   'sec': 'good', 'flow': 'good'}


def test_limits_and_missing_blocks():
    fg = [ma.tile_tones({'fg': {'score': s}})['fg'] for s in (24, 25, 45, 55, 56)]
    assert fg == ['bad', 'warn', 'neutral', 'neutral', 'good']
    assert ma.tile_tones({'stress': {'level': 'warning', 'divergence': True}}) == {'flow': 'bad'}
    assert ma.tile_tones({'stress': {'level': 'elevated', 'bull': 50, 'bear': 20}}) == {'flow': 'warn'}
    # low score, but more bears than bulls: grey, green only with a recovery
    washed = {'level': 'calm', 'bull': 20.0, 'bear': 45.0, 'recovery_level': 'none'}
    assert ma.tile_tones({'stress': washed}) == {'flow': 'neutral'}
    assert ma.tile_tones({'stress': {**washed, 'recovery_level': 'turning'}}) == {'flow': 'good'}
    assert ma.tile_tones({'sector': {'leader': ('Utilities', 1.0, 0.5)}}) == {'sec': 'warn'}
    assert ma.tile_tones({'fg': None, 'rotation': {'home': None}}) == {}


def test_every_tone_and_state_is_mapped():
    tones = set(ma._QUAD_TONE.values()) | set(ma._CORR_TONE.values()) | set(ma._STRESS_TONE.values())
    assert tones <= set(ma._TONE_RGB)
    assert set(ma._QUAD_TONE) == set(ma._QUAD_KEYS) and set(ma._STRESS_TONE) == set(ma._STRESS_KEYS)


def test_header_renders_with_tiles(tmp_path, monkeypatch):
    at = _render_app(tmp_path, monkeypatch, DATA)
    assert len(at.metric) == 5
    assert any('Vorsicht' in c.value for c in at.caption)


# ── Overall verdict only with enough inputs ──────────────────────────────────

SECTOR = {'universe': 'EU Sectors', 'leader': ('Health Care', 5.0, 5.1), 'laggard': ('Energy', -4.0, -3.0)}
HOME = {'home': {'code': 'DE', 'quadrant': 'Lagging', 'rsc': -1.0, 'rsc_prev': -0.5}}


def test_one_input_alone_gives_no_verdict():
    assert ma._verdict(None, None, SECTOR) == (None, None)
    assert ma._verdict({'score': 20.0}, None, None) == (None, None)
    # cross-asset extremes without the home market are not a rotation value
    assert ma._verdict(None, {'home': None, 'leader': {'code': 'Gold'}}, SECTOR) == (None, None)
    assert ma.verdict_gaps(None, {'home': None}, SECTOR) == ['fg', 'rot']


def test_two_or_three_inputs_judge_as_before():
    assert ma._verdict({'score': 40.0}, None, SECTOR) == ('risk_off', -2.0)
    assert ma._verdict(None, HOME, SECTOR) == ('risk_off', -2.0)
    assert ma._verdict({'score': 50.0}, {'home': {'quadrant': 'Improving'}}, None) == ('neutral', 0.5)
    assert ma._verdict({'score': 60.0}, {'home': {'quadrant': 'Leading'}}, SECTOR) == ('risk_on', 1.0)


def _stub_blocks(monkeypatch, fg=None, rotation=None, sector=None):
    for name, value in (('fear_greed', fg), ('rotation', rotation), ('sector', sector), ('stress', None)):
        monkeypatch.setattr(ma, f'_block_{name}', lambda *a, _v=value, **k: _v)
    monkeypatch.setattr(ma, '_block_correlation', lambda: None)
    monkeypatch.setattr(ma, '_block_best_stocks', lambda *a, **k: None)
    monkeypatch.setattr(ma, '_block_freshness', lambda *a, **k: None)


def test_incomplete_result_is_not_kept_for_the_day(tmp_path, monkeypatch):
    from tradinglib import portfolio_analysis, rotation_cache
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(portfolio_analysis, 'signal_timeframe', lambda u: '1d')
    store = {}
    monkeypatch.setattr(rotation_cache, 'get', store.get)
    monkeypatch.setattr(rotation_cache, 'put', store.__setitem__)
    assess = getattr(ma.assess, '__wrapped__', ma.assess)      # without Streamlit's own cache

    _stub_blocks(monkeypatch, sector=SECTOR)
    assert assess('^GDAXI', '2026-01-05', username='x')['verdict'] is None
    assert store == {}

    # an entry of an older version still carries a verdict from one input
    key = rotation_cache.assessment_key('^GDAXI', 'x', '1d')
    store[key] = {'ticker': '^GDAXI', 'sector': SECTOR, 'verdict': 'risk_off', 'verdict_score': -1.0}
    assert assess('^GDAXI', '2026-01-05', username='x')['verdict'] is None

    _stub_blocks(monkeypatch, fg={'score': 40.0}, sector=SECTOR)      # prices loaded meanwhile
    assert assess('^GDAXI', '2026-01-05', username='x')['verdict'] == 'risk_off'
    assert store[key]['fg'] == {'score': 40.0}

    _stub_blocks(monkeypatch)                                         # complete entry: not recomputed
    assert assess('^GDAXI', '2026-01-05', username='x')['verdict'] == 'risk_off'


def _render_app(tmp_path, monkeypatch, data, lang='de'):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    # the script runs in this process: a stub set inside it would outlive the test
    monkeypatch.setattr(ma, 'assess', lambda *a, **k: data)
    script = tmp_path / 'app.py'
    script.write_text('from tradinglib import i18n, market_assessment as ma\n'
                      f'i18n.load_language({lang!r})\n'
                      'ma.render(username="x")\n', encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    return at


def test_header_names_the_missing_inputs(tmp_path, monkeypatch):
    for lang, label, sector in (('de', 'Zu wenig Daten', 'Stärkster Sektor'),
                                ('en', 'Not enough data', 'Strongest sector')):
        at = _render_app(tmp_path, monkeypatch, {'verdict': None, 'sector': SECTOR}, lang)
        assert label in at.markdown[0].value and 'Risk' not in at.markdown[0].value
        assert 'Fear & Greed (GDAXI), Rotation GDAXI' in at.info[0].value
        assert sector not in at.info[0].value
        assert at.code[0].value.endswith('silvesto.py prices /group:INDEX,CURRENCIES 1d:max')


def test_no_hint_with_a_verdict(tmp_path, monkeypatch):
    at = _render_app(tmp_path, monkeypatch, DATA)
    assert 'Risk-on' in at.markdown[0].value
    assert not at.info and not at.code
