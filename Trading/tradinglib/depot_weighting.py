"""How other weightings of today's depot would have done -- replayed backwards.

Companion of ``depot_whatif``: same positions, same price histories (young
positions represented by their market index until their first price), but the
weights come from a rule instead of from today's depot:

* ``depot``  today's weights (the reference, identical to the what-if depot row)
* ``cost``   weights by purchase amount (``cost_weights``): today's weights minus
             what the winners gained since the buy
* ``equal``  1/N
* ``invvol`` inverse volatility -- quieter positions get more
* ``erc``    equal risk contribution (risk parity with correlations)
* ``minvar`` long-only minimum variance
* ``hrp``    hierarchical risk parity (Lopez de Prado): correlation clusters,
             risk split top-down over the cluster tree

**Causal:** every rule is estimated at each rebalancing date from the
``LOOKBACK`` trading days *before* that date only (covariances with
Ledoit-Wolf shrinkage). With rebalancing 'none' the weights are set once at the
start and then drift.

**Cap:** no position above ``cap`` (raised to 1/N when N positions could not
reach 100 % otherwise); minimum variance takes it as a bound, the other rules
are capped afterwards by redistributing the excess.

The selection caveat of the what-if tab applies unchanged: the positions are
today's, chosen with today's knowledge. The comparison shows how the *rules*
distribute the same picks, not whether the picks were good. No costs, no taxes.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from tradinglib import depot_evolution as de
from tradinglib import depot_whatif as wi

logger = logging.getLogger(__name__)

METHODS = ('depot', 'equal', 'invvol', 'erc', 'minvar', 'hrp')
COST = 'cost'                                  # today's positions weighted by purchase amount
CAPS = (0.0, 0.10, 0.15, 0.20, 0.25, 0.33)      # 0 = no cap
DEFAULT_CAP = 0.20
LOOKBACK = 252                                 # trading days used for each estimate
MIN_OBS = 60                                   # fewer observations: position left out


# ---------------------------------------------------------------------------
# weights
# ---------------------------------------------------------------------------

def cap_weights(w: pd.Series, cap: float) -> pd.Series:
    """Weights (sum 1) with no entry above *cap*; the excess goes to the others
    in proportion to their weight. ``cap <= 0`` = no cap."""
    w = w.clip(lower=0).astype(float)
    if w.sum() <= 0:
        return w
    w = w / w.sum()
    n = int((w > 0).sum())
    if cap <= 0 or n == 0:
        return w
    cap = max(cap, 1.0 / n)
    for _ in range(n + 1):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = float((w[over] - cap).sum())
        w[over] = cap
        free = (~over) & (w > 0) & (w < cap - 1e-12)
        if not free.any():
            break
        w[free] += excess * w[free] / w[free].sum()
    return w / w.sum()


def ledoit_wolf(x: np.ndarray) -> np.ndarray:
    """Ledoit-Wolf covariance (shrinkage towards a scaled identity), numerically the
    same as ``sklearn.covariance.LedoitWolf`` -- written out because importing
    scikit-learn costs ~5 s on the first page render."""
    x = x - x.mean(axis=0)
    n, p = x.shape
    emp = x.T @ x / n
    x2 = x ** 2
    trace = x2.sum(axis=0) / n
    mu = trace.sum() / p
    beta_ = float((x2.T @ x2).sum())
    delta_ = float(((x.T @ x) ** 2).sum()) / n ** 2
    beta = (beta_ / n - delta_) / (p * n)
    delta = (delta_ - 2 * mu * trace.sum() + p * mu ** 2) / p
    beta = min(beta, delta)
    shrink = 0.0 if beta == 0 else beta / delta
    return (1 - shrink) * emp + shrink * mu * np.eye(p)


def _cov(window: pd.DataFrame) -> pd.DataFrame:
    """Shrunk covariance of daily returns (Ledoit-Wolf)."""
    c = ledoit_wolf(window.fillna(0.0).to_numpy())
    return pd.DataFrame(c, index=window.columns, columns=window.columns)


def _erc(cov: pd.DataFrame) -> pd.Series:
    """Equal risk contribution: min 0.5 y'Cy - mean(log y), w = y / sum(y) (Spinu)."""
    from scipy.optimize import minimize
    c = cov.to_numpy()
    n = len(c)
    y0 = 1.0 / np.sqrt(np.diag(c))
    res = minimize(lambda y: 0.5 * y @ c @ y - np.log(y).sum() / n, y0,
                   jac=lambda y: c @ y - 1.0 / (n * y),
                   bounds=[(1e-10, None)] * n, method='L-BFGS-B')
    y = res.x if res.success else y0
    return pd.Series(y / y.sum(), index=cov.index)


