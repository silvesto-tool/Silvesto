"""Section "Buy / Sell" of the briefing: what the user's own rules ask for today.

Nothing is invented here. A sell line is either a trailing stop of the own depot that was
breached since the previous report or a new sell signal of the user's strategies; a buy line
is always a new signal of those strategies (they need the strategy extension). Stops that
have been breached for longer are only counted -- otherwise the section would ask for the
same sales every morning. Rebalancing stays a section of its own: it changes sizes.

"New" is decided against the previous report, not against the calendar: ``state`` carries
the stops and signals already reported. A block that failed keeps the state of the report
before, so nothing is reported twice and nothing gets lost.
"""
from __future__ import annotations

import pandas as pd

SIGNAL_DAYS = 7         # signals that old may still turn up late (repaired prices)
PUSH_ITEMS = 5


def _payload(prev: dict | None) -> dict:
    return (prev or {}).get('payload', prev or {}) or {}


def _known_stops(prev: dict | None) -> set | None:
    """Stops breached in the previous report; None without one to compare with."""
    pp = _payload(prev)
    state = (pp.get('actions') or {}).get('state') or {}
    if state.get('stops') is not None:
        return set(state['stops'])
    old = (pp.get('trails') or {}).get('breached')          # reports from before this section
    return None if old is None else set(old)


def signals_since(prev: dict | None, kind: str, today: str) -> str:
    """First signal date to look at: a week, or back to the previous report if that is older."""
    start = pd.Timestamp(today) - pd.Timedelta(days=SIGNAL_DAYS)
    if kind != 'weekly' and (prev or {}).get('date'):
        start = min(start, pd.Timestamp(prev['date']))
    return start.strftime('%Y-%m-%d')


def signal_key(row: dict) -> str:
    return '|'.join(str(row.get(k) or '') for k in ('side', 'ticker', 'strategy', 'date'))


def _new_signals(rows: list, prev: dict | None, kind: str) -> list:
    if kind == 'weekly':
        return list(rows)
    known = ((_payload(prev).get('actions') or {}).get('state') or {}).get('signals')
    if known is not None:
        return [r for r in rows if signal_key(r) not in set(known)]
    # First report with this section: the last one was made in the morning and could only
    # contain signals dated before its own day.
    base = (prev or {}).get('date')
    if not base:
        base = max((r['date'] for r in rows), default='')
    return [r for r in rows if r['date'] >= base]


def build(payload: dict, prev: dict | None, kind: str, signals: dict | None = None,
          failed: bool = False) -> dict:
    """Rows of the section.

    *prev*: the report to compare with (yesterday's, for a weekly one that of a week ago).
    *signals*: ``{'rows': [...], 'as_of': date}`` of the strategies, None when this depot has
    none; *failed*: they could not be read. Rows carry ``side, ticker, name, strategy, date,
    price`` and, when the own depot holds the same company, ``own_ticker``.
    """
    own = (payload.get('depots') or {}).get('own') or {}
    names = {p['ticker']: p for p in own.get('positions') or []}
    trails = payload.get('trails') or {}
    known = _known_stops(prev)
    old_state = (_payload(prev).get('actions') or {}).get('state') or {}
    out = {'sell': [], 'buy': [], 'open_stops': 0, 'missing': [], 'compared': known is not None,
           'signals': None, 'state': {'stops': sorted(known) if known is not None else None,
                                      'signals': old_state.get('signals')}}
    breached = trails.get('breached')
    if breached is None:
        out['missing'].append('stops')
    else:
        new = [tk for tk in breached if known is not None and tk not in known]
        out['open_stops'] = len(breached) - len(new)
        rows = {r['ticker']: r for r in trails.get('rows') or []}
        for tk in new:
            r, pos = rows.get(tk) or {}, names.get(tk) or {}
            out['sell'].append({'rule': 'stop', 'ticker': tk, 'name': pos.get('name') or '',
                                'price': r.get('price'), 'stop': r.get('stop'), 'dist': r.get('dist'),
                                'gain_pct': pos.get('gain_pct')})
        # A ticker without a price today is not "recovered": it would come back as new tomorrow.
        blind = set(trails.get('no_price') or []) | set(trails.get('fx_failed') or [])
        out['state']['stops'] = sorted(set(breached) | ((known or set()) & blind))
    if failed:
        out['missing'].append('signals')
    elif signals is not None:
        rows = signals.get('rows') or []
        out['signals'] = {'as_of': signals.get('as_of')}
        for r in _new_signals(rows, prev, kind):
            held = r.get('own_ticker')
            out[r['side']].append({**r, 'rule': 'signal',
                                   'own_stop': bool(held and held in set(breached or []))})
        out['state']['signals'] = sorted({signal_key(r) for r in rows})
    # what concerns the own depot first
    out['sell'].sort(key=lambda r: (r['rule'] != 'stop', not r.get('own_ticker'), r.get('date') or ''))
    return out


