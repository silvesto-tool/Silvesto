"""Bond allocation for a stock depot: how much, and which maturities.

The question this answers is a risk question, not a return forecast: *how large
does a government bond share have to be so that depot + bonds stays inside the
volatility the investor chose, given how stocks and bonds move together right
now?*  Return was measured as barely predictable (``score_eval``); risk and
co-movement are, so the allocation is set on that axis.

The rules, in the order they are applied:

1. **Risk budget.** Every risk profile carries a target volatility for the
   whole depot (``TARGET_VOL``, editable). The proposal is the *smallest* bond
   share whose mix stays at or below that target -- the rest stays in stocks,
   which over 5-10 years carry the higher expected return.
2. **Current co-movement, read conservatively.** Volatilities come from the last
   year, correlations from the *higher* of the 1-year and 3-year value. Since
   2022 the stock/bond correlation has swung between -0.5 and +0.2 within
   weeks; assuming the weaker hedge of the two windows keeps a short negative
   spell from inflating the bond's diversification benefit.
3. **Duration matched to the horizon.** Older investors spend from the depot
   over the whole horizon, so the money is needed on average after about half
   of it. The bond part is split between short (1-3 y), medium (7-10 y) and
   long (15-30 / 20+ y) government bond ETFs so that its average duration lands
   near horizon / 2 (band ``DURATION_BAND`` around it, never above the
   horizon): a rate rise is then earned back by higher reinvestment yields
   before the money is due, and the bond part is not just cash. Inside that
   band the split with the lowest mix volatility wins, so a long bond only gets
   weight while it actually hedges the depot. (A pure minimum-volatility rule
   would always pick the shortest bonds.)
4. **Stress check.** The chosen mix is replayed through three historical
   episodes (financial crisis 2008/09, Covid crash 2020, rate shock 2022) with
   the depot's current weights. 2022 is the case where stocks and bonds fell
   together -- the one a volatility target alone does not show.

Everything is in the system currency: depot positions and bond ETFs are
converted with ``fx_history``. US Treasuries are the unhedged UCITS listings
(currency risk included); their pre-listing history is spliced from the US
ETFs SHY/IEF/TLT. Bond prices are fetched from Yahoo with dividends reinvested
(``auto_adjust``) and nothing is written to the local price databases.

No Streamlit here; ``propose()`` is pure and is what the tests exercise.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from itertools import product

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

TRADING_DAYS = 252
VOL_WINDOW = 252                # volatilities: the last year
CORR_WINDOWS = (252, 756)       # correlations: the higher of 1 and 3 years
MIN_OBS = 120                   # fewer common returns -> no proposal
BOND_STEP = 0.05                # grid of the bond share
SPLIT_STEP = 0.10               # grid of the maturity split inside the bond part
MAX_BOND = 0.95
DURATION_BAND = (1.0, 1.5)      # allowed duration: horizon/2 - 1 .. horizon/2 + 1.5 (<= horizon)
HISTORY_START = '2007-01-01'

CONFIG_KEY = 'bond_mix'
REGIONS = ('eu', 'us', 'both')
HORIZON_RANGE = (3, 15)
DEFAULT_HORIZON = 7             # older investors, 5-10 years

# Target volatility of the whole depot per risk profile. Policy, not measured:
# roughly the volatility of a 25/75, 45/55, 60/40 and 75/25 stock/bond mix over
# 2003-2026 in EUR. Editable in the tab and stored per user.
TARGET_VOL = {'conservative': 0.06, 'balanced': 0.08, 'dynamic': 0.10, 'offensive': 0.12}

MATURITIES = ('short', 'mid', 'long')

# ticker, name, approx. effective duration (years), currency of the quote,
# proxy for the history before the listing (US ETF, USD).
SLEEVES = {
    'eu': {
        'short': ('IBGS.AS', 'iShares € Govt Bond 1-3yr', 1.9, 'EUR', None),
        'mid':   ('IBGM.AS', 'iShares € Govt Bond 7-10yr', 7.8, 'EUR', None),
        'long':  ('IBGL.AS', 'iShares € Govt Bond 15-30yr', 16.0, 'EUR', None),
    },
    'us': {
        'short': ('IUSU.DE', 'iShares $ Treasury Bond 1-3yr', 1.9, 'EUR', 'SHY'),
        'mid':   ('IUSM.DE', 'iShares $ Treasury Bond 7-10yr', 7.1, 'EUR', 'IEF'),
        'long':  ('IS04.DE', 'iShares $ Treasury Bond 20+yr', 16.0, 'EUR', 'TLT'),
    },
}

# Historical stress episodes (start, end) -- inclusive dates.
SCENARIOS = {
    'gfc':   ('2008-01-02', '2009-03-09'),
    'covid': ('2020-02-19', '2020-03-23'),
    'rates': ('2021-12-31', '2022-10-14'),
}
MIN_COVERAGE = 0.6              # depot weight with prices in a scenario, else '–'

# Positions that already are bond funds count as bonds, not as the stock part.
_BOND_NAME = re.compile(r'\b(bond|bonds|anleihe|anleihen|treasury|govt|government|'
                        r'gilt|bund|rentenfonds|aggregate)\b', re.I)


@dataclass
class Proposal:
    ok: bool
    reason: str = ''                        # i18n suffix when not ok: bm.why.<reason>
    target_vol: float = 0.0
    horizon: float = 0.0
    region: str = 'eu'
    bond_share: float = 0.0                 # share of the whole depot in bonds
    split: dict = field(default_factory=dict)   # {maturity: share of the bond part}
    duration: float = 0.0                   # average duration of the bond part
    vol_now: float = np.nan                 # depot as it is (incl. existing bonds)
    vol_mix: float = np.nan                 # depot + proposed bonds
    reachable: bool = True                  # target reachable at all
    existing_bonds: float = 0.0             # bond funds already held, share of depot
    corr: dict = field(default_factory=dict)    # {maturity: (corr 1y, corr 3y)}
    sleeve_vol: dict = field(default_factory=dict)
    curve: pd.DataFrame = field(default_factory=pd.DataFrame)      # bond share -> vol, stress
    scenarios: pd.DataFrame = field(default_factory=pd.DataFrame)  # per scenario: now vs mix
    obs: int = 0


# ---------------------------------------------------------------------------
# pure helpers
# ---------------------------------------------------------------------------

def is_bond_fund(name: str) -> bool:
    return bool(_BOND_NAME.search(str(name or '')))


def splits(step: float = SPLIT_STEP) -> list[tuple[float, float, float]]:
    """All (short, mid, long) shares on a simplex grid."""
    n = int(round(1 / step))
    out = []
    for a, b in product(range(n + 1), repeat=2):
        if a + b <= n:
            out.append((a / n, b / n, (n - a - b) / n))
    return out


def sleeve_duration(split, durations: dict) -> float:
    return float(sum(w * durations[m] for w, m in zip(split, MATURITIES)))


def duration_target(horizon: float) -> float:
    """Average due date of money spent evenly over *horizon* years."""
    return horizon / 2.0


def allowed_splits(horizon: float, durations: dict) -> list[tuple[float, float, float]]:
    """Splits whose duration lies in the band around horizon/2 (and not above the horizon).

    Falls back to the split(s) closest to the target when the band is empty
    (e.g. a horizon so short that even the short ETF is too long).
    """
    grid = splits()
    target = duration_target(horizon)
    lo = target - DURATION_BAND[0]
    hi = min(target + DURATION_BAND[1], horizon)
    ok = [s for s in grid if lo - 1e-9 <= sleeve_duration(s, durations) <= hi + 1e-9]
    if ok:
        return ok
    dist = min(abs(sleeve_duration(s, durations) - target) for s in grid)
    return [s for s in grid if abs(sleeve_duration(s, durations) - target) <= dist + 1e-9]


def _nearest_psd(c: np.ndarray) -> np.ndarray:
    """Correlation matrix with negative eigenvalues clipped (element-wise max can break PSD)."""
    vals, vecs = np.linalg.eigh(c)
    if vals.min() >= 0:
        return c
    vals = np.clip(vals, 1e-8, None)
    out = vecs @ np.diag(vals) @ vecs.T
    d = np.sqrt(np.diag(out))
    out = out / np.outer(d, d)
    np.fill_diagonal(out, 1.0)
    return out


def covariance(returns: pd.DataFrame, vol_window: int = VOL_WINDOW,
               corr_windows=CORR_WINDOWS) -> tuple[pd.Series, pd.DataFrame, dict]:
    """(annual vol per column, conservative correlation matrix, raw corr per window)."""
    vol = returns.tail(vol_window).std() * np.sqrt(TRADING_DAYS)
    raw = {w: returns.tail(w).corr() for w in corr_windows}
    stacked = np.maximum.reduce([raw[w].to_numpy() for w in corr_windows])
    np.fill_diagonal(stacked, 1.0)
    corr = pd.DataFrame(_nearest_psd(stacked), index=returns.columns, columns=returns.columns)
    return vol, corr, raw


def mix_vol(weights: np.ndarray, vol: np.ndarray, corr: np.ndarray) -> float:
    cov = corr * np.outer(vol, vol)
    return float(np.sqrt(max(weights @ cov @ weights, 0.0)))


def _weights(bond: float, split) -> np.ndarray:
    return np.array([1.0 - bond, *(bond * s for s in split)])


def drawdown(path_returns: pd.Series) -> tuple[float, float]:
    """(total return, max drawdown) of a daily return series."""
    if path_returns.empty:
        return np.nan, np.nan
    eq = (1 + path_returns.fillna(0.0)).cumprod()
    return float(eq.iloc[-1] - 1), float((eq / eq.cummax() - 1).min())


def propose(returns: pd.DataFrame, target_vol: float, horizon: float, durations: dict,
            region: str = 'eu', existing_bonds: float = 0.0,
            scenario_returns: dict | None = None, coverage: dict | None = None) -> Proposal:
    """The bond share and maturity split for one depot.

    returns           daily returns, columns 'depot' + MATURITIES (system currency),
                      the depot column being its *stock* part only
    durations         {maturity: years}
    existing_bonds    bond funds already held, as a share of the depot (0..1)
    scenario_returns  {scenario: same-shaped frame} for the stress check
    coverage          {scenario: share of the depot weight with prices}
    """
    cols = ['depot', *MATURITIES]
    r = returns.reindex(columns=cols).dropna()
    base = Proposal(ok=False, target_vol=target_vol, horizon=horizon, region=region,
                    existing_bonds=existing_bonds, obs=len(r))
    if len(r) < MIN_OBS:
        base.reason = 'history'
        return base
    vol, corr, raw = covariance(r)
    v, c = vol.to_numpy(), corr.to_numpy()
    base.corr = {m: (float(raw[CORR_WINDOWS[0]].at['depot', m]), float(raw[CORR_WINDOWS[-1]].at['depot', m]))
                 for m in MATURITIES}
    base.sleeve_vol = {m: float(vol[m]) for m in MATURITIES}

    # the depot as it is: stock part + the bond funds it already holds (as short bonds)
    now_split = (1.0, 0.0, 0.0)
    base.vol_now = mix_vol(_weights(existing_bonds, now_split), v, c)

    allowed = allowed_splits(horizon, durations)
    grid = np.round(np.arange(0.0, MAX_BOND + 1e-9, BOND_STEP), 4)
    # bonds already held (with deposits) may exceed the grid: the share held is then the proposal
    grid = np.unique(np.append(grid, round(min(max(existing_bonds, 0.0), 1.0), 4)))
    best = None                  # (bond, vol, split) of the smallest feasible bond share
    lowest = None                # (vol, bond, split) overall, when the target is out of reach
    for b in grid:
        if b + 1e-9 < existing_bonds:
            continue            # never propose selling bonds already held
        cand = min(((mix_vol(_weights(b, s), v, c), s) for s in allowed), key=lambda x: x[0])
        if lowest is None or cand[0] < lowest[0]:
            lowest = (cand[0], b, cand[1])
        if best is None and cand[0] <= target_vol + 1e-12:
            best = (b, cand[0], cand[1])
    if best is not None:
        b, vm, s = best
    else:
        vm, b, s = lowest
        base.reachable = False
    base.ok = True
    base.bond_share, base.vol_mix = float(b), float(vm)
    base.split = dict(zip(MATURITIES, s))
    base.duration = sleeve_duration(s, durations)

    # trade-off table: the same split at a few bond shares
    rows = []
    for bb in sorted({0.0, 0.2, 0.4, 0.6, 0.8, float(b)}):
        row = {'bond': bb, 'vol': mix_vol(_weights(bb, s), v, c)}
        for name, frame in (scenario_returns or {}).items():
            cov_ok = (coverage or {}).get(name, 1.0) >= MIN_COVERAGE
            fr = frame.reindex(columns=cols).dropna()
            if not cov_ok or fr.empty:
                row[name] = np.nan
                continue
            path = fr.to_numpy() @ _weights(bb, s)
            row[name] = drawdown(pd.Series(path, index=fr.index))[1]
        rows.append(row)
    base.curve = pd.DataFrame(rows)

    sc = []
    for name, frame in (scenario_returns or {}).items():
        fr = frame.reindex(columns=cols).dropna()
        cov_ok = (coverage or {}).get(name, 1.0) >= MIN_COVERAGE
        rec = {'scenario': name, 'coverage': (coverage or {}).get(name, np.nan)}
        for label, w in (('now', _weights(existing_bonds, now_split)), ('mix', _weights(b, s))):
            if not cov_ok or fr.empty:
                rec[f'{label}_ret'] = rec[f'{label}_dd'] = np.nan
                continue
            tot, dd = drawdown(pd.Series(fr.to_numpy() @ w, index=fr.index))
            rec[f'{label}_ret'], rec[f'{label}_dd'] = tot, dd
        sc.append(rec)
    base.scenarios = pd.DataFrame(sc)
    return base


# ---------------------------------------------------------------------------
# loaders
# ---------------------------------------------------------------------------

def _remote_close(ticker: str, start: str = HISTORY_START) -> pd.Series:
    """Closes with dividends and interest payments reinvested; nothing is stored.

    Built from the plain closes and the payments. The source's 'Adj Close' is not
    used: for London titles it applies payments in pence at the wrong scale."""
    from tradinglib import depot_evolution as de
    close = _raw_close(ticker, start)
    if close.empty:
        return close
    return de.total_return(close, de.load_dividends([ticker]).get(ticker))


def _raw_close(ticker: str, start: str = HISTORY_START) -> pd.Series:
    """Plain closes (split-adjusted, without payments); nothing is stored."""
    from tradinglib import market_data
    try:
        df = market_data.download(ticker, start=start, interval='1d', force_remote=True)
    except Exception as exc:
        logger.warning('bond_mix: download %s failed: %s', ticker, exc)
        return pd.Series(dtype=float)
    if df is None or df.empty:
        return pd.Series(dtype=float)
    close = df['Close'] if 'Close' in df.columns.get_level_values(0) else df.iloc[:, 0]
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    close = pd.to_numeric(close, errors='coerce')
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    close = close[close > 0].dropna()
    return close[~close.index.duplicated(keep='last')].sort_index()


def _to_system(close: pd.Series, currency: str, system_currency: str,
               db_path: str) -> pd.Series:
    if close.empty:
        return close
    from tradinglib import fx_history
    fx = fx_history.per_unit(currency, system_currency, db_path)
    if fx is None:
        return close
    fx = fx.copy()
    fx.index = pd.to_datetime(fx.index).normalize()
    fx = fx[~fx.index.duplicated(keep='last')].sort_index()
    j = pd.concat([close.rename('c'), fx.rename('f')], axis=1).sort_index()
    j['f'] = j['f'].ffill()
    j = j.dropna()
    return (j['c'] * j['f']).loc[close.index.intersection(j.index)]


def _business_returns(close: pd.Series) -> pd.Series:
    if close.empty:             # no source delivered prices: no DatetimeIndex to filter
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    s = close[close.index.dayofweek < 5]
    return s.pct_change(fill_method=None).iloc[1:]


def bond_returns(region: str, system_currency: str = 'EUR',
                 db_path: str = 'database', start: str = HISTORY_START) -> tuple[pd.DataFrame, dict, dict]:
    """(daily returns per maturity in system currency, durations, product info).

    'both' averages the EU and US sleeve of each maturity 50/50.
    """
    regions = ('eu', 'us') if region == 'both' else (region,)
    per_region = {}
    for reg in regions:
        cols = {}
        for mat, (tk, _name, _dur, ccy, proxy) in SLEEVES[reg].items():
            r = _business_returns(_to_system(_remote_close(tk, start), ccy, system_currency, db_path))
            if proxy:
                pr = _business_returns(_to_system(_remote_close(proxy, start), 'USD',
                                                  system_currency, db_path))
                if not pr.empty:
                    first = r.index[0] if not r.empty else pr.index[-1] + pd.Timedelta(days=1)
                    r = pd.concat([pr[pr.index < first], r])
            cols[mat] = r
        per_region[reg] = pd.DataFrame(cols)
    if len(per_region) == 1:
        out = per_region[regions[0]]
    else:
        a, b = per_region['eu'], per_region['us']
        idx = a.index.union(b.index)
        out = (a.reindex(idx).fillna(0.0) + b.reindex(idx).fillna(0.0)) / 2
        out = out[(a.reindex(idx).notna() & b.reindex(idx).notna()).all(axis=1)]
    durations = {m: float(np.mean([SLEEVES[reg][m][2] for reg in regions])) for m in MATURITIES}
    info = {m: [(SLEEVES[reg][m][0], SLEEVES[reg][m][1]) for reg in regions] for m in MATURITIES}
    return out.sort_index(), durations, info


def depot_returns(positions: pd.DataFrame, prices: dict, system_currency: str = 'EUR',
                  db_path: str = 'database') -> tuple[pd.Series, float, pd.DataFrame]:
    """(daily return of the stock part at today's weights, existing bond share, per-ticker returns).

    Days on which a position has no price are carried by the others (weights
    re-normalised), so a young listing does not cut the history short; the
    scenario check reports how much of the weight that covered.
    """
    pos = positions.copy()
    pos['positionValue'] = pd.to_numeric(pos['positionValue'], errors='coerce').fillna(0.0).clip(lower=0)
    total = float(pos['positionValue'].sum())
    if total <= 0:
        return pd.Series(dtype=float), 0.0, pd.DataFrame()
    bonds = pos['longName'].map(is_bond_fund) if 'longName' in pos.columns else False
    existing = float(pos.loc[bonds, 'positionValue'].sum() / total) if bonds is not False else 0.0
    stocks = pos.loc[~bonds] if bonds is not False else pos
    from tradinglib.portfolio_review import _close, _CCY_ALIAS
    rets = {}
    for _, row in stocks.iterrows():
        tk = row['ticker']
        close = _close(prices.get(tk))
        if close.empty:
            continue
        ccy = str(row.get('currency') or '')
        ccy = _CCY_ALIAS.get(ccy, ccy) if ccy in ('GBp', 'GBX') else ccy
        close = _to_system(close, ccy or system_currency, system_currency, db_path)
        close.index = close.index.normalize()
        close = close[~close.index.duplicated(keep='last')]
        rets[tk] = _business_returns(close)
    if not rets:
        return pd.Series(dtype=float), existing, pd.DataFrame()
    frame = pd.DataFrame(rets).sort_index()
    w = stocks.set_index('ticker')['positionValue'].reindex(frame.columns).fillna(0.0)
    have = frame.notna()
    wd = have.mul(w, axis=1)
    norm = wd.sum(axis=1)
    port = (frame.fillna(0.0).mul(w, axis=1).sum(axis=1) / norm.where(norm > 0)).dropna()
    frame.attrs['weights'] = w / w.sum() if w.sum() > 0 else w
    return port, existing, frame


def scenario_inputs(depot: pd.Series, per_ticker: pd.DataFrame, bonds: pd.DataFrame
                    ) -> tuple[dict, dict]:
    """Frames per stress scenario and the share of the depot weight they cover."""
    w = per_ticker.attrs.get('weights', pd.Series(dtype=float))
    frames, coverage = {}, {}
    for name, (start, end) in SCENARIOS.items():
        d = depot.loc[start:end]
        b = bonds.loc[start:end]
        frames[name] = pd.concat([d.rename('depot'), b], axis=1).dropna()
        if per_ticker.empty or w.empty:
            coverage[name] = 0.0
            continue
        sub = per_ticker.loc[start:end]
        first = sub.notna().iloc[:5].any() if len(sub) else pd.Series(False, index=per_ticker.columns)
        coverage[name] = float(w[first[first].index].sum()) if len(sub) else 0.0
    return frames, coverage


ADJUST_GAP = 0.10      # hint when proposal and held bond share differ by >= 10 pp
CHANGE_GAP = 0.10      # daily briefing: repeat the hint only when the proposal moved this much


def evaluate(positions: pd.DataFrame, prices: dict, opts: dict, system_currency: str = 'EUR',
             db_path: str = 'database', bond_loader=None, deposits: float = 0.0) -> dict:
    """Proposal for one depot as a plain dict (JSON-able; the briefing archives it).

    opts: region, horizon, target_vol (see ``settings``). *bond_loader* replaces
    ``bond_returns`` (the page passes a cached version, tests a stub).
    *deposits* (fixed deposits and call money, ``depot_risk.cash_total``) count as bonds
    already held, as on the allocation page: shares and amounts then refer to depot plus
    deposits. In the risk calculation they stand in for short bonds -- slightly more
    volatile than a deposit, so the proposal errs on the safe side.
    """
    region = opts.get('region', 'eu')
    loader = bond_loader or bond_returns
    dep, existing, per = depot_returns(positions, prices, system_currency, db_path)
    total = float(pd.to_numeric(positions['positionValue'], errors='coerce').fillna(0).clip(lower=0).sum())
    try:
        deposits = max(float(deposits or 0), 0.0)
    except (TypeError, ValueError):
        deposits = 0.0
    if deposits > 0 and total + deposits > 0:
        existing = (existing * total + deposits) / (total + deposits)
        total += deposits
    out = {'ok': False, 'reason': '', 'region': region, 'horizon': float(opts.get('horizon', DEFAULT_HORIZON)),
           'target_vol': float(opts.get('target_vol') or 0), 'existing': existing, 'total': total,
           'deposits': deposits}
    if dep.empty:
        out['reason'] = 'history'
        return out
    bonds, durations, info = loader(region, system_currency, db_path)
    if bonds is None or bonds.empty:
        out['reason'] = 'bond_data'
        return out
    rets = pd.concat([dep.rename('depot'), bonds], axis=1).dropna()
    frames, coverage = scenario_inputs(dep, per, bonds)
    p = propose(rets, out['target_vol'], out['horizon'], durations, region, existing, frames, coverage)
    if not p.ok:
        out['reason'] = p.reason
        return out
    b, e = p.bond_share, existing
    stocks = total * (1 - e)
    out.update({
        'ok': True, 'bond_share': b, 'gap': b - e, 'vol_now': p.vol_now, 'vol_mix': p.vol_mix,
        'reachable': p.reachable, 'split': p.split, 'duration': p.duration,
        'duration_target': duration_target(out['horizon']), 'durations': durations,
        'products': {m: [list(x) for x in info[m]] for m in MATURITIES},
        'corr': {m: list(v) for m, v in p.corr.items()}, 'sleeve_vol': p.sleeve_vol,
        # switch: sell stocks, buy bonds to b of today's value; new money: keep the stocks
        'amount_switch': max(b * total - e * total, 0.0),
        'amount_new': max((b * stocks / (1 - b) if b < 1 else 0.0) - e * total, 0.0),
        'curve': p.curve.to_dict('records'),
        'scenarios': p.scenarios.to_dict('records'),
        'obs': p.obs, 'as_of': rets.index[-1].strftime('%Y-%m-%d'),
    })
    return out


def _pct(v, d: int = 0) -> str:
    try:
        return f'{float(v) * 100:.{d}f} %'
    except (TypeError, ValueError):
        return '–'


def hint_text(res: dict, profile_label: str, cur: str) -> str:
    """The proposal as one paragraph (depot review, briefing page and export)."""
    from tradinglib.i18n import t
    parts = []
    for m in MATURITIES:
        w = (res.get('split') or {}).get(m, 0)
        if w > 0.001:
            names = ' / '.join(f'{n} ({tk})' for tk, n in (res.get('products') or {}).get(m, []))
            parts.append(t('bm.split_part', share=f'{w * 100:.0f}', mat=t(f'bm.mat.{m}'), names=names))
    key = 'bm.hint' if res.get('reachable', True) else 'bm.hint_unreachable'
    return t(key, profile=profile_label or '–', target=_pct(res.get('target_vol')),
             share=_pct(res.get('bond_share')), existing=_pct(res.get('existing')),
             split='; '.join(parts), duration=f"{res.get('duration') or 0:.1f}",
             horizon=f"{res.get('horizon') or 0:.0f}",
             amount=f"{res.get('amount_switch') or 0:,.0f} {cur}",
             amount_new=f"{res.get('amount_new') or 0:,.0f} {cur}")


def needs_hint(cur: dict | None) -> bool:
    """The proposal differs enough from what is held to mention it."""
    return bool(cur and cur.get('ok') and abs(cur.get('gap') or 0) >= ADJUST_GAP - 1e-9)


def changed(cur: dict | None, prev: dict | None) -> bool:
    """New since the previous report: first time, or the proposal moved by CHANGE_GAP."""
    if not needs_hint(cur):
        return False
    if not prev or not prev.get('ok') or not needs_hint(prev):
        return True
    return abs((cur.get('bond_share') or 0) - (prev.get('bond_share') or 0)) >= CHANGE_GAP - 1e-9


def target_for(profile_name: str) -> float:
    return TARGET_VOL.get(profile_name or '', TARGET_VOL['balanced'])


def settings(username: str, profile_name: str = '') -> dict:
    """Stored inputs of the user: region, horizon, target_vol."""
    out = {'region': 'eu', 'horizon': DEFAULT_HORIZON, 'target_vol': target_for(profile_name),
           'target_from_profile': True}
    try:
        from tradinglib.system_config import SystemConfig
        raw = SystemConfig(username=username).get_value(CONFIG_KEY, None)
        if isinstance(raw, str):
            import ast
            raw = ast.literal_eval(raw)
        if isinstance(raw, dict):
            if raw.get('region') in REGIONS:
                out['region'] = raw['region']
            if raw.get('horizon'):
                out['horizon'] = float(raw['horizon'])
            if raw.get('target_vol') and not raw.get('target_from_profile', False):
                out['target_vol'] = float(raw['target_vol'])
                out['target_from_profile'] = False
    except Exception:
        logger.debug('bond_mix: no stored settings', exc_info=True)
    return out


def save_settings(username: str, values: dict) -> None:
    from tradinglib.system_config import SystemConfig
    SystemConfig(username=username).set_value(CONFIG_KEY, {
        'region': values.get('region', 'eu'),
        'horizon': float(values.get('horizon', DEFAULT_HORIZON)),
        'target_vol': float(values.get('target_vol', 0) or 0),
        'target_from_profile': bool(values.get('target_from_profile', False)),
    })
