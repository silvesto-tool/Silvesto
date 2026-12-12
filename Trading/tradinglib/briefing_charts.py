"""Trend charts of the briefing as plain SVG (no Streamlit, no plotting library).

One small chart per held position / index: about six months of daily closes,
SMA 50 and SMA 200, for own positions also the entry (break-even) and the
trailing stop. The same markup is used on the Briefing page and in the
printable export, so both show identical pictures.
"""
from __future__ import annotations

import base64
import html
import math

# Price blue, SMA 50 in primary ink (black; white on dark), SMA 200 red -- the
# user's choice. Entry violet (dashed) and stop orange (dotted) keep clear of
# those two. Status colours only for the trend badge (always with arrow + text).
_THEMES = {
    'light': {'surface': '#fcfcfb', 'ink': '#0b0b0b', 'ink2': '#52514e', 'muted': '#898781',
              'grid': '#e1e0d9', 'axis': '#c3c2b7', 'border': 'rgba(11,11,11,0.10)',
              'price': '#2a78d6', 'sma50': '#0b0b0b', 'sma200': '#e34948',
              'entry': '#6250d6', 'stop': '#eb6834',
              'up': '#006300', 'down': '#d03b3b', 'side': '#52514e'},
    'dark': {'surface': '#1a1a19', 'ink': '#f0efec', 'ink2': '#c3c2b7', 'muted': '#898781',
             'grid': '#2c2c2a', 'axis': '#383835', 'border': 'rgba(255,255,255,0.10)',
             'price': '#3987e5', 'sma50': '#f0efec', 'sma200': '#e66767',
             'entry': '#9085e9', 'stop': '#d95926',
             'up': '#0ca30c', 'down': '#e66767', 'side': '#c3c2b7'},
}
_ARROW = {'up': '▲', 'down': '▼', 'side': '►'}
_MONTHS = {
    'de': ['Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez'],
    'en': ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
}
W, H = 320, 150
_PAD_L, _PAD_R, _PAD_T, _PAD_B = 4, 48, 8, 18


def _num(v, d: int = 2, sign: bool = False) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return '–'
    if not math.isfinite(v):
        return '–'
    if not sign and abs(v) >= 1000:
        d = 0
    return f"{v:{'+' if sign else ''},.{d}f}"


def _vals(seq) -> list:
    return [v for v in (seq or []) if v is not None]


def _ticks(lo: float, hi: float, n: int = 3) -> list:
    """About *n* round gridline values inside [lo, hi]."""
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first = math.ceil(lo / step) * step
    out, v = [], first
    while v <= hi + 1e-9 * span:
        out.append(round(v, 10))
        v += step
    return out


def _path(xs: list, ys: list) -> str:
    """Polyline path; a missing value breaks the line."""
    parts, pen = [], False
    for x, y in zip(xs, ys):
        if y is None:
            pen = False
            continue
        parts.append(f"{'L' if pen else 'M'}{x:.1f},{y:.1f}")
        pen = True
    return ''.join(parts)


