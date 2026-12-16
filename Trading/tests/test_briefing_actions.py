"""Briefing section "Buy / Sell": what counts as new, push lines, page and export. Invented values."""
import json
import re
from pathlib import Path

from tradinglib import briefing as b, briefing_actions as ba

ROOT = Path(__file__).resolve().parent.parent
LANG = {c: json.loads((ROOT / 'locales' / f'{c}.json').read_text(encoding='utf-8')) for c in ('de', 'en')}


def _t(key, **kw):
    return LANG['de'][key].format(**kw)


def _payload(breached=(), no_price=(), actions=None):
    p = {'currency': 'EUR',
         'depots': {'own': {'n': 2, 'total': 1000.0, 'findings': [], 'positions': [
             {'ticker': tk, 'name': f'Muster {tk}', 'value': 500.0, 'gain_pct': 5.0} for tk in ('AAA', 'BBB')]}},
         'trails': {'mult': 2.5, 'breached': list(breached), 'near': [], 'no_price': list(no_price),
                    'fx_failed': [], 'rows': [{'ticker': tk, 'price': 9.0, 'stop': 10.0, 'dist': -10.0,
                                               'breached': 1} for tk in breached]}}
    if actions is not None:
        p['actions'] = actions
    return p


def _rep(day, payload):
    return {'date': day, 'kind': 'daily', 'payload': payload}


def _sig(side, ticker, date, **kw):
    return {'side': side, 'ticker': ticker, 'name': '', 'strategy': 'Muster', 'date': date, 'price': 1.0,
            'currency': 'EUR', **kw}


def test_only_newly_breached_stops_are_sales():
    act = ba.build(_payload(['AAA', 'BBB']), _rep('2026-06-01', _payload(['AAA'])), 'daily')
    assert [(r['ticker'], r['name'], r['stop']) for r in act['sell']] == [('BBB', 'Muster BBB', 10.0)]
    assert act['open_stops'] == 1 and act['buy'] == [] and act['signals'] is None
    again = ba.build(_payload(['AAA', 'BBB']), _rep('2026-06-02', _payload(['AAA', 'BBB'], actions=act)), 'daily')
    assert again['sell'] == [] and again['open_stops'] == 2


def test_without_an_earlier_report_stops_are_only_counted():
    act = ba.build(_payload(['AAA', 'BBB']), None, 'daily')
    assert act['sell'] == [] and act['open_stops'] == 2 and not act['compared']
    assert _t('brief.act_first', n=2) in ba.view(act, _t, 'EUR')['notes']


def test_a_day_without_price_or_without_stops_does_not_make_old_ones_new():
    first = ba.build(_payload(['AAA']), _rep('2026-06-01', _payload(['AAA'])), 'daily')
    blind = ba.build(_payload([], no_price=['AAA']), _rep('2026-06-02', _payload(['AAA'], actions=first)), 'daily')
    back = ba.build(_payload(['AAA']), _rep('2026-06-03', _payload([], actions=blind)), 'daily')
    assert back['sell'] == []
    failed = {**_payload(), 'trails': {}}
    act = ba.build(failed, _rep('2026-06-02', _payload(['AAA'], actions=first)), 'daily')
    assert act['missing'] == ['stops'] and act['state']['stops'] == ['AAA']
    v = ba.view(act, _t, 'EUR')
    assert v['warnings'] and not v['none']                 # never an all-clear without the figures


def test_signals_are_reported_once():
    sig = {'as_of': '2026-06-02', 'rows': [_sig('buy', 'CCC', '2026-06-01'), _sig('sell', 'DDD', '2026-05-29')]}
    first = ba.build(_payload(), _rep('2026-06-01', _payload()), 'daily', sig)
    assert [r['ticker'] for r in first['buy']] == ['CCC'] and first['sell'] == []       # 29.05. was known then
    sig['rows'].append(_sig('buy', 'EEE', '2026-05-29'))                                 # turns up late
    nxt = ba.build(_payload(), _rep('2026-06-02', _payload(actions=first)), 'daily', sig)
    assert [r['ticker'] for r in nxt['buy']] == ['EEE']
    lost = ba.build(_payload(), _rep('2026-06-03', _payload(actions=nxt)), 'daily', None, failed=True)
    assert lost['missing'] == ['signals'] and lost['state']['signals'] == nxt['state']['signals']


def test_weekly_shows_all_signals_of_the_week():
    sig = {'as_of': '2026-06-05', 'rows': [_sig('buy', 'CCC', '2026-06-01'), _sig('sell', 'DDD', '2026-06-04')]}
    prev = _rep('2026-05-30', _payload(actions=ba.build(_payload(), None, 'daily', sig)))
    act = ba.build(_payload(), prev, 'weekly', sig)
    assert len(act['buy']) == len(act['sell']) == 1
    assert ba.signals_since(prev, 'weekly', '2026-06-06') == '2026-05-30'


