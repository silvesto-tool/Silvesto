"""World factor depot built from index funds: target, drift, rebalancing, success.

The user describes the depot as *sleeves* (building blocks such as "USA",
"Europe small cap value", "Emerging markets"): a target share, the fund of the
fund list that fills it, and an exchange-traded index fund that stands in for
it before the fund has prices of its own (``proxy``). Nothing here proposes
target shares -- they are the user's decision.

Four things are computed, all without writing to the price databases:

* **Drift** -- where each sleeve stands today against its target, with a band
  (absolute percentage points and/or relative to the target).
* **Rebalancing proposal** -- once a sleeve leaves its band: new money first
  to the sleeves below target, the rest as switches from the sleeves above to
  the ones below. In Spain a switch between funds (traspaso) is tax-free, so
  the proposal is a list of traspasos; booking them stays with the traspaso form.
* **Replay** of the target depot over as many years as the funds and their
  stand-ins have prices, next to a benchmark, with the key figures of a
  returns comparison (p. a. over 1/3/5/10 years, worst calendar year, longest
  wait until a lasting gain).
* **Success of the real depot** -- time-weighted return of the booked fund
  trades (traspaso rows are internal and no cash flow), against the target
  depot over the same days and against the benchmark.

Limits that the page states: the stand-ins have prices from 2009-2018 on, the
funds mostly from 2018; such a window is far too short to prove that a
factor pays off. The replay shows how the mix behaved, not that it will do better.
Costs (beyond what is in the prices) and taxes are ignored.
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

SETTINGS_KEY = 'factor_depot'
DEFAULT_BENCHMARK = 'SPYI.DE'           # MSCI ACWI IMI (all countries, all sizes)
REBALANCE_MODES = ('band', 'yearly', 'none')

# Exchange-traded index funds that can stand in for a sleeve. All listed in EUR on
# Xetra; the names come from the master data.
PROXY_CATALOG = (
    'SPYI.DE',   # MSCI ACWI IMI
    'EUNL.DE',   # MSCI World
    'VGVF.DE',   # FTSE Developed World
    'SXR8.DE',   # S&P 500
    'EXSA.DE',   # STOXX Europe 600
    'IS3N.DE',   # MSCI EM IMI
    'VFEM.DE',   # FTSE Emerging Markets
    'IUSN.DE',   # MSCI World Small Cap
    'ZPRS.DE',   # MSCI World Small Cap
    'XRS2.DE',   # Russell 2000
    'SPYX.DE',   # MSCI EM Small Cap
    'ZPRV.DE',   # MSCI USA Small Cap Value Weighted
    'ZPRX.DE',   # MSCI Europe Small Cap Value Weighted
    'IS3S.DE',   # MSCI World Value Factor
    'XDEV.DE',   # MSCI World Value
    'IS3Q.DE',   # MSCI World Quality Factor
    'IS3R.DE',   # MSCI World Momentum Factor
    'XDEB.DE',   # MSCI World Minimum Volatility
)

DEFAULTS = {
    'sleeves': [],            # [{'name', 'target' (%), 'fund' (ticker or ''), 'proxy' (ticker)}]
    'benchmark': DEFAULT_BENCHMARK,
    'broker': 'CaixaBank',    # depot whose fund trades count ('' = all depots)
    'band_pp': 5.0,           # sleeve outside when |actual - target| > this many points ...
    'band_rel': 25.0,         # ... or more than this share of its target (0 = off)
    'min_trade': 500.0,       # smaller switches are not proposed
    'rebalance': 'band',      # replay: back to target when a band is left (checked monthly)
}

TRADING_DAYS = 252


# ── settings ─────────────────────────────────────────────────────────────────

def _num(v, default=0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(x) else x


def clean_sleeves(rows) -> list[dict]:
    """Sleeves with trimmed names and tickers; rows without a name are dropped."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        name = str(r.get('name') or '').strip()
        if not name or name.lower() == 'nan':
            continue
        fund = str(r.get('fund') or '').strip().upper()
        proxy = str(r.get('proxy') or '').strip().upper()
        out.append({'name': name, 'target': max(_num(r.get('target')), 0.0),
                    'fund': '' if fund in ('NAN', 'NONE') else fund,
                    'proxy': '' if proxy in ('NAN', 'NONE') else proxy})
    return out


