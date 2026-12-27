"""Backtest results after capital-gains tax -- trading strategies against holding an ETF.

A strategy that sells often pays tax every year; an ETF held for the whole period
pays once, at the end. The gap can decide whether trading was worth it, so every
backtest result can be shown after tax as well.

Rules (presets from ``withdrawal_simulation.TAX_REGIMES``):

* **Germany** (``de``, ``de_kist8``, ``de_kist9``): flat rate on the net gain of the
  calendar year, minus the saver's allowance. Two loss pots: a loss on a **stock**
  offsets only stock gains (Aktienverlusttopf); a loss on anything else (funds, ETFs,
  certificates) offsets every gain. Unused losses are carried into the next years
  without limit. Equity ETFs/funds are 30 % tax-free (Teilfreistellung), for gains and
  losses alike.
* **Spain** (``es``): progressive savings scale (base del ahorro), no allowance, one
  loss pot carried for **four** years. **Two-month rule** (art. 33.5 f LIRPF): a loss
  on a listed security does not count while the same security was bought within two
  months before or after the sale and is still held; it counts when that purchase is
  sold.
* ``off``: no tax.

Household (switches in the withdrawal simulator, :func:`setup_of`): a couple with a
portfolio owned in equal parts and assessed separately splits the gains -- each person
with the full scale and allowance. A portfolio owned by one person is taxed on that person
alone. Joint assessment (Zusammenveranlagung / tributación conjunta) puts the whole
household on one scale; in Germany it doubles the allowance, in Spain the savings scale is
NOT doubled (the 3,400 € joint reduction is used up by the general base -- pensions --
first and is not modelled).

Taxes fall due at the end of each year and leave the account. With a capital
figure the later gains shrink accordingly (``drag``): a strategy that has paid 2 %
of its capital in tax trades 2 % smaller from then on. Open positions at the end
are shown two ways: tax still deferred, or as if everything were sold on the last
day.

The ETF held for comparison pays tax once on the gain at the end (Germany: 30 % of it
tax-free, minus one year's allowance). Not modelled: the German advance lump sum
(Vorabpauschale -- a prepayment credited at the sale, so a timing effect only),
church-tax deduction details, withholding tax on dividends, fees, the Spanish offset
of net losses against up to 25 % of interest/dividends, and the share of a loss the
two-month rule defers when only part of the position was bought back (the whole loss
waits).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tradinglib import withdrawal_simulation as ws

REGIMES = ('de', 'de_kist8', 'de_kist9', 'es', 'off')
FUND_TYPES = {'ETF', 'MUTUALFUND'}
WASH_MONTHS = {'es': 2}        # two-month rule for listed securities
CARRY_YEARS = {'es': 4}        # losses expire after this many years (None = never)


def _german(regime: str) -> bool:
    return str(regime).startswith('de')


def setup(regime: str = 'de', persons: int = 1, shared: bool = True, joint: bool = False,
          brackets=None, allowance: float | None = None, exemption: float | None = None) -> dict:
    """Tax setup: regime, household and (optionally edited) brackets/allowance/exemption."""
    regime = ws._LEGACY_TAX.get(regime, regime)
    regime = regime if regime in REGIMES else 'de'
    r = ws.tax_regime(regime)
    return {'regime': regime, 'persons': max(int(persons), 1), 'shared': bool(shared),
            'joint': bool(joint), 'brackets': list(brackets) if brackets else r['brackets'],
            'allowance': float(r['allowance'] if allowance is None else allowance),
            'exemption': float(r['fund_exemption'] if exemption is None else exemption)}


def _as_setup(regime, persons: int = 1) -> dict:
    return dict(regime) if isinstance(regime, dict) else setup(regime, persons)


def _rules(regime, persons: int = 1) -> dict:
    s = _as_setup(regime, persons)
    units, allow = ws.tax_units(s['persons'], s['shared'], s['joint'])
    return {'brackets': s['brackets'], 'allowance': s['allowance'] * allow,
            'exemption': s['exemption'], 'persons': units, 'german': _german(s['regime']),
            'wash_months': WASH_MONTHS.get(s['regime'], 0),
            'carry_years': CARRY_YEARS.get(s['regime'])}


def _tax_on(base: float, rules: dict) -> float:
    """Tax on the taxable base of one year (after loss offset, before the allowance)."""
    left = max(base - rules['allowance'], 0.0)
    if left <= 0:
        return 0.0
    per_unit = left / rules['persons']
    return float(ws.progressive_tax(per_unit, rules['brackets'])) * rules['persons']


def _year_base(stock_gain: float, stock_loss: float, other: float, pots: dict, rules: dict,
               year: int | None = None) -> float:
    """Taxable base of one year; updates the carried loss pots in place.

    *stock_gain* >= 0, *stock_loss* <= 0 (stocks), *other* = net of everything else
    (already reduced by the fund exemption)."""
    if not rules['german']:
        # one pot; with a carry limit the losses are kept per year of origin, oldest used first
        vint = pots.get('vintages')
        if vint is None:
            vint = [[year if year is not None else 0, pots['other']]] if pots.get('other', 0.0) < 0 else []
            pots['vintages'] = vint
        lim = rules.get('carry_years')
        if lim and year is not None:
            vint[:] = [v for v in vint if year - v[0] <= lim]
        net = stock_gain + stock_loss + other
        if net > 0:
            for v in vint:
                use = min(net, -v[1])
                v[1] += use
                net -= use
                if net <= 0:
                    break
            vint[:] = [v for v in vint if v[1] < -1e-9]
        elif net < 0:
            vint.append([year if year is not None else 0, net])
        pots['other'] = float(sum(v[1] for v in vint))
        return max(net, 0.0)
    # stock pot: stock losses (this year and carried) only against stock gains
    stock = stock_gain + stock_loss + pots['stock']
    pots['stock'] = min(stock, 0.0)
    stock = max(stock, 0.0)
    # general pot: other losses (this year and carried) against everything
    gen = other + pots['other']
    total = stock + gen
    if gen < 0:
        pots['other'] = min(total, 0.0)
        return max(total, 0.0)
    pots['other'] = 0.0
    return total


def defer_wash_sales(trades: pd.DataFrame, months: int, open_buys: pd.DataFrame | None = None
                     ) -> tuple[pd.DataFrame, float]:
    """Spanish two-month rule on closed *trades* (``ticker``, ``buy_date``, ``sell_date``, ``gain``).

    A loss waits while another lot of the same ticker -- bought within *months* before or
    after the sale and still held at the sale -- is in the portfolio; it is added to the
    result of that lot when the lot is sold (chains included). Losses waiting on lots that
    are still open (*open_buys*: ``ticker``, ``buy_date``) are returned as the second value.
    Adds ``taxed`` (gain that counts in the year of the sale) and ``deferred`` (loss moved on).
    """
    d = trades.sort_values('sell_date', kind='stable').reset_index(drop=True)
    d['taxed'] = d['gain'].astype(float)
    d['deferred'] = 0.0
    if months <= 0 or d.empty or 'ticker' not in d or 'buy_date' not in d:
        return d, 0.0
    off = pd.DateOffset(months=int(months))
    buy = pd.to_datetime(d['buy_date'], errors='coerce')
    sell = d['sell_date']
    by_ticker = {tk: np.flatnonzero((d['ticker'] == tk).values) for tk in d['ticker'].unique()}
    open_by = {}
    if open_buys is not None and not open_buys.empty:
        ob = pd.to_datetime(open_buys['buy_date'], errors='coerce')
        for tk, b in zip(open_buys['ticker'], ob):
            if pd.notna(b):
                open_by.setdefault(tk, []).append(b)
    pending = np.zeros(len(d))
    to_open = 0.0
    gain = d['gain'].to_numpy(float)
    taxed = gain.copy()
    deferred = np.zeros(len(d))
    for i in range(len(d)):
        eff = gain[i] + pending[i]
        taxed[i] = eff
        if eff >= 0:
            continue
        s, tk = sell.iat[i], d['ticker'].iat[i]
        lo, hi = s - off, s + off
        j_next = None
        for j in by_ticker.get(tk, ()):
            if j != i and sell.iat[j] > s and pd.notna(buy.iat[j]) and lo <= buy.iat[j] <= hi:
                j_next = j          # sorted by sale: the first match is sold first
                break
        if j_next is not None:
            pending[j_next] += eff
        elif any(lo <= b <= hi for b in open_by.get(tk, ())):
            to_open += eff
        else:
            continue
        taxed[i] = 0.0
        deferred[i] = eff
    d['taxed'] = taxed
    d['deferred'] = deferred
    return d, float(to_open)


def _yearly(trades: pd.DataFrame, rules: dict, fund=None, open_buys=None) -> tuple[pd.DataFrame, float]:
    cols = ['year', 'gain', 'taxable', 'tax', 'net', 'carry_stock', 'carry_other', 'deferred', 'wash_n']
    if trades is None or trades.empty:
        return pd.DataFrame(columns=cols), 0.0
    d = trades.copy()
    d['sell_date'] = pd.to_datetime(d['sell_date'], errors='coerce')
    d['gain'] = pd.to_numeric(d['gain'], errors='coerce')
    d = d.dropna(subset=['sell_date', 'gain'])
    if d.empty:
        return pd.DataFrame(columns=cols), 0.0
    if callable(fund):
        d['fund'] = [bool(fund(r)) for r in d.itertuples(index=False)]
    elif 'fund' not in d:
        d['fund'] = False
    d, to_open = defer_wash_sales(d, rules['wash_months'], open_buys)
    pots = {'stock': 0.0, 'other': 0.0}
    rows = []
    for year in range(int(d['sell_date'].dt.year.min()), int(d['sell_date'].dt.year.max()) + 1):
        g = d[d['sell_date'].dt.year == year]
        st_ = g.loc[~g['fund'], 'taxed']
        other = float(g.loc[g['fund'], 'taxed'].sum()) * (1 - rules['exemption'])
        base = _year_base(float(st_[st_ > 0].sum()), float(st_[st_ < 0].sum()), other, pots, rules, year)
        tax = _tax_on(base, rules)
        gross = float(g['gain'].sum())
        rows.append({'year': year, 'gain': gross, 'taxable': base, 'tax': tax, 'net': gross - tax,
                     'carry_stock': pots['stock'], 'carry_other': pots['other'],
                     'deferred': float(g['deferred'].sum()), 'wash_n': int((g['deferred'] < 0).sum())})
    return pd.DataFrame(rows, columns=cols), to_open


def yearly(trades: pd.DataFrame, regime='de', persons: int = 1, fund=None,
           open_buys: pd.DataFrame | None = None) -> pd.DataFrame:
    """Tax per calendar year of the closed *trades*.

    *trades*: ``sell_date`` and ``gain`` (money, system currency); optional ``fund``
    (bool, ETF/fund instead of stock), or a callable *fund(row) -> bool*; ``ticker`` and
    ``buy_date`` for the Spanish two-month rule. *regime*: name or :func:`setup` dict.
    Returns year, gain (gross), taxable, tax, net, carry_stock, carry_other, deferred
    (losses of the year moved on by the two-month rule, chains counted at every step) and
    wash_n (number of such sales).
    """
    return _yearly(trades, _rules(regime, persons), fund, open_buys)[0]


def summary(closed: pd.DataFrame, open_gain: float = 0.0, regime='de', persons: int = 1,
            capital: float | None = None, fund=None, open_fund: bool = False,
            open_buys: pd.DataFrame | None = None) -> dict:
    """Gross, tax and net of a backtest.

    *closed*: see :func:`yearly`. *open_gain*: unrealised gain of the positions still
    held at the end (*open_buys*: their ticker and buy_date, for the two-month rule).
    *capital*: start capital -- with it the tax drag on later years is included
    (``net_drag``); without it the taxes are simply subtracted.
    Returns gross, tax, net, net_drag, rate (tax / gross), open_gain, open_tax
    (tax if the open positions were sold on the last day, after the carried losses,
    the losses waiting on them and the allowance left in the last year),
    net_liquidated, deferred_open, years.
    """
    rules = _rules(regime, persons)
    y, to_open = _yearly(closed, rules, fund, open_buys)
    gross = float(y['gain'].sum()) if not y.empty else 0.0
    tax = float(y['tax'].sum()) if not y.empty else 0.0
    net = gross - tax
    # drag: taxes paid at the end of a year shrink everything earned afterwards
    net_drag = net
    if capital and capital > 0 and not y.empty:
        scale, equity, total = 1.0, float(capital), 0.0
        for r in y.itertuples(index=False):
            earned = r.gain * scale
            paid = r.tax * scale
            equity += earned - paid
            total += earned - paid
            if equity > 0 and paid > 0:
                scale *= max(1 - paid / (equity + paid), 0.0)
        net_drag = total
    # open positions: sold on the last day, in the last year with what is left
    open_tax = 0.0
    if open_gain or to_open:
        last = int(y['year'].iloc[-1]) if not y.empty else None
        pots = {'stock': float(y['carry_stock'].iloc[-1]) if not y.empty else 0.0,
                'other': float(y['carry_other'].iloc[-1]) if not y.empty else 0.0}
        used = float(y['taxable'].iloc[-1]) if not y.empty else 0.0
        g = float(open_gain or 0.0) + to_open
        if open_fund:
            base = _year_base(0.0, 0.0, g * (1 - rules['exemption']), pots, rules, last)
        else:
            base = _year_base(max(g, 0.0), min(g, 0.0), 0.0, pots, rules, last)
        open_tax = max(_tax_on(used + base, rules) - _tax_on(used, rules), 0.0)
    return {'gross': gross, 'tax': tax, 'net': net, 'net_drag': net_drag,
            'rate': tax / gross if gross > 0 else 0.0, 'open_gain': float(open_gain or 0.0),
            'open_tax': open_tax, 'net_liquidated': net_drag + float(open_gain or 0.0) - open_tax,
            'deferred_open': to_open, 'years': y}


def hold_after_tax(gain: float, regime='de', persons: int = 1, fund: bool = True) -> float:
    """Gain of a position held for the whole period, after the tax at the sale at the end.

    An equity ETF (*fund*) is 30 % tax-free in Germany. One year's allowance applies."""
    if not gain or gain <= 0:
        return float(gain or 0.0)
    rules = _rules(regime, persons)
    pots = {'stock': 0.0, 'other': 0.0}
    if fund:
        base = _year_base(0.0, 0.0, gain * (1 - rules['exemption']), pots, rules)
    else:
        base = _year_base(gain, 0.0, 0.0, pots, rules)
    return float(gain) - _tax_on(base, rules)


