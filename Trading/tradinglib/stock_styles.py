"""Rules for the stock part of the asset allocation: today's list, an amount to invest, a backtest.

The candidates of the allocation page are ranked by today's master data (``quality``:
valuation, profit, dividend). Those figures have no history before 08/2026, so that list
cannot be replayed. The other rules here only need prices and dividends, which reach back
far enough to replay them point in time -- every decision uses data up to that day only:

* ``cashflow``: the companies paying the largest share of all dividends of the universe.
  This is the rule of evolutionary portfolio theory (Evstigneev, Hens, Schenk-Hoppe):
  in their market model the strategy that survives weights every asset by its expected
  share of all dividends. Estimated as in :mod:`depot_evolution` (mean of the last five
  yearly shares, today's share count). Buybacks are not counted, there is no history.
* ``yield``: dividends of the last 12 months against the price.
* ``momentum``: return over twelve months, leaving out the last one.
* ``trend``: above the 200-day average, 50-day above the 200-day, nearest to the high.
* ``lowvol``: the lowest daily volatility over one year.
* ``mix``: half of the places by cash flow, half by momentum. The two tilts moved against
  each other (correlation of their excess returns -0.36, 2016-2026), so the mix was steadier
  than either.

Every rule takes the same number of stocks from each sector (``per_sector``). The weights
are equal, by share of dividends (``evo``) or by inverse volatility (``invvol``), at most
``CAP`` per stock. A risk profile can cut stocks whose ATR is above its limit.
With currency shares (:mod:`currency_mix`) the places and the weights are split over USD,
EUR and the rest of the world; ``BENCH_MIX`` is the equal-weight reference in that split.

**Measured 2016-2026** (754 stocks of the default indices, EUR, dividends reinvested,
quarterly, 0.1 % per trade, 3 per sector) against all stocks equally weighted (15.6 % a year):
cash flow 11.0 %, whole market by dividends 12.6 % (with a lower volatility), yield 15.3 %,
momentum 26.6 %, trend 13.0 %, low volatility 9.7 % (volatility 12.4 % instead of 16.3 %).
The universe is today's index members, so companies that rose into an index are in it
from the start. That favours momentum most: its best years came from later index joiners,
and among the calmer half of the stocks it had no lead at all (11.4 %). No figure here is a
forecast.

Loaders read the price databases (read-only) and fetch dividends from the configured
source; nothing is stored. No Streamlit here.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import tradinglib.depot_evolution as de
import tradinglib.sector_compare as sc

logger = logging.getLogger(__name__)

STYLES = ('quality', 'cashflow', 'yield', 'momentum', 'trend', 'lowvol', 'mix')
REPLAYABLE = STYLES[1:]
NEEDS_DIVIDENDS = ('cashflow', 'yield', 'mix')
WEIGHTS = ('equal', 'evo', 'invvol')
REBALANCE = {'quarterly': 'QE', 'yearly': 'YE'}
YEARS = (5, 10)
PER_SECTOR = (1, 2, 3)
CAP = 0.20                      # largest weight of one stock
COST = 0.001                    # per trade, of the amount moved
HISTORY_ROWS = 3100             # daily bars: ten years plus one for the first signals
ATR_BARS = 14
MOM_BARS, MOM_SKIP = 252, 21
SLOW, FAST, HIGH_BARS = 200, 50, 252
VOL_BARS = 252
DIV_BARS = 252
MAX_YIELD = 0.12                # above: special payment or collapsed price
MAX_DAY = 0.75                  # a daily move beyond this is a data error
FILL_LIMIT = 5                  # holidays of one exchange inside the joint calendar
BENCH = 'all'                   # every stock of the universe, equally weighted
BENCH_MIX = 'all_mix'           # the same, scaled to the shares per trading currency
EVO_MARKET = 'evo_market'       # every stock of the universe, weighted by dividends


# ---------------------------------------------------------------------------
# loading (read-only)
# ---------------------------------------------------------------------------

def _history(ticker: str, db_path: str, rows: int) -> pd.DataFrame:
    df = sc._read(f'yf_{ticker}.db', db_path,
                  'SELECT substr(Date, 1, 10) AS d, Close, High, Low, Volume FROM day_data '
                  f'WHERE Close IS NOT NULL ORDER BY Date DESC LIMIT {int(rows)}')
    if df.empty:
        return df
    out = pd.DataFrame({c: pd.to_numeric(df[c], errors='coerce').to_numpy(dtype=float)
                        for c in ('Close', 'High', 'Low', 'Volume')},
                       index=pd.to_datetime(df['d'], format='%Y-%m-%d', errors='coerce'))
    out = out[out.index.notna() & (out['Close'] > 0) & (out.index.dayofweek < 5)]
    return out[~out.index.duplicated()].sort_index()


def _clean_start(h: pd.DataFrame) -> pd.DataFrame:
    """Only the part after the last jump that nobody traded (split or unit not adjusted)."""
    from tradinglib import data_quality as dq
    a, vol = h['Close'].to_numpy(float), h['Volume'].to_numpy(float)
    r = a[1:] / a[:-1]
    bad = [k for k in np.flatnonzero((r < dq._GAP_LO) | (r > dq._GAP_HI)) + 1 if not dq.is_real_move(a, vol, k)]
    return h.iloc[bad[-1]:] if bad else h


def _atr_pct(h: pd.DataFrame) -> pd.Series:
    prev = h['Close'].shift(1)
    tr = pd.concat([h['High'] - h['Low'], (h['High'] - prev).abs(), (h['Low'] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / ATR_BARS, min_periods=ATR_BARS).mean() / h['Close']


def load_panel(tickers, currencies: dict, db_path: str = 'database', currency: str = 'EUR',
               dividends: dict | None = None, rows: int = HISTORY_ROWS, workers: int = 2) -> dict:
    """Prices in *currency*, ATR share and (with *dividends*) payments of the tickers.

    *currencies*: quotation currency per ticker. *dividends*: per share, in the quotation
    unit, as :func:`depot_evolution.load_dividends` returns them; None = prices only.
    """
    from tradinglib import fx_history as fx
    tickers = list(dict.fromkeys(tickers))
    fxs = {c: fx.per_unit(c, currency, db_path) for c in {currencies.get(t) or currency for t in tickers}}

    def one(tk):
        try:
            h = _history(tk, db_path, rows)
        except Exception:
            logger.warning('history of %s not readable', tk, exc_info=True)
            return tk, None
        if len(h) < VOL_BARS:
            return tk, None
        h = _clean_start(h)
        cur = currencies.get(tk) or currency
        f = fxs.get(cur)
        if f is not None:
            factor = f.reindex(f.index.union(h.index)).ffill().reindex(h.index)
        else:
            factor = pd.Series(0.01 if cur in ('GBp', 'GBX') and currency == 'GBP' else 1.0, index=h.index)
        return tk, (h['Close'] * factor, h['Close'], _atr_pct(h))

    # more threads are slower: the work after the read holds the GIL
    with ThreadPoolExecutor(max_workers=workers) as ex:
        got = {tk: v for tk, v in ex.map(one, tickers) if v is not None}
    if not got:
        return {}
    close = pd.DataFrame({tk: v[0] for tk, v in got.items()}).sort_index()
    local = pd.DataFrame({tk: v[1] for tk, v in got.items()}).reindex(close.index)
    atr = pd.DataFrame({tk: v[2] for tk, v in got.items()}).reindex(close.index)
    alive = close.bfill().notna()
    # a holiday of one exchange on the last days (Xetra on 24 Dec) is no delisting: there the
    # last price carries on, as inside the history
    alive.iloc[-FILL_LIMIT:] |= close.ffill(limit=FILL_LIMIT).notna().iloc[-FILL_LIMIT:]
    close = close.ffill(limit=FILL_LIMIT).where(alive)
    local = local.ffill(limit=FILL_LIMIT).where(alive)
    panel = {'close': close, 'atr': atr.ffill(limit=FILL_LIMIT).where(alive),
             'first': {tk: close[tk].first_valid_index() for tk in close.columns}}
    panel['div'], panel['payouts'] = _dividends(dividends or {}, close, local, db_path)
    panel['has_dividends'] = dividends is not None
    return prepare(panel)


def _dividends(dividends: dict, close: pd.DataFrame, local: pd.DataFrame,
               db_path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(payments per share in the panel currency on the trading days, total payments per company).

    The ratio of the converted to the local price turns a payment into the panel currency,
    pence included. Payments above ``MAX_PAYMENT`` of the price are data errors."""
    arr = np.zeros(close.shape)
    ratio = (close / local).ffill()
    rat, loc = ratio.to_numpy(), local.to_numpy()
    cols = {tk: k for k, tk in enumerate(close.columns)}
    shares = de.load_shares(list(dividends), db_path)['shares'] if dividends else pd.Series(dtype=float)
    totals = {}
    for tk, d in dividends.items():
        k = cols.get(tk)
        if k is None or d is None or d.empty or ratio[tk].dropna().empty:
            continue
        r = ratio[tk].dropna()
        conv = r.reindex(r.index.union(d.index)).bfill().ffill().reindex(d.index)
        if tk in shares.index:
            totals[tk] = d * conv * shares[tk]
        pos = close.index.searchsorted(d.index)
        amount = d.to_numpy(dtype=float)
        keep = (pos > 0) & (pos < len(close.index))
        pos, amount = pos[keep], amount[keep]
        before, fx = loc[pos - 1, k], rat[pos, k]
        good = np.isfinite(before) & np.isfinite(fx) & (amount > 0) & (amount <= de.MAX_PAYMENT * before)
        np.add.at(arr[:, k], pos[good], amount[good] * fx[good])
    div = pd.DataFrame(arr, index=close.index, columns=close.columns)
    payouts = pd.DataFrame(totals).sort_index() if totals else pd.DataFrame()
    return div, payouts