def normalize(settings: dict | None) -> dict:
    s = {**DEFAULTS, **(settings or {})}
    s['sleeves'] = clean_sleeves(s.get('sleeves'))
    s['benchmark'] = str(s.get('benchmark') or DEFAULT_BENCHMARK).strip().upper()
    s['broker'] = str(s.get('broker') or '').strip()
    for k in ('band_pp', 'band_rel', 'min_trade'):
        s[k] = max(_num(s.get(k), DEFAULTS[k]), 0.0)
    if s.get('rebalance') not in REBALANCE_MODES:
        s['rebalance'] = DEFAULTS['rebalance']
    return s


def problems(settings: dict) -> list[tuple[str, dict]]:
    """What keeps the depot from being evaluated: ``[(code, params)]`` (locale ``fd.err_<code>``)."""
    s = normalize(settings)
    out = []
    sl = s['sleeves']
    if not sl:
        return [('no_sleeves', {})]
    total = sum(x['target'] for x in sl)
    if abs(total - 100.0) > 0.05:
        out.append(('target_sum', {'total': round(total, 2)}))
    names = [x['name'] for x in sl]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        out.append(('dup_name', {'items': ', '.join(dup)}))
    funds = [x['fund'] for x in sl if x['fund']]
    dupf = sorted({f for f in funds if funds.count(f) > 1})
    if dupf:
        out.append(('dup_fund', {'items': ', '.join(dupf)}))
    empty = [x['name'] for x in sl if not x['fund'] and not x['proxy']]
    if empty:
        out.append(('no_prices', {'items': ', '.join(empty)}))
    return out


def load_settings(username: str) -> dict:
    try:
        from tradinglib.system_config import SystemConfig
        raw = SystemConfig(username=username or 'admin').get_value(SETTINGS_KEY, None)
    except Exception:
        logger.debug('factor depot: settings not readable', exc_info=True)
        raw = None
    return normalize(raw if isinstance(raw, dict) else None)


def save_settings(username: str, settings: dict) -> dict:
    s = normalize(settings)
    from tradinglib.system_config import SystemConfig
    SystemConfig(username=username or 'admin').set_value(SETTINGS_KEY, s)
    return s


def target_weights(settings: dict) -> pd.Series:
    """Target share per sleeve as a fraction (sum 1 when the targets add up)."""
    sl = normalize(settings)['sleeves']
    w = pd.Series({x['name']: x['target'] / 100.0 for x in sl}, dtype=float)
    return w[w > 0]


# ── holdings and drift ───────────────────────────────────────────────────────

def _broker_rows(trades: pd.DataFrame, broker: str) -> pd.DataFrame:
    if trades is None or trades.empty:
        return pd.DataFrame()
    if not broker or 'broker' not in trades.columns:
        return trades
    from tradinglib import depot
    keys = trades['broker'].map(depot.broker_key)
    return trades[keys == depot.broker_key(broker)]


def holdings(trades: pd.DataFrame, settings: dict, prices: dict) -> pd.DataFrame:
    """Held units and value per fund of the depot.

    prices: {ticker: price in system currency} (latest). Columns ticker, shares,
    price, value, sleeve ('' = held but not part of any sleeve).
    """
    from tradinglib import traspaso as tr
    s = normalize(settings)
    rows = _broker_rows(trades, s['broker'])
    cols = ['ticker', 'shares', 'price', 'value', 'sleeve']
    if rows.empty or 'ticker' not in rows.columns:
        return pd.DataFrame(columns=cols)
    sleeve_of = {x['fund']: x['name'] for x in s['sleeves'] if x['fund']}
    out = []
    for tk in sorted(set(rows['ticker'].astype(str).str.upper().str.strip()) - {'', 'NAN', 'NONE'}):
        sh = tr.held(rows, tk)
        if sh <= tr.EPS:
            continue
        px = prices.get(tk)
        out.append({'ticker': tk, 'shares': sh, 'price': px,
                    'value': sh * px if px is not None else np.nan, 'sleeve': sleeve_of.get(tk, '')})
    return pd.DataFrame(out, columns=cols)


def outside_band(actual: float, target: float, band_pp: float, band_rel: float) -> bool:
    """True when *actual* (%) has left the band around *target* (%)."""
    diff = abs(actual - target)
    if band_pp > 0 and diff > band_pp + 1e-9:
        return True
    if band_rel > 0 and target > 0 and diff / target * 100 > band_rel + 1e-9:
        return True
    return False


