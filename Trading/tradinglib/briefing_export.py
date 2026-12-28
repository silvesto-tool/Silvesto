"""Printable export of one briefing report (self-contained HTML, no Streamlit).

The file opens in any browser; "Print -> Save as PDF" turns it into a PDF
(A4, charts are not split across pages). No PDF library is needed, so the
export works in every installation.
"""
from __future__ import annotations

import html
import math
import re

import pandas as pd

from tradinglib import briefing
from tradinglib import briefing_actions, briefing_hype
from tradinglib import briefing_charts as bc
from tradinglib.i18n import t

_LEVEL_ICON = {'check': '🔴', 'note': '🟠', 'data': '🔵'}

_CSS = """
@page { size: A4; margin: 12mm; }
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; box-sizing: border-box; }
body { font-family: -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #0b0b0b;
       background: #f9f9f7; margin: 0; font-size: 12px; line-height: 1.4; }
main { max-width: 1000px; margin: 0 auto; padding: 16px; }
h1 { font-size: 20px; margin: 0 0 2px 0; }
h2 { font-size: 15px; margin: 18px 0 6px 0; padding-bottom: 3px; border-bottom: 1px solid #e1e0d9;
     break-after: avoid; page-break-after: avoid; }
h3 { font-size: 13px; margin: 10px 0 4px 0; break-after: avoid; page-break-after: avoid; }
.muted { color: #52514e; }
.small { font-size: 11px; }
.ai { background: #eef4fc; border-left: 3px solid #2a78d6; padding: 4px 10px; margin: 8px 0; }
.ai p { margin: 4px 0; }
.kpis { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 4px 0; }
.kpis b { font-size: 13px; }
table { border-collapse: collapse; width: 100%; margin: 4px 0 6px 0; font-size: 11px; }
th, td { padding: 3px 6px; border-bottom: 1px solid #e1e0d9; text-align: left; vertical-align: top; }
th { color: #52514e; font-weight: 600; }
td.n, th.n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
tr { break-inside: avoid; page-break-inside: avoid; }
ul { margin: 2px 0 6px 18px; padding: 0; }
.bar { position: sticky; top: 0; background: #f9f9f7; padding: 8px 0; text-align: right; }
.bar button { font-size: 13px; padding: 6px 14px; cursor: pointer; }
@media print { .noprint { display: none !important; } body { background: #fff; } main { padding: 0; } }
"""


def _f(v, d: int = 1, sign: bool = False) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return '–'
    if not math.isfinite(v):
        return '–'
    return f"{v:{'+' if sign else ''},.{d}f}"


def _e(v) -> str:
    return html.escape('' if v is None else str(v))


def _table(cols: list, rows: list) -> str:
    """cols: [(label, numeric)], rows: lists of already formatted cell strings (escaped)."""
    if not rows:
        return ''
    head = ''.join(f'<th class="n">{_e(c)}</th>' if num else f'<th>{_e(c)}</th>' for c, num in cols)
    body = ''.join('<tr>' + ''.join(f'<td class="n">{v}</td>' if num else f'<td>{v}</td>'
                                    for v, (_, num) in zip(r, cols)) + '</tr>' for r in rows)
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _md(text: str) -> str:
    """Tiny Markdown subset of the AI text: **bold**, headings and '-'/'*' bullets."""
    out, items = [], []

    def flush():
        if items:
            out.append('<ul>' + ''.join(f'<li>{x}</li>' for x in items) + '</ul>')
            items.clear()
    for line in (text or '').splitlines():
        s = _e(line.strip())
        s = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s)
        if re.match(r'^[-*•]\s+', s):
            items.append(re.sub(r'^[-*•]\s+', '', s))
            continue
        flush()
        if not s:
            continue
        m = re.match(r'^#{1,6}\s+(.*)$', s)
        out.append(f'<p><b>{m.group(1)}</b></p>' if m else f'<p>{s}</p>')
    flush()
    return ''.join(out)


