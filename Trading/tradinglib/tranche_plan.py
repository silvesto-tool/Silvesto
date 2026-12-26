"""Investing a sum in monthly tranches instead of at once, with two optional rules.

A plan spreads ``total`` over ``months`` equal tranches, one at the start of every month; each
tranche is the rest still waiting divided by the tranches left, so a rule that invests early
makes the later tranches smaller. The money waiting earns ``cash_rate`` (% a year).

* **Crash levels** (``crash``): when the market index closes ``drop`` % below its level at the
  start of the plan, ``share`` % of the rest goes in at once (default: -10 % half, -20 % all).
* **End of a bear market** (``bear_end``): once the index has closed at least ``BEAR_DROP``
  below its 52-week high during the plan, the whole rest goes in at the first close back above
  its 200-day line.

**Measured 2026-12-26** (every start month; S&P 500 from 1985 with 2 % dividends and the
T-bill rate, DAX from 1988 at 3 % on cash, Nikkei from 1985; value after three years): buying
at once was ahead most of the time. Twelve tranches beat it in 25 % (S&P), 37 % (DAX) and 42 %
(Nikkei) of the starts, the median cost 2.5 to 4 %, 24 tranches 5 to 8 %. The protection lasts
only while money waits: in the first year the worst point of the S&P was -51 % at once, -41 %
with 12 and -20 % with 24 tranches; after three years there was hardly a difference. The crash
levels won in quick recoveries (1987, 2020) and lost in long bear markets (2000s), and they make
the worst point deeper, not flatter -- a bet on a quick recovery, not a protection. The end of a
bear market fired in a quarter (S&P) to two thirds (Nikkei) of the starts and lowered the median
cost slightly (S&P 12 months -4.1 -> -3.8 %), without harm in 2000 or 2007. A first version
(rest at the first close above the 200-day line after any close below it) fired in four of five
starts on noise -- in 80 % the index was below the line again within three months.

**Selection per tranche** (:func:`stock_buys`, measured 2026-12-26 on 754 stocks, every start
month 2015-2023, 12 tranches, smallest purchase 500, value after three years): re-selecting at
every tranche (bought stocks keep their places) against the list frozen at the start made
hardly a difference for cash flow, dividend, low volatility and mix (median -0.8 to +1.6
points); momentum +9, trend +4, not in every year and flattered by today's index members as
the universe. Without a smallest purchase both are equal: the first tranche buys every stock.

No Streamlit here. Prices are read read-only from the local databases.
"""
from __future__ import annotations

import datetime as dt
import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

CONFIG_KEY = 'tranche_plan'
MONTHS = (3, 24)
INDICES = ('^SPX', '^GDAXI', '^STOXX50E', '^NDX', '^FTSE', '^N225')
# yearly dividend yield added to price indices (the DAX is a total return index)
DIVIDENDS = {'^SPX': 0.02, '^NDX': 0.008, '^STOXX50E': 0.03, '^FTSE': 0.035, '^N225': 0.015}
LEVELS = ((10.0, 50.0), (20.0, 100.0))   # (drop below start %, share of the rest %)
BEAR_DROP = 0.20
SMA_DAYS = 200
HIGH_DAYS = 252
HORIZONS = (12, 36)
DEFAULTS = {'active': False, 'total': 0.0, 'months': 12, 'start': None, 'index': '^SPX', 'cash_rate': 2.0,
            'crash': False, 'levels': [list(x) for x in LEVELS], 'bear_end': False, 'done': [],
            'selection': 'fresh', 'frozen': None}
