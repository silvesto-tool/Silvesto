"""Relative-dividends rule of evolutionary finance, plus dividends, costs and taxes.

Optional add-ons for the weighting comparison (``depot_weighting``). With none of
them switched on the comparison is unchanged.

**Rule.** Evstigneev, Hens and Schenk-Hoppé show that in their market model one
portfolio rule survives in the long run: weight every asset by its expected share
of all dividends paid. Estimated here as the mean of the last ``YEARS`` yearly
shares, from payments before the rebalancing date only. What counts is the total
paid by the company (dividend per share x shares), not the dividend yield.

**Approximation.** The number of shares is today's (market value / price) for the
whole period; share counts of the past are not available far enough back. A company
that issued many shares since is weighted too high in early years, one that bought
back its own too low. Share buybacks are not counted as a payout.

**Funds and non-payers** have no company dividend. They get 0, or keep 1/N each.
"""
from __future__ import annotations

import logging
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

EVO = 'evo'
YEARS = 5                       # yearly dividend shares averaged into the expectation
NONPAYERS = ('equal', 'zero')   # titles without a dividend keep 1/N, or get nothing
MAX_PAYMENT = 0.25              # single payment above 25 % of the price = data error


# ---------------------------------------------------------------------------
# pure
# ---------------------------------------------------------------------------

def weights(payouts: pd.DataFrame, asof, cols, first: dict | None = None,
            nonpayers: str = 'equal') -> pd.Series:
    """Weights (sum 1) by expected relative dividends, from payments before *asof*.

    *payouts*: total payments per company (rows = ex-dates, one currency).
    *first*: first own price per ticker; years before a listing do not count
    against a young company. Without any payer everybody gets 1/N."""
    cols, asof = list(cols), pd.Timestamp(asof)
    if payouts.empty:
        return pd.Series(1.0 / len(cols), index=cols)
    past = payouts.reindex(columns=cols)
    past = past.loc[past.index < asof].fillna(0.0)
    shares = []
    for k in range(YEARS):
        lo, hi = asof - pd.DateOffset(years=k + 1), asof - pd.DateOffset(years=k)
        paid = past.loc[(past.index >= lo) & (past.index < hi)].sum()
        if paid.sum() <= 0:
            continue
        rel = paid / paid.sum()
        for tk, d in (first or {}).items():
            if tk in rel.index and (d is None or pd.Timestamp(d) > lo):
                rel[tk] = np.nan
        shares.append(rel)
    n = len(cols)
    avg = pd.DataFrame(shares, columns=cols).mean().fillna(0.0) if shares else pd.Series(0.0, index=cols)
    if avg.sum() <= 0:
        return pd.Series(1.0 / n, index=cols)
    w = avg / avg.sum()
    if nonpayers == 'equal':
        none = avg <= 0
        w = w * (1 - none.sum() / n)
        w[none] = 1.0 / n
    return w


def dividend_yields(dividends: dict, closes: dict, index) -> pd.DataFrame:
    """Payment / previous close per day of *index* (0 without a payment).

    A payment on a day missing in *index* moves to the next one. Both figures come
    in the quotation unit of the ticker (pence for London), so the ratio has none."""
    out = {}
    for tk, d in dividends.items():
        y = pd.Series(0.0, index=index)
        c = closes.get(tk)
        if c is not None and len(c) and len(d):
            for day, amount in d.items():
                before = c.loc[c.index < day]
                pos = index.searchsorted(day)
                if before.empty or pos >= len(index):
                    continue
                ratio = float(amount) / float(before.iloc[-1])
                if 0 < ratio <= MAX_PAYMENT:
                    y.iloc[pos] += ratio
        out[tk] = y
    return pd.DataFrame(out, index=index)


def total_return(close: pd.Series, dividends: pd.Series | None) -> pd.Series:
    """Closes with every payment reinvested on its ex-date (same first value)."""
    if dividends is None or dividends.empty or len(close) < 2:
        return close
    y = dividend_yields({'x': dividends}, {'x': close}, close.index)['x']
    growth = close.pct_change(fill_method=None).fillna(0.0) + y
    return close.iloc[0] * (1 + growth).cumprod()


def tax_dividends(inputs: dict, tax_rate: float) -> dict:
    """Copy of the replay inputs (``depot_whatif.load_inputs``), whose returns include
    the dividends, with the tax on every payment of the positions and of their market
    index taken off."""
    def less_tax(returns, yields):
        return returns - yields.reindex(index=returns.index, columns=returns.columns).fillna(0.0) * tax_rate

    dividends, closes, stocks = inputs['dividends'], inputs['closes'], inputs['stocks']
    out = dict(inputs)
    out['stocks'] = less_tax(stocks, dividend_yields(
        {tk: dividends[tk] for tk in stocks.columns if tk in dividends}, closes, stocks.index))
    names, done, proxies = inputs.get('proxy_names', {}), {}, {}
    for tk, r in inputs['proxies'].items():
        name = names.get(tk)
        if r is None or name not in dividends:
            proxies[tk] = r
            continue
        if name not in done:
            y = dividend_yields({name: dividends[name]}, closes, r.index)
            done[name] = less_tax(r.to_frame(name), y)[name]
        proxies[tk] = done[name]
    out['proxies'] = proxies
    return out


