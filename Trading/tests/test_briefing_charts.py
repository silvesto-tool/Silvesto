"""Briefing trend charts (own positions + indices) and the printable export."""
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd
import pytest

from tradinglib import briefing as b
from tradinglib import briefing_charts as bc
from tradinglib import briefing_export as be
from tradinglib import i18n


def _prices(values, end='2026-12-04'):
    idx = pd.bdate_range(end=end, periods=len(values))
    return pd.DataFrame({'Close': values}, index=idx)


def test_trend_state():
    assert b.trend_state(110, 105, 100) == 'up'
    assert b.trend_state(90, 95, 100) == 'down'
    assert b.trend_state(100, 105, 95) == 'side'
    assert b.trend_state(100, 105, None) is None


def test_trend_chart_window_sma_and_trend():
    ch = b.trend_chart(_prices(np.linspace(50, 150, 400)))
    assert len(ch['dates']) == len(ch['close']) == len(ch['sma50']) == len(ch['sma200']) == b.CHART_BARS
    assert ch['trend'] == 'up' and ch['last'] == 150
    assert ch['dates'][-1] == '2026-12-04'
    assert ch['sma200'][0] is not None          # SMA from the full history, not the window
    assert ch['chg'] == pytest.approx((150 / ch['close'][0] - 1) * 100, rel=1e-4)


def test_trend_chart_short_history():
    assert b.trend_chart(_prices([1.0] * 10)) is None
    ch = b.trend_chart(_prices(np.linspace(10, 20, 60)))
    assert ch['sma200'] == [None] * 60 and ch['trend'] is None


def test_charts_block_entry_and_stop_in_listing_currency(monkeypatch):
    from tradinglib import portfolio_review as pr
    seen = {}

    def fake(tickers, db_path):
        seen['t'] = list(tickers)
        return {tk: _prices(np.linspace(80, 100, 260)) for tk in tickers if tk != '^N225'}
    monkeypatch.setattr(pr, 'load_prices', fake)
    depots = {'own': {'positions': [{'ticker': 'AAA', 'name': 'Alpha', 'gain_pct': 25.0, 'weight': 60.0},
                                    {'ticker': 'BBB', 'name': 'Beta', 'gain_pct': None}]}}
    # stop and price in system currency: half of the listing price (e.g. pence vs. pounds)
    trails = {'rows': [{'ticker': 'AAA', 'stop': 45.0, 'price': 50.0}]}
    out = b.charts_block(depots, trails, 'database')
    assert seen['t'][:2] == ['AAA', 'BBB'] and '^GDAXI' in seen['t']
    a, bb = out['own']
    assert a['entry'] == pytest.approx(80.0) and a['stop'] == pytest.approx(90.0)
    assert 'entry' not in bb and 'stop' not in bb
    assert a['since_buy'] == 25.0 and 'since_buy' not in bb
    assert [x['ticker'] for x in out['indices']] == [tk for tk in b.INDEX_NAMES if tk != '^N225']
    assert out['indices'][0]['name'] == 'DAX'


def _item(**kw):
    ch = b.trend_chart(_prices(np.linspace(80, 100, 260)))
    return {'ticker': 'AAA', 'name': 'Alpha <AG>', **ch, **kw}


def test_svg_far_stop_not_scaled_but_named():
    item = _item(entry=95.0, stop=10.0)
    s = bc.svg(item, 'de', labels={'entry': 'Einstand', 'stop': 'Stop'})
    assert s.startswith('<svg') and s.endswith('</svg>')
    assert 'Einstand: 95.00' in s and 'Stop:' not in s          # stop far below: no line
    card = bc.card_html(item, 'de', labels={'stop': 'Stop', 'entry': 'Einstand'})
    assert 'Stop 10.00' in card and 'Alpha &lt;AG&gt;' in card


def test_svg_breaks_line_at_missing_values():
    item = _item()
    item['close'] = item['close'][:3] + [None] + item['close'][4:]
    s = bc.svg(item)
    price = re.findall(r'<path d="([^"]+)"[^>]*stroke="#2a78d6"', s)[0]
    assert price.count('M') == 2
    assert bc.svg({'close': [1.0]}) == ''


def test_dark_theme_uses_dark_steps():
    assert '#3987e5' in bc.svg(_item(), dark=True) and '#2a78d6' not in bc.svg(_item(), dark=True)