KINDS = ('tranche', 'crash', 'bear', 'manual')
SELECTIONS = ('fresh', 'frozen')


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def clean(values: dict | None) -> dict:
    out = {**DEFAULTS, 'levels': [list(x) for x in LEVELS], 'done': []}
    v = values if isinstance(values, dict) else {}
    out['active'] = bool(v.get('active', False))
    for key, lo, hi in (('total', 0.0, 1e9), ('cash_rate', -2.0, 20.0)):
        try:
            out[key] = min(max(float(v[key]), lo), hi)
        except (KeyError, TypeError, ValueError):
            pass
    try:
        out['months'] = int(min(max(int(v['months']), MONTHS[0]), MONTHS[1]))
    except (KeyError, TypeError, ValueError):
        pass
    try:
        out['start'] = dt.date.fromisoformat(str(v['start'])[:10]).isoformat() if v.get('start') else None
    except ValueError:
        out['start'] = None
    if v.get('index') in INDICES:
        out['index'] = v['index']
    out['crash'] = bool(v.get('crash', False))
    out['bear_end'] = bool(v.get('bear_end', False))
    levels = []
    for item in v.get('levels') or []:
        try:
            drop, share = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 < drop < 100 and 0 < share <= 100:
            levels.append([drop, share])
    if levels:
        out['levels'] = sorted(levels)
    done = []
    for item in v.get('done') or []:
        try:
            done.append({'date': dt.date.fromisoformat(str(item['date'])[:10]).isoformat(),
                         'amount': max(float(item['amount']), 0.0),
                         'kind': item.get('kind') if item.get('kind') in KINDS else 'tranche'})
        except (KeyError, TypeError, ValueError):
            continue
    out['done'] = done
    out['selection'] = v.get('selection') if v.get('selection') in SELECTIONS else 'fresh'
    out['frozen'] = _clean_frozen(v.get('frozen'))
    return out


def _clean_frozen(value) -> dict | None:
    """``{'day', 'weights': {ticker: weight}, 'names': {ticker: name}, 'region': {ticker: region}}``
    with positive weights summing to 1, or None."""
    if not isinstance(value, dict) or not isinstance(value.get('weights'), dict):
        return None
    w = {}
    for tk, x in value['weights'].items():
        try:
            if float(x) > 0:
                w[str(tk)] = float(x)
        except (TypeError, ValueError):
            continue
    total = sum(w.values())
    if not w or total <= 0:
        return None
    try:
        day = dt.date.fromisoformat(str(value.get('day'))[:10]).isoformat()
    except ValueError:
        day = None
    names = value.get('names') if isinstance(value.get('names'), dict) else {}
    region = value.get('region') if isinstance(value.get('region'), dict) else {}
    return {'day': day, 'weights': {tk: x / total for tk, x in w.items()},
            'names': {tk: str(names.get(tk) or '') for tk in w},
            'region': {tk: str(region[tk]) for tk in w if region.get(tk)}}


def freeze(targets: dict) -> dict | None:
    """The frozen list from :func:`asset_allocation_page.stock_targets`."""
    w = targets.get('weights')
    if w is None or not len(w):
        return None
    region = targets.get('region')
    return _clean_frozen({'day': targets.get('day'), 'weights': w.to_dict(), 'names': targets.get('names') or {},
                          'region': region.to_dict() if region is not None else {}})


def stock_buys(plan: dict, targets: dict, money: float) -> pd.DataFrame:
    """What to buy with *money* (the stock part of the tranche due) without selling anything.

    'fresh': today's list of the candidates tab (*targets*). 'frozen': the list stored at the
    start of the plan; only its stocks count as held and get money, at today's prices.
    Columns of :func:`stock_styles.buy_plan` plus ``name``."""
    import tradinglib.stock_styles as ss
    price = targets.get('price', pd.Series(dtype=float))
    now = targets.get('now', pd.Series(dtype=float))
    frozen = plan.get('frozen') if plan.get('selection') == 'frozen' else None
    if frozen:
        w = pd.Series(frozen['weights'], dtype=float)
        region = pd.Series(frozen['region'], dtype=object).reindex(w.index) if frozen['region'] else None
        names = frozen['names']
        now = now.reindex(now.index.intersection(w.index))
    else:
        w, region, names = targets.get('weights', pd.Series(dtype=float)), targets.get('region'), targets.get('names', {})
    if not len(w) or money <= 0:
        return pd.DataFrame(columns=['name', 'now', 'weight', 'target', 'buy', 'price', 'shares', 'value', 'after',
                                     'action'])
    if region is not None and region.isna().any():
        region = None
    out = ss.buy_plan(now, w, money, price.reindex(w.index.union(now.index)), region, targets.get('min_buy', 0.0))
    out.insert(0, 'name', [names.get(tk) or tk for tk in out.index])
    return out


def settings(username: str) -> dict:
    try:
        from tradinglib.system_config import SystemConfig
        return clean(SystemConfig(username=username).get_value(CONFIG_KEY, None))
    except Exception:
        logger.debug('tranche_plan: no stored plan', exc_info=True)
        return clean(None)


def save_settings(username: str, values: dict) -> None:
    from tradinglib.system_config import SystemConfig
    SystemConfig(username=username).set_value(CONFIG_KEY, clean(values))