def prepare(panel: dict) -> dict:
    """Adds the rolling figures every rule reads and the daily total return."""
    c = panel['close']
    lr = np.log(c).diff()
    prev = c.shift(1)
    tr = ((c + panel['div']) / prev - 1).where(prev.notna() & c.notna())
    panel.update({
        'ret': tr.where(tr.abs() <= MAX_DAY, 0.0),
        'slow': c.rolling(SLOW, min_periods=int(SLOW * 0.9)).mean(),
        'fast': c.rolling(FAST, min_periods=int(FAST * 0.9)).mean(),
        'high': c.rolling(HIGH_BARS, min_periods=int(HIGH_BARS * 0.8)).max(),
        'vol': lr.rolling(VOL_BARS, min_periods=int(VOL_BARS * 0.8)).std() * np.sqrt(252),
        'ttm': panel['div'].rolling(DIV_BARS, min_periods=1).sum(),
    })
    return panel


# ---------------------------------------------------------------------------
# rules (pure)
# ---------------------------------------------------------------------------

def signals(panel: dict, day) -> pd.DataFrame:
    """Figures per stock as of *day* (the last bar on or before it); kept in the panel,
    because every rule of a comparison asks for the same days."""
    memo = panel.setdefault('_signals', {})
    key = pd.Timestamp(day)
    if key not in memo:
        memo[key] = _signals(panel, key)
    return memo[key]