# ── texts ────────────────────────────────────────────────────────────────────

def _f(v, d: int = 2, sign: bool = False) -> str:
    try:
        return f"{float(v):{'+' if sign else ''},.{d}f}"
    except (TypeError, ValueError):
        return '–'


def _text(row: dict, t, cur: str) -> str:
    if row['rule'] == 'stop':
        return t('brief.act_stop', price=f"{_f(row.get('price'))} {cur}", stop=f"{_f(row.get('stop'))} {cur}",
                 dist=_f(row.get('dist'), 1, True), gain=_f(row.get('gain_pct'), 1, True))
    from tradinglib.ext import strategy_signals
    return strategy_signals.describe(row, t)


def view(act: dict | None, t, cur: str) -> dict | None:
    """Texts for page and export: ``title, sell, buy`` (ticker, name, text), ``notes``, ``warnings``.

    *t* is the translate function ``t(key, **values)``. None for reports without the section.
    """
    if not act:
        return None
    multi = act.get('signals') is not None or 'signals' in act.get('missing', [])
    rows = {side: [(r['ticker'], r.get('name') or '', _text(r, t, cur)) for r in act.get(side) or []]
            for side in ('sell', 'buy')}
    warnings = [t(f'brief.act_missing_{m}') for m in act.get('missing', [])]
    notes = []
    if act.get('open_stops'):
        notes.append(t('brief.act_open' if act.get('compared') else 'brief.act_first', n=act['open_stops']))
    notes.append(t('brief.act_note'))
    if act.get('signals') is not None:
        notes.append(t('brief.sig_note', date=_day((act['signals'] or {}).get('as_of'), True)))
    none = ''
    if not rows['sell'] and not rows['buy'] and not warnings:
        none = t('brief.sig_none' if multi else 'brief.act_none')
    return {'title': t('brief.sig_title' if multi else 'brief.act_title'), **rows, 'none': none,
            'notes': notes, 'warnings': warnings}


def _day(date: str | None, year: bool = False) -> str:
    return pd.Timestamp(date).strftime('%d.%m.%Y' if year else '%d.%m.') if date else '–'


def push_lines(act: dict | None, lang: dict) -> list[str]:
    """At most one line per side for the push message."""
    out = []
    for side, default in (('sell', 'Verkaufen: {items}'), ('buy', 'Kaufen: {items}')):
        rows = (act or {}).get(side) or []
        if rows:
            items = [f"{r['ticker']} ({'Stop' if r['rule'] == 'stop' else r.get('strategy') or '–'})" for r in rows]
            more = f' +{len(items) - PUSH_ITEMS}' if len(items) > PUSH_ITEMS else ''
            out.append(lang.get(f'brief.push_act_{side}', default).format(
                items=', '.join(items[:PUSH_ITEMS]) + more))
    return out


def prompt_lines(act: dict | None, cur: str) -> list[str]:
    """Scaffold for the AI summary: results to repeat, not to judge or extend."""
    rows = [(side, r) for side in ('sell', 'buy') for r in (act or {}).get(side) or []]
    if not rows:
        return []
    out = ['\nKAUFEN / VERKAUFEN (neue Treffer der eigenen Regeln des Nutzers; nur wiedergeben, '
           'nicht bewerten, keine Titel ergaenzen):']
    for side, r in rows[:12]:
        what = 'Verkauf' if side == 'sell' else 'Kauf'
        if r['rule'] == 'stop':
            out.append(f"  {what} {r['ticker']}: Trailing Stop im eigenen Depot neu gerissen, Kurs "
                       f"{_f(r.get('price'))} {cur}, Stop {_f(r.get('stop'))} {cur}")
        else:
            out.append(f"  {what} {r['ticker']}: Signal der Strategie {r.get('strategy') or '–'} vom {r['date']}"
                       + (f", auch im eigenen Depot ({r['own_ticker']})" if r.get('own_ticker')
                          else ', nicht im eigenen Depot'))
    return out