def drift(settings: dict, hold: pd.DataFrame) -> pd.DataFrame:
    """One row per sleeve: target %, value, actual %, difference in points, band state."""
    s = normalize(settings)
    value = hold.groupby('sleeve')['value'].sum() if not hold.empty else pd.Series(dtype=float)
    # positions outside every sleeve are shown, but do not count towards the shares
    total = float(value.drop('', errors='ignore').sum()) if len(value) else 0.0
    out = []
    for x in s['sleeves']:
        v = float(value.get(x['name'], 0.0) or 0.0)
        act = v / total * 100 if total > 0 else 0.0
        out.append({'sleeve': x['name'], 'fund': x['fund'], 'target': x['target'], 'value': v,
                    'actual': act, 'diff': act - x['target'],
                    'outside': total > 0 and outside_band(act, x['target'], s['band_pp'], s['band_rel'])})
    df = pd.DataFrame(out, columns=['sleeve', 'fund', 'target', 'value', 'actual', 'diff', 'outside'])
    unassigned = float(value.get('', 0.0) or 0.0)
    df.attrs['total'] = total
    df.attrs['unassigned'] = unassigned
    return df


def proposal(dr: pd.DataFrame, settings: dict, new_cash: float = 0.0, force: bool = False) -> dict:
    """Moves that bring the sleeves back to target.

    New money goes to the sleeves below target first (in proportion to their
    gap), what is left in proportion to the targets. Switches only when a band
    is left (or *force*): from the sleeve furthest above target to the one
    furthest below, until every gap is closed; switches under ``min_trade`` are
    dropped. Returns {'triggered', 'outside': [sleeves], 'buys': [...],
    'switches': [...]} with amounts in system currency.
    """
    s = normalize(settings)
    new_cash = max(float(new_cash or 0.0), 0.0)
    fund_of = {x['name']: x['fund'] for x in s['sleeves']}
    total = float(dr['value'].sum()) if not dr.empty else 0.0
    grand = total + new_cash
    outside = dr.loc[dr['outside'], 'sleeve'].tolist() if not dr.empty else []
    res = {'triggered': bool(outside) or force, 'outside': outside, 'buys': [], 'switches': []}
    if dr.empty or grand <= 0:
        return res
    gap = {r.sleeve: r.target / 100 * grand - r.value for r in dr.itertuples()}

    # 1. new money
    if new_cash > 0:
        under = {k: g for k, g in gap.items() if g > 0}
        alloc = {}
        need = sum(under.values())
        if need > 0:
            for k, g in under.items():
                alloc[k] = min(g, new_cash * g / need) if need > new_cash else g
        rest = new_cash - sum(alloc.values())
        if rest > 1e-6:
            tw = {r.sleeve: r.target for r in dr.itertuples() if r.target > 0}
            tsum = sum(tw.values())
            for k, w in tw.items():
                alloc[k] = alloc.get(k, 0.0) + rest * w / tsum
        for k, a in alloc.items():
            if a >= 0.005:
                res['buys'].append({'sleeve': k, 'fund': fund_of.get(k, ''), 'amount': a})
                gap[k] -= a

    # 2. switches
    if not res['triggered']:
        return res
    over = {k: -g for k, g in gap.items() if g < -1e-6}
    under = {k: g for k, g in gap.items() if g > 1e-6}
    while over and under:
        src = max(over, key=over.get)
        dst = max(under, key=under.get)
        amt = min(over[src], under[dst])
        if amt >= s['min_trade']:
            res['switches'].append({'src': src, 'src_fund': fund_of.get(src, ''),
                                    'dst': dst, 'dst_fund': fund_of.get(dst, ''), 'amount': amt})
        over[src] -= amt
        under[dst] -= amt
        if over[src] <= 1e-6:
            over.pop(src)
        if under[dst] <= 1e-6:
            under.pop(dst)
    return res


# ── returns: replay of the target depot ──────────────────────────────────────