def _signals(panel: dict, day) -> pd.DataFrame:
    c = panel['close']
    i = int(c.index.searchsorted(pd.Timestamp(day), side='right')) - 1
    if i < MOM_BARS:
        return pd.DataFrame()
    row = lambda name: panel[name].iloc[i]
    price = c.iloc[i]
    ok = price.notna() & row('vol').notna()
    out = pd.DataFrame({
        'price': price,
        'mom': c.iloc[i - MOM_SKIP] / c.iloc[i - MOM_BARS] - 1,
        'from_high': price / row('high') - 1,
        'trend_ok': (price > row('slow')) & (row('fast') > row('slow')),
        'vol': row('vol'),
        'atr': row('atr'),
        'yield': row('ttm') / price,
    })
    cols = list(price.index[ok])
    if panel.get('has_dividends') and len(panel['payouts']) and cols:
        evo = de.weights(panel['payouts'], c.index[i], cols, panel['first'], nonpayers='zero')
        out['evo'] = evo.reindex(out.index)
    else:
        out['evo'] = np.nan
    out.attrs['day'] = c.index[i]
    return out[ok]


def score(sig: pd.DataFrame, style: str) -> pd.Series:
    """Higher is better; NaN = not eligible for *style*."""
    if sig.empty:
        return pd.Series(dtype=float)
    if style == 'cashflow':
        return sig['evo'].where(sig['evo'] > 0)
    if style == 'yield':
        return sig['yield'].where((sig['yield'] > 0) & (sig['yield'] <= MAX_YIELD))
    if style == 'momentum':
        return sig['mom']
    if style == 'trend':
        return sig['from_high'].where(sig['trend_ok'].astype(bool))
    if style == 'lowvol':
        return -sig['vol']
    raise ValueError(f'no price rule for {style!r}')


