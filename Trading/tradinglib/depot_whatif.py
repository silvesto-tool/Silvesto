"""What if this depot had been bought 5, 10, 15 or 20 years ago -- per risk profile.

Replays today's own depot backwards, once as it is and once per risk profile
with the profile's share of government bonds and commodities next to it:

* **Stock part** = today's positions at today's weights. A position younger
  than the window is represented by an index of its market until its first
  price (``PROXIES``, by listing suffix); the report says how much of the
  stock part that covered.
* **Bond part** = the maturity split ``bond_mix`` proposes for the profile
  (region and horizon from the depot review settings).
* **Commodities** = gold, broad commodities, both or none, as a fixed policy share.
* **Rebalancing** = back to the target weights once a year, or never.

All prices are total returns (dividends reinvested, Yahoo ``auto_adjust``),
converted to the system currency; nothing is written to the local price
databases. Index proxies quoted as price indices (IBEX, FTSE, CAC) leave out
their dividends -- a small understatement for those positions only.

The big caveat is selection: today's positions were chosen with today's
knowledge. The replay shows how the *mixes* behave over time -- how deep the
falls, how long the recoveries, how much the bonds and commodities change
that -- not what an investor would have earned back then. Costs and taxes are
ignored.

``simulate()``/``metrics()``/``run()`` are pure; the loaders do the network.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from tradinglib import bond_mix as bm

logger = logging.getLogger(__name__)

HORIZONS = (5, 10, 15, 20)
HISTORY_START = '2001-01-01'
TRADING_DAYS = 252
PROFILES = ('conservative', 'balanced', 'dynamic', 'offensive')
DEPOT = 'depot'                         # the row "depot as it is today"
MARKET = 'market'                       # same weights, each position replaced by its market index
REBALANCE = ('yearly', 'none')
COMMODITIES = ('gold', 'broad', 'both', 'none')
# A day beyond this is a data error in the price history (unadjusted split,
# wrong quote), not a market move: such days count as 0.
MAX_DAILY_MOVE = 0.75

# Commodity share per profile (policy, editable on the page): gold as a crisis
# diversifier carries more weight where the risk budget is tighter.
COMMODITY_SHARE = {'conservative': 0.10, 'balanced': 0.10, 'dynamic': 0.05, 'offensive': 0.05}

# ticker, quote currency
COMMODITY_TICKERS = {'gold': [('GLD', 'USD')], 'broad': [('DBC', 'USD')],
                     'both': [('GLD', 'USD'), ('DBC', 'USD')], 'none': []}

# Index of the market a young position stands in for, by listing suffix.
PROXIES = {
    '.DE': ('^GDAXI', 'EUR'), '.F': ('^GDAXI', 'EUR'), '.MC': ('^IBEX', 'EUR'),
    '.PA': ('^FCHI', 'EUR'), '.L': ('^FTSE', 'GBP'), '': ('SPY', 'USD'),
}
DEFAULT_PROXY = ('^GDAXI', 'EUR')


def proxy_for(ticker: str) -> tuple[str, str]:
    t = str(ticker or '')
    suffix = t[t.rfind('.'):] if '.' in t and not t.startswith('^') else ''
    return PROXIES.get(suffix, DEFAULT_PROXY if suffix else PROXIES[''])


# ---------------------------------------------------------------------------
# pure
# ---------------------------------------------------------------------------

def simulate(returns: pd.DataFrame, weights: pd.Series, rebalance: str = 'yearly') -> pd.Series:
    """Value path (start 1.0) of a portfolio with target *weights* (sum 1).

    *returns*: daily simple returns per asset, no gaps (fill before). With
    'yearly' the weights are reset at the first trading day of every calendar
    year; with 'none' they drift (buy and hold).
    """
    w = weights.reindex(returns.columns).fillna(0.0)
    if w.sum() <= 0 or returns.empty:
        return pd.Series(dtype=float)
    w = w / w.sum()
    r = returns.fillna(0.0)
    chunks = [r] if rebalance == 'none' else [g for _, g in r.groupby(r.index.year)]
    out, value = [], 1.0
    for g in chunks:
        path = (1 + g).cumprod().mul(w, axis=1).sum(axis=1) * value
        out.append(path)
        value = float(path.iloc[-1])
    start = pd.Series([1.0], index=[r.index[0] - pd.Timedelta(days=1)])
    return pd.concat([start, *out])


def metrics(path: pd.Series) -> dict:
    """End value, return p.a., volatility, max drawdown, worst calendar year, longest recovery."""
    if path is None or len(path) < 3:
        return {}
    years = (path.index[-1] - path.index[0]).days / 365.25
    total = float(path.iloc[-1] / path.iloc[0])
    daily = path.pct_change().dropna()
    dd = path / path.cummax() - 1
    yearly = path.groupby(path.index.year).last()
    first = path.iloc[0]
    yr = yearly.pct_change()
    yr.iloc[0] = yearly.iloc[0] / first - 1
    # longest time below a previous high: from the high until it is reached again
    # (or until the end while still below)
    under = (dd < -1e-9).to_numpy()
    dates = path.index
    longest, peak = 0, None
    for i in range(len(path)):
        if under[i] and peak is None:
            peak = dates[i - 1]
        elif not under[i] and peak is not None:
            longest = max(longest, (dates[i] - peak).days)
            peak = None
    if peak is not None:
        longest = max(longest, (dates[-1] - peak).days)
    return {'start': path.index[0], 'end': path.index[-1], 'years': years, 'multiple': total,
            'cagr': total ** (1 / years) - 1 if years > 0 else np.nan,
            'vol': float(daily.std() * np.sqrt(TRADING_DAYS)), 'max_dd': float(dd.min()),
            'worst_year': float(yr.min()), 'worst_year_label': int(yr.idxmin()),
            'recovery_months': longest / 30.44}


def profile_weights(stock_w: pd.Series, bond_split: dict, bond_cols: dict, commodity_cols: list,
                    shares: dict) -> pd.Series:
    """Asset weights of one mix: stock positions, bond maturities, commodities.

    shares: {'stock', 'bond', 'commodity'} summing to 1.
    bond_cols: {maturity: column name}.
    """
    w = {}
    s = stock_w / stock_w.sum() if stock_w.sum() > 0 else stock_w
    for tk, x in s.items():
        w[tk] = w.get(tk, 0.0) + x * shares['stock']
    for m, x in bond_split.items():
        if x > 0:
            w[bond_cols[m]] = w.get(bond_cols[m], 0.0) + x * shares['bond']
    if commodity_cols:
        for c in commodity_cols:
            w[c] = w.get(c, 0.0) + shares['commodity'] / len(commodity_cols)
    elif shares.get('commodity', 0) > 0:
        # no commodity chosen: the share stays with the stocks instead of vanishing
        for tk, x in s.items():
            w[tk] = w.get(tk, 0.0) + x * shares['commodity']
    return pd.Series(w, dtype=float)


def default_shares(bond_share: float, commodity: float) -> dict:
    """Commodities first, the risk-budget split of stocks/bonds on the rest."""
    return {'stock': (1 - bond_share) * (1 - commodity), 'bond': bond_share * (1 - commodity),
            'commodity': commodity}


def run(returns: pd.DataFrame, mixes: dict, horizons=HORIZONS, rebalance: str = 'yearly',
        required: list | None = None, today=None) -> dict:
    """Paths and metrics per horizon and mix.

    returns   daily returns of every asset used by a mix (stocks already
              proxy-filled), business-day index
    mixes     {name: asset weights}
    required  columns that must have data for a horizon to start (bonds,
              commodities); the start moves forward until they do
    Returns {horizon: {'start_req', 'start', 'paths': {name: series}, 'metrics': {name: dict}}}.
    """
    end = returns.index[-1] if today is None else pd.Timestamp(today)
    req = [c for c in (required or []) if c in returns.columns]
    first_ok = max((returns[c].first_valid_index() for c in req), default=returns.index[0])
    out = {}
    for h in horizons:
        start_req = end - pd.DateOffset(years=h)
        start = max(start_req, first_ok)
        r = returns.loc[returns.index > start]
        if len(r) < TRADING_DAYS // 2:
            out[h] = {'start_req': start_req, 'start': None, 'paths': {}, 'metrics': {}}
            continue
        paths, mets = {}, {}
        for name, w in mixes.items():
            cols = [c for c in w.index if w[c] > 0]
            p = simulate(r[cols], w[cols], rebalance)
            if not p.empty:
                paths[name], mets[name] = p, metrics(p)
        out[h] = {'start_req': start_req, 'start': r.index[0], 'paths': paths, 'metrics': mets}
    return out


def fill_with_proxies(stocks: pd.DataFrame, proxies: dict[str, pd.Series]) -> tuple[pd.DataFrame, dict]:
    """Stock returns with the proxy's return before a position's first price.

    Returns (filled frame, {ticker: first own date}).
    """
    out = stocks.copy()
    first = {}
    for tk in stocks.columns:
        fv = stocks[tk].first_valid_index()
        first[tk] = fv
        px = proxies.get(tk)
        if px is None:
            continue
        px = px.reindex(stocks.index)
        if fv is None:
            out[tk] = px
        else:
            out.loc[stocks.index < fv, tk] = px[stocks.index < fv]
    return out, first


def coverage(stock_w: pd.Series, first: dict, start) -> float:
    """Share of the stock weight that has its own prices from *start* on."""
    if start is None or stock_w.sum() <= 0:
        return np.nan
    w = stock_w / stock_w.sum()
    own = [tk for tk, d in first.items() if d is not None and d <= start + pd.Timedelta(days=7)]
    return float(w.reindex(own).fillna(0).sum())


# ---------------------------------------------------------------------------
# loaders
# ---------------------------------------------------------------------------

def _remote_closes(tickers: list[str]) -> dict[str, pd.Series]:
    """Plain closes, one request per ticker; nothing is stored. Payments are added in
    ``load_inputs``.

    Single requests on purpose: a batch request came back with shortened
    histories for some tickers once (same tickers complete on the next try),
    which silently moved the replay's start coverage.
    """
    out = {}
    for tk in tickers:
        for attempt in range(2):
            s = bm._raw_close(tk, HISTORY_START)
            if not s.empty:
                out[tk] = s
                break
    return out


def clean_returns(r: pd.Series) -> tuple[pd.Series, int]:
    """Daily returns with data errors set to 0 (moves beyond MAX_DAILY_MOVE)."""
    bad = (r > MAX_DAILY_MOVE) | (r < -MAX_DAILY_MOVE)
    return r.mask(bad, 0.0), int(bad.sum())


def _returns_in(close: pd.Series, currency: str, system_currency: str, db_path: str) -> pd.Series:
    from tradinglib.portfolio_review import _CCY_ALIAS
    ccy = _CCY_ALIAS.get(currency, currency) if currency in ('GBp', 'GBX') else currency
    s = bm._to_system(close, ccy or system_currency, system_currency, db_path)
    return clean_returns(bm._business_returns(s))[0]


def load_inputs(positions: pd.DataFrame, system_currency: str = 'EUR', db_path: str = 'database',
                region: str = 'eu', commodity: str = 'gold') -> dict:
    """Everything the replay needs, fetched once (the page caches it).

    Returns {'stocks': returns per position (raw, NaN before listing),
             'proxies': {ticker: proxy returns}, 'bonds': returns per maturity,
             'commodities': returns per commodity ticker, 'weights': today's weights,
             'closes': plain closes, 'dividends': payments per share,
             'bond_flags': {ticker: is bond fund}, 'proxy_names': {ticker: proxy}}.
    """
    pos = positions.copy()
    pos['positionValue'] = pd.to_numeric(pos['positionValue'], errors='coerce').fillna(0).clip(lower=0)
    pos = pos[pos['positionValue'] > 0]
    tickers = pos['ticker'].tolist()
    ccy = dict(zip(pos['ticker'], pos.get('currency', pd.Series('', index=pos.index)).fillna('')))
    proxy_map = {tk: proxy_for(tk) for tk in tickers}
    comm = COMMODITY_TICKERS[commodity]
    need = sorted(set(tickers) | {p for p, _ in proxy_map.values()} | {c for c, _ in comm})
    closes = _remote_closes(need)
    from tradinglib import depot_evolution as de
    dividends = de.load_dividends(need)
    total = {tk: de.total_return(c, dividends.get(tk)) for tk, c in closes.items()}

    stocks = {}
    for tk in tickers:
        if tk in closes:
            # Yahoo quotes .L in pence like the depot; the depot currency is the listing one
            stocks[tk] = _returns_in(total[tk], ccy.get(tk) or system_currency, system_currency, db_path)
    proxy_ret = {}
    for p, pc in set(proxy_map.values()):
        if p in closes:
            proxy_ret[p] = _returns_in(total[p], pc, system_currency, db_path)
    commodities = {c: _returns_in(total[c], cc, system_currency, db_path) for c, cc in comm if c in closes}
    # bonds as far back as the stocks (the depot review needs only 3 years)
    bonds, durations, info = bm.bond_returns(region, system_currency, db_path, start=HISTORY_START)
    w = pos.set_index('ticker')['positionValue']
    return {'stocks': pd.DataFrame(stocks), 'proxies': {tk: proxy_ret.get(p) for tk, (p, _) in proxy_map.items()},
            'proxy_names': {tk: p for tk, (p, _) in proxy_map.items()},
            'bonds': bonds, 'bond_info': info, 'durations': durations,
            'commodities': pd.DataFrame(commodities), 'weights': w / w.sum(),
            'closes': closes, 'dividends': dividends,
            'bond_flags': {tk: bm.is_bond_fund(n) for tk, n in zip(pos['ticker'], pos.get('longName', ''))}}


def build(inputs: dict, allocations: dict, bond_splits: dict, rebalance: str = 'yearly',
          horizons=HORIZONS, today=None) -> dict:
    """Run the replay for the depot, its markets and every profile in *allocations*.

    allocations  {profile: {'stock', 'bond', 'commodity'}}
    bond_splits  {profile: {maturity: share}}
    The MARKET row holds today's stock weights, but every position is its market
    index: the gap between DEPOT and MARKET is the effect of the stock picks
    (chosen with today's knowledge), the gap between MARKET and the profiles
    the effect of the mix.
    """
    w = inputs['weights']
    flags = inputs['bond_flags']
    stock_w = w[[tk for tk in w.index if not flags.get(tk)]]
    raw = inputs['stocks'].reindex(columns=list(w.index))
    proxies = {tk: p for tk, p in inputs['proxies'].items() if p is not None}
    filled, first = fill_with_proxies(raw, proxies)
    bonds = inputs['bonds'].add_prefix('bond_')
    comm = inputs['commodities'].add_prefix('comm_')
    names = inputs.get('proxy_names', {})
    idx_cols = {}
    for tk in stock_w.index:
        if tk in proxies and names.get(tk):
            idx_cols.setdefault(f'idx_{names[tk]}', proxies[tk])
    idx = pd.DataFrame(idx_cols)
    rets = pd.concat([filled, bonds, comm, idx], axis=1).sort_index()
    rets = rets[rets.index.dayofweek < 5]
    # holidays of one market: zero return there, not a missing day for everyone
    for c in rets.columns:
        fv = rets[c].first_valid_index()
        if fv is not None:
            rets.loc[rets.index >= fv, c] = rets.loc[rets.index >= fv, c].fillna(0.0)
    bond_cols = {m: f'bond_{m}' for m in bm.MATURITIES}
    comm_cols = list(comm.columns)
    mixes = {DEPOT: w}
    mkt = {}
    for tk, x in (stock_w / stock_w.sum()).items():
        col = f'idx_{names.get(tk)}'
        if col in idx.columns:
            mkt[col] = mkt.get(col, 0.0) + x
    if mkt:
        mixes[MARKET] = pd.Series(mkt, dtype=float)
    for prof, sh in allocations.items():
        mixes[prof] = profile_weights(stock_w, bond_splits.get(prof, {'short': 1.0}), bond_cols,
                                      comm_cols, sh)
    required = list(bond_cols.values()) + comm_cols
    res = run(rets, mixes, horizons, rebalance, required, today)
    for h, r in res.items():
        r['coverage'] = coverage(stock_w, first, r['start'])
    return res


# ---------------------------------------------------------------------------
# interpretation (pure): facts for the text below the charts
# ---------------------------------------------------------------------------

PICK_GAP = 0.01          # depot vs its markets: below 1 pp p.a. counts as "about the same"
TARGET_GAP = 0.015       # realised vs target volatility: within 1.5 pp counts as "held"
RATIO_TIE = 0.03         # return per volatility closer than this counts as "the same"
CRISIS_GAP = 0.25        # bonds caught clearly less of a fall in one crisis than in the others


def window_drawdown(path: pd.Series, start: str, end: str) -> float | None:
    """Largest fall of *path* inside [start, end] (as the crisis test of the depot
    review), None if the path does not cover the window (10 days slack at the start)."""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    if path is None or path.empty or path.index[0] > s + pd.Timedelta(days=10)             or path.index[-1] < e:
        return None
    sub = path.loc[s:e]
    if len(sub) < 2:
        return None
    return float((sub / sub.cummax() - 1).min())


def interpret(out: dict, h: int, profile: str, target_vol: float | None = None) -> list[dict]:
    """Facts that explain the replay of horizon *h* for the user's *profile*.

    Every fact is {'key': i18n key, **numbers}; the page formats and words them.
    Only comparisons the numbers carry, no forecast.
    """
    res = out.get(h) or {}
    m = res.get('metrics') or {}
    paths = res.get('paths') or {}
    d = m.get(DEPOT)
    if not d:
        return []
    prof = profile if profile in m else ('balanced' if 'balanced' in m else None)
    facts = []
    p = m.get(prof) if prof else None
    if p:
        key = 'wi.int.tradeoff' if p['cagr'] <= d['cagr'] else 'wi.int.tradeoff_better'
        facts.append({'key': key, 'profile': prof, 'cagr_p': p['cagr'], 'cagr_d': d['cagr'],
                      'gap': d['cagr'] - p['cagr'], 'dd_p': p['max_dd'], 'dd_d': d['max_dd'],
                      'mult_p': p['multiple'], 'mult_d': d['multiple']})

    mk = m.get(MARKET)
    if mk:
        gap = d['cagr'] - mk['cagr']
        key = 'wi.int.pick_plus' if gap > PICK_GAP else 'wi.int.pick_minus' if gap < -PICK_GAP \
            else 'wi.int.pick_flat'
        facts.append({'key': key, 'gap': gap, 'cagr_d': d['cagr'], 'cagr_m': mk['cagr'],
                      'dd_d': d['max_dd'], 'dd_m': mk['max_dd']})

    ratios = {n: x['cagr'] / x['vol'] for n, x in m.items() if x.get('vol', 0) > 0}
    if ratios:
        best = max(ratios, key=ratios.get)
        tie = best != DEPOT and DEPOT in ratios and ratios[best] - ratios[DEPOT] < RATIO_TIE
        key = 'wi.int.ratio_depot' if best == DEPOT else 'wi.int.ratio_tie' if tie             else 'wi.int.ratio_market' if best == MARKET else 'wi.int.ratio'
        facts.append({'key': key,
                      'best': best, 'ratio_best': ratios[best], 'ratio_d': ratios.get(DEPOT, np.nan)})

    if p and target_vol:
        diff = p['vol'] - target_vol
        key = 'wi.int.target_ok' if abs(diff) <= TARGET_GAP else \
            'wi.int.target_high' if diff > 0 else 'wi.int.target_low'
        facts.append({'key': key, 'profile': prof, 'vol': p['vol'], 'target': target_vol})

    if p:
        crises = []
        for name, (s, e) in bm.SCENARIOS.items():
            rd, rp = window_drawdown(paths.get(DEPOT), s, e), window_drawdown(paths.get(prof), s, e)
            if rd is not None and rp is not None and rd < 0:
                crises.append({'scenario': name, 'depot': rd, 'profile_ret': rp,
                               'caught': 1 - rp / rd})
        if crises:
            facts.append({'key': 'wi.int.crises', 'profile': prof, 'items': crises})
            caught = {c['scenario']: c['caught'] for c in crises}
            if 'rates' in caught and len(caught) > 1:
                others = np.mean([v for k, v in caught.items() if k != 'rates'])
                if others - caught['rates'] > CRISIS_GAP:
                    facts.append({'key': 'wi.int.rates_note', 'caught_rates': caught['rates'],
                                  'caught_other': float(others)})
        same = p['recovery_months'] >= 0.9 * d['recovery_months']
        facts.append({'key': 'wi.int.recovery_same' if same else 'wi.int.recovery', 'profile': prof,
                      'months_d': d['recovery_months'], 'months_p': p['recovery_months']})

        horizons = [x for x in sorted(out) if DEPOT in (out[x].get('metrics') or {})
                    and prof in out[x]['metrics']]
        if len(horizons) > 1:
            more = sum(out[x]['metrics'][DEPOT]['cagr'] > out[x]['metrics'][prof]['cagr']
                       for x in horizons)
            deeper = sum(out[x]['metrics'][DEPOT]['max_dd'] < out[x]['metrics'][prof]['max_dd']
                         for x in horizons)
            facts.append({'key': 'wi.int.horizons', 'profile': prof, 'n': len(horizons),
                          'more': more, 'deeper': deeper})
    return facts