def sleeve_returns(fund_ret: dict, proxy_ret: dict, settings: dict) -> tuple[pd.DataFrame, dict]:
    """Daily returns per sleeve: the fund's own, the stand-in's before the fund's first price.

    Returns (frame, {sleeve: first date of the fund's own prices or None}).
    """
    s = normalize(settings)
    cols, first = {}, {}
    for x in s['sleeves']:
        own = fund_ret.get(x['fund']) if x['fund'] else None
        px = proxy_ret.get(x['proxy']) if x['proxy'] else None
        own = own.dropna() if own is not None and len(own) else None
        px = px.dropna() if px is not None and len(px) else None
        if own is None and px is None:
            continue
        if own is None:
            cols[x['name']], first[x['name']] = px, None
            continue
        first[x['name']] = own.index[0]
        if px is None:
            cols[x['name']] = own
        else:
            cols[x['name']] = pd.concat([px[px.index < own.index[0]], own])
    if not cols:
        return pd.DataFrame(), first
    df = pd.DataFrame(cols).sort_index()
    return df, first


def common_start(returns: pd.DataFrame):
    """First day on which every column has data (None for an empty frame)."""
    if returns.empty:
        return None
    starts = [returns[c].first_valid_index() for c in returns.columns]
    return None if any(x is None for x in starts) else max(starts)


def simulate(returns: pd.DataFrame, weights: pd.Series, mode: str = 'band',
             band_pp: float = 5.0, band_rel: float = 25.0) -> tuple[pd.Series, int]:
    """Value path (start 1.0) and the number of rebalancings.

    'yearly' resets to target on the first day of each calendar year, 'none'
    lets the weights drift, 'band' checks at each month end and resets when a
    weight has left its band. *returns* must have no gaps (fill before).
    """
    w = weights.reindex(returns.columns).fillna(0.0)
    if w.sum() <= 0 or returns.empty:
        return pd.Series(dtype=float), 0
    w = w / w.sum()
    r = returns.fillna(0.0)
    if mode == 'none':
        chunks = [r]
    elif mode == 'yearly':
        chunks = [g for _, g in r.groupby(r.index.year)]
    else:
        chunks = [g for _, g in r.groupby([r.index.year, r.index.month])]
    out, value, hold, n = [], 1.0, w.copy(), 0
    for i, g in enumerate(chunks):
        growth = (1 + g).cumprod()
        path = growth.mul(hold, axis=1)
        tot = path.sum(axis=1)
        out.append(tot * value)
        end = path.iloc[-1]
        value = float(out[-1].iloc[-1])
        if mode == 'yearly':
            hold = w.copy()
            n += 1 if i > 0 else 0
            continue
        cur = end / end.sum()
        if mode == 'band' and any(outside_band(cur[c] * 100, w[c] * 100, band_pp, band_rel)
                                  for c in w.index if w[c] > 0):
            hold, n = w.copy(), n + 1
        else:
            hold = cur
    start = pd.Series([1.0], index=[r.index[0] - pd.Timedelta(days=1)])
    return pd.concat([start, *out]), n


def annualized(path: pd.Series, years: int) -> float | None:
    """Return p. a. over the last *years* (None when the path is shorter)."""
    if path is None or len(path) < 2:
        return None
    end = path.index[-1]
    target = end - pd.DateOffset(years=years)
    if path.index[0] > target + pd.Timedelta(days=7):
        return None
    start = float(path[path.index <= target].iloc[-1]) if (path.index <= target).any() else float(path.iloc[0])
    return (float(path.iloc[-1]) / start) ** (1 / years) - 1


def longest_wait(path: pd.Series) -> dict | None:
    """Worst entry at a year end: years until the value stayed above the entry for good.

    Looks at calendar year ends only (as a returns matrix does), plus the start of
    the path. An entry that is still below at the end counts up to today. Returns
    {'years', 'start' (entry month 'MM.YYYY'), 'until' (year), 'open'} or None when
    the path is too short.
    """
    if path is None or len(path) < 3:
        return None
    ye = path.groupby(path.index.year).last()
    first_year = path.index[0].year
    # the start value counts as the end of the year before -- unless the path
    # starts on the last day of its year, which is a year end already
    prepended = (path.index.year == first_year).sum() > 1
    if prepended:
        ye = pd.concat([pd.Series([float(path.iloc[0])], index=[first_year - 1]), ye])
    if path.index[-1].month < 12:
        ye = ye.iloc[:-1]           # incomplete last year: only finished years count
        last_value = float(path.iloc[-1])
    else:
        last_value = float(ye.iloc[-1])
    years = list(ye.index)
    vals = ye.to_numpy()
    best = None
    for i, y0 in enumerate(years):
        v0 = vals[i]
        later = vals[i + 1:]
        if not len(later):
            continue
        # first year from which every later year end (and today) is at or above v0
        until, open_ = None, False
        for j in range(len(later)):
            if (later[j:] >= v0 - 1e-12).all() and last_value >= v0 - 1e-12:
                until = years[i + 1 + j]
                break
        if until is None:
            until, open_ = years[-1], True
        wait = until - y0
        if best is None or wait > best['years']:
            # entry month: the real start for the first point, else January after the year end
            entry = path.index[1] if (i == 0 and prepended) else pd.Timestamp(int(y0) + 1, 1, 1)
            best = {'years': int(wait), 'start': entry.strftime('%m.%Y'), 'until': int(until),
                    'open': open_}
    return best