def allowed(sig: pd.DataFrame, max_atr: float | None) -> pd.Series:
    """Stocks within the ATR limit of a risk profile (None = all)."""
    if max_atr is None or sig.empty:
        return pd.Series(True, index=sig.index)
    return (sig['atr'] <= max_atr).fillna(False)


def select(sig: pd.DataFrame, style: str, meta: pd.DataFrame, per_sector: int,
           max_atr: float | None = None, shares: dict | None = None, taken=()) -> list[str]:
    """The best *per_sector* stocks of every sector, one listing per company.

    *meta*: ``sector`` and ``name`` per ticker (and ``currency`` for *shares*). ``mix`` fills
    the places of a sector by turns, best by cash flow first, then best by momentum.

    *shares* (``currency_mix``): the same number of places, but split over USD, EUR and the
    rest of the world in proportion; inside a region one sector after the other.

    *taken* (stocks kept from the depot, rows of *meta*) fill their places first; only the
    new tickers are returned."""
    if sig.empty:
        return []
    from tradinglib.asset_allocation_candidates import _company
    taken = [tk for tk in taken if tk in meta.index]
    idx = sig.index.union(pd.Index(taken))
    ok = allowed(sig, max_atr)
    sector = meta['sector'].reindex(idx).fillna('')
    company = meta['name'].reindex(idx).fillna('').map(_company)
    company = company.where(company != '', pd.Series(idx, index=idx))
    kept = {company[tk] for tk in taken}
    rules = ('cashflow', 'momentum') if style == 'mix' else (style,)
    ranked = [score(sig, r).where(ok).dropna().sort_values(ascending=False) for r in rules]
    ranked = [r[[tk not in taken and company[tk] not in kept for tk in r.index]] for r in ranked]
    if shares:
        import tradinglib.currency_mix as cm
        pools = [list(r.index) for r in ranked]
        sectors = {sector[tk] for pool in pools for tk in pool if sector[tk]}
        region = cm.region_of(meta['currency'].reindex(idx))
        return cm.pick(pools, region, sector, company, per_sector * len(sectors), shares, per_sector,
                       taken=taken)
    out = []
    for sec in sorted(s for s in sector.unique() if s):
        lists = [[tk for tk in r.index if sector[tk] == sec] for r in ranked]
        held = [tk for tk in taken if sector[tk] == sec]
        got, names, k = [], set(kept), len(held)
        if len(held) >= per_sector:
            continue
        per = per_sector - len(held)
        while len(got) < per and any(lists):
            lst = lists[k % len(lists)]
            while lst:
                tk = lst.pop(0)
                if company[tk] not in names:
                    got.append(tk)
                    names.add(company[tk])
                    break
            k += 1
        out += got
    return out