def svg(ch: dict, lang: str = 'de', dark: bool = False, labels: dict | None = None,
        width: int = W, height: int = H) -> str:
    """One trend chart as an SVG string (empty string without data)."""
    c = _THEMES['dark' if dark else 'light']
    labels = labels or {}
    close = ch.get('close') or []
    n = len(close)
    if n < 2:
        return ''
    price_vals = _vals(close) + _vals(ch.get('sma50')) + _vals(ch.get('sma200'))
    lo, hi = min(price_vals), max(price_vals)
    span = (hi - lo) or abs(hi) * 0.01 or 1.0
    # Entry/stop widen the scale only when they are near; far-away levels would
    # flatten the price line, so they are named in the footer instead.
    refs = {}
    for key in ('entry', 'stop'):
        v = ch.get(key)
        if v is not None and lo - 0.5 * span <= v <= hi + 0.5 * span:
            refs[key] = v
    lo = min([lo] + list(refs.values()))
    hi = max([hi] + list(refs.values()))
    pad = (hi - lo) * 0.06 or span * 0.06
    lo, hi = lo - pad, hi + pad

    x0, x1 = _PAD_L, width - _PAD_R
    y0, y1 = _PAD_T, height - _PAD_B

    def X(i):
        return x0 + (x1 - x0) * i / (n - 1)

    def Y(v):
        return y1 - (y1 - y0) * (v - lo) / (hi - lo)

    xs = [X(i) for i in range(n)]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
           f'width="100%" role="img" style="display:block;font-family:sans-serif">']
    # gridlines + value labels (right), recessive
    for v in _ticks(lo, hi):
        y = Y(v)
        out.append(f'<line x1="{x0}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{c["grid"]}" '
                   f'stroke-width="1"/>')
        out.append(f'<text x="{x1 + 4}" y="{y + 3:.1f}" font-size="9" fill="{c["muted"]}">'
                   f'{_num(v, 2 if abs(v) < 100 else 0)}</text>')
    out.append(f'<line x1="{x0}" x2="{x1}" y1="{y1}" y2="{y1}" stroke="{c["axis"]}" stroke-width="1"/>')
    # month labels at the first bar of each month
    months = _MONTHS.get(lang, _MONTHS['en'])
    dates = ch.get('dates') or []
    prev, last_x = None, -99.0
    for i, d in enumerate(dates[:n]):
        ym = d[:7]
        if ym != prev and prev is not None and xs[i] - last_x > 24 and xs[i] < x1 - 10:
            out.append(f'<line x1="{xs[i]:.1f}" x2="{xs[i]:.1f}" y1="{y1}" y2="{y1 + 3}" '
                       f'stroke="{c["axis"]}" stroke-width="1"/>')
            out.append(f'<text x="{xs[i]:.1f}" y="{height - 5}" font-size="9" text-anchor="middle" '
                       f'fill="{c["muted"]}">{months[int(d[5:7]) - 1]}</text>')
            last_x = xs[i]
        prev = ym
    # reference levels: entry (dashed, secondary ink) and stop (dashed, critical)
    for key, dash in (('entry', '4 3'), ('stop', '2 2')):
        if key in refs:
            y = Y(refs[key])
            out.append(f'<line x1="{x0}" x2="{x1}" y1="{y:.1f}" y2="{y:.1f}" stroke="{c[key]}" '
                       f'stroke-width="1.25" stroke-dasharray="{dash}">'
                       f'<title>{html.escape(labels.get(key, key))}: {_num(refs[key])}</title></line>')
    # SMA 200, SMA 50, then price on top
    for key, wdt in (('sma200', 1.5), ('sma50', 1.5), ('close', 2)):
        ys = [None if v is None else Y(v) for v in (ch.get(key) or [])[:n]]
        d = _path(xs, ys)
        if d:
            col = c['price'] if key == 'close' else c[key]
            out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{wdt}" '
                       f'stroke-linejoin="round" stroke-linecap="round">'
                       f'<title>{html.escape(labels.get(key, key))}</title></path>')
    # end marker with a surface ring
    if close[-1] is not None:
        out.append(f'<circle cx="{xs[-1]:.1f}" cy="{Y(close[-1]):.1f}" r="3.5" fill="{c["price"]}" '
                   f'stroke="{c["surface"]}" stroke-width="2"><title>{html.escape(dates[-1] if dates else "")}: '
                   f'{_num(close[-1])}</title></circle>')
    out.append('</svg>')
    return ''.join(out)


def as_img(svg_text: str, alt: str = '', style: str = 'display:block;width:100%') -> str:
    """SVG wrapped in an <img> data URI.

    Streamlit's st.html sanitises inline <svg> away; an image survives (the
    <title> tooltips are lost, the picture is identical).
    """
    if not svg_text:
        return ''
    if 'width="100%"' in svg_text:
        svg_text = svg_text.replace('width="100%" ', '', 1)
    b64 = base64.b64encode(svg_text.encode('utf-8')).decode('ascii')
    return f'<img alt="{html.escape(alt)}" style="{style}" src="data:image/svg+xml;base64,{b64}">'