def key_figures(path: pd.Series) -> dict:
    """Figures of a returns comparison for one value path."""
    from tradinglib import depot_whatif as wi
    if path is None or len(path) < 3:
        return {}
    m = wi.metrics(path)
    m.update({f'p{y}': annualized(path, y) for y in (1, 3, 5, 10)})
    m['wait'] = longest_wait(path)
    return m


# ── success of the real depot ────────────────────────────────────────────────

def depot_path(trades: pd.DataFrame, settings: dict, closes: dict) -> tuple[pd.Series, pd.Series]:
    """Time-weighted value path (start 1.0) of the fund trades of the depot, and its value.

    closes: {ticker: daily close in system currency}. Before a fund's first close
    the trade price stands in. Buys and sells are cash flows at the start of their
    day, traspaso rows are internal (no flow). Returns (index path, value series);
    both empty when nothing is held.
    """
    s = normalize(settings)
    rows = _broker_rows(trades, s['broker'])
    if rows.empty or 'ticker' not in rows.columns:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    df = rows.copy()
    df['tk'] = df['ticker'].astype(str).str.upper().str.strip()
    df['act'] = df['action'].astype(str).str.lower().str.strip()
    df = df[df['act'].isin(['buy', 'sell'])]
    df['day'] = pd.to_datetime(df['timestamp'], errors='coerce').dt.normalize()
    df = df[df['day'].notna()]
    if df.empty:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    df['sh'] = pd.to_numeric(df['shares'], errors='coerce').fillna(0.0).abs()
    df['sh'] = df['sh'].where(df['act'] == 'buy', -df['sh'])
    df['val'] = pd.to_numeric(df['value'], errors='coerce').fillna(0.0).abs()
    tid = df['traspaso_id'] if 'traspaso_id' in df.columns else pd.Series(None, index=df.index)
    internal = tid.notna() & (tid.astype(str).str.strip() != '')
    df['flow'] = np.where(internal, 0.0, np.where(df['act'] == 'buy', df['val'], -df['val']))

    start = df['day'].min()
    last = max([start] + [c.index.max() for c in closes.values() if c is not None and len(c)])
    days = pd.bdate_range(start, max(last, df['day'].max()))
    units = df.pivot_table(index='day', columns='tk', values='sh', aggfunc='sum') \
              .reindex(days).fillna(0.0).cumsum()
    px = pd.DataFrame(index=days)
    for tk in units.columns:
        c = closes.get(tk)
        c = c.reindex(days).ffill() if c is not None and len(c) else pd.Series(np.nan, index=days)
        first = df[(df['tk'] == tk) & (df['act'] == 'buy')].sort_values('day')
        if len(first):
            p0 = first['val'].iloc[0] / max(first['sh'].iloc[0], 1e-12)
            c = c.fillna(p0)
        px[tk] = c.ffill()
    value = (units * px).sum(axis=1)
    flow = df.groupby('day')['flow'].sum().reindex(days).fillna(0.0)
    prev = value.shift(1).fillna(0.0)
    base = prev + flow
    r = pd.Series(np.where(base > 1e-9, value / base.where(base > 1e-9, 1.0) - 1, 0.0), index=days)
    held = value > 1e-9
    if not held.any():
        return pd.Series(dtype=float), value
    first_day = held.idxmax()
    r = r[r.index >= first_day]
    path = (1 + r).cumprod()
    path = pd.concat([pd.Series([1.0], index=[first_day - pd.Timedelta(days=1)]), path])
    return path, value