def weigh(names, sig: pd.DataFrame, rule: str = 'equal', cap: float = CAP,
          region: pd.Series | None = None, shares: dict | None = None,
          min_weight: float = 0.0) -> pd.Series:
    """Weights (sum 1) of *names*: equal, by share of dividends or by inverse volatility.

    ``evo`` gives a stock without dividends nothing as long as one of them pays. With
    *region* and *shares* every trading-currency region gets exactly its share.

    With *min_weight* a stock that would get less is left out (it is missing from the
    result) and the others are weighed again; the smallest one goes first, one at a time,
    because every removal lifts the rest."""
    names = list(names)
    w = _weights(names, sig, rule, cap, region, shares)
    while min_weight > 0 and len(w) > 1:
        small = w[(w > 0) & (w < min_weight - 1e-12)]
        if small.empty:
            break
        names.remove(small.idxmin())
        w = _weights(names, sig, rule, cap, region, shares)
    return w


def _weights(names: list, sig: pd.DataFrame, rule: str, cap: float,
             region: pd.Series | None, shares: dict | None) -> pd.Series:
    from tradinglib.depot_weighting import cap_weights
    if not names:
        return pd.Series(dtype=float)
    w = pd.Series(1.0, index=names)
    if rule == 'evo' and 'evo' in sig:
        e = sig['evo'].reindex(names).fillna(0.0)
        w = e if e.sum() > 0 else w
    elif rule == 'invvol':
        v = sig['vol'].reindex(names)
        w = (1 / v).replace([np.inf, -np.inf], np.nan).fillna(0.0)
        w = w if w.sum() > 0 else pd.Series(1.0, index=names)
    if shares and region is not None:
        import tradinglib.currency_mix as cm
        return cm.scale(w, region, shares, cap)
    return cap_weights(w, cap)


def order(amount: float, weights: pd.Series, price: pd.Series, fractional: bool = False) -> pd.DataFrame:
    """Amount, number of shares and value per stock for *amount*; ``rest`` stays as cash.

    Whole shares by default; a stock dearer than its amount gets none, one without a price NaN."""
    w = weights[weights > 0]
    p = price.reindex(w.index)
    target = amount * w
    shares = (target / p if fractional else np.floor(target / p)).where(p > 0)   # NaN: no price
    out = pd.DataFrame({'weight': w, 'target': target, 'price': p, 'shares': shares, 'value': shares * p})
    out.attrs['rest'] = float(amount - out['value'].sum())       # NaN values count as not invested
    return out


# ---------------------------------------------------------------------------
# backtest (pure)
# ---------------------------------------------------------------------------

def rebalance_days(index: pd.DatetimeIndex, years: int, rebalance: str = 'quarterly', end=None) -> list:
    """Last trading day of every quarter (or year) of the last *years* years, plus the last day."""
    end = pd.Timestamp(end) if end is not None else index[-1]
    start = end - pd.DateOffset(years=years)
    span = index[(index >= start - pd.DateOffset(days=40)) & (index <= end)]
    if not len(span):
        return []
    marks = pd.Series(span, index=span).resample(REBALANCE[rebalance]).last().dropna()
    days = [d for d in marks if d >= start - pd.DateOffset(days=40)]
    days = [d for d in days if d >= span[0]]
    if days and days[0] < start:
        days = days[1:] if len(days) > 1 and days[1] <= start else days
    if days and days[-1] < span[-1]:
        days.append(span[-1])
    return days


