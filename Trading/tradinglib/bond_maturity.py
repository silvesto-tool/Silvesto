"""Maturity of the bond part: yields today, what a rate change costs, which duration fits.

The asset allocation page treats all bonds alike, yet a fund with 15-30 years falls about
eight times as far as one with 1-3 years when rates rise. This module supplies the missing
half, without Streamlit:

* **Yields** of government bonds in the system currency: the ECB curve of AAA issuers for
  the euro, the par yields of the US Treasury for the dollar. Both are free and need no key
  (FRED carries the latter too, but takes about ten seconds). Other currencies have no table. Stored in ``<TradingDB>/macro.db`` (``credit_daily``).
* **One year ahead** (``table``): the yield as income plus the price change of a fund with
  the duration of the sleeves in ``bond_mix``. An estimate, not a forecast: fund costs,
  credit risk and a change of the curve's shape are left out.
* **Duration** (``fitting``): the rule of ``bond_mix`` -- half the horizon the user set in
  the portfolio review -- so that this page and the review never name different maturities.
* **Risk profile** (``profile_gap``): the review sizes bonds by the target volatility of the
  profile. A target split far from the stock share behind that volatility is a
  contradiction between two settings of the same user.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import sqlite3
from contextlib import closing

import numpy as np
import pandas as pd
import requests

import tradinglib.credit_data as credit
from tradinglib import bond_mix as bm

logger = logging.getLogger(__name__)

# years on the curve whose mean stands for a sleeve
POINTS = {'short': (2,), 'mid': (7, 10), 'long': (20, 30)}
YEARS = sorted({y for v in POINTS.values() for y in v})
REGION = {'EUR': 'eu', 'USD': 'us'}
ECB = ('https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.'
       + '+'.join(f'SR_{y}Y' for y in YEARS))
TREASURY = ('https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
            'daily-treasury-rates.csv/{year}/all')
REFRESH_HOURS = 20
MAX_AGE = 30                     # days; older yields are not shown as today's
_TIMEOUT = 15                    # the page waits for it

# Stock share that goes with a target volatility: the mixes ``bond_mix.TARGET_VOL`` was set by.
PROFILE_STOCKS = {'conservative': 25, 'balanced': 45, 'dynamic': 60, 'offensive': 75}
PROFILE_GAP = 10                 # points between split and profile that are still no contradiction


# ---------------------------------------------------------------------------
# yields
# ---------------------------------------------------------------------------

def _sid(currency: str, years: int) -> str:
    return f'YIELD_{currency}_{years}Y'


def fetch_curve(currency: str) -> pd.DataFrame:
    """The last days of the curve: one row per day, one column per maturity in years."""
    if currency == 'EUR':
        r = requests.get(ECB, params={'lastNObservations': 5, 'format': 'csvdata'}, timeout=_TIMEOUT)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text))
        df['years'] = df['KEY'].str.extract(r'SR_(\d+)Y$')[0].astype(int)
        out = df.pivot(index='TIME_PERIOD', columns='years', values='OBS_VALUE')
    else:
        year, out = dt.date.today().year, pd.DataFrame()
        for y in (year, year - 1):           # one file per year, empty on the first days of January
            r = requests.get(TREASURY.format(year=y), timeout=_TIMEOUT, params={
                'type': 'daily_treasury_yield_curve', 'field_tdr_date_value': y, '_format': 'csv'})
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text)) if r.text.strip() else pd.DataFrame()
            if len(df):
                out = df.set_index(pd.to_datetime(df['Date'], format='%m/%d/%Y')).rename(
                    columns={f'{n} Yr': n for n in YEARS})
                break
        if out.empty:
            raise ValueError('no yields in the answer')
    out.index = pd.to_datetime(out.index)
    return out[YEARS].apply(pd.to_numeric, errors='coerce').dropna().astype(float).sort_index().tail(5)


def ensure_fresh(currency: str) -> bool:
    """Load the curve at most once per ``REFRESH_HOURS``; a failure keeps the stored one."""
    if currency not in REGION:
        return False
    key, now = f'yield_{currency}_attempt', dt.datetime.now()
    last = credit.get_meta(key)
    if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=REFRESH_HOURS):
        return False
    try:
        curve = fetch_curve(currency)
    except Exception as e:
        logger.warning('bond_maturity: yields %s not loaded: %s', currency, e)
        curve = pd.DataFrame()
    try:
        with closing(credit._connect()) as con:
            con.executemany('INSERT OR REPLACE INTO credit_daily (series, date, value) VALUES (?,?,?)',
                            [(_sid(currency, y), d.date().isoformat(), float(v))
                             for y in curve.columns for d, v in curve[y].items()])
            con.execute('INSERT OR REPLACE INTO credit_meta VALUES (?, ?)', (key, now.isoformat(timespec='seconds')))
            con.commit()
    except sqlite3.Error as e:
        logger.warning('bond_maturity: yields %s not stored: %s', currency, e)
        return False
    return not curve.empty


def yields(currency: str, today=None) -> tuple[dict[str, float], pd.Timestamp | None]:
    """({sleeve: yield in percent}, day of the curve) from the store; empty without a recent one."""
    if currency not in REGION:
        return {}, None
    curve = pd.DataFrame({y: credit.load(_sid(currency, y)) for y in YEARS}).dropna()
    if curve.empty or (pd.Timestamp(today or dt.date.today()) - curve.index[-1]).days > MAX_AGE:
        return {}, None
    last = curve.iloc[-1]
    return {m: float(last[list(p)].mean()) for m, p in POINTS.items()}, curve.index[-1]


# ---------------------------------------------------------------------------
# rules (pure)
# ---------------------------------------------------------------------------

def durations(currency: str) -> dict[str, float]:
    return {m: v[2] for m, v in bm.SLEEVES[REGION.get(currency, 'eu')].items()}


def table(now: dict[str, float], dur: dict[str, float]) -> pd.DataFrame:
    """Per sleeve: yield, duration and the result after a year with rates 1 point up or down."""
    df = pd.DataFrame({'yield': pd.Series(now), 'duration': pd.Series(dur)}).reindex(bm.MATURITIES)
    for name, shift in (('up', 0.01), ('down', -0.01)):
        df[name] = df['yield'] + (np.exp(-df['duration'] * shift) - 1) * 100
    return df


def advantage(df: pd.DataFrame) -> tuple[float, float]:
    """(extra yield of medium over short bonds, rise in rates that uses it up), both in points."""
    extra = float(df.at['mid', 'yield'] - df.at['short', 'yield'])
    return extra, extra / float(df.at['mid', 'duration'] - df.at['short', 'duration'])


def fitting(horizon: float, dur: dict[str, float]) -> tuple[float, float, dict[str, float]]:
    """(lowest, highest duration, the shortest split that reaches it) by the rule of ``bond_mix``."""
    mid = bm.duration_target(horizon)
    allowed = bm.allowed_splits(horizon, dur)
    split = min(allowed, key=lambda s: bm.sleeve_duration(s, dur))
    return (max(mid - bm.DURATION_BAND[0], 0.0), min(mid + bm.DURATION_BAND[1], horizon),
            dict(zip(bm.MATURITIES, split)))


def profile_gap(stocks: float, target_vol: float) -> dict | None:
    """Target split and target volatility contradict each other: ``{expected, nearest}``, else None.

    *stocks* in percent, *target_vol* as a fraction. Outside the range of the four profiles
    nothing is known, both values are held at its ends.
    """
    names = sorted(PROFILE_STOCKS, key=PROFILE_STOCKS.get)
    shares = [PROFILE_STOCKS[n] for n in names]
    expected = float(np.interp(target_vol, [bm.TARGET_VOL[n] for n in names], shares))
    have = float(np.clip(stocks, shares[0], shares[-1]))
    if abs(have - expected) <= PROFILE_GAP + 1e-9:
        return None
    return {'expected': expected, 'nearest': min(names, key=lambda n: abs(PROFILE_STOCKS[n] - have))}