def chart_labels() -> dict:
    return {'close': t('brief.chart_close'), 'sma50': 'SMA 50', 'sma200': 'SMA 200',
            'entry': t('brief.chart_entry'), 'stop': t('brief.chart_stop'),
            'trend_up': t('brief.chart_up'), 'trend_down': t('brief.chart_down'),
            'trend_side': t('brief.chart_side'), 'chg': t('brief.chart_chg'),
            'since_buy': t('brief.chart_since_buy'),
            'vs_sma200': t('brief.chart_vs_sma200')}


def _reason(r: dict) -> str:
    if r.get('text'):
        return r['text']
    if r.get('code') == 'move':
        return t('brief.reason_move', d=_f(r.get('d1'), 1, True))
    if r.get('code') == 'event':
        return t('brief.reason_event', what=t('brief.ev_earnings' if r.get('kind') == 'earnings'
                                                else 'brief.ev_exdiv'),
                 date=pd.Timestamp(r['date']).strftime('%d.%m.'))
    return t(f"brief.r_{r.get('code')}")


def _attention(att: dict) -> str:
    out = []
    if att.get('new'):
        out.append(f"<b>{_e(t('brief.att_new', n=len(att['new'])))}</b><ul>" + ''.join(
            f"<li><b>{_e(x['ticker'])}</b>: " + _e('; '.join(
                (_LEVEL_ICON.get(r.get('level'), '') + ' ' if r.get('level') else '') + _reason(r)
                for r in x['reasons'])) + '</li>' for x in att['new']) + '</ul>')
    if att.get('reminder'):
        out.append(f"<b>{_e(t('brief.att_reminder', n=len(att['reminder']), days=briefing.REMIND_BDAYS))}</b><ul>"
                   + ''.join(f"<li><b>{_e(x['ticker'])}</b> –"
                             f"{_e(t('brief.att_since', date=pd.Timestamp(x['since']).strftime('%d.%m.')))}: "
                             + _e('; '.join(_reason(r) for r in x['rules'])) + '</li>'
                             for x in att['reminder']) + '</ul>')
    if att.get('resolved'):
        out.append(f"<p><b>{_e(t('brief.att_resolved', n=len(att['resolved'])))}</b> " + _e(', '.join(
            f"{x['ticker']} ({', '.join(t(f'brief.r_{r}') for r in x['rules'])})"
            for x in att['resolved'])) + '</p>')
    if not out:
        out.append(f"<p>✅ {_e(t('brief.att_none'))}</p>")
    return ''.join(out)


def _actions(act: dict | None, cur: str) -> str:
    v = briefing_actions.view(act, t, cur)
    if not v:
        return ''
    out = [f"<h2>{_e(v['title'])}</h2>"]
    for side in ('sell', 'buy'):
        if v[side]:
            out.append(f"<b>{_e(t(f'brief.act_{side}', n=len(v[side])))}</b><ul>" + ''.join(
                f'<li><b>{_e(tk)}</b> {_e(name)}: {_e(text)}</li>' for tk, name, text in v[side]) + '</ul>')
    if v['none']:
        out.append(f"<p>✅ {_e(v['none'])}</p>")
    out += [f'<p>⚠️ {_e(w)}</p>' for w in v['warnings']]
    return ''.join(out) + f"<p class='muted small'>{_e(' '.join(v['notes']))}</p>"


_PLAN_ICON = {'error': '🔴 ', 'warning': '🟡 ', 'success': '✅ ', 'info': 'ℹ️ ', 'caption': ''}


def _plan(plan: dict | None) -> str:
    lines = briefing.plan_lines(plan, t)
    if not lines:
        return ''
    return f"<h2>{_e(t('brief.plan_head'))}</h2>" + ''.join(
        f"<p class='muted small'>{_e(text)}</p>" if kind == 'caption' else f"<p>{_PLAN_ICON[kind]}{_e(text)}</p>"
        for kind, text in lines)