def backtest(panel: dict, meta: pd.DataFrame, style: str, weight: str = 'equal', per_sector: int = 3,
             years: int = 10, rebalance: str = 'quarterly', max_atr: float | None = None,
             cost: float = COST, end=None, shares: dict | None = None,
             min_weight: float = 0.0) -> tuple[pd.Series, float]:
    """(value of 1 over time, turnover per year) of a rule replayed point in time.

    *style* can also be ``BENCH`` (every stock, equal), ``BENCH_MIX`` (every stock, equal
    inside its currency region, scaled to *shares*) or ``EVO_MARKET`` (every stock by
    dividends). Between two dates the positions drift with their total return."""
    ret = panel['ret']
    region = None
    if shares:
        import tradinglib.currency_mix as cm
        region = cm.region_of(meta['currency'])
    days = rebalance_days(ret.index, years, rebalance, end)
    if len(days) < 2:
        return pd.Series(dtype=float), np.nan
    parts, value, held, moved = [], 1.0, pd.Series(dtype=float), 0.0
    for d, nxt in zip(days[:-1], days[1:]):
        sig = signals(panel, d)
        if style == BENCH:
            names = list(sig.index)
            w = pd.Series(1.0 / len(names), index=names) if names else pd.Series(dtype=float)
        elif style == BENCH_MIX:
            names = list(sig.index)
            w = cm.scale(pd.Series(1.0, index=names), region, shares) if names else pd.Series(dtype=float)
        elif style == EVO_MARKET:
            w = sig['evo'][sig['evo'] > 0] if 'evo' in sig else pd.Series(dtype=float)
            w = w / w.sum() if w.sum() > 0 else w
        else:
            w = weigh(select(sig, style, meta, per_sector, max_atr, shares), sig, weight,
                      region=region, shares=shares, min_weight=min_weight)
        if w.empty:
            parts.append(pd.Series(value, index=ret.loc[d:nxt].index[1:]))
            continue
        both = w.index.union(held.index)
        turn = float((w.reindex(both).fillna(0) - held.reindex(both).fillna(0)).abs().sum())
        moved += turn
        value *= 1 - turn * cost
        seg = ret.loc[d:nxt].iloc[1:][list(w.index)].fillna(0.0)
        if seg.empty:
            continue
        grow = (1 + seg).cumprod()
        path = (grow * w).sum(axis=1)
        parts.append(value * path)
        value *= float(path.iloc[-1])
        held = w * grow.iloc[-1]
        held = held / held.sum()
    if not parts:
        return pd.Series(dtype=float), np.nan
    curve = pd.concat([pd.Series(1.0, index=[days[0]])] + parts)
    span = (days[-1] - days[0]).days / 365.25
    return curve[~curve.index.duplicated()], moved / span if span > 0 else np.nan


def stats(curve: pd.Series, bench: pd.Series | None = None) -> dict:
    """Return a year, volatility, worst fall, best and worst calendar year, years ahead of *bench*."""
    if curve is None or len(curve) < 2:
        return {}
    r = curve.pct_change().dropna()
    span = (curve.index[-1] - curve.index[0]).days / 365.25
    years = yearly(curve)
    out = {'pa': (curve.iloc[-1] ** (1 / span) - 1) * 100 if span > 0 else np.nan,
           'vol': r.std() * np.sqrt(252) * 100, 'dd': ((curve / curve.cummax()).min() - 1) * 100,
           'best': years.max(), 'worst': years.min(), 'total': (curve.iloc[-1] - 1) * 100}
    if bench is not None and len(bench) > 1:
        b = yearly(bench).reindex(years.index)
        out['ahead'] = int((years > b).sum())
        out['years'] = int(b.notna().sum())
    return out


def yearly(curve: pd.Series) -> pd.Series:
    """Return per calendar year in percent (a started year counts from its first value)."""
    ends = curve.groupby(curve.index.year).last()
    starts = pd.Series([curve.iloc[0]] + list(ends.iloc[:-1]), index=ends.index)
    out = (ends / starts - 1) * 100
    if (curve.index.year == curve.index[0].year).sum() == 1:     # a start on 30 Dec is no year
        out = out.iloc[1:]
    return out