# ---------------------------------------------------------------------------
# prices (read-only)
# ---------------------------------------------------------------------------

def load_index(ticker: str, db_path: str = 'database') -> pd.Series:
    """Daily closes of *ticker* from the local database, oldest first; empty when missing."""
    import tradinglib.sector_compare as sc
    df = sc._read(f'yf_{ticker}.db', db_path,
                  'SELECT substr(Date, 1, 10) AS d, Close FROM day_data WHERE Close IS NOT NULL')
    if df.empty:
        return pd.Series(dtype=float)
    s = pd.Series(pd.to_numeric(df['Close'], errors='coerce').to_numpy(dtype=float),
                  index=pd.to_datetime(df['d'], format='%Y-%m-%d', errors='coerce'))
    s = s[s.index.notna() & (s > 0) & (s.index.dayofweek < 5)]
    return s[~s.index.duplicated(keep='last')].sort_index()


def frame(close: pd.Series, dividend: float = 0.0, cash_rate: float = 0.0) -> pd.DataFrame:
    """Close, total-return level, cash level, 200-day line and 52-week high per day."""
    years = (close.index - close.index[0]).days.to_numpy() / 365.25 if len(close) else np.array([])
    return pd.DataFrame({
        'close': close, 'tr': close.to_numpy() * np.exp(dividend * years),
        'cash': np.cumprod(np.full(len(close), (1 + cash_rate / 100) ** (1 / 252))),
        'sma': close.rolling(SMA_DAYS).mean(), 'high': close.rolling(HIGH_DAYS, min_periods=SMA_DAYS).max()},
        index=close.index)


def month_starts(index: pd.DatetimeIndex) -> np.ndarray:
    """Position of the first trading day of every month (the first, maybe partial month left out)."""
    m = index.to_period('M')
    return np.nonzero(np.r_[True, m[1:] != m[:-1]])[0][1:]


# ---------------------------------------------------------------------------
# rules and simulation
# ---------------------------------------------------------------------------

def triggers(close: np.ndarray, sma: np.ndarray, high: np.ndarray, i0: int, stop: int, plan: dict) -> list:
    """(day, kind, share of the rest) of the rules between *i0* and *stop* (exclusive)."""
    out = []
    if plan.get('crash'):
        for drop, share in plan['levels']:
            hit = np.nonzero(close[i0:stop] <= close[i0] * (1 - drop / 100))[0]
            if len(hit):
                out.append((i0 + int(hit[0]), f'crash{drop:g}', share / 100))
    if plan.get('bear_end'):
        deep = np.nonzero(close[i0:stop] <= high[i0:stop] * (1 - BEAR_DROP))[0]
        if len(deep):
            k0 = i0 + int(deep[0])
            up = np.nonzero(close[k0:stop] > sma[k0:stop])[0]
            if len(up):
                out.append((k0 + int(up[0]), 'bear', 1.0))
    return out


def simulate(f: dict, ms: np.ndarray, j0: int, plan: dict, iend: int) -> np.ndarray:
    """Wealth per day from the start of month *j0* to *iend*, start sum 1 (arrays of :func:`frame`)."""
    close, tr, cash = f['close'], f['tr'], f['cash']
    x = int(plan['months'])
    i0 = ms[j0]
    n = iend - i0 + 1
    du, dc = np.zeros(n), np.zeros(n)
    cu = 1.0 / cash[i0]
    dc[0] += cu
    stop = ms[j0 + x] if j0 + x < len(ms) else iend + 1
    events = [(ms[j0 + k], 'tranche', 0.0) for k in range(x) if j0 + k < len(ms) and ms[j0 + k] <= iend]
    events += triggers(close, f['sma'], f['high'], i0, min(stop, iend + 1), plan)
    events.sort(key=lambda e: (e[0], e[1] != 'tranche'))
    left = x
    for day, kind, share in events:
        if cu <= 1e-15:
            break
        value = cu * cash[day]
        if kind == 'tranche':
            amount = value / left
            left -= 1
        else:
            amount = value * share
        du[day - i0] += amount / tr[day]
        dc[day - i0] -= amount / cash[day]
        cu -= amount / cash[day]
    return np.cumsum(du) * tr[i0:iend + 1] + np.cumsum(dc) * cash[i0:iend + 1]