def _depot(src: str, d: dict, cur: str, att: dict | None) -> str:
    out = [f"<h2>{_e(t(f'brief.src_{src}'))}</h2>"]
    if not d or not d.get('n'):
        return out[0] + f"<p class='muted'>{_e(t('brief.empty_depot'))}</p>"
    fnd = d.get('findings', [])
    out.append('<div class="kpis">'
               f"<span>{_e(t('brief.value'))}: <b>{_f(d['total'], 0)} {_e(cur)}</b> "
               f"({_f(d.get('day_abs'), 0, True)} {_e(cur)})</span>"
               f"<span>{_e(t('brief.day'))}: <b>{_f(d.get('day_pct'), 2, True)} %</b></span>"
               f"<span>{_e(t('brief.week'))}: <b>{_f(d.get('week_pct'), 2, True)} %</b></span>"
               f"<span>{_e(t('brief.to_check'))}: <b>{sum(1 for f in fnd if f['level'] == 'check')}</b></span>"
               '</div>')
    if d.get('profile'):
        out.append(f"<p class='muted small'>{_e(t('brief.profile', profile=d['profile'], n=d['n']))}</p>")
    if att is not None:
        out.append(_attention(att))
    pos = d.get('positions', [])
    out.append(f"<h3>{_e(t('brief.all_positions', n=len(pos)))}</h3>")
    out.append(_table(
        [(t('brief.col_ticker'), False), (t('brief.col_name'), False), (t('brief.col_value'), True),
         (t('brief.col_weight'), True), (t('brief.col_day'), True), (t('brief.col_week'), True),
         (t('brief.col_gain'), True)],
        [[_e(p['ticker']), _e(p.get('name')), f"{_f(p.get('value'), 0)} {_e(cur)}",
          f"{_f(p.get('weight'), 1)} %", f"{_f(p.get('d1'), 2, True)} %", f"{_f(p.get('d5'), 2, True)} %",
          f"{_f(p.get('gain_pct'), 1, True)} %"] for p in pos]))
    reb = d.get('rebalance') or {}
    trades = reb.get('trades') or []
    if trades:
        out.append(f"<h3>{_e(t('brief.reb_title', n=len(trades)))}</h3>")
        if src == 'multi':
            out.append(f"<p class='muted small'>{_e(t('brief.reb_multi'))}</p>")
        out.append(_table(
            [(t('brief.reb_side'), False), (t('brief.col_ticker'), False), (t('brief.col_name'), False),
             (t('brief.reb_shares'), True), (t('brief.col_value'), True), (t('brief.reb_now'), True),
             (t('brief.reb_target'), True), (t('brief.reb_new'), True), (t('brief.reb_reason'), False)],
            [[_e(t(f"brief.reb_side_{x['side']}")), _e(x['ticker']), _e(x.get('name')),
              f"{float(x.get('shares') or 0):.4g}", f"{_f(x.get('value'), 0)} {_e(cur)}",
              f"{_f(x.get('weight'), 1)} %", f"{_f(x.get('target'), 1)} %", f"{_f(x.get('new_weight'), 1)} %",
              _e(t(f"brief.reb_r_{x['reason']}"))] for x in trades]))
    bd = d.get('bonds') or {}
    if src == 'own' and bd.get('ok'):
        from tradinglib.bond_mix import hint_text
        head = t('brief.bonds_title', share=_f(bd['bond_share'] * 100, 0),
                 existing=_f((bd.get('existing') or 0) * 100, 0))
        out.append(f"<h3>{_e(head)}</h3>{_md(hint_text(bd, bd.get('profile', ''), cur))}")
        sc = [s for s in bd.get('scenarios') or [] if s.get('now_dd') is not None]
        if sc:
            out.append(_table(
                [(t('brief.bonds_scenario'), False), (t('brief.bonds_now'), True), (t('brief.bonds_mix'), True)],
                [[_e(t(f"bm.sc.{s['scenario']}")), f"{_f((s.get('now_dd') or 0) * 100, 0)} %",
                  f"{_f((s.get('mix_dd') or 0) * 100, 0)} %"] for s in sc]))
        out.append(f"<p class='muted small'>{_e(t('brief.bonds_caption'))}</p>")
    if fnd:
        out.append(f"<h3>{_e(t('brief.findings', n=len(fnd)))}</h3><ul>" + ''.join(
            f"<li>{_LEVEL_ICON.get(f['level'], '•')} <b>{_e(f['ticker'] or t('brief.depot'))}</b>: "
            f"{_e(f['text'])}</li>" for f in fnd) + '</ul>')
    return ''.join(out)