def _open_mask(df: pd.DataFrame) -> pd.Series:
    if 'sellVolume' in df:
        return pd.to_numeric(df['sellVolume'], errors='coerce').fillna(0) <= 0
    if 'sellDate' in df:
        return df['sellDate'].isna()
    return pd.Series(False, index=df.index)


def backtest_trades(df: pd.DataFrame, fund_tickers=()) -> tuple[pd.DataFrame, float]:
    """(closed trades for :func:`summary`, unrealised gain of open positions) from a
    simulator trade frame (``sellDate``, ``gain``, ``sellVolume`` empty or 0 = still open)."""
    cols = ['sell_date', 'gain', 'fund', 'ticker', 'buy_date']
    if df is None or df.empty or 'gain' not in df:
        return pd.DataFrame(columns=cols), 0.0
    is_open = _open_mask(df)
    funds = set(fund_tickers or ())
    closed = df.loc[~is_open]
    tick = closed['ticker'] if 'ticker' in closed else pd.Series(None, index=closed.index, dtype=object)
    out = pd.DataFrame({'sell_date': pd.to_datetime(closed.get('sellDate'), errors='coerce'),
                        'gain': pd.to_numeric(closed['gain'], errors='coerce'),
                        'fund': tick.isin(funds),
                        'ticker': tick,
                        'buy_date': pd.to_datetime(closed.get('buyDate'), errors='coerce')})
    open_gain = float(pd.to_numeric(df.loc[is_open, 'gain'], errors='coerce').fillna(0).sum())
    return out.reset_index(drop=True), open_gain