def _minvar(cov: pd.DataFrame, cap: float) -> pd.Series:
    """Long-only minimum variance with an upper bound per position."""
    from scipy.optimize import minimize
    c = cov.to_numpy() * 1e4            # daily variances are tiny: scale for the solver
    n = len(c)
    hi = 1.0 if cap <= 0 else max(cap, 1.0 / n)
    x0 = np.full(n, 1.0 / n)
    res = minimize(lambda w: w @ c @ w, x0, jac=lambda w: 2 * c @ w, method='SLSQP',
                   bounds=[(0.0, hi)] * n,
                   constraints=[{'type': 'eq', 'fun': lambda w: w.sum() - 1.0,
                                 'jac': lambda w: np.ones_like(w)}],
                   options={'maxiter': 500, 'ftol': 1e-12})
    w = np.clip(res.x, 0, None) if res.success else x0
    return pd.Series(w / w.sum(), index=cov.index)


def _hrp(cov: pd.DataFrame) -> pd.Series:
    """Hierarchical risk parity: single-linkage tree on correlation distance,
    quasi-diagonal order, recursive bisection with inverse-variance cluster risk."""
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform
    c = cov.to_numpy()
    sd = np.sqrt(np.diag(c))
    corr = c / np.outer(sd, sd)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, None))
    np.fill_diagonal(dist, 0.0)
    order = leaves_list(linkage(squareform(dist, checks=False), 'single'))
    w = np.ones(len(c))

    def cluster_var(items):
        sub = c[np.ix_(items, items)]
        ivp = 1.0 / np.diag(sub)
        ivp /= ivp.sum()
        return float(ivp @ sub @ ivp)

    groups = [order]
    while groups:
        nxt = []
        for g in groups:
            if len(g) < 2:
                continue
            a, b = g[:len(g) // 2], g[len(g) // 2:]
            va, vb = cluster_var(a), cluster_var(b)
            alpha = 1 - va / (va + vb)
            w[a] *= alpha
            w[b] *= 1 - alpha
            nxt += [a, b]
        groups = nxt
    return pd.Series(w / w.sum(), index=cov.index)


def weights_for(method: str, hist: pd.DataFrame, today_w: pd.Series, cap: float = 0.0,
                evo: dict | None = None, asof=None) -> pd.Series:
    """Target weights of *method* from the returns in *hist* (only data before the
    rebalancing date). Positions without ``MIN_OBS`` returns in the window are left
    out of the estimated rules. *evo* ({'payouts', 'first', 'nonpayers'}) and *asof*
    belong to the relative-dividends rule (``depot_evolution``)."""
    cols = list(today_w.index)
    if method == de.EVO:
        day = asof if asof is not None else hist.index[-1] + pd.Timedelta(days=1)
        return cap_weights(de.weights(evo['payouts'], day, cols, evo.get('first'),
                                      evo.get('nonpayers', 'equal')), cap)
    if method == 'depot':
        w = today_w.clip(lower=0)
        return w / w.sum() if w.sum() > 0 else w
    if method == 'equal':
        return cap_weights(pd.Series(1.0, index=cols), cap)
    win = hist.reindex(columns=cols).tail(LOOKBACK)
    cnt, sd = win.notna().sum(), win.std()
    ok = [c for c in cols if cnt[c] >= MIN_OBS and sd[c] > 0]
    if len(ok) < 2:
        return cap_weights(pd.Series(1.0, index=cols), cap)
    win = win[ok]
    if method == 'invvol':
        w = 1.0 / win.std()
    else:
        cov = _cov(win)
        if method == 'erc':
            w = _erc(cov)
        elif method == 'minvar':
            return _minvar(cov, cap).reindex(cols).fillna(0.0)
        elif method == 'hrp':
            w = _hrp(cov)
        else:
            raise ValueError(method)
    return cap_weights(w.reindex(cols).fillna(0.0), cap)


# ---------------------------------------------------------------------------
# replay
# ---------------------------------------------------------------------------

def simulate(returns: pd.DataFrame, history: pd.DataFrame, method: str, today_w: pd.Series,
             rebalance: str = 'yearly', cap: float = 0.0, evo: dict | None = None,
             costs: dict | None = None) -> tuple[pd.Series, list[float]]:
    """Value path (start 1.0) and the turnover of every rebalancing after the first.

    *returns* = the replay window; *history* = all returns (the estimates at a
    rebalancing date see only rows before it). *costs* ({'fee', 'tax', 'allowance'},
    the allowance relative to the start value) charges every rebalancing; the first
    purchase is free, gains still open at the end stay untaxed. The totals paid are
    added to it as 'paid_fee' and 'paid_tax'."""
    r = returns.fillna(0.0)
    chunks = [r] if rebalance == 'none' else [g for _, g in r.groupby(r.index.year)]
    out, value, turnover, drifted = [], 1.0, [], None
    held = basis = None
    loss = 0.0
    for g in chunks:
        w = weights_for(method, history.loc[history.index < g.index[0]], today_w, cap,
                        evo, g.index[0])
        w = w.reindex(g.columns).fillna(0.0)
        if w.sum() <= 0:
            return pd.Series(dtype=float), []
        w = w / w.sum()
        if drifted is not None:
            turnover.append(float((w - drifted).abs().sum() / 2))
            if costs:
                x = de.rebalance(held, basis, w, costs.get('fee', 0.0), costs.get('tax', 0.0),
                                 costs.get('allowance', 0.0), loss)
                basis, loss, value = x['basis'], x['loss'], float(x['holdings'].sum())
                costs['paid_fee'] = costs.get('paid_fee', 0.0) + x['fee']
                costs['paid_tax'] = costs.get('paid_tax', 0.0) + x['tax']
        elif costs:
            basis = w * value
        growth = (1 + g).cumprod()
        path = growth.mul(w, axis=1).sum(axis=1) * value
        last = growth.iloc[-1] * w
        drifted = last / last.sum()
        held = last * value
        out.append(path)
        value = float(path.iloc[-1])
    start = pd.Series([1.0], index=[r.index[0] - pd.Timedelta(days=1)])
    return pd.concat([start, *out]), turnover


def position_returns(inputs: dict) -> pd.DataFrame:
    """Daily returns of today's positions, young ones filled with their market
    index (as in ``depot_whatif.build``), business days, 0 on market holidays."""
    w = inputs['weights']
    raw = inputs['stocks'].reindex(columns=list(w.index))
    proxies = {tk: p for tk, p in inputs['proxies'].items() if p is not None}
    filled, _ = wi.fill_with_proxies(raw, proxies)
    rets = filled.sort_index()
    rets = rets[rets.index.dayofweek < 5]
    for c in rets.columns:
        fv = rets[c].first_valid_index()
        if fv is not None:
            rets.loc[rets.index >= fv, c] = rets.loc[rets.index >= fv, c].fillna(0.0)
    return rets


def cost_weights(positions: pd.DataFrame, tickers) -> pd.Series:
    """Weights by purchase amount: position value / (1 + gain since the buy).

    Takes out what the winners gained since they were bought -- the part of
    today's weights that already knows the outcome. Positions without a gain
    count at today's value. Approximation: the gain is in the listing currency,
    so the purchase amount is valued at today's exchange rate."""
    df = positions.drop_duplicates('ticker').set_index('ticker')
    v = pd.to_numeric(df['positionValue'], errors='coerce').fillna(0).clip(lower=0)
    g = pd.to_numeric(df.get('gainPct', pd.Series(np.nan, index=df.index)), errors='coerce')
    g = g.where(g > -100).fillna(0.0)
    cost = (v / (1 + g / 100)).reindex(list(tickers)).fillna(0.0)
    return cost / cost.sum() if cost.sum() > 0 else cost


def market_mix(inputs: dict) -> tuple[pd.DataFrame, pd.Series]:
    """Benchmark: today's stock weights, every position replaced by its home index
    (the ``MARKET`` row of ``depot_whatif.build``). Returns (index returns, weights);
    empty when no index series is available."""
    w = inputs['weights']
    flags = inputs.get('bond_flags', {})
    stock_w = w[[tk for tk in w.index if not flags.get(tk)]]
    names = inputs.get('proxy_names', {})
    cols, mix = {}, {}
    for tk, x in (stock_w / stock_w.sum()).items():
        p, name = inputs['proxies'].get(tk), names.get(tk)
        if p is None or not name:
            continue
        cols.setdefault(name, p)
        mix[name] = mix.get(name, 0.0) + x
    if not mix:
        return pd.DataFrame(), pd.Series(dtype=float)
    return pd.DataFrame(cols), pd.Series(mix, dtype=float)


def run(returns: pd.DataFrame, today_w: pd.Series, horizons=wi.HORIZONS,
        rebalance: str = 'yearly', cap: float = DEFAULT_CAP, methods=METHODS,
        today=None, benchmark: tuple[pd.DataFrame, pd.Series] | None = None,
        cost_w: pd.Series | None = None, evo: dict | None = None,
        costs: dict | None = None) -> dict:
    """{horizon: {'start_req', 'start', 'paths', 'metrics', 'turnover'}} plus
    ``'now'``: {method: weights from the latest LOOKBACK days} (what each rule would
    hold today).

    *benchmark* (index returns, weights), e.g. from ``market_mix``, is replayed over
    the same days as ``wi.MARKET`` with fixed weights (reset like the rules).
    *cost_w* (from ``cost_weights``) adds the rule ``COST``: fixed weights by
    purchase amount, rebalanced like ``depot``. *evo* adds the relative-dividends
    rule, *costs* charges fees and tax on every rule (not on the benchmark); the
    result then has ``'paid'``: {method: {'fee', 'tax'}} relative to the start value."""
    end = returns.index[-1] if today is None else pd.Timestamp(today)
    # the first estimate needs a full look-back window before the start
    first_ok = returns.index[min(LOOKBACK, len(returns) - 1)]
    rules = [(m, m, today_w) for m in methods]
    if cost_w is not None and cost_w.sum() > 0:
        rules.insert(1 if 'depot' in methods else 0, (COST, 'depot', cost_w))
    if evo is not None:
        rules.append((de.EVO, de.EVO, today_w))
    out = {}
    for h in horizons:
        start_req = end - pd.DateOffset(years=h)
        r = returns.loc[(returns.index > max(start_req, first_ok)) & (returns.index <= end)]
        if len(r) < wi.TRADING_DAYS // 2:
            out[h] = {'start_req': start_req, 'start': None, 'paths': {}, 'metrics': {},
                      'turnover': {}}
            continue
        paths, mets, turn, paid = {}, {}, {}, {}
        for m, rule, base in rules:
            try:
                charge = dict(costs) if costs else None
                p, to = simulate(r, returns, rule, base, rebalance, cap, evo, charge)
            except Exception:
                logger.warning('weighting %s failed for %s years', m, h, exc_info=True)
                continue
            if not p.empty:
                paths[m], mets[m] = p, wi.metrics(p)
                turn[m] = float(np.mean(to)) if to else np.nan
                if charge:
                    paid[m] = {'fee': charge.get('paid_fee', 0.0), 'tax': charge.get('paid_tax', 0.0)}
        if benchmark is not None and not benchmark[0].empty:
            b = benchmark[0].reindex(r.index).fillna(0.0)
            p = wi.simulate(b, benchmark[1], rebalance)
            if not p.empty:
                paths[wi.MARKET], mets[wi.MARKET] = p, wi.metrics(p)
                turn[wi.MARKET] = np.nan
        out[h] = {'start_req': start_req, 'start': r.index[0], 'paths': paths, 'metrics': mets,
                  'turnover': turn, 'paid': paid}
    hist = returns.loc[returns.index <= end]
    out['now'] = {m: weights_for(rule, hist, base, cap, evo) for m, rule, base in rules}
    return out