def rebalance(holdings: pd.Series, basis: pd.Series, target: pd.Series, fee: float = 0.0,
              tax_rate: float = 0.0, allowance: float = 0.0, loss: float = 0.0) -> dict:
    """Trade *holdings* to the weights *target*; fees and tax are paid from the sales.

    *basis* = purchase amounts (average cost), *loss* = losses carried forward from
    earlier years, *allowance* = tax-free gains this year. Returns the new holdings and
    basis, the fee, the tax and the loss carried on."""
    total = float(holdings.sum())
    target = target / target.sum()
    cost = tax = 0.0
    carried = loss
    for _ in range(50):                 # fees and tax reduce what is left to distribute
        new = target * (total - cost - tax)
        sold = (holdings - new).clip(lower=0)
        part = (sold / holdings.where(holdings > 0)).fillna(0.0)
        gain = float((part * (holdings - basis)).sum())
        net = gain - loss
        carried = max(-net, 0.0)
        c = fee * float((new - holdings).abs().sum())
        x = tax_rate * max(net - allowance, 0.0)
        done = abs(c - cost) + abs(x - tax) < 1e-12 * max(total, 1.0)
        cost, tax = c, x
        if done:
            break
    bought = (new - holdings).clip(lower=0)
    return {'holdings': new, 'basis': basis * (1 - part) + bought, 'fee': cost, 'tax': tax,
            'loss': carried}


# ---------------------------------------------------------------------------
# loaders
# ---------------------------------------------------------------------------

def _clean(d) -> pd.Series:
    if not isinstance(d, pd.Series) or d.empty:
        return pd.Series(dtype=float)
    s = pd.to_numeric(d, errors='coerce').dropna()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s[s > 0].groupby(level=0).sum().sort_index()


def load_dividends(tickers, workers: int = 4) -> dict[str, pd.Series]:
    """Split-adjusted dividends per share, from the configured source; nothing is stored."""
    from tradinglib.providers import lookup

    def one(tk):
        try:
            return tk, _clean(lookup('dividends', tk, default=pd.Series(dtype=float)))
        except Exception:
            logger.warning('dividends of %s failed', tk, exc_info=True)
            return tk, pd.Series(dtype=float)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, sorted(set(tickers))))


def missing_payments(dividends: dict, tickers, db_path: str = 'database') -> list[str]:
    """Titles that pay a dividend according to the master data, but without a payment
    in *dividends*: the source does not deliver it, so their return is prices only."""
    from tradinglib.tools import Tools
    none = [tk for tk in tickers if not len(dividends.get(tk, ()))]
    path = Tools().get_path(path=db_path, file_name='asset_info.db')
    if not none or not os.path.exists(path):
        return []
    con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    try:
        payers = {r[0] for r in con.execute(
            'SELECT ticker FROM asset_info WHERE CAST(dividendRate AS REAL) > 0 '
            f"AND ticker IN ({','.join('?' * len(none))})", none)}
    except sqlite3.Error:
        logger.warning('dividend rates not available', exc_info=True)
        return []
    finally:
        con.close()
    return [tk for tk in none if tk in payers]


def load_shares(tickers, db_path: str = 'database') -> pd.DataFrame:
    """Shares (market value / price) and currency per company; funds are left out."""
    from tradinglib.tools import Tools
    tickers = list(tickers)
    empty = pd.DataFrame(columns=['shares', 'currency', 'unit'])
    path = Tools().get_path(path=db_path, file_name='asset_info.db')
    if not tickers or not os.path.exists(path):
        return empty
    con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    try:
        df = pd.read_sql_query(
            'SELECT ticker, currency, quoteType, marketCap, currentPrice FROM asset_info '
            f"WHERE ticker IN ({','.join('?' * len(tickers))})", con, params=tickers)
    except Exception:
        logger.warning('share counts not available', exc_info=True)
        return empty
    finally:
        con.close()
    df = df[df['quoteType'].fillna('EQUITY') == 'EQUITY'].drop_duplicates('ticker').set_index('ticker')
    # London quotes price and dividend in pence, the market value in pounds
    unit = df['currency'].isin(['GBp', 'GBX']).map({True: 0.01, False: 1.0})
    price = pd.to_numeric(df['currentPrice'], errors='coerce') * unit
    shares = pd.to_numeric(df['marketCap'], errors='coerce') / price.where(price > 0)
    out = pd.DataFrame({'shares': shares, 'unit': unit,
                        'currency': df['currency'].replace({'GBp': 'GBP', 'GBX': 'GBP'})})
    return out[out['shares'] > 0]


def load_payouts(dividends: dict, tickers, system_currency: str = 'EUR',
                 db_path: str = 'database') -> pd.DataFrame:
    """Total dividends per company and ex-date in *system_currency*."""
    from tradinglib import bond_mix as bm
    info = load_shares(tickers, db_path)
    cols = {}
    for tk in info.index:
        d = dividends.get(tk)
        if d is None or d.empty:
            continue
        paid = d * info.at[tk, 'unit'] * info.at[tk, 'shares']
        cols[tk] = bm._to_system(paid, info.at[tk, 'currency'] or system_currency, system_currency, db_path)
    out = pd.DataFrame(cols)
    return out if out.empty else out.sort_index()