def open_lots(df: pd.DataFrame) -> pd.DataFrame:
    """Ticker and buy date of the positions still open at the end (for the two-month rule)."""
    if df is None or df.empty or 'ticker' not in df or 'buyDate' not in df:
        return pd.DataFrame(columns=['ticker', 'buy_date'])
    o = df.loc[_open_mask(df)]
    return pd.DataFrame({'ticker': o['ticker'].values,
                         'buy_date': pd.to_datetime(o['buyDate'], errors='coerce').values})


def backtest_summary(df: pd.DataFrame, tax_setup, capital: float | None = None,
                     fund_tickers=()) -> dict:
    """:func:`summary` straight from a simulator trade frame."""
    closed, open_gain = backtest_trades(df, fund_tickers)
    return summary(closed, open_gain, tax_setup, capital=capital, open_buys=open_lots(df))


def fund_tickers(tickers, db_path: str = 'database') -> set:
    """Tickers whose ``asset_info.quoteType`` is ETF or fund (read-only; empty on error)."""
    tickers = [str(x) for x in set(list(tickers) if tickers is not None else []) if x]
    if not tickers:
        return set()
    try:
        import sqlite3
        from pathlib import Path
        from tradinglib.tools import Tools
        p = Tools().get_path(path=db_path, file_name='asset_info.db')
        if not Path(p).exists():
            return set()
        con = sqlite3.connect(f'{Path(p).resolve().as_uri()}?mode=ro', uri=True)
        try:
            out = set()
            for i in range(0, len(tickers), 500):
                part = tickers[i:i + 500]
                q = ('SELECT ticker, quoteType FROM asset_info WHERE ticker IN ('
                     + ','.join('?' * len(part)) + ')')
                out |= {tk for tk, qt in con.execute(q, part)
                        if str(qt or '').upper() in FUND_TYPES}
            return out
        finally:
            con.close()
    except Exception:
        return set()


