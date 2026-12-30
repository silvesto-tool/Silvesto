"""Market Overview archive: storage, weekly run, prompt selection, calendar and hint."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from tradinglib import market_overview_archive as moa
from tradinglib import market_overview_page as mo

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def dbdir(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    return tmp_path


def _rec(owner='alice', kind='manual', created='2026-12-05 10:00:00', **kw):
    rec = {'owner': owner, 'kind': kind, 'created': created, 'analysis': f'text {created}',
           'interval': '1d', 'period': '6mo', 'model': 'm1', 'provider': 'p1',
           'prompt': 'PROMPT', 'freetext': '', 'verdict': 'neutral',
           'indicators_data': [{'id': 'AAA', 'close': 1.5}], 'headlines': {'x': ['h']},
           'provider_log': [{'provider': 'p1', 'ok': True}]}
    rec.update(kw)
    return rec


# ── storage ──────────────────────────────────────────────────────────────────

def test_save_and_load_round_trip(dbdir):
    entry_id = moa.save(_rec())
    rec = moa.load(entry_id)
    assert rec['date'] == '2026-12-05'
    assert rec['analysis'] == 'text 2026-12-05 10:00:00'
    assert rec['indicators_data'] == [{'id': 'AAA', 'close': 1.5}]
    assert rec['headlines'] == {'x': ['h']}
    assert rec['provider_log'][0]['provider'] == 'p1'


def test_latest_of_a_day_is_the_last_run(dbdir):
    moa.save(_rec(created='2026-12-05 09:00:00'))
    moa.save(_rec(created='2026-12-05 18:00:00'))
    moa.save(_rec(created='2026-12-04 18:00:00'))
    assert moa.latest('alice', day='2026-12-05')['created'] == '2026-12-05 18:00:00'
    assert moa.latest('alice')['created'] == '2026-12-05 18:00:00'
    assert moa.latest('alice', day='2026-12-01') is None


def test_archives_are_per_user(dbdir):
    moa.save(_rec(owner='alice'))
    moa.save(_rec(owner='bob', created='2026-12-06 10:00:00'))
    assert list(moa.archive('alice')['date']) == ['2026-12-05']
    assert list(moa.archive('bob')['date']) == ['2026-12-06']
    assert moa.latest('carol') is None


def test_no_database_means_empty_archive(dbdir):
    assert moa.archive('alice').empty
    assert moa.latest('alice') is None
    assert not moa.has_weekly('alice', '2026-12-05')
    assert not (dbdir / moa.DB_NAME).exists()


def test_calendar_marks_manual_only_days(dbdir):
    moa.save(_rec(kind='manual', created='2026-12-03 10:00:00'))
    moa.save(_rec(kind='weekly', created='2026-12-05 11:00:00'))
    moa.save(_rec(kind='manual', created='2026-12-05 15:00:00'))
    assert moa.calendar_marks(moa.archive('alice')) == {'2026-12-03': 'ᵐ', '2026-12-05': ''}


def test_weekly_run_is_found_in_the_same_iso_week(dbdir):
    moa.save(_rec(kind='weekly', created='2026-12-05 11:00:00'))   # Saturday
    assert moa.week_start('2026-12-05') == '2026-11-30'
    assert moa.has_weekly('alice', '2026-12-06')                   # Sunday, same week
    assert not moa.has_weekly('alice', '2026-12-07')               # next Monday
    moa.save(_rec(kind='manual', created='2026-12-08 11:00:00', owner='bob'))
    assert not moa.has_weekly('bob', '2026-12-08')                 # manual does not count


# ── risk-off hint ────────────────────────────────────────────────────────────

@pytest.mark.parametrize('now, last, expected', [
    ('risk_off', None, True),
    ('risk_off', {'verdict': 'neutral'}, True),
    ('risk_off', {'verdict': None}, True),
    ('risk_off', {'verdict': 'risk_off'}, False),
    ('neutral', {'verdict': 'risk_on'}, False),
    (None, None, False),
])
def test_refresh_hint_only_when_turned_risk_off(now, last, expected):
    assert moa.needs_refresh_hint(now, last) is expected


def test_cached_verdict_never_computes(dbdir, monkeypatch):
    from tradinglib import market_assessment as ma
    from tradinglib import rotation_cache
    assert ma.cached_verdict('alice') is None                      # nothing stored, no computation
    calls = []
    monkeypatch.setattr(rotation_cache, 'get_recent',
                        lambda key, days=3: calls.append(key) or
                        {'fg': {'score': 20}, 'rotation': {'home': {'quadrant': 'Lagging'}},
                         'sector': {'leader': ['Utilities']}})
    assert ma.cached_verdict('alice') == 'risk_off'
    assert len(calls) == 1


def test_recent_cache_reads_older_days(dbdir, monkeypatch):
    import datetime as dt
    from tradinglib import rotation_cache as rc
    rc.put('k1', {'a': 1})
    with rc.ts.open_db(rc._db_path()) as conn:
        old = (dt.date.today() - dt.timedelta(days=2)).isoformat()
        conn.execute("UPDATE rotation_cache SET day=? WHERE cache_key='k1'", (old,))
        conn.commit()
    assert rc.get('k1') is None                    # today only
    assert rc.get_recent('k1', 3) == {'a': 1}
    assert rc.get_recent('k1', 1) is None
    assert rc.get_recent('missing') is None


# ── prompt selection = page selection ────────────────────────────────────────

class _Conf:
    def __init__(self, values):
        self.values = values

    def get_value(self, key, default=None):
        return self.values.get(key, default)


def test_saved_selection_matches_the_page_order(monkeypatch):
    pool = [('ZZZ', 'ZZZ', 'Krypto z', 'Krypto'), ('^VIX', '^VIX', 'Vix', 'Angstbarometer'),
            ('BBB', 'BBB', 'Stock b', 'USA'), ('AAA', 'AAA', 'Stock a', 'USA'),
            ('GC=F', 'GC=F', 'Gold', 'Metalle'), ('XXX', 'XXX', 'Odd', 'Unbekannt')]
    monkeypatch.setattr(mo, '_load_index_symbols', lambda: pool)
    monkeypatch.setattr(mo, '_CORR_LOCKED_IDS', ['GC=F'])
    conf = _Conf({mo._CFG_INSTRUMENTS_KEY: ['ZZZ', 'AAA', 'XXX', 'GONE'],
                  mo._CFG_SECTIONS_KEY: {'macro': False},
                  mo._CFG_FREETEXT_KEY: 'Und Gold?'})
    sections, symbols, freetext = mo.saved_selection(conf)
    # category order of the page, then pool order; locked always in, unknown dropped
    assert [s[0] for s in symbols] == ['AAA', 'GC=F', 'ZZZ', 'XXX']
    assert sections['macro'] is False
    assert set(sections) == set(mo._SECTION_DEFAULTS)
    assert freetext == 'Und Gold?'


def test_saved_selection_falls_back_to_defaults(monkeypatch):
    pool = [(sid, sid, sid, 'USA') for sid in mo._DEFAULT_INSTRUMENTS] + [('NOPE', 'NOPE', 'n', 'USA')]
    monkeypatch.setattr(mo, '_load_index_symbols', lambda: pool)
    sections, symbols, freetext = mo.saved_selection(_Conf({}))
    ids = {s[0] for s in symbols}
    assert set(mo._DEFAULT_INSTRUMENTS) <= ids and 'NOPE' not in ids
    assert all(sections[k] == d for k, (_l, d) in mo._SECTION_DEFAULTS.items())
    assert freetext == ''


def test_build_prep_feeds_the_prompt_builder(monkeypatch):
    seen = {}
    monkeypatch.setattr(mo, '_compute_for_symbol',
                        lambda did, yf, iv, pd_, ind, conf: {'id': did, 'iv': iv})
    monkeypatch.setattr(mo, '_fetch_sentiment_headlines', lambda: {'h': ['x']})
    monkeypatch.setattr(mo, 'load_edge_context', lambda m, c: ('MACRO' if m else '', 'COT' if c else ''))

    def _prompt(results, symbols, iv, pd_, ind, heads, sections, freetext, macro, cot):
        seen.update(results=results, iv=iv, macro=macro, cot=cot, freetext=freetext)
        return 'P'
    monkeypatch.setattr(mo, '_build_market_prompt', _prompt)
    syms = [('A', 'A', 'a', 'USA'), ('B', 'B', 'b', 'Europa')]
    steps = []
    prep = mo.build_prep(None, '1wk', '2y', ['rsi'], {'macro': True}, syms, 'Q',
                         progress=lambda i, n, d, name: steps.append((i, n, d)))
    assert prep['prompt'] == 'P' and prep['interval'] == '1wk' and prep['freetext'] == 'Q'
    assert [r['id'] for r in prep['results']] == ['A', 'B']
    assert prep['results'][1]['category'] == 'Europa'
    assert steps == [(1, 2, 'A'), (2, 2, 'B')]
    assert seen['macro'] == 'MACRO' and seen['cot'] == ''


# ── weekly run ───────────────────────────────────────────────────────────────

class _Client:
    calls = 0

    def __init__(self, username=None):
        self.provider_name = 'fake'
        self.model_used = 'fake-1'
        self.provider_log = [{'provider': 'fake', 'ok': True}]

    def run_question(self, prompt, max_tokens=0):
        _Client.calls += 1
        assert max_tokens == 2800
        return f'Antwort auf {prompt}'


@pytest.fixture()
def headless(dbdir, monkeypatch):
    from tradinglib import market_assessment
    from tradinglib import system_config as sysconf
    monkeypatch.setattr(sysconf, 'SystemConfig', lambda username=None: _Conf({}))
    monkeypatch.setattr(mo, '_get_active_indicators', lambda conf: ('1d', '6mo', ['rsi']))
    monkeypatch.setattr(mo, 'saved_selection',
                        lambda conf: ({'macro': True}, [('A', 'A', 'a', 'USA')], 'Frage'))
    built = []

    def _prep(conf, iv, pd_, ind, sections, symbols, freetext, **kw):
        built.append((iv, pd_))
        return {'results': [{'id': 'A'}], 'headlines': {}, 'prompt': f'P-{iv}-{pd_}',
                'interval': iv, 'period': pd_, 'indicators': ind, 'freetext': freetext}
    monkeypatch.setattr(mo, 'build_prep', _prep)
    monkeypatch.setattr(market_assessment, 'cached_verdict', lambda username: 'risk_on')
    _Client.calls = 0
    return built


def test_weekly_run_uses_weekly_bars_and_stores(headless):
    res = moa.run_weekly('alice', today='2026-12-05', client_factory=_Client)
    assert res['status'] == 'saved'
    assert headless == [('1wk', '2y')]
    rec = moa.latest('alice')
    assert rec['kind'] == 'weekly' and rec['date'] == '2026-12-05'
    assert rec['analysis'] == 'Antwort auf P-1wk-2y'
    assert rec['verdict'] == 'risk_on' and rec['freetext'] == 'Frage'
    assert rec['model'] == 'fake-1' and rec['interval'] == '1wk'


def test_weekly_run_once_per_week_unless_forced(headless):
    moa.run_weekly('alice', today='2026-12-05', client_factory=_Client)
    assert moa.run_weekly('alice', today='2026-12-06', client_factory=_Client)['status'] == 'skipped'
    assert _Client.calls == 1
    assert moa.run_weekly('alice', today='2026-12-06', force=True,
                          client_factory=_Client)['status'] == 'saved'
    assert len(moa.archive('alice')) == 2


def test_dry_run_sends_and_stores_nothing(headless):
    res = moa.run_weekly('alice', today='2026-12-05', dry=True, client_factory=_Client)
    assert res['status'] == 'dry' and res['prompt'] == 'P-1wk-2y'
    assert _Client.calls == 0 and moa.archive('alice').empty


def test_ai_failure_stores_nothing(headless):
    class _Broken(_Client):
        def run_question(self, prompt, max_tokens=0):
            raise RuntimeError('quota')
    res = moa.run_weekly('alice', today='2026-12-05', client_factory=_Broken)
    assert res['status'] == 'error' and 'quota' in res['error']
    assert moa.archive('alice').empty


def test_cli_rejects_unknown_arguments(capsys):
    assert moa.main(['x', '/user:alice', 'C:/Program Files/Git/dry']) == 2
    assert 'Unknown argument' in capsys.readouterr().out


def test_cli_passes_options(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(moa, 'run_weekly', lambda **kw: seen.update(kw) or
                        {'status': 'dry', 'prompt': 'xx', 'symbols': 3, 'date': 'd'})
    assert moa.main(['x', '/user:alice', '/dry', '/force', '/interval:1d', '/period:6mo']) == 0
    assert seen == {'username': 'alice', 'dry': True, 'force': True,
                    'interval': '1d', 'period': '6mo'}


# ── wiring ───────────────────────────────────────────────────────────────────

def test_command_job_and_texts_are_wired():
    import silvesto
    assert silvesto.COMMANDS['market-overview'] == ('analysis', 'tradinglib.market_overview_archive')
    for name in ('install.ps1', 'install.sh'):
        text = (ROOT / name).read_text(encoding='utf-8')
        if '# private' ':start' not in text:
            continue   # public build: the job plan with the AI jobs is not exported
        assert '"market-overview",       "/user:admin",                        "saturday",' \
               '       "MARKET_OVERVIEW_WEEKLY"' in text
    src = (ROOT / 'tradinglib' / 'market_overview_page.py').read_text(encoding='utf-8')
    src += (ROOT / 'tradinglib' / 'market_overview_archive.py').read_text(encoding='utf-8')
    import re
    keys = set(re.findall(r"t\('(mv\.[a-z0-9_]+)'", src))
    keys |= {'mv.kind_weekly', 'mv.kind_manual'}
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        missing = sorted(k for k in keys if k not in loc)
        assert not missing, (lang, missing)


def test_calendar_grid_keeps_the_briefing_keys():
    from streamlit.testing.v1 import AppTest
    script = (
        "from tradinglib import calendar_grid\n"
        "import streamlit as st\n"
        "st.session_state.setdefault('_brief_month', '2026-12')\n"
        "picked = calendar_grid.month_grid({'2026-12-05': 'ʷ', '2026-12-07': ''}, '2026-12-07', 'brief')\n"
        "st.write(f'picked={picked}')\n"
    )
    at = AppTest.from_string(script, default_timeout=60).run()
    labels = {b.key: b.label for b in at.button}
    assert labels['brief_day_2026-12-05'] == '5ʷ'
    assert labels['brief_day_2026-12-07'] == '7'
    assert at.button(key='brief_day_2026-12-06').disabled
    assert {'brief_prev', 'brief_next'} <= set(labels)
    at.button(key='brief_day_2026-12-05').click().run()
    assert any('picked=2026-12-05' in m.value for m in at.markdown)
