"""Per-user briefings: admins share one archive, other users get their own."""
import os
import sqlite3
import sys
import textwrap

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from tradinglib import briefing as b
from tradinglib import depot


@pytest.fixture(autouse=True)
def _strategy_engine(monkeypatch):
    """These tests describe the admins' briefing with the Multi depot (strategy extension)."""
    from tradinglib import ext_availability
    monkeypatch.setattr(ext_availability, 'STRATEGY_ENGINE_AVAILABLE', True)

from test_briefing import _AI, _Push, _payload, dbdir  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def admins(monkeypatch):
    monkeypatch.setattr(depot, '_admins', lambda: {'karl'})


def _user_payload(total=500.0):
    p = _payload(total)
    p['depots'] = {'own': p['depots']['own']}
    return p


def test_owner_and_sources():
    assert b.owner('karl') == b.ADMIN_OWNER and b.owner('admin') == b.ADMIN_OWNER
    assert b.owner('silvesto') == 'silvesto'
    assert b.owner('silvesto', is_admin=True) == b.ADMIN_OWNER
    assert b.sources_for('karl') == ('own', 'multi')
    assert b.sources_for('silvesto') == ('own',)


def test_old_archive_is_migrated_to_the_admins(dbdir):
    with sqlite3.connect(dbdir / b.DB_NAME) as con:
        con.execute('CREATE TABLE reports (date TEXT NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL, '
                    'payload TEXT NOT NULL, ai_text TEXT, push_text TEXT, sent INTEGER DEFAULT 0, '
                    'PRIMARY KEY (date, kind))')
        con.execute("INSERT INTO reports VALUES ('2026-12-02', 'daily', 'x', '{}', 'KI', 'push', 1)")
    rep = b.load('2026-12-02')
    assert rep['sent'] and rep['ai_text'] == 'KI' and rep['owner'] == b.ADMIN_OWNER
    assert b.load('2026-12-02', who='silvesto') is None
    with sqlite3.connect(dbdir / b.DB_NAME) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {'reports'}


def test_user_run_has_no_ai_no_push_and_its_own_archive(dbdir, monkeypatch):
    b.save({'date': '2026-12-02', 'kind': 'daily', 'created': 'x', 'payload': _payload(1000.0),
            'ai_text': 'Admin-KI'})
    b.save({'date': '2026-12-01', 'kind': 'daily', 'created': 'x', 'payload': _payload(9999.0)})
    monkeypatch.setattr(b, 'collect', lambda *a, **k: _user_payload(500.0))
    ai, push = _AI(), _Push()
    rep = b.run('silvesto', today='2026-12-02', ai_client=ai, notifier=push)
    assert rep['owner'] == 'silvesto' and not rep['sent'] and rep['ai_text'] == ''
    assert ai.prompts == [] and push.sent == []
    # the admins' report of the same day is untouched
    assert b.load('2026-12-02')['ai_text'] == 'Admin-KI'
    assert b.load('2026-12-02', who='silvesto')['payload']['depots']['own']['total'] == 500.0
    # no comparison with the admins' depot of yesterday
    assert rep['payload']['changes_day'] == {}
    assert list(b.archive(who='silvesto')['date']) == ['2026-12-02']
    assert set(b.archive()['date']) == {'2026-12-01', '2026-12-02'}


def test_user_collect_skips_multi_and_reads_the_own_trails(dbdir, monkeypatch):
    from tradinglib import own_trades_analysis as ota
    seen = {}

    def upd(db_path, currency, mult, db_name='trades.db', **k):
        seen['update'] = db_name
        return {'updated': [], 'no_price': [], 'fx_failed': []}

    def load_trails(db_path, tickers=None, db_name='trades.db'):
        seen['load'] = db_name
        import pandas as pd
        return pd.DataFrame(columns=['ticker', 'last_price', 'trail_stop', 'high_water_mark',
                                     'dist_to_trail', 'breached'])
    monkeypatch.setattr(ota, 'update_trails', upd)
    monkeypatch.setattr(ota, 'load_trails', load_trails)
    sources = []
    monkeypatch.setattr(b, 'depot_block', lambda src, *a, **k: sources.append(src) or {'source': src, 'n': 0})
    for name in ('market_block', 'sectors_block', 'trend_block', 'events_block', 'news_block'):
        monkeypatch.setattr(b, name, lambda *a, **k: {})
    ensured = []
    monkeypatch.setattr(depot, 'ensure', lambda user, **k: ensured.append(user) or True)
    p = b.collect('silvesto', 'database', '2026-12-02', news=False)
    assert sources == ['own'] and list(p['depots']) == ['own']
    assert ensured == ['silvesto']          # sample depot before the first login
    assert seen == {'update': 'trades_silvesto.db', 'load': 'trades_silvesto.db'}
    sources.clear()
    b.collect('karl', 'database', '2026-12-02', news=False)
    assert sources == ['own', 'multi'] and ensured == ['silvesto']