def variants(plan: dict) -> dict:
    """At once, equal tranches and (when a rule is on) tranches with the rules of *plan*."""
    base = {'months': plan['months'], 'levels': plan['levels'], 'crash': False, 'bear_end': False}
    out = {'once': {**base, 'months': 1}, 'equal': base}
    if plan.get('crash') or plan.get('bear_end'):
        out['rules'] = {**base, 'crash': plan.get('crash'), 'bear_end': plan.get('bear_end')}
    return out


def backtest(f: pd.DataFrame, plan: dict, horizons=HORIZONS) -> pd.DataFrame:
    """Value after each horizon and the worst point on the way, per start month and variant."""
    ok = f.dropna(subset=['sma', 'high'])
    if ok.empty:
        return pd.DataFrame(columns=['start', 'h', 'variant', 'w', 'worst', 'vs'])
    arrays = {c: f[c].to_numpy(dtype=float) for c in f}
    ms = month_starts(f.index)
    first = f.index.get_loc(ok.index[0])
    rows, var = [], variants(plan)
    for j0 in range(len(ms)):
        if ms[j0] < first or j0 + horizons[0] >= len(ms):
            continue
        hmax = max(h for h in horizons if j0 + h < len(ms))
        iend = ms[j0 + hmax]
        for name, p in var.items():
            w = simulate(arrays, ms, j0, p, iend)
            for h in horizons:
                if j0 + h < len(ms):
                    k = ms[j0 + h] - ms[j0]
                    rows.append({'start': f.index[ms[j0]], 'h': h, 'variant': name, 'w': float(w[k]),
                                 'worst': float(w[:k + 1].min() - 1)})
    df = pd.DataFrame(rows)
    once = df[df['variant'] == 'once'].set_index(['start', 'h'])['w']
    df['vs'] = (df['w'] / once.reindex(pd.MultiIndex.from_frame(df[['start', 'h']])).to_numpy() - 1) * 100
    return df


def summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per horizon and variant: starts, share ahead of 'at once', median and spread of the
    difference (%), median and worst lowest point (% of the start sum)."""
    out = []
    for (h, v), g in df.groupby(['h', 'variant'], sort=False):
        out.append({'h': h, 'variant': v, 'starts': len(g),
                    'ahead': (g['vs'] > 0).mean() * 100 if v != 'once' else np.nan,
                    'median': g['vs'].median(), 'p10': g['vs'].quantile(0.1), 'p90': g['vs'].quantile(0.9),
                    'worst_median': g['worst'].median() * 100, 'worst_min': g['worst'].min() * 100})
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# today's state of a running plan
# ---------------------------------------------------------------------------

def _months_between(a: dt.date, b: dt.date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def schedule(plan: dict) -> pd.DataFrame:
    """Month, due date and amount of every tranche if no rule fires (equal parts)."""
    start = dt.date.fromisoformat(plan['start']) if plan.get('start') else dt.date.today()
    x = int(plan['months'])
    dates = [start if k == 0 else dt.date(start.year + (start.month - 1 + k) // 12, (start.month - 1 + k) % 12 + 1, 1)
             for k in range(x)]
    return pd.DataFrame({'month': range(1, x + 1), 'date': dates, 'amount': plan['total'] / x})


def status(plan: dict, f: pd.DataFrame | None, today: dt.date | None = None) -> dict:
    """What a running plan asks for today.

    ``invested``/``rest`` from the recorded investments; ``month`` (1-based, capped at the plan
    length); ``due_tranches`` = scheduled tranches due and not yet recorded; ``due`` = amount to
    invest now (a fired rule first: its share of the rest, else rest / tranches left per due
    tranche, in the last month the whole rest); ``reason`` = ``crash<drop>``, ``bear``,
    ``tranche``, ``done`` or ``wait``; ``drop`` = index against its start level (%),
    ``levels`` = hit date per crash level, ``bear`` = ``none``/``bear``/``ended``."""
    today = today or dt.date.today()
    start = dt.date.fromisoformat(plan['start']) if plan.get('start') else today
    x = int(plan['months'])
    invested = float(sum(d['amount'] for d in plan['done']))
    rest = max(float(plan['total']) - invested, 0.0)
    tranches_done = sum(1 for d in plan['done'] if d['kind'] == 'tranche')
    month = min(max(_months_between(start, today) + 1, 1), x)
    due_count = month if today >= start else 0
    out = {'invested': invested, 'rest': rest, 'month': month, 'months': x, 'due': 0.0, 'reason': 'wait',
           'due_tranches': max(due_count - tranches_done, 0), 'drop': np.nan, 'levels': {}, 'bear': 'none',
           'start_level': np.nan, 'last_day': None}
    if rest <= 0.005:
        out['reason'] = 'done'
        return out
    kinds_done = [d for d in plan['done'] if d['kind'] in ('crash', 'bear')]
    fired = None
    if f is not None and len(f) and today >= start:
        window = f[(f.index >= pd.Timestamp(start)) & (f.index <= pd.Timestamp(today))]
        if len(window):
            c = window['close'].to_numpy(dtype=float)
            out['start_level'] = float(c[0])
            out['drop'] = (c[-1] / c[0] - 1) * 100
            out['last_day'] = window.index[-1].date()
            for drop, share in plan['levels']:
                hit = np.nonzero(c <= c[0] * (1 - drop / 100))[0]
                out['levels'][drop] = window.index[hit[0]].date() if len(hit) else None
            deep = np.nonzero(c <= window['high'].to_numpy(dtype=float) * (1 - BEAR_DROP))[0]
            if len(deep):
                out['bear'] = 'bear'
                up = np.nonzero(c[deep[0]:] > window['sma'].to_numpy(dtype=float)[deep[0]:])[0]
                if len(up):
                    out['bear'] = 'ended'
                    out['bear_day'] = window.index[deep[0] + up[0]].date()
            n_crash = sum(1 for d in kinds_done if d['kind'] == 'crash')
            if plan.get('bear_end') and out['bear'] == 'ended' and not any(d['kind'] == 'bear' for d in kinds_done):
                fired = ('bear', 1.0)
            elif plan.get('crash'):
                hit_levels = [(d, s) for d, s in plan['levels'] if out['levels'].get(d)]
                if len(hit_levels) > n_crash:
                    drop, share = hit_levels[n_crash]
                    fired = (f'crash{drop:g}', share / 100)
    if fired:
        out['reason'], out['due'] = fired[0], rest * fired[1]
    elif month >= x and today >= start:
        out['reason'], out['due'] = 'tranche', rest
    elif out['due_tranches'] > 0:
        left = max(x - tranches_done, 1)
        out['reason'], out['due'] = 'tranche', rest * min(out['due_tranches'], left) / left
    return out


def rest_hint(f: pd.DataFrame | None, today: dt.date | None = None) -> dict:
    """State of the bear-market rule today, for the button 'invest the rest now' -- whether or
    not the rule runs automatically. ``state``: ``ended`` (a bear market of at least
    ``BEAR_DROP`` within the last year is over: the index closes above its 200-day line again),
    ``bear`` (still below the line), ``none`` (no bear market); ``from_high`` (% below the
    52-week high at the low), ``to_sma`` (% of the index against its 200-day line today),
    ``since`` (first close above the line after the low)."""
    today = today or dt.date.today()
    out = {'state': 'none', 'from_high': np.nan, 'to_sma': np.nan, 'since': None}
    if f is None or f.empty:
        return out
    w = f[(f.index <= pd.Timestamp(today))].iloc[-HIGH_DAYS:].dropna(subset=['sma', 'high'])
    if w.empty:
        return out
    c, sma, high = (w[k].to_numpy(dtype=float) for k in ('close', 'sma', 'high'))
    out['to_sma'] = (c[-1] / sma[-1] - 1) * 100
    gap = c / high - 1
    deep = np.nonzero(gap <= -BEAR_DROP)[0]
    if not len(deep):
        out['from_high'] = float(gap.min() * 100)
        return out
    low = deep[0] + int(np.argmin(c[deep[0]:]))
    out['from_high'] = float(gap[deep[0]:].min() * 100)
    up = np.nonzero(c[low:] > sma[low:])[0]
    if len(up) and c[-1] > sma[-1]:
        out['state'], out['since'] = 'ended', w.index[low + up[0]].date()
    else:
        out['state'] = 'bear'
    return out


def record(plan: dict, amount: float, kind: str, day: dt.date | None = None) -> dict:
    """*plan* with one more recorded investment."""
    p = clean(plan)
    p['done'].append({'date': (day or dt.date.today()).isoformat(), 'amount': max(float(amount), 0.0),
                      'kind': kind if kind in KINDS else 'tranche'})
    return p