def _trails(tr: dict, cur: str) -> str:
    if not tr or not tr.get('rows'):
        return ''
    return (f"<h2>{_e(t('brief.trails', mult=_f(tr.get('mult'), 1)))}</h2>"
            f"<p class='muted small'>{_e(t('brief.trails_caption', b=len(tr.get('breached', [])), n=len(tr.get('near', []))))}</p>"
            + _table([(t('brief.col_ticker'), False), (t('brief.col_status'), False),
                      (t('brief.col_price'), True), (t('brief.col_stop'), True), (t('brief.col_dist'), True)],
                     [[_e(r['ticker']), '🔴' if r['breached'] else ('🟠' if (r['dist'] or 99) < 3 else '🟢'),
                       f"{_f(r['price'], 2)} {_e(cur)}", f"{_f(r['stop'], 2)} {_e(cur)}",
                       f"{_f(r['dist'], 1, True)} %"] for r in tr['rows']]))


def _sector_lists(sectors: dict) -> str:
    cells = []
    for key in ('1w', '1m', '3m'):
        rows = sectors.get(key, [])[:5]
        cells.append(f"<div><b>{_e(t(f'brief.win_{key}'))}</b><ol style='margin:2px 0 0 18px;padding:0'>"
                     + ''.join(f"<li>{_e(r['sector'])} {_f(r['ret'], 1, True)} %</li>" for r in rows)
                     + '</ol></div>')
    return ('<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px">'
            + ''.join(cells) + '</div>')


def _market(mk: dict, sectors: dict, uni: str = 'us', sectors_us: dict | None = None) -> str:
    if not mk and not sectors:
        return ''
    out = [f"<h2>{_e(t('brief.market'))}</h2>"]
    if mk:
        lead_uni = briefing.leader_universe(mk, uni)
        rsc = mk.get('sector_leader_rsc')
        verdict = t(f"ma.verdict_{mk.get('verdict')}") if mk.get('verdict') else '–'
        out.append('<div class="kpis">'
                   f"<span>{_e(t('brief.verdict', ticker=str(mk.get('ticker', '')).lstrip('^')))}: <b>{_e(verdict)}</b></span>"
                   f"<span>Fear &amp; Greed: <b>{_f(mk.get('fg_score'), 0)}</b>"
                   + (f" ({_f(mk.get('fg_delta'), 1, True)})" if mk.get('fg_delta') is not None else '')
                   + (f" {_e(mk.get('fg_band'))}" if mk.get('fg_band') else '') + '</span>'
                   f"<span>{_e(t(f'brief.sector_leader_{lead_uni}'))}: <b>{_e(mk.get('sector_leader') or '–')}</b>"
                   + (f" ({_f(rsc, 1, True)})" if rsc is not None else '') + '</span>'
                   '</div>')
        out.append(f"<p class='muted small'>{_e(t('brief.sector_leader_print'))}</p>")
    if sectors:
        out.append(f"<h3>{_e(t(f'brief.sectors_{uni}'))}</h3>" + _sector_lists(sectors))
    if sectors_us:
        out.append(f"<h3>{_e(t('brief.sectors_us_cmp'))}</h3>" + _sector_lists(sectors_us))
    out.append(f"<p class='muted small'>{_e(t('brief.market_caption'))}</p>")
    return ''.join(out)


def _indices(indices: list) -> str:
    if not indices:
        return ''
    return (f"<h2>{_e(t('brief.indices'))}</h2>" + _table(
        [(t('brief.col_index'), False), (t('brief.col_level'), True), (t('brief.col_day'), True),
         (t('brief.col_week'), True), (t('brief.col_month'), True), (t('brief.col_ytd'), True),
         (t('brief.col_sma200'), True), (t('brief.col_high'), True), (t('brief.col_date'), False)],
        [[_e(x['name']), _f(x.get('close'), 0)] + [f"{_f(x.get(k), 1, True)} %" for k in
                                                   ('d1', 'd5', 'd21', 'ytd', 'vs_sma200', 'from_high')]
         + [_e(x.get('date'))] for x in indices])
        + f"<p class='muted small'>{_e(t('brief.indices_caption'))}</p>")


