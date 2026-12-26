"""Candidates for the three parts of the asset allocation, from the stored master data.

**Stocks** are ranked by three equal parts, each 0..100 and higher is better:

* ``valuation``: expected P/E, EV/EBITDA and price-to-book against the same sector
  (``sector_compare.valuation``, turned round so that cheap is high)
* ``profit``: return on equity, return on assets and operating margin against the same
  sector (financials without the margin)
* ``dividend``: yield against all stocks of the selection

A stock is only listed when it pays a dividend it earns (``payout``), has no red flag of
the quality score, and is not among the weakest in any of the three parts (``MIN_PART``):
an average would let a very high yield hide a weak company.

The list is cut twice: ``per_sector`` and ``count``. ``min_home`` reserves a share of it for
stocks quoted in the user's own currency, because a worldwide ranking is dominated by the
many US members. The score itself is not touched by it.

``region_mix`` with ``regions`` (:mod:`currency_mix`) puts a share on USD, EUR and the rest of
the world instead: the places of the list and the weights follow these shares, ``min_home``
is then not used.

``keep_depot`` keeps the stocks of the depot: they take their places in the list (sector, region,
company) and the rule only fills the places left; nothing is sold (see ``stock_styles.buy_plan``).

``balanced`` (2 or 3) replaces these three limits by the same number of stocks from every
sector. Measured 2016-2026 with random baskets spread evenly over eleven sectors: 22 stocks
moved by 15.5 % a year, 33 by 15.1 %, 50 by 14.9 %; below two per sector everything hangs on
one company, above three the gain is small and some sectors run out of candidates.

``style`` picks the rule of the stock list: ``quality`` is the ranking above, the others come
from :mod:`stock_styles` (cash flow, momentum, trend, ...) and need prices only, so they can be
replayed. ``amount`` splits a sum over the three parts and the listed stocks; no stock gets
less than ``min_position`` of it (smaller ones are left out, see ``min_weight``); ``profile_cut``
leaves out stocks whose ATR is above the limit of the user's risk profile.

``price_state`` adds how far the price has run or fallen. It warns and never filters: a stock
that has doubled or dropped by 40 % lost another 30 % within a year 1.5 to 2 times as often as
the average one, but did not earn less on average (measured 2015-2025, today's members only).

**Bonds and commodities** have no valuation, profit or (for commodities) income to rank.
Within each kind of fund the cheap and heavily traded one comes first.

All of this is a filter on today's figures. It has not been measured as a strategy -- the
history of these figures only starts in 08/2026 -- and says nothing about future returns.
All access is read-only. No Streamlit here.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import tradinglib.asset_allocation as al
import tradinglib.sector_compare as sc

logger = logging.getLogger(__name__)

CONFIG_KEY = 'asset_allocation_candidates'
DEFAULT_INDICES = ('^GDAXI', '^MDAXI', '^STOXX50E', '^FCHI', '^SSMI', '^FTSE', '^SPX')
DEFAULTS = {'indices': list(DEFAULT_INDICES), 'min_cap': 5.0, 'min_yield': 2.0,
            'max_payout': 80.0, 'per_sector': 3, 'count': 20, 'min_home': 50, 'balanced': 0,
            'style': 'quality', 'amount': 0.0, 'profile_cut': True,
            'region_mix': False, 'regions': None, 'keep_depot': False, 'min_position': 500.0}
LIMITS = {'min_cap': (0, 500), 'min_yield': (0, 10), 'max_payout': (20, 150),
          'per_sector': (1, 20), 'count': (5, 60), 'min_home': (0, 100),
          'min_position': (0, 1_000_000)}
AMOUNT_MAX = 100_000_000
BALANCED = (0, 2, 3)             # stocks per sector; 0 = list by points
PARTS = ('valuation', 'profit', 'dividend')
MIN_PART = 33.0                  # none of the three parts below this
MAX_YIELD = 12.0                 # above: special payment, collapsed price or wrong figure
REAL_ESTATE = 'Real Estate'      # pays out of cash flow; profit after depreciation says little
INDEBTED = ('Utilities', REAL_ESTATE)   # high debt is normal there and says nothing about one company
BAD_FLAGS = ('leverage', 'interest', 'cash_burn', 'losses')
TURNOVER_BARS = 60
HOT = 100.0                      # percent in 12 months: 'run hot'
FALLEN = -40.0                   # percent from the 12-month high: 'fallen hard'
MIN_TURNOVER = 50_000            # average traded value per day of a fund

_EXTRA = ('returnOnEquity', 'returnOnAssets', 'operatingMargins', 'dividendYield', 'payoutRatio',
          'fiveYearAvgDividendYield')
_LEVERED = re.compile(r'leverage|inverse|\bshort\b(?!.{0,3}(dur|term|mat))|\b[-+]?[2345]x\b|\bdaily\b(?! hedged)|'
                      r'incomeshares|option|\byield etp\b|market neutral', re.I)
# kind of fund -> pattern; the first match counts
BOND_KINDS = (
    ('money', r'overnight|overnig|money mark|geldmarkt|€str|\b0-1 ?(y|yr)?\b|0-6 ?m|1m - 1y'),
    ('fixed_term', r'ibonds|bulletshares|fixed maturity|target maturity|\bterm\b.*20\d\d|20\d\d.*\bterm\b'),
    ('inflation', r'inflation|\btips\b|linked'),
    ('risky', r'high yield|emerging|\bem\b|crossover|fallen|china|india|brazil|coco|\bat1\b|cat bond|convertible|clo\b|'
              r'spread widening|italy|btp|asia|hybrid|subordinated|private|local'),
    ('corporate', r'corp|credit'),
    ('government', r'gov|treasur|bund|gilt|staatsanleihe|germany|eurozone'),
    ('aggregate', r'aggregate'),
)
COMMODITY_KINDS = (
    ('gold', r'(?<!silver )\bgold\b(?!.*silver)|xetra-gold'),
    ('broad', r'\bcommodit|rohstoff'),
)
# funds worth a look for the safe part; the risky and fixed-term ones move or end on their own
SAFE_KINDS = {'bonds': ('money', 'government', 'aggregate', 'corporate', 'inflation'),
              'commodities': ('gold', 'broad')}
PER_KIND = 3


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def clean(values: dict | None) -> dict:
    out = {**DEFAULTS, 'indices': list(DEFAULT_INDICES)}
    values = values if isinstance(values, dict) else {}
    if isinstance(values.get('indices'), (list, tuple)) and values['indices']:
        out['indices'] = [str(x) for x in values['indices']]
    for key, (lo, hi) in LIMITS.items():
        try:
            v = min(max(float(values[key]), lo), hi)
        except (KeyError, TypeError, ValueError):
            continue
        out[key] = int(v) if isinstance(DEFAULTS[key], int) else v
    if values.get('balanced') in BALANCED:
        out['balanced'] = int(values['balanced'])
    from tradinglib.stock_styles import STYLES
    if values.get('style') in STYLES:
        out['style'] = values['style']
    try:
        out['amount'] = min(max(float(values['amount']), 0.0), float(AMOUNT_MAX))
    except (KeyError, TypeError, ValueError):
        pass
    if 'profile_cut' in values:
        out['profile_cut'] = bool(values['profile_cut'])
    import tradinglib.currency_mix as cm
    out['regions'] = cm.clean(values.get('regions')) or dict(cm.DEFAULT_SHARES)
    out['region_mix'] = bool(values.get('region_mix', False))
    out['keep_depot'] = bool(values.get('keep_depot', False))
    return out


def shares(opt: dict) -> dict | None:
    """The currency shares of *opt* when the split is switched on, else None."""
    return opt['regions'] if opt.get('region_mix') and opt.get('regions') else None


def idle_fields(opt: dict) -> dict:
    """Settings that do nothing with *opt*, mapped to the reason (``amount``, ``style``,
    ``balanced``, ``regions``). The smallest position needs an amount; dividend and payout
    limits only filter the quality list; length, sector limit and home share only shape the
    list by points; the home share also gives way to the currency split."""
    out = {} if opt.get('amount', 0) > 0 else {'min_position': 'amount'}
    if opt.get('style', 'quality') != 'quality':
        for key in ('min_yield', 'max_payout', 'per_sector', 'count', 'min_home'):
            out[key] = 'style'
        return out
    if opt.get('balanced'):
        for key in ('per_sector', 'count', 'min_home'):
            out[key] = 'balanced'
        return out
    if shares(opt):
        out['min_home'] = 'regions'
    return out


def min_weight(opt: dict, base: float) -> float:
    """Smallest weight of one stock: ``min_position`` against *base* (the money of the stock
    part); 0 without an amount or without a minimum."""
    if opt.get('amount', 0) <= 0 or opt.get('min_position', 0) <= 0 or base <= 0:
        return 0.0
    return float(opt['min_position']) / float(base)


def settings(username: str) -> dict:
    try:
        from tradinglib.system_config import SystemConfig
        return clean(SystemConfig(username=username).get_value(CONFIG_KEY, None))
    except Exception:
        logger.debug('asset_allocation_candidates: no stored settings', exc_info=True)
        return clean(None)


def save_settings(username: str, values: dict) -> None:
    from tradinglib.system_config import SystemConfig
    SystemConfig(username=username).set_value(CONFIG_KEY, clean(values))


# ---------------------------------------------------------------------------
# stocks
# ---------------------------------------------------------------------------

def load_stocks(indices, db_path: str = 'database', currency: str = 'EUR') -> pd.DataFrame:
    """Figures per stock of the indices, index = ticker; ``market_cap`` in billions of *currency*."""
    from tradinglib import portfolio_map as pm
    from tradinglib.utils import DataUtils
    tickers = sc.members(indices, db_path)
    df = sc._info(tickers, db_path) if tickers else pd.DataFrame()
    if df.empty:
        return df
    have = set(sc._read('asset_info.db', db_path, 'PRAGMA table_info(asset_info)').get('name', []))
    cols = ', '.join(c if c in have else f'NULL AS {c}' for c in _EXTRA)
    extra = sc._chunked('asset_info.db', db_path,
                        f'SELECT ticker, {cols} FROM asset_info WHERE ticker IN ({{ph}})',
                        list(df.index)).drop_duplicates('ticker').set_index('ticker')
    for c in _EXTRA:
        df[c] = pd.to_numeric(extra[c], errors='coerce').replace([np.inf, -np.inf], np.nan).reindex(df.index)
    # Yahoo divides a price in one currency by a book value in another
    major = df['currency'].map(lambda c: DataUtils.normalize_currency(c)[0])
    df.loc[df['report_ccy'].fillna('').ne('') & (major != df['report_ccy']), ['ev_ebitda', 'pb']] = np.nan
    fx: dict = {}
    df['market_cap'] = df['market_cap'] * df['currency'].map(lambda c: pm._fx_factor(c, currency, fx)) / 1e9
    dead = inactive(db_path)
    return df[~df.index.isin(dead)]


def inactive(db_path: str = 'database') -> set[str]:
    """Tickers marked as delisted, renamed or without data."""
    return set(sc._read('asset_info.db', db_path, 'SELECT ticker FROM asset_status').get('ticker', []))


def rate(df: pd.DataFrame) -> pd.DataFrame:
    """Add ``valuation``, ``profit``, ``dividend`` (0..100, higher is better) and ``score``."""
    df = df.copy()
    for part in PARTS:
        df[part] = np.nan
    for sector, g in df.groupby('sector'):
        g = g.assign(member=True)
        df.loc[g.index, 'valuation'] = 100 - sc.valuation(g, sector)
        # a return on equity says nothing once the equity is gone or almost gone
        roe = g['returnOnEquity'].where(g['returnOnEquity'].abs() <= 1.0)
        figs = [roe, g['returnOnAssets']] + ([] if sector == sc.FINANCIAL else [g['operatingMargins']])
        r = pd.concat([sc.percentile(x, x) for x in figs], axis=1)
        df.loc[g.index, 'profit'] = r.mean(axis=1).where(r.notna().sum(axis=1) >= 2)
    paying = df['dividendYield'].where(df['dividendYield'].between(0, MAX_YIELD))
    df['dividend'] = sc.percentile(paying, paying)
    df['score'] = df[list(PARTS)].mean(axis=1, skipna=False)
    return df


def reasons(df: pd.DataFrame, opt: dict) -> pd.Series:
    """Why a rated stock is not listed ('' = candidate); the first reason counts.

    A balanced list ignores the debt flag in the sectors ``INDEBTED``: with it hardly any
    utility or property company would be left.
    """
    dy, payout = df['dividendYield'], df['payoutRatio'] * 100
    estate = df['sector'] == REAL_ESTATE
    flags = df['flags'].fillna('')
    if opt.get('balanced'):
        flags = flags.mask(df['sector'].isin(INDEBTED), flags.str.replace('leverage', ''))
    checks = [
        ('size', ~(df['market_cap'] >= opt['min_cap'])),
        ('implausible', dy > MAX_YIELD),
        ('yield', ~(dy >= opt['min_yield'])),
        # 0 next to a paid dividend means: not known
        ('payout', ~estate & ~(payout.gt(0) & payout.le(opt['max_payout']))),
        ('flags', flags.map(lambda f: any(b in f for b in BAD_FLAGS))),
        ('incomplete', df['score'].isna()),
        ('weak_part', df[list(PARTS)].min(axis=1) < MIN_PART),
    ]
    out = pd.Series('', index=df.index)
    for name, hit in checks:
        out[(out == '') & hit] = name
    return out


def _company(name: str) -> str:
    """Company without share class and legal form, so that two listings count once."""
    s = re.sub(r'[^\w ]', ' ', str(name or '').lower())
    s = re.sub(r'\b(inc|corp|corporation|plc|ag|se|sa|nv|ltd|limited|company|co|group|holdings?|the|class [a-z]|'
               r'aktiengesellschaft|kgaa|vz|vorzugsaktien|s a|n v)\b', ' ', s)
    return ' '.join(s.split())


def is_home(currencies: pd.Series, currency: str) -> pd.Series:
    """Quoted in *currency*; pence count as pounds."""
    from tradinglib.utils import DataUtils
    return currencies.map(lambda c: DataUtils.normalize_currency(c)[0] == currency).astype(bool)


def held_meta(tickers, db_path: str = 'database') -> pd.DataFrame:
    """``name``, ``sector``, ``industry``, ``currency`` of held stocks from the master data
    (index = ticker, every ticker of *tickers*; unknown fields empty)."""
    tickers = list(dict.fromkeys(tickers))
    df = sc._chunked('asset_info.db', db_path,
                     'SELECT ticker, COALESCE(longName, shortName) AS name, sector, industry, currency '
                     'FROM asset_info WHERE ticker IN ({ph})', sorted(tickers)) if tickers else pd.DataFrame()
    cols = ['name', 'sector', 'industry', 'currency']
    df = (df.drop_duplicates('ticker').set_index('ticker') if not df.empty
          else pd.DataFrame(columns=cols, index=pd.Index([], name='ticker')))
    return df.reindex(tickers)[cols].fillna('')


def _held_frame(held: pd.DataFrame | None, ok: pd.DataFrame) -> pd.DataFrame:
    """Held stocks with the columns the list needs; figures of *ok* win."""
    cols = ['name', 'sector', 'industry', 'currency']
    if held is None or held.empty:
        return pd.DataFrame(columns=cols)
    out = held.reindex(columns=cols).fillna('').copy()
    known = out.index.intersection(ok.index)
    out.loc[known, cols] = ok.loc[known, cols].fillna('').to_numpy()
    return out


def pick_stocks(rated: pd.DataFrame, opt: dict, currency: str = 'EUR',
                held: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.Series, dict]:
    """(candidates best first, left-out stocks per reason, what cut the list).

    First the best stocks in *currency* fill the share ``min_home``, then the best of all
    the rest; the limit per sector counts both. The third value counts the stocks that pass
    every filter and are still not listed: ``sector`` (its places are taken), ``length``
    (list full) and ``double`` (another listing of the same company is in), plus ``home``
    (listed stocks in *currency*) and ``wanted`` (how many ``min_home`` asks for).

    With ``balanced`` the list is made by :func:`_pick_balanced` and ordered by sector. With
    currency shares (:func:`shares`) each region first fills its places, ``min_home`` is unused.

    *held* (``held_meta``: stocks kept from the depot) take their places first; they count
    against ``count``, the sector limit, the company and their currency region. Only the new
    stocks are returned.
    """
    if rated.empty:
        return rated, pd.Series(dtype=int), {}
    if opt.get('balanced'):
        return _pick_balanced(rated, opt, held)
    why = reasons(rated, opt)
    ok = rated[why == ''].sort_values('score', ascending=False)
    keep = _held_frame(held, rated)
    ok = ok.drop(index=ok.index.intersection(keep.index))
    home, company = is_home(ok['currency'], currency), ok['name'].map(_company)
    kept_company = keep['name'].map(_company)
    wanted = int(np.ceil(opt['count'] * opt['min_home'] / 100))
    held_home = int(is_home(keep['currency'], currency).sum()) if len(keep) else 0
    stages = [(ok.index[home], max(wanted - held_home, 0)), (ok.index, None)]   # (tickers, places of this stage)
    mix = shares(opt)
    if mix:
        import tradinglib.currency_mix as cm
        region = cm.region_of(ok['currency'])
        q = cm.quotas(opt['count'], mix)
        for r in cm.region_of(keep['currency']):
            q[r] = max(q[r] - 1, 0)
        scarce = sorted((r for r in cm.REGIONS if q[r]), key=lambda r: (region == r).sum() / q[r])
        stages = [(ok.index[region == r], q[r]) for r in scarce]   # the scarcest region chooses first
        stages.append((ok.index[region.map(lambda r: mix.get(r, 0) > 0).astype(bool)], None))
        wanted = 0
    taken, names, places = [], set(kept_company), {}
    for sec in keep['sector']:
        places[sec] = places.get(sec, 0) + 1
    start = len(keep)
    for tickers, size in stages:
        free = max(opt['count'] - start, 0)
        if size is None:
            limit = free
        elif mix:
            limit = len(taken) + size           # a region may need places the depot took elsewhere
        else:
            limit = min(len(taken) + size, free)
        for tk in tickers:
            if len(taken) >= limit:
                break
            sector = ok.at[tk, 'sector']
            if tk in taken or company[tk] in names or places.get(sector, 0) >= opt['per_sector']:
                continue
            taken.append(tk)
            names.add(company[tk])
            places[sector] = places.get(sector, 0) + 1
    cut = {'sector': 0, 'length': 0, 'double': 0, 'home': int(home[taken].sum()), 'wanted': wanted}
    for tk in ok.index.difference(taken):
        full = places.get(ok.at[tk, 'sector'], 0) >= opt['per_sector']
        cut['double' if company[tk] in names else 'sector' if full else 'length'] += 1
    return _listed(ok, taken), why[why != ''].value_counts(), cut


def _listed(ok: pd.DataFrame, taken: list) -> pd.DataFrame:
    ok = ok[ok.index.isin(taken)].copy()
    # a yield far above its own average usually means that the price has dropped
    ok['yield_jump'] = ok['dividendYield'] > 1.5 * ok['fiveYearAvgDividendYield']
    return ok


def _pick_balanced(rated: pd.DataFrame, opt: dict,
                   held: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.Series, dict]:
    """The same number of stocks from every sector, as far as there are candidates.

    Within a sector the first place goes to the best stock outside the most frequent trading
    currency, the others to the best that are left. Each stock comes from another industry;
    an industry repeats only when the sector offers nothing else. ``short`` in the third value
    names the sectors with too few stocks, ``abroad`` counts those outside the ``main`` currency.

    With currency shares (:func:`shares`) the places (``balanced`` x sectors) are split over
    the regions first; inside a region the sectors take turns, best sector first.

    *held* stocks fill their sector places (and region places) first; only new ones are returned.
    """
    from tradinglib.utils import DataUtils
    size = opt['balanced']
    why = reasons(rated, opt)
    passed = rated[(why == '') & rated['sector'].fillna('').ne('')].sort_values('score', ascending=False)
    ok = passed[~passed['name'].map(_company).duplicated()]
    keep = _held_frame(held, rated)
    kept_company = set(keep['name'].map(_company))
    ok = ok[~ok.index.isin(keep.index) & ~ok['name'].map(_company).isin(kept_company)]
    major = rated['currency'].map(lambda c: DataUtils.normalize_currency(c)[0])
    main = major.mode().iloc[0]
    taken, short = [], {}
    mix = shares(opt)
    if mix:
        import tradinglib.currency_mix as cm
        sectors = sorted(x for x in rated['sector'].dropna().unique() if x)
        both = pd.concat([keep[['name', 'sector', 'industry', 'currency']],
                          ok[['name', 'sector', 'industry', 'currency']]])
        taken = cm.pick([list(ok.index)], cm.region_of(both['currency']), both['sector'],
                        both['name'].map(_company), size * len(sectors), mix, size,
                        both['industry'].fillna(''), taken=list(keep.index))
        got = pd.concat([ok.loc[taken, 'sector'], keep['sector']]).value_counts()
        short = {s: int(got.get(s, 0)) for s in sectors if got.get(s, 0) < size}
        sectors = []
    else:
        sectors = sorted(x for x in rated['sector'].dropna().unique() if x)
    for sector in sectors:
        group = ok[ok['sector'] == sector]
        mine = keep[keep['sector'] == sector]
        got, used = list(mine.index), {i or tk for tk, i in mine['industry'].items()}
        abroad = group.index[major[group.index] != main]
        mine_abroad = int((keep.loc[mine.index, 'currency'].map(lambda c: DataUtils.normalize_currency(c)[0])
                           != main).sum()) if len(mine) else 0
        for tickers, limit, repeat in ((abroad, 0 if mine_abroad else min(len(got) + 1, size), False),
                                       (group.index, size, False), (group.index, size, True)):
            for tk in tickers:
                if len(got) >= limit:
                    break
                industry = group.at[tk, 'industry'] or tk       # unknown: an industry of its own
                if tk not in got and (repeat or industry not in used):
                    got.append(tk)
                    used.add(industry)
        taken += [tk for tk in got if tk not in mine.index]
        if len(got) < size:
            short[sector] = len(got)
    cut = {'sector': len(ok) - len(taken), 'length': 0, 'double': len(passed) - len(ok), 'short': short,
           'abroad': int((major[taken] != main).sum()), 'main': main}
    out = _listed(ok, taken).sort_values(['sector', 'score'], ascending=[True, False])
    return out, why[why != ''].value_counts(), cut


def _state(ticker: str, db_path: str) -> dict:
    close, volume = sc._closes(ticker, db_path)
    figs = sc.price_figures(close, volume=volume)
    out = {'ret_12m': np.nan, 'from_high': np.nan, 'last': figs['last']}
    if not figs['issue']:                     # a split that was not adjusted looks like a crash
        year = close[close.index >= close.index[-1] - pd.DateOffset(months=12)]
        out.update(ret_12m=figs['ret_12m'], from_high=float(year.iloc[-1] / year.max() - 1) * 100)
    return out


def price_state(tickers, db_path: str = 'database') -> pd.DataFrame:
    """Per ticker ``ret_12m`` and ``from_high`` (percent, closes in the listing currency), ``hot``, ``fallen``.

    Empty where the prices have a break or ended more than a week before the newest of the list.
    """
    tickers = list(tickers)
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(lambda tk: _state(tk, db_path), tickers))
    df = pd.DataFrame(rows, index=tickers, columns=['ret_12m', 'from_high', 'last'])
    last = pd.to_datetime(df.pop('last'))
    df[last < last.max() - pd.Timedelta(days=sc.STALE_DAYS)] = np.nan
    df['hot'], df['fallen'] = df['ret_12m'] >= HOT, df['from_high'] <= FALLEN
    return df


# ---------------------------------------------------------------------------
# bond and commodity funds
# ---------------------------------------------------------------------------

def kind_of(name: str, cls: str) -> str:
    kinds = {'bonds': BOND_KINDS, 'commodities': COMMODITY_KINDS}[cls]
    return next((k for k, rx in kinds if re.search(rx, name, re.I)), '')


def in_currency(name: str, currency: str, cls: str) -> bool:
    """Bond fund without currency risk for an investor in *currency*, judged by the name.

    Commodities are priced in dollars everywhere, so the question does not arise there.
    """
    if cls != 'bonds':
        return True
    hedged = re.search(rf'{currency} ?\(?(hdg|hedged)|(hdg|hedged) ?(to )?\(?{currency}|\bh{currency}\b|'
                       rf'{currency} ?\(h\)|\(h\) ?{currency}', name, re.I)
    if hedged:
        return True
    home = {'EUR': r'€|euro\b|\beur\b(?=.*(gov|corp|bond|overnight|aggregate))|eurozone|\bemu\b|germany|pfandbrief',
            'USD': r'\$|\bus\b|\busd\b(?=.*(gov|corp|bond|aggregate))|treasur', 'GBP': r'gilt|£|\bgbp\b',
            'CHF': r'\bchf\b|swiss'}.get(currency)
    foreign = {'EUR': r'\$|\busd?\b(?! acc| dis)|u\.s\.|global|world|japan|treasur|\bcny\b|\bgbp\b|£|gilt|\bchf\b',
               'USD': r'€|euro|global|japan|gilt', 'GBP': r'€|euro|\$|global|japan',
               'CHF': r'€|euro|\$|global|japan'}.get(currency)
    return bool(home and re.search(home, name, re.I) and not re.search(foreign, name, re.I))


def _turnover(ticker: str, db_path: str) -> tuple[float, float]:
    """(average traded value per day, return over 12 months in percent) from local prices."""
    close, volume = sc._closes(ticker, db_path)
    if len(close) < TURNOVER_BARS:
        return np.nan, np.nan
    year = close[close.index >= close.index[-1] - pd.DateOffset(months=12)]
    full = close.index[0] <= close.index[-1] - pd.DateOffset(months=12)
    return (float((close * volume.fillna(0)).tail(TURNOVER_BARS).mean()),
            float((year.iloc[-1] / year.iloc[0] - 1) * 100) if full else np.nan)


def load_funds(cls: str, db_path: str = 'database', currency: str = 'EUR') -> pd.DataFrame:
    """Plain funds of one class with kind, cost (percent a year), yield and daily turnover."""
    have = set(sc._read('asset_info.db', db_path, 'PRAGMA table_info(asset_info)').get('name', []))
    if 'ticker' not in have:
        return pd.DataFrame()
    want = {'quoteType': 'qt', 'currency': 'currency', 'netExpenseRatio': 'cost', 'dividendYield': 'yield_'}
    cols = ', '.join(f'{c} AS {a}' if c in have else f'NULL AS {a}' for c, a in want.items())
    df = sc._read('asset_info.db', db_path,
                  f"SELECT ticker, COALESCE(longName, shortName, '') AS name, {cols} FROM asset_info "
                  "WHERE quoteType IN ('ETF', 'EQUITY') AND currency = ?", (currency,))
    if df.empty:
        return df
    dead = inactive(db_path)
    df['kind'] = [kind_of(n, cls) for n in df['name']]
    # one mask: an empty list would select no columns instead of no rows
    df = df[np.array([kind in SAFE_KINDS[cls] and tk not in dead and not _LEVERED.search(nm)
                      and al.asset_class(tk, qt, nm) == cls and in_currency(nm, currency, cls)
                      for tk, qt, nm, kind in zip(df['ticker'], df['qt'], df['name'], df['kind'])], dtype=bool)]
    if df.empty:
        return df
    with ThreadPoolExecutor(max_workers=8) as ex:
        figs = list(ex.map(lambda tk: _turnover(tk, db_path), df['ticker']))
    df['turnover'], df['ret_12m'] = [f[0] for f in figs], [f[1] for f in figs]
    df['cost'] = pd.to_numeric(df['cost'], errors='coerce').where(lambda x: x > 0)
    dy = pd.to_numeric(df.pop('yield_'), errors='coerce')
    df['yield'] = dy.where(dy.between(0.01, MAX_YIELD))         # 0 = accumulating or not known
    return df.set_index('ticker')


def pick_funds(df: pd.DataFrame, per_kind: int = PER_KIND) -> pd.DataFrame:
    """The cheapest and most traded funds of each kind, one per fund family and index."""
    if df.empty:
        return df
    df = df[df['turnover'] >= MIN_TURNOVER].copy()
    parts = []
    for kind, g in df.groupby('kind'):
        cost = 1 - g['cost'].rank(pct=True)
        rank = g.assign(score=(cost.fillna(0.5) + g['turnover'].rank(pct=True)) * 50)
        rank['_base'] = rank['name'].map(_fund)
        rank = rank.sort_values('score', ascending=False).drop_duplicates('_base').head(per_kind)
        parts.append(rank.drop(columns='_base'))
    if not parts:
        return df.assign(score=np.nan)
    out = pd.concat(parts)
    order = {k: i for i, k in enumerate(SAFE_KINDS['bonds'] + SAFE_KINDS['commodities'])}
    return out.sort_values(['kind', 'score'], key=lambda s: s.map(order) if s.name == 'kind' else -s)


def _fund(name: str) -> str:
    """Fund without its share class (accumulating, distributing, currency)."""
    s = re.split(r'\bucits\b|\betc\b|\betf\b', name.lower())[0]
    return ' '.join(re.sub(r'[^\w ]|\b(eur|usd|hedged|hdg|acc|dist|dis)\b', ' ', s).split())