def compare(panel: dict, meta: pd.DataFrame, weight: str = 'equal', per_sector: int = 3, years: int = 10,
            rebalance: str = 'quarterly', max_atr: float | None = None,
            shares: dict | None = None, min_weight: float = 0.0) -> tuple[pd.DataFrame, dict]:
    """(stats per rule plus the references, curves); rules without dividends are left out
    when the panel has none. With *shares* the rules split by trading currency, and
    ``BENCH_MIX`` shows what the split alone did to all stocks. *min_weight* (smallest
    position, as a share of the stock part) applies to the rules, not to the references."""
    rows = [BENCH] + ([BENCH_MIX] if shares else []) + [EVO_MARKET] + list(REPLAYABLE)
    if not panel.get('has_dividends'):
        rows = [r for r in rows if r not in NEEDS_DIVIDENDS + (EVO_MARKET,)]
    refs = (BENCH, BENCH_MIX, EVO_MARKET)
    curves, turns = {}, {}
    for r in rows:
        curves[r], turns[r] = backtest(panel, meta, r, weight, per_sector, years, rebalance,
                                       None if r in refs else max_atr,
                                       shares=None if r in (BENCH, EVO_MARKET) else shares,
                                       min_weight=0.0 if r in refs else min_weight)
    bench = curves.get(BENCH)
    table = pd.DataFrame({r: {**stats(c, None if r == BENCH else bench), 'turnover': turns[r] * 100}
                          for r, c in curves.items() if len(c) > 1}).T
    return table, curves


# ---------------------------------------------------------------------------
# today's dividends from the master data (no history needed)
# ---------------------------------------------------------------------------

def payout_today(tickers, db_path: str = 'database', currency: str = 'EUR') -> pd.Series:
    """Yearly dividends of each company in *currency* (market value x yield), stocks only.

    The share of each in the sum is today's weight of the evolutionary rule, measured on
    the payment of the last twelve months instead of the five-year mean."""
    from tradinglib import portfolio_map as pm
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return pd.Series(dtype=float)
    df = sc._chunked('asset_info.db', db_path,
                     'SELECT ticker, quoteType, marketCap, dividendYield, currency FROM asset_info '
                     'WHERE ticker IN ({ph})', tickers)
    if df.empty:
        return pd.Series(dtype=float)
    df = df.drop_duplicates('ticker').set_index('ticker')
    df = df[df['quoteType'].fillna('EQUITY') == 'EQUITY']
    cap = pd.to_numeric(df['marketCap'], errors='coerce')
    dy = pd.to_numeric(df['dividendYield'], errors='coerce')
    dy = dy.where((dy > 0) & (dy <= MAX_YIELD * 100))
    fx: dict = {}
    factor = df['currency'].map(lambda c: pm._fx_factor(c, currency, fx))
    out = (cap * dy / 100 * factor).dropna()
    return out[out > 0]


# ---------------------------------------------------------------------------
# from the depot to the proposal (pure)
# ---------------------------------------------------------------------------

REB_ABS = 0.05      # act when a stock is 5 points of the stock part off its target ...
REB_REL = 0.25      # ... or a quarter of its own target weight (the "5/25 rule")
REB_ORDER = {'sell_all': 0, 'sell': 1, 'buy': 2, 'new': 3, 'hold': 4}