def test_markdown_subset_is_escaped():
    h = be._md('**1. Lage**\n- **A:** x < y\n\n<script>')
    assert '<b>1. Lage</b>' in h and '<li><b>A:</b> x &lt; y</li>' in h and '<script>' not in h


def _report():
    from tests.test_briefing import _payload
    p = _payload(1000.0, findings=[('check', 'position_weight', 'AAA')])
    p['charts'] = {'own': [_item(ticker='AAA', name='Alpha', entry=90.0)],
                   'indices': [_item(ticker='^GDAXI', name='DAX')]}
    p['indices'] = [{'ticker': '^GDAXI', 'name': 'DAX', 'close': 20000.0, 'd1': 1.0, 'date': '2026-12-04'}]
    return {'date': '2026-12-05', 'kind': 'weekly', 'created': '2026-12-05T08:00:00', 'payload': p,
            'ai_text': '**Fazit** alles ruhig'}


def test_export_html_has_sections_and_charts():
    i18n.load_language('de')
    h = be.to_html(_report())
    assert h.startswith('<!DOCTYPE html>') and '@page' in h and 'window.print()' in h
    assert 'Wochenbericht KW 49' in h and '<b>Fazit</b>' in h
    assert h.count('viewBox="0 0 320 150"') == 2
    assert h.index('Trends – eigene Positionen') < h.index('Trends – Indizes')
    assert be.file_name(_report()) == 'briefing_2026-12-05_weekly.html'


def test_export_without_charts_still_works():
    i18n.load_language('de')
    rep = _report()
    del rep['payload']['charts']
    h = be.to_html(rep)
    assert '<svg' not in h and 'Trends –' not in h


def test_page_shows_charts_and_export_button(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv('TradingDB', str(tmp_path))
    with sqlite3.connect(tmp_path / 'config.db') as conn:
        conn.execute('CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT)')
    b.save(_report(), 'database')
    script = tmp_path / 'app.py'
    script.write_text(
        'from tradinglib import i18n, briefing_page\n'
        'i18n.load_language("de")\n'
        'briefing_page.render("karl", "database", date="2026-12-05", kind="weekly", is_admin=True)\n',
        encoding='utf-8')
    at = AppTest.from_file(str(script), default_timeout=60).run()
    assert not at.exception
    labels = [e.label for e in at.expander]
    assert any(x.startswith('Trends – eigene Positionen (1 Charts') for x in labels)
    assert any(x.startswith('Trends – Indizes') for x in labels)
    htmls = [e.proto.body for e in at.get('html')]
    assert len(htmls) == 2
    # st.html sanitises with DOMPurify's html profile, which drops inline <svg>:
    # the page must embed the charts as images
    assert all('<svg' not in h and 'data:image/svg+xml;base64,' in h for h in htmls)


def test_as_img_roundtrip():
    import base64
    s = bc.svg(_item())
    tag = bc.as_img(s, 'AAA')
    data = base64.b64decode(tag.split('base64,')[1].split('"')[0]).decode('utf-8')
    assert data.startswith('<svg xmlns=') and 'width="100%"' not in data
    assert bc.as_img('') == ''


def test_card_shows_change_since_buy():
    labels = {'chg': '6 Mon.', 'since_buy': 'seit Kauf'}
    h = bc.card_html(_item(since_buy=-12.345), labels=labels)
    assert '6 Mon.' in h and 'seit Kauf <b>-12.3 %</b>' in h
    h = bc.card_html(_item(), labels=labels)          # index charts: no buy
    assert 'seit Kauf' not in h and '6 Mon.' in h


def test_with_since_buy_fills_archived_reports():
    charts = {'own': [{'ticker': 'AAA'}, {'ticker': 'BBB', 'since_buy': 5.0}], 'indices': [{'ticker': '^GDAXI'}]}
    depots = {'own': {'positions': [{'ticker': 'AAA', 'gain_pct': 12.5}, {'ticker': 'BBB', 'gain_pct': 9.0}]}}
    out = b.with_since_buy(charts, depots)
    assert out['own'][0]['since_buy'] == 12.5 and out['own'][1]['since_buy'] == 5.0
    assert 'since_buy' not in charts['own'][0]           # input untouched
    assert out['indices'] == charts['indices'] and b.with_since_buy({}, depots) == {}