def test_report_sources_and_multi_weights():
    assert b.report_sources({'depots': {'own': {}}}) == ('own',)
    assert b.report_sources({'depots': {'own': {}, 'multi': {}}}) == ('own', 'multi')
    assert b.report_sources({}) == b.SOURCES
    assert not b.has_multi_weights([{'w_own': 10.0, 'w_multi': None}])
    assert b.has_multi_weights([{'w_own': 10.0, 'w_multi': 0.0}])


def _page(dbdir, user, is_admin):
    from streamlit.testing.v1 import AppTest
    script = dbdir / 'app.py'
    script.write_text(
        'from tradinglib import i18n, briefing_page, depot\n'
        'depot._admins = lambda: {"karl"}\n'
        'i18n.load_language("de")\n'
        f'briefing_page.render("{user}", "database", date="2026-12-02", kind="daily", '
        f'is_admin={is_admin})\n', encoding='utf-8')
    return AppTest.from_file(str(script), default_timeout=60).run()


def test_page_shows_only_the_own_archive(dbdir):
    b.save({'date': '2026-12-02', 'kind': 'daily', 'created': 'x', 'payload': _payload(1000.0),
            'ai_text': 'Admin-KI'})
    at = _page(dbdir, 'silvesto', False)
    assert not at.exception, at.exception
    assert any('ohne KI-Zusammenfassung' in i.value for i in at.info)
    assert not any(i.value == 'Admin-KI' for i in at.info)
    # the create button is there, without the AI option
    assert any(e.label == 'Bericht jetzt erstellen' for e in at.expander)
    assert not [c for c in at.checkbox if c.form_id == 'brief_create']     # no AI option
    assert any('ein vorhandener Bericht des Tages wird ersetzt' in c.value for c in at.caption)


def test_user_create_button_runs_without_ai_and_push(dbdir, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(b, 'run', b.run)          # the page script replaces it in this process
    script = dbdir / 'app.py'
    script.write_text(textwrap.dedent("""        import datetime as dt
        import streamlit as st
        from tradinglib import i18n, briefing_page, briefing, depot
        depot._admins = lambda: {"karl"}
        calls = st.session_state.setdefault("calls", [])
        def fake_run(user, db_path, **k):
            calls.append((user, k))
            rep = {"owner": briefing.owner(user), "date": dt.date.today().isoformat(),
                   "kind": k["kind"], "created": "x", "payload": {"depots": {"own": {"n": 0}}}}
            briefing.save(rep, db_path)
            return rep
        briefing.run = fake_run
        i18n.load_language("de")
        briefing_page.render("silvesto", "database", is_admin=False)
        """), encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    next(b for b in at.button if b.form_id == 'brief_create').click().run()
    assert not at.exception, at.exception
    calls = at.session_state['calls']
    assert calls and calls[0][0] == 'silvesto'
    assert calls[0][1]['ai'] is False and calls[0][1]['notify'] is False and calls[0][1]['force'] is True


def test_page_and_export_of_a_user_report_have_no_multi_depot(dbdir):
    from tradinglib import briefing_export, i18n
    p = _user_payload(500.0)
    p['sector_table'] = [{'sector': 'Energy', 'etf': 'XLE', '1d': 1.0, '1w': 1.0, '1m': 1.0,
                          '3m': 1.0, 'w_own': 100.0, 'w_multi': None}]
    b.save({'owner': 'silvesto', 'date': '2026-12-02', 'kind': 'daily', 'created': 'x', 'payload': p})
    at = _page(dbdir, 'silvesto', False)
    assert not at.exception, at.exception
    heads = [m.value for m in at.markdown]
    assert any('Eigene' in h for h in heads) and not any('Multi Strategies' in h for h in heads)
    sector = [d.value for d in at.dataframe if 'Anteil eigenes Depot' in d.value.columns]
    assert sector and 'Anteil Multi' not in sector[0].columns
    i18n.load_language('de')
    html = briefing_export.to_html(b.load('2026-12-02', who='silvesto'))
    assert 'Multi Strategies' not in html