def legend_html(labels: dict, dark: bool = False, own: bool = True, img: bool = False) -> str:
    """One legend for a whole grid of charts (short line keys, text in ink)."""
    c = _THEMES['dark' if dark else 'light']
    keys = [('close', c['price'], ''), ('sma50', c['sma50'], ''), ('sma200', c['sma200'], '')]
    if own:
        keys += [('entry', c['entry'], '4 3'), ('stop', c['stop'], '2 2')]
    items = []
    for key, col, dash in keys:
        sw = (f'<svg xmlns="http://www.w3.org/2000/svg" width="18" height="8" viewBox="0 0 18 8" '
              f'style="vertical-align:middle"><line x1="1" x2="17" y1="4" y2="4" '
              f'stroke="{col}" stroke-width="2"' + (f' stroke-dasharray="{dash}"' if dash else '')
              + '/></svg>')
        if img:
            sw = as_img(sw, key, 'display:inline-block;vertical-align:middle;width:18px;height:8px')
        items.append(f'<span style="margin-right:14px;white-space:nowrap">{sw} '
                     f'{html.escape(labels.get(key, key))}</span>')
    return f'<div style="font-size:12px;color:{c["ink2"]};margin:2px 0 8px 0">{"".join(items)}</div>'


def card_html(item: dict, lang: str = 'de', dark: bool = False, labels: dict | None = None,
              link: str = '', img: bool = False) -> str:
    """Title line (name, trend badge, change), the chart, and a footer with the levels."""
    c = _THEMES['dark' if dark else 'light']
    labels = labels or {}
    tr = item.get('trend')
    badge = ''
    if tr:
        badge = (f'<span style="color:{c[tr]};font-weight:600;white-space:nowrap">'
                 f'{_ARROW[tr]} {html.escape(labels.get("trend_" + tr, tr))}</span>')
    name = html.escape(str(item.get('name') or item.get('ticker') or ''))
    tk = html.escape(str(item.get('ticker') or ''))
    title = (f'<a href="{html.escape(link)}" target="_self" style="color:{c["ink"]};text-decoration:none">'
             f'{name}</a>' if link else name)
    if tk and tk != name:
        title += f' <span style="color:{c["muted"]};font-weight:400">{tk}</span>'
    chg = item.get('chg')
    parts = []
    if chg is not None:
        parts.append(f'<span style="color:{c["ink2"]};white-space:nowrap">{html.escape(labels.get("chg", ""))} '
                     f'{_num(chg, 1, True)} %</span>')
    if item.get('since_buy') is not None:
        parts.append(f'<span style="color:{c["ink"]};white-space:nowrap">{html.escape(labels.get("since_buy", ""))} '
                     f'<b>{_num(item["since_buy"], 1, True)} %</b></span>')
    chg_txt = f'<span style="color:{c["muted"]}"> · </span>'.join(parts)
    foot = [f'{html.escape(labels.get("close", ""))} {_num(item.get("last"))}']
    if item.get('vs_sma200') is not None:
        foot.append(f'{html.escape(labels.get("vs_sma200", "SMA 200"))} {_num(item["vs_sma200"], 1, True)} %')
    for key in ('entry', 'stop'):
        if item.get(key) is not None:
            foot.append(f'{html.escape(labels.get(key, key))} {_num(item[key])}')
    return (f'<div style="border:1px solid {c["border"]};border-radius:8px;padding:8px 10px 6px 10px;'
            f'background:{c["surface"]};break-inside:avoid;page-break-inside:avoid">'
            f'<div style="display:flex;justify-content:space-between;gap:8px;font-size:13px;'
            f'color:{c["ink"]};font-weight:600;margin-bottom:2px">'
            f'<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{title}</span>{badge}</div>'
            f'<div style="font-size:11px;margin-bottom:2px">{chg_txt}</div>'
            f'{as_img(svg(item, lang, dark, labels), str(item.get("ticker") or "")) if img else svg(item, lang, dark, labels)}'
            f'<div style="font-size:11px;color:{c["ink2"]};margin-top:2px">{" · ".join(foot)}</div></div>')


def grid_html(items: list, lang: str = 'de', dark: bool = False, labels: dict | None = None,
              link_fn=None, min_width: int = 260, img: bool = False) -> str:
    """Responsive grid of chart cards."""
    cards = ''.join(card_html(x, lang, dark, labels, link_fn(x['ticker']) if link_fn else '', img)
                    for x in items)
    return (f'<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax({min_width}px,1fr));'
            f'gap:10px">{cards}</div>')
