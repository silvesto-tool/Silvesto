"""Weekly briefing section "Run hot": stocks far above their 200-day average (no Streamlit).

Uses the suggested filters 'hot' and 'crack' of the page "All assets" (``asset_filters``), so
page and briefing always mean the same thing. New = hot now and on no stored day of the weeks
before the last one; a stock that swings around the limit is not reported again and again.

A picture of the situation, not a signal: such stocks lost more than 30 % within a year about
twice as often as the average one, but did not earn less on average (measured 2015-2025).
"""
from __future__ import annotations

import pandas as pd

from tradinglib import asset_filters as af

SIM_DB = 'asset_simulation_all.db'
WEEK, HISTORY = 7, 28                   # days back: "a week ago", and how far "new" looks back
TOP, PUSH_ITEMS = 10, 4
MIN_HITS, MIN_FACTOR = 3, 1.5           # a sector stands out: hits, and times its usual share


def _num(v):
    return None if pd.isna(v) else round(float(v), 1)


def build(held, db_path: str = 'database', currency: str = 'EUR') -> dict:
    """``n, n_before, new, n_new, sectors, held, no_data, as_of``; {} without simulation data."""
    full = af.snapshot(SIM_DB, db_path, currency)
    # stocks only: on weekends crypto alone has rows, which would move every date below
    df = full[full['quoteType'] == 'EQUITY'].reset_index(drop=True) if len(full) else full
    if df.empty:
        return {}
    match = af.Matcher(df, SIM_DB, db_path)
    hot = match.select(af.BUILTIN['hot'][1])
    newest = pd.Timestamp(df['Date'].max()).normalize()
    past = af.hit_days(af.BUILTIN['hot'][1] + "\n(quoteType = 'EQUITY')", SIM_DB, newest - pd.Timedelta(days=HISTORY),
                       newest - pd.Timedelta(days=WEEK), db_path, currency)
    days = past.groupby('day')['ticker'].nunique()
    new = hot[~hot['ticker'].isin(past['ticker'])]
    base = df.loc[df['cap_bn'] >= 1, 'sector'].value_counts(normalize=True)
    count = hot['sector'].value_counts()
    sectors = [{'sector': s, 'n': int(n), 'share': _num(n / len(hot) * 100), 'usual': _num(base.get(s, 0) * 100)}
               for s, n in count.items()
               if n >= MIN_HITS and n / len(hot) >= MIN_FACTOR * base.get(s, 0)]
    held = list(dict.fromkeys(held))
    # own positions count at any size: the formulas without the line on the market value
    own = {k: match.select('\n'.join(x for x in af.BUILTIN[k][1].split('\n') if 'cap_bn' not in x)) for k in
           ('hot', 'crack')}
    return {
        'as_of': str(newest.date()), 'n': len(hot), 'n_new': len(new),
        'n_before': int(days.iloc[-1]) if len(days) else None,
        'new': [{'ticker': r['ticker'], 'name': r['longName'], 'sector': r['sector'] or '',
                 'over': _num(r['over_sma200']), 'cap': _num(r['cap_bn']), 'pe': _num(r['forwardPE'])}
                for _, r in new.head(TOP).iterrows()],
        'sectors': sectors,
        'held': [{'ticker': r['ticker'], 'name': r['longName'], 'kind': k, 'over': _num(r['over_sma200']),
                  'high': _num(r['from_high'])}
                 for k, x in own.items() for _, r in x[x['ticker'].isin(held)].iterrows()],
        'no_data': sorted(set(held) - set(full['ticker']))}


def view(h: dict | None, t, cur: str) -> dict | None:
    """Texts for page and export; *t* is the translate function ``t(key, **values)``."""
    if not h:
        return None
    lines = [t('brief.hype_count', n=h['n'], new=h['n_new'])
             + (' ' + t('brief.hype_before', n=h['n_before']) if h.get('n_before') is not None else '')]
    if h['sectors']:
        lines.append(t('brief.hype_sectors', items=', '.join(
            t('brief.hype_sector', sector=s['sector'], n=s['n'], share=f"{s['share']:.0f}", usual=f"{s['usual']:.0f}")
            for s in h['sectors'])))
    held = [(r['ticker'], r['name'] or '', t(f"brief.hype_held_{r['kind']}", over=f"{r['over'] or 0:.0f}",
                                             high=f"{-(r['high'] or 0):.0f}")) for r in h['held']]
    notes = [t('brief.hype_note', date=pd.Timestamp(h['as_of']).strftime('%d.%m.%Y'))]
    if h['no_data']:
        notes.append(t('brief.hype_no_data', items=', '.join(h['no_data'])))
    return {'title': t('brief.hype_title'), 'lines': lines, 'held': held,
            'held_none': '' if held else t('brief.hype_held_none'),
            'new_title': t('brief.hype_new', n=h['n_new'], top=len(h['new'])) if h['new'] else '',
            'columns': [t(f'brief.hype_col_{c}', cur=cur) for c in ('ticker', 'name', 'sector', 'over', 'cap', 'pe')],
            'rows': [[r['ticker'], r['name'] or '', r['sector'], r['over'], r['cap'], r['pe']] for r in h['new']],
            'notes': notes}


def push_line(h: dict | None, lang: dict) -> str | None:
    """New names, and own positions first because they matter most."""
    if not h or not (h['new'] or h['held']):
        return None
    parts = []
    own = list(dict.fromkeys(r['ticker'] for r in h['held'] if r['kind'] == 'hot'))
    if own:
        parts.append(lang.get('brief.push_hype_own', 'im Depot {items}').format(items=', '.join(own[:PUSH_ITEMS])))
    if h['new']:
        names = [r['ticker'] for r in h['new'][:PUSH_ITEMS]]
        more = h['n_new'] - len(names)
        parts.append(lang.get('brief.push_hype_new', 'neu {items}').format(
            items=', '.join(names) + (f' (+{more})' if more > 0 else '')))
    return lang.get('brief.push_hype', 'Heiß gelaufen: {items}').format(items='; '.join(parts)) if parts else None


def prompt_lines(h: dict | None) -> list[str]:
    """Scaffold for the AI summary."""
    if not h or not h['n']:
        return []
    out = [f"\nHEISS GELAUFEN (mind. 50 % ueber SMA200 und staerkste 5 %; Lagebild, weder Kauf- noch "
           f"Verkaufssignal): {h['n']} Aktien, davon neu {h['n_new']}"
           + (f" ({', '.join(r['ticker'] for r in h['new'][:5])})" if h['new'] else '')]
    if h['sectors']:
        out.append('  Haeufung: ' + ', '.join(f"{s['sector']} {s['n']}" for s in h['sectors']))
    for r in h['held']:
        out.append(f"  Im Depot: {r['ticker']} " + (f"{r['over']:.0f} % ueber SMA200" if r['kind'] == 'hot'
                                                    else 'nach starkem Anstieg unter SMA50'))
    return out