def buy_plan(now: pd.Series, weights: pd.Series, new_money: float, price: pd.Series | None = None,
             group: pd.Series | None = None, min_buy: float = 0.0) -> pd.DataFrame:
    """Invest *new_money* without selling anything: what to buy per stock.

    *now*: value per held stock; *weights*: target weights (sum 1) over held and new stocks.
    The target value of a stock is its weight of (held + new money). Only stocks below their
    target get money, in proportion to the gap; one above its target is kept as it is. With
    enough money the list reaches the weights exactly; with less, every gap closes by the
    same fraction. Whole shares where *price* is known (NaN without a price).

    With *group* (currency region per stock) the money first goes to the groups below their
    share, then inside a group to its stocks below their target: a region the depot already
    overfills gets nothing, even for a new stock of its own.

    With *min_buy* no purchase is smaller: the smallest one below it is dropped and its money
    goes to the other purchases of its group in proportion to their size (they end a little
    above their target), one at a time; money of a group with no purchase left stays unspent.

    Columns ``now``, ``weight``, ``target``, ``buy``, ``price``, ``shares``, ``value`` (bought),
    ``after`` and ``action`` (``new``, ``top_up``, ``keep``, ``none`` = listed, no money, ``small`` = new,
    but its purchase would stay below *min_buy*); ``attrs['rest']`` = money not spent,
    ``attrs['small']`` = stocks whose purchase was dropped by *min_buy*."""
    idx = now.index.union(weights.index)
    cur = now.reindex(idx).fillna(0.0).clip(lower=0).astype(float)
    w = weights.reindex(idx).fillna(0.0).clip(lower=0).astype(float)
    w = w / w.sum() if w.sum() > 0 else w
    money = max(float(new_money), 0.0)
    target = w * (cur.sum() + money)
    gap = (target - cur).clip(lower=0)
    buy = gap * (money / gap.sum()) if gap.sum() > 0 else w * money
    if group is not None and gap.sum() > 0:
        g = group.reindex(idx).fillna('')
        g_gap = (target.groupby(g).sum() - cur.groupby(g).sum()).clip(lower=0)
        if g_gap.sum() > 0:
            g_money = g_gap * (money / g_gap.sum())
            inner = gap.groupby(g).transform('sum')
            buy = (gap / inner.where(inner > 0) * g.map(g_money)).fillna(0.0)
    small = []
    if min_buy > 0:
        buy, small = _min_buys(buy, float(min_buy), group)
    p = price.reindex(idx) if price is not None else pd.Series(np.nan, index=idx)
    shares = np.floor(buy / p).where(p > 0)
    value = (shares * p).fillna(0.0)
    action = pd.Series('keep', index=idx)
    action[(cur <= 0) & (buy <= 0)] = 'none'
    action[(cur > 0) & (buy > 0)] = 'top_up'
    action[(cur <= 0) & (buy > 0)] = 'new'
    action[action.index.isin(small) & (cur <= 0)] = 'small'
    out = pd.DataFrame({'now': cur, 'weight': w, 'target': target, 'buy': buy, 'price': p, 'shares': shares,
                        'value': value, 'after': cur + value, 'action': action})
    out.attrs['rest'] = float(money - value.sum())
    out.attrs['small'] = list(small)
    return out


def _min_buys(buy: pd.Series, min_buy: float, group: pd.Series | None) -> tuple[pd.Series, list]:
    """*buy* without purchases below *min_buy*; the dropped tickers in order."""
    buy = buy.astype(float).copy()
    g = group.reindex(buy.index).fillna('') if group is not None else pd.Series('', index=buy.index)
    dropped = []
    for _ in range(len(buy)):
        low = buy[(buy > 1e-9) & (buy < min_buy - 1e-9)]
        if low.empty:
            break
        tk = low.idxmin()
        freed, buy[tk] = float(buy[tk]), 0.0
        dropped.append(tk)
        mates = buy.where((g == g[tk]) & (buy > 0), 0.0)
        if mates.sum() > 0:
            buy += mates * (freed / float(mates.sum()))
    return buy, dropped


def rebalance_plan(now: pd.Series, target: pd.Series, total: float | None = None) -> pd.DataFrame:
    """Value now, value at the target weight, difference and action per stock.

    *now*: value per held stock; *target*: weights of the proposal (sum 1); *total*: value of
    the stock part after the change, by default the value held now. A stock moves only when it
    is ``REB_ABS`` of the total or ``REB_REL`` of its target off; held stocks outside the
    proposal are sold, missing ones bought (``new``). Measured on the class split, checking
    rarely with a band cost no return against checking monthly and saved trades and tax."""
    now = now[now > 0].astype(float)
    target = target[target > 0].astype(float)
    total = float(now.sum() if total is None else total)
    idx = now.index.union(target.index)
    cur = now.reindex(idx).fillna(0.0)
    want = (target / target.sum() * total).reindex(idx).fillna(0.0) if target.sum() > 0 else cur * 0
    diff = want - cur
    off = (diff.abs() >= REB_ABS * total) | (diff.abs() >= REB_REL * want)
    action = pd.Series('hold', index=idx)
    action[off & (diff > 0)] = 'buy'
    action[off & (diff < 0)] = 'sell'
    action[(want <= 0) & (cur > 0)] = 'sell_all'
    action[(cur <= 0) & (want > 0)] = 'new'
    return pd.DataFrame({'now': cur, 'target': want, 'diff': diff, 'action': action})