def test_signal_window_reaches_back_to_the_last_report():
    assert ba.signals_since(_rep('2026-06-01', {}), 'daily', '2026-06-02') == '2026-05-26'
    assert ba.signals_since(_rep('2026-05-11', {}), 'daily', '2026-06-02') == '2026-05-11'
    assert ba.signals_since(None, 'daily', '2026-06-02') == '2026-05-26'


def test_own_depot_first_and_flagged():
    sig = {'as_of': '2026-06-02', 'rows': [_sig('sell', 'DDD', '2026-06-02'),
                                           _sig('sell', 'AAA.X', '2026-06-02', own_ticker='AAA')]}
    act = ba.build(_payload(['AAA', 'BBB']), _rep('2026-06-01', _payload(['AAA'])), 'daily', sig)
    assert [r['ticker'] for r in act['sell']] == ['BBB', 'AAA.X', 'DDD']
    assert act['sell'][1]['own_stop'] and not act['sell'][2]['own_stop']


def test_push_has_one_line_per_side_and_names_a_stop_once():
    act = ba.build(_payload(['BBB']), _rep('2026-06-01', _payload()), 'daily', {
        'as_of': '2026-06-02', 'rows': [_sig('buy', f'C{i}', '2026-06-02') for i in range(7)]})
    p = _payload(['BBB'], actions=act)
    p['attention'] = {'own': {'new': [{'ticker': 'BBB', 'reasons': [{'code': 'stop_breached'}]}]}}
    _, text = b.build_push(_rep('2026-06-02', p), LANG['de'])
    lines = text.split('\n')
    assert 'Verkaufen: BBB (Stop)' in lines
    buy = next(x for x in lines if x.startswith('Kaufen: '))
    assert buy.count('(Muster)') == ba.PUSH_ITEMS and buy.endswith('+2')
    assert 'Stops: 1 gerissen, 0 nah' in lines
    assert not ba.push_lines(None, LANG['de'])


def test_prompt_lists_hits_and_allows_only_them():
    act = ba.build(_payload(['BBB']), _rep('2026-06-01', _payload()), 'daily')
    text = b.build_prompt(_rep('2026-06-02', _payload(['BBB'], actions=act)))
    assert 'Verkauf BBB: Trailing Stop' in text and 'und die Liste KAUFEN / VERKAUFEN hinaus' in text
    plain = b.build_prompt(_rep('2026-06-02', _payload()))
    assert 'KAUFEN / VERKAUFEN' not in plain and 'ueber die Regel-Befunde hinaus' in plain


def test_run_stores_the_section_without_strategies(tmp_path, monkeypatch):
    monkeypatch.setenv('TradingDB', str(tmp_path))
    monkeypatch.setattr(b, 'sources_for', lambda *a, **k: ('own',))
    b.save(_rep('2026-06-01', _payload(['AAA'])) | {'created': 'x'})
    monkeypatch.setattr(b, 'collect', lambda *a, **k: {**_payload(['AAA', 'BBB']), 'errors': {}})
    p = b.run('admin', today='2026-06-02', ai=False, notify=False)['payload']
    assert [r['ticker'] for r in p['actions']['sell']] == ['BBB'] and p['errors'] == {}
    v = ba.view(p['actions'], _t, 'EUR')
    assert v['title'] == LANG['de']['brief.act_title'] and '9.00 EUR' in v['sell'][0][2]


def test_page_and_export_show_the_section(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from tradinglib import briefing_export as bx
    act = ba.build(_payload(['BBB']), _rep('2026-06-01', _payload()), 'daily')
    html = bx._actions(act, 'EUR')
    assert '<b>BBB</b> Muster BBB' in html and bx._actions(None, 'EUR') == ''
    at = AppTest.from_string(
        f'from tradinglib.briefing_page import _actions\n_actions({act!r}, "EUR")\n_actions(None, "EUR")\n',
        default_timeout=30).run()
    assert not at.exception and any('Muster BBB' in m.value for m in at.markdown) and not at.success
    calm = ba.build(_payload(), _rep('2026-06-01', _payload()), 'daily')
    at = AppTest.from_string(f'from tradinglib.briefing_page import _actions\n_actions({calm!r}, "EUR")\n',
                             default_timeout=30).run()
    assert at.success


def test_texts_exist_in_both_languages():
    src = (ROOT / 'tradinglib' / 'briefing_actions.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"['\"](brief\.act_[a-z_]+[a-z])['\"]", src))
    keys |= {'brief.act_sell', 'brief.act_buy', 'brief.act_missing_stops', 'brief.push_act_sell', 'brief.push_act_buy'}
    for lang, d in LANG.items():
        assert not keys - set(d), (lang, keys - set(d))