HOUSEHOLD_KEY = 'wd_tax_household'   # {'shared': bool, 'joint': bool}


def setup_of(username: str | None) -> dict:
    """Tax setup the user keeps in the withdrawal simulator, else Germany for one person.

    Regime: the simulator's current choice (``wd_settings['tax']``), else the older
    ``wd_tax`` entry. Brackets edited there (``wd_tax_brackets``), allowance and fund
    exemption (``wd_settings``), household single/couple (``wd_settings['hh']``) and the
    switches shared portfolio / joint assessment (:data:`HOUSEHOLD_KEY`).
    """
    try:
        from tradinglib.system_config import SystemConfig
        sc = SystemConfig(username=username or 'admin')
        settings = sc.get_value('wd_settings', None) or {}
        settings = settings if isinstance(settings, dict) else {}
        legacy = sc.get_value('wd_tax', None) or {}
        legacy = legacy if isinstance(legacy, dict) else {}
        key = settings.get('tax') or legacy.get('regime') or 'de'
        key = ws._LEGACY_TAX.get(key, key)
        if key not in REGIMES:
            key = 'de'
        brackets = None
        saved_br = sc.get_value('wd_tax_brackets', None) or {}
        if isinstance(saved_br, dict) and saved_br.get(key):
            brackets = [((float(u) if u is not None else ws.INF), float(r) / 100.0)
                        for u, r in saved_br[key] if r is not None]
        allowance = settings.get(f'tax_allow_{key}')
        fex = settings.get(f'tax_fex_{key}')
        hh = sc.get_value(HOUSEHOLD_KEY, None) or {}
        hh = hh if isinstance(hh, dict) else {}
        return setup(key, 2 if settings.get('hh') == 'couple' else 1,
                     shared=bool(hh.get('shared', True)), joint=bool(hh.get('joint', False)),
                     brackets=brackets,
                     allowance=float(allowance) if isinstance(allowance, (int, float)) else None,
                     exemption=float(fex) / 100.0 if isinstance(fex, (int, float)) else None)
    except Exception:
        return setup('de')


def regime_of(username: str | None) -> str:
    """Name of the user's tax regime (see :func:`setup_of`)."""
    return setup_of(username)['regime']


def household_key(tax_setup: dict) -> str:
    """'single' | 'joint' | 'shared' (separate, equal parts) | 'owner' (separate, one owner)."""
    s = _as_setup(tax_setup)
    if s['persons'] < 2:
        return 'single'
    if s['joint']:
        return 'joint'
    return 'shared' if s['shared'] else 'owner'


def rate_label(regime) -> float:
    """Top rate of the regime (for captions)."""
    return float(np.max([r for _, r in _as_setup(regime)['brackets']]))