def _sector_rows(rows: list) -> str:
    multi = briefing.has_multi_weights(rows)
    return _table(
        [(t('brief.col_sector'), False), ('ETF', False), (t('brief.col_day'), True),
         (t('brief.col_week'), True), (t('brief.col_month'), True), (t('brief.col_quarter'), True),
         (t('brief.col_w_own'), True)] + ([(t('brief.col_w_multi'), True)] if multi else []),
        [[_e(t('brief.sector_other') if r['sector'] == briefing.OTHER_SECTOR else r['sector']),
          _e(r['etf'])] + [f"{_f(r.get(k), 1, True)} %" if r.get(k) is not None else '' for k in ('1d', '1w', '1m', '3m')]
         + [f"{_f(r.get('w_own'), 0)} %"] + ([f"{_f(r.get('w_multi'), 0)} %"] if multi else [])
         for r in rows])


def _sector_table(rows: list, uni: str = 'us', rows_us: list | None = None) -> str:
    if not rows:
        return ''
    out = (f"<h2>{_e(t(f'brief.sectors_{uni}'))}</h2>" + _sector_rows(rows)
           + f"<p class='muted small'>{_e(t(f'brief.sectors_caption_{uni}'))}</p>")
    if rows_us:
        out += (f"<h2>{_e(t('brief.sectors_us_cmp'))}</h2>" + _sector_rows(rows_us)
                + f"<p class='muted small'>{_e(t('brief.sectors_caption_us'))}</p>")
    return out


def _events(ev: list) -> str:
    if not ev:
        return ''
    rows = []
    for e in ev:
        if e['kind'] == 'earnings':
            what = t('brief.ev_earnings') + (' ' + t('brief.ev_estimate') if e.get('estimate') else '')
        else:
            what = t('brief.ev_exdiv') + (' ' + t('brief.ev_agm') if e.get('agm') else '')
        rows.append([_e(e['date']), _e(e['ticker']), _e(e.get('name')), _e(what)])
    return (f"<h2>{_e(t('brief.events', days=briefing.EVENT_DAYS))}</h2>" + _table(
        [(t('brief.col_date'), False), (t('brief.col_ticker'), False), (t('brief.col_name'), False),
         (t('brief.col_event'), False)], rows))


def _trend(tb: dict) -> str:
    rows = (tb or {}).get('rows') or []
    if not rows:
        return ''
    keys = list(rows[0].keys())
    return (f"<h2>{_e(t('brief.trend', n=tb.get('n', len(rows))))}</h2>" + _table(
        [(k, isinstance(rows[0].get(k), (int, float))) for k in keys],
        [[_f(r.get(k), 2) if isinstance(r.get(k), (int, float)) else _e(r.get(k)) for k in keys]
         for r in rows])
        + f"<p class='muted small'>{_e(t('brief.trend_caption'))}</p>")


def _hype(h: dict | None, cur: str) -> str:
    v = briefing_hype.view(h, t, cur)
    if not v:
        return ''
    out = [f"<h2>{_e(v['title'])}</h2>"] + [f'<p>{_e(x)}</p>' for x in v['lines']]
    if v['held']:
        out.append(f"<b>{_e(t('brief.hype_held'))}</b><ul>" + ''.join(
            f'<li><b>{_e(tk)}</b> {_e(name)}: {_e(text)}</li>' for tk, name, text in v['held']) + '</ul>')
    else:
        out.append(f"<p>{_e(v['held_none'])}</p>")
    if v['rows']:
        out.append(f"<b>{_e(v['new_title'])}</b>" + _table(
            [(c, k > 2) for k, c in enumerate(v['columns'])],
            [[_e(x) for x in r[:3]] + [_f(r[3], 0), _f(r[4], 1), _f(r[5], 1)] for r in v['rows']]))
    return ''.join(out) + f"<p class='muted small'>{_e(' '.join(v['notes']))}</p>"


