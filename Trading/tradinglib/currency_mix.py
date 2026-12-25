"""Split the stock part of the asset allocation by trading currency: x % USD, y % EUR, z % world.

A ranking over the default indices is dominated by the many US members, so a list of the
best stocks per sector ends up mostly in dollars. This module puts a share on three regions
of the trading currency:

* ``USD``: stocks quoted in US dollars
* ``EUR``: stocks quoted in euros
* ``world``: everything else (pounds, Swiss francs, yen, ...; pence count as pounds)

The share works twice: the places of a list are spread in proportion (:func:`quotas`), and
the weights are scaled so that each region holds exactly its share (:func:`scale`). When a
region has fewer candidates than places, its free places go to the best of the other regions
with a share, but the weight of the short region stays: it is then spread over fewer stocks.
A region without any stock passes its share on to the others in proportion.

The trading currency is a stand-in for the market, not for where a company earns its money:
a US company listed in Frankfurt counts as EUR. The default indices are national, so the two
mostly agree. Nothing here is measured as a strategy. No Streamlit here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

REGIONS = ('USD', 'EUR', 'world')
DEFAULT_SHARES = {'USD': 40, 'EUR': 40, 'world': 20}


def region_of(currencies: pd.Series) -> pd.Series:
    """'USD', 'EUR' or 'world' per entry; an unknown currency counts as world."""
    from tradinglib.utils import DataUtils

    def one(c):
        major = DataUtils.normalize_currency(c)[0] if isinstance(c, str) and c.strip() else ''
        return major if major in ('USD', 'EUR') else 'world'
    return currencies.map(one).astype(object)


def clean(shares) -> dict | None:
    """Whole percent per region, 0..100 and 100 together; None when that does not hold."""
    if not isinstance(shares, dict):
        return None
    try:
        out = {r: int(round(float(shares.get(r, 0) or 0))) for r in REGIONS}
    except (TypeError, ValueError):
        return None
    if any(v < 0 or v > 100 for v in out.values()) or sum(out.values()) != 100:
        return None
    return out


def quotas(n: int, shares: dict) -> dict:
    """Places per region for a list of *n* (largest remainder). A region with a share gets
    at least one place as long as there are enough places."""
    n = max(int(n), 0)
    raw = {r: n * shares.get(r, 0) / 100 for r in REGIONS}
    q = {r: int(np.floor(v)) for r, v in raw.items()}
    for r in sorted(REGIONS, key=lambda r: raw[r] - q[r], reverse=True)[:n - sum(q.values())]:
        q[r] += 1
    wanted = [r for r in REGIONS if shares.get(r, 0) > 0]
    if n >= len(wanted):
        for r in wanted:
            if q[r] == 0:
                big = max(REGIONS, key=lambda x: q[x])
                q[big] -= 1
                q[r] = 1
    return q


def _next(pools, sec, k, sector, taken, names, company, industry, used):
    """Best ticker of sector *sec*, rule ``k`` first; a new industry before a repeated one."""
    for strict in ((True, False) if industry is not None else (False,)):
        for j in range(len(pools)):
            for tk in pools[(k + j) % len(pools)]:
                if sector[tk] != sec or tk in taken or company[tk] in names:
                    continue
                if strict and (industry[tk] or tk) in used.get(sec, set()):
                    continue
                return tk
    return None


def spread(pools: list, sector: pd.Series, company: pd.Series, n: int, per_sector: int,
           taken: list | None = None, industry: pd.Series | None = None) -> list:
    """Up to *n* tickers, one sector after the other: first the best of every sector, then
    the second best, ..., at most *per_sector* per sector (counting *taken*).

    *pools*: lists of tickers, best first, one per rule; the k-th place of a sector comes from
    rule k (``mix`` takes turns between cash flow and momentum). Sectors whose best stock ranks
    higher come first, so a short list holds the strongest sectors. One listing per company."""
    taken = list(taken or [])
    names = {company[tk] for tk in taken}
    count, used = {}, {}
    for tk in taken:
        count[sector[tk]] = count.get(sector[tk], 0) + 1
        if industry is not None:
            used.setdefault(sector[tk], set()).add(industry[tk] or tk)
    order = list(dict.fromkeys(sector[tk] for pool in pools for tk in pool if sector[tk]))
    got = []
    while len(got) < n:
        added = False
        for sec in order:
            if len(got) >= n:
                break
            if count.get(sec, 0) >= per_sector:
                continue
            tk = _next(pools, sec, count.get(sec, 0), sector, set(taken) | set(got), names, company,
                       industry, used)
            if tk is None:
                continue
            got.append(tk)
            names.add(company[tk])
            count[sec] = count.get(sec, 0) + 1
            if industry is not None:
                used.setdefault(sec, set()).add(industry[tk] or tk)
            added = True
        if not added:
            break
    return got


def pick(pools: list, region: pd.Series, sector: pd.Series, company: pd.Series, n: int, shares: dict,
         per_sector: int, industry: pd.Series | None = None, taken=()) -> list:
    """*n* tickers spread over the regions by *shares*, inside each region by :func:`spread`.

    The region with the fewest candidates per place chooses first. *per_sector* counts all
    regions together; when that leaves a region short, it may fill up to *per_sector* per
    sector of its own. Places a region still cannot fill go to the best of the other regions
    with a share.

    *taken* (stocks kept from the depot) use up places, sector places and the places of their
    region; a region they already fill gets no new stock. Only the new tickers are returned."""
    taken = [tk for tk in taken]
    q = quotas(n, shares)
    for tk in taken:
        r = region.get(tk)
        if r in q:
            q[r] = max(q[r] - 1, 0)
    pools = [[tk for tk in pool if tk not in taken] for pool in pools]
    mine = {r: [[tk for tk in pool if region.get(tk) == r] for pool in pools] for r in REGIONS}
    size = {r: len({tk for pool in mine[r] for tk in pool}) for r in REGIONS}
    out = list(taken)
    for r in sorted((r for r in REGIONS if q[r]), key=lambda r: size[r] / q[r]):
        got = spread(mine[r], sector, company, q[r], per_sector, out, industry)
        if len(got) < q[r]:
            own = [tk for tk in out if region.get(tk) == r] + got
            seen = {company[tk] for tk in out}
            more = spread([[tk for tk in pool if company[tk] not in seen] for pool in mine[r]], sector, company,
                          q[r] - len(got), per_sector, own, industry)
            got += more
        out += got
    if len(out) < n:
        ok = [[tk for tk in pool if shares.get(region.get(tk), 0) > 0] for pool in pools]
        out += spread(ok, sector, company, n - len(out), per_sector, out, industry)
    return out[len(taken):]


def scale(w: pd.Series, region: pd.Series, shares: dict, cap: float = 0.0) -> pd.Series:
    """Weights (sum 1) with exactly *shares* per region; inside a region in proportion to *w*,
    capped at *cap* of the whole (as far as the region has enough stocks for it)."""
    from tradinglib.depot_weighting import cap_weights
    if w.empty:
        return w
    reg = region.reindex(w.index)
    present = [r for r in REGIONS if shares.get(r, 0) > 0 and (reg == r).any()]
    total = sum(shares[r] for r in present)
    out = pd.Series(0.0, index=w.index)
    if not total:
        return cap_weights(w, cap)
    for r in present:
        part = w[reg == r].clip(lower=0).astype(float)
        if part.sum() <= 0:
            part = pd.Series(1.0, index=part.index)
        s = shares[r] / total
        inner = cap_weights(part, cap / s if cap > 0 else 0.0)
        out[inner.index] = inner * s
    return out


def summary(weights: pd.Series, region: pd.Series) -> pd.DataFrame:
    """Stocks and weight (percent) per region, in the order of ``REGIONS``."""
    reg = region.reindex(weights.index)
    return pd.DataFrame({'n': [int((reg == r).sum()) for r in REGIONS],
                         'weight': [float(weights[reg == r].sum()) * 100 for r in REGIONS]}, index=list(REGIONS))