def compare_since(paths: dict, start) -> pd.DataFrame:
    """Return of each path from *start* to its end, rebased (rows: name, total, p. a.)."""
    out = []
    for name, p in paths.items():
        if p is None or len(p) < 2:
            continue
        q = p[p.index >= pd.Timestamp(start) - pd.Timedelta(days=1)]
        if len(q) < 2:
            continue
        tot = float(q.iloc[-1] / q.iloc[0]) - 1
        yrs = (q.index[-1] - q.index[0]).days / 365.25
        out.append({'name': name, 'total': tot,
                    'pa': (1 + tot) ** (1 / yrs) - 1 if yrs >= 1 else None})
    return pd.DataFrame(out, columns=['name', 'total', 'pa'])


# ── loaders (network; nothing is stored) ─────────────────────────────────────

def load_total_returns(tickers, system_currency: str = 'EUR', db_path: str = 'database',
                       currencies: dict | None = None) -> dict:
    """{ticker: daily total-return series in system currency} (payments reinvested).

    One request per ticker (as the what-if replay does). The quote currency comes
    from *currencies*, else the master data, else the system currency.
    """
    from tradinglib import bond_mix as bm
    from tradinglib import depot_evolution as de
    from tradinglib import depot_whatif as wi
    tickers = [t for t in dict.fromkeys(tickers) if t]
    closes = wi._remote_closes(tickers)
    divs = de.load_dividends(list(closes)) if closes else {}
    ccy = dict(currencies or {})
    missing = [t for t in closes if not ccy.get(t)]
    if missing:
        ccy.update(_master_currencies(missing, db_path))
    out = {}
    for tk, c in closes.items():
        tr = de.total_return(c, divs.get(tk))
        s = bm._to_system(tr, ccy.get(tk) or system_currency, system_currency, db_path)
        out[tk] = s[s.index.dayofweek < 5].dropna()
    return out


def _master_currencies(tickers, db_path: str) -> dict:
    import os
    import sqlite3
    from tradinglib.tools import Tools
    p = Tools().get_path(path=db_path, file_name='asset_info.db')
    if not os.path.exists(p):
        return {}
    con = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
    try:
        q = f"SELECT ticker, currency FROM asset_info WHERE ticker IN ({','.join('?' * len(tickers))})"
        return {t: c for t, c in con.execute(q, list(tickers)) if c}
    except Exception:
        return {}
    finally:
        con.close()


def returns_of(levels: dict) -> dict:
    """{ticker: daily returns} from level series, with data errors set to 0."""
    from tradinglib import depot_whatif as wi
    out = {}
    for tk, s in levels.items():
        if s is None or len(s) < 2:
            continue
        out[tk] = wi.clean_returns(s.pct_change(fill_method=None).iloc[1:])[0]
    return out


def local_closes(tickers, system_currency: str = 'EUR', db_path: str = 'database',
                 currencies: dict | None = None) -> dict:
    """{ticker: daily close in system currency} from the local price files (read-only)."""
    from tradinglib import bond_mix as bm
    from tradinglib import fund_list as fl
    tickers = [t for t in dict.fromkeys(tickers) if t]
    ccy = dict(currencies or {})
    missing = [t for t in tickers if not ccy.get(t)]
    if missing:
        ccy.update(_master_currencies(missing, db_path))
    out = {}
    for tk in tickers:
        c = fl._close(tk, db_path)
        if c.empty:
            continue
        c.index = c.index.normalize()
        c = c[~c.index.duplicated(keep='last')]
        out[tk] = bm._to_system(c, ccy.get(tk) or system_currency, system_currency, db_path)
    return out


def usd_monthly(monthly_sys: pd.Series, system_currency: str = 'EUR',
                db_path: str = 'database') -> pd.Series:
    """Monthly returns in system currency converted to USD (month-end exchange rates)."""
    if system_currency == 'USD' or monthly_sys.empty:
        return monthly_sys
    from tradinglib import fx_history
    fx = fx_history.per_unit(system_currency, 'USD', db_path)   # USD per unit of system currency
    if fx is None or fx.empty:
        return pd.Series(dtype=float)
    fx = fx.copy()
    fx.index = pd.to_datetime(fx.index).normalize()
    fx = fx[~fx.index.duplicated(keep='last')].sort_index()
    fxm = fx.resample('ME').last()
    fx_ret = fxm.pct_change()
    fx_ret.index = fx_ret.index.normalize()
    j = pd.concat([monthly_sys.rename('r'), fx_ret.rename('f')], axis=1, join='inner').dropna()
    return (1 + j['r']) * (1 + j['f']) - 1