def _news(news: list) -> str:
    if not news:
        return ''
    out = [f"<h2>{_e(t('brief.news'))}</h2>"]
    for n in news:
        out.append(f"<h3>{_e(n['ticker'])}</h3><ul>" + ''.join(
            f"<li><a href=\"{_e(i['link'])}\">{_e(i['title'])}</a> "
            f"<span class='muted small'>{_e(i.get('published'))}</span></li>" for i in n['items']) + '</ul>')
    return ''.join(out)


def charts_section(charts: dict, lang: str = 'de', dark: bool = False, link_fn=None,
                   min_width: int = 260, img: bool = False) -> tuple[str, str]:
    """(own, indices) HTML: heading-less legend + grid; '' where there is nothing."""
    labels = chart_labels()
    own, idx = (charts or {}).get('own') or [], (charts or {}).get('indices') or []
    a = (bc.legend_html(labels, dark, own=True, img=img)
         + bc.grid_html(own, lang, dark, labels, link_fn, min_width, img)) if own else ''
    b = (bc.legend_html(labels, dark, own=False, img=img)
         + bc.grid_html(idx, lang, dark, labels, link_fn, min_width, img)) if idx else ''
    return a, b


def to_html(rep: dict) -> str:
    """The whole report as one printable HTML page (current UI language)."""
    p = rep.get('payload') or {}
    cur = p.get('currency', '')
    lang = p.get('language') or 'de'
    weekly = rep.get('kind') == 'weekly'
    day = pd.Timestamp(rep['date'])
    title = (t('brief.title_weekly', week=day.isocalendar()[1], date=day.strftime('%d.%m.%Y')) if weekly
             else t('brief.title_daily', date=day.strftime('%d.%m.%Y')))
    att = None if weekly else p.get('attention')
    own_c, idx_c = charts_section(briefing.with_since_buy(p.get('charts') or {}, p.get('depots')),
                                  lang, False, None, min_width=200)
    parts = [f"<h1>{_e(title)}</h1>",
             f"<p class='muted small'>{_e(t('brief.created', ts=(rep.get('created') or '')[:16].replace('T', ' ')))}</p>"]
    if rep.get('ai_text'):
        parts.append(f"<div class='ai'>{_md(rep['ai_text'])}</div>")
    parts.append(_actions(p.get('actions'), cur))
    parts.append(_plan(p.get('plan')))
    for src in briefing.report_sources(p):
        parts.append(_depot(src, (p.get('depots') or {}).get(src) or {}, cur,
                            None if att is None else (att.get(src) or {})))
        if src == 'own' and own_c:
            parts.append(f"<h2>{_e(t('brief.charts_own'))}</h2>{own_c}"
                         f"<p class='muted small'>{_e(t('brief.charts_caption'))}</p>")
    parts.append(_trails(p.get('trails') or {}, cur))
    uni = p.get('sector_universe') or 'us'
    parts.append(_market(p.get('market') or {}, p.get('sectors') or {}, uni, p.get('sectors_us') or {}))
    parts.append(_indices(p.get('indices') or []))
    if idx_c:
        parts.append(f"<h2>{_e(t('brief.charts_idx'))}</h2>{idx_c}")
    parts.append(_sector_table(p.get('sector_table') or [], uni, p.get('sector_table_us') or []))
    parts.append(_events(p.get('events') or []))
    parts.append(_trend(p.get('trend') or {}))
    parts.append(_hype(p.get('hype'), cur))
    parts.append(_news(p.get('news') or []))
    disc = t('brief.disclaimer') + (' ' + t('brief.disclaimer_ai') if rep.get('ai_text') else '')
    parts.append(f"<p class='muted small' style='margin-top:18px'>{_e(disc)}</p>")
    return (f'<!DOCTYPE html><html lang="{_e(lang)}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{_e(title)}</title><style>{_CSS}</style></head><body><main>'
            f'<div class="bar noprint"><button onclick="window.print()">'
            f'{_e(t("brief.export_print"))}</button></div>'
            + ''.join(parts) + '</main></body></html>')


def file_name(rep: dict) -> str:
    return f"briefing_{rep.get('date', '')}_{rep.get('kind', 'daily')}.html"
