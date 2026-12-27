"""Risk of the whole wealth: depot plus fixed deposits, as one set of numbers.

The depot review judges the positions; the bond-mix check looks at the stock part.
What neither says is how much the *whole* wealth can lose: the depot including
bond funds and commodities, plus the money in fixed deposits and call accounts
(entered in the withdrawal simulator, ``<user>:wd_banks``).

* **Fluctuation of the whole**: depot volatility (from the review) times the depot
  share of the wealth; deposits count as riskless.
* **Crisis replay**: today's positions at today's weights through 2008/09, the
  Covid crash 2020 and the rate shock 2022 (``bond_mix.SCENARIOS``), every position
  in system currency, bond funds included. The loss is the largest drawdown inside
  the window, in money, on the depot only -- the deposits do not fall. A scenario
  is shown only when positions with prices then cover at least 60 % of the depot
  (``bond_mix.MIN_COVERAGE``); titles listed later are carried by the others.
* **Clusters**: the largest foreign currency and the largest sector, by weight.

A replay is not a forecast: the next crisis hits other sectors. It answers "what
would today's depot have done", the one question a rule can answer without a
market view. Read-only, no Streamlit.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

BANKS_KEY = 'wd_banks'


def cash_total(username: str | None) -> float:
    """Fixed deposits and call money the user entered in the withdrawal simulator."""
    try:
        from tradinglib.system_config import SystemConfig
        rows = SystemConfig(username=username or 'admin').get_value(BANKS_KEY, None)
    except Exception:
        logger.debug('depot risk: deposits not readable', exc_info=True)
        return 0.0
    if not isinstance(rows, list):
        return 0.0
    amounts = pd.to_numeric(pd.Series([r.get('amount') for r in rows if isinstance(r, dict)],
                                      dtype=object), errors='coerce')
    return float(amounts.clip(lower=0).fillna(0).sum())


def all_position_returns(positions: pd.DataFrame, prices: dict, system_currency: str = 'EUR',
                         db_path: str = 'database') -> tuple[pd.Series, pd.DataFrame]:
    """Daily return of the whole depot at today's weights, bond funds included
    (``bond_mix.depot_returns`` leaves them out), and the per-ticker returns."""
    from tradinglib import bond_mix as bm
    pos = positions.copy()
    if 'longName' in pos.columns:
        pos['longName'] = ''            # no bond exclusion: everything is in the replay
    dep, _existing, per = bm.depot_returns(pos, prices, system_currency, db_path)
    return dep, per


def scenarios(dep: pd.Series, per: pd.DataFrame, depot_value: float) -> list[dict]:
    """Drawdown and money lost per crisis window; coverage = depot weight with prices."""
    from tradinglib import bond_mix as bm
    if dep is None or dep.empty:
        return []
    frames, coverage = bm.scenario_inputs(dep, per, pd.DataFrame(index=dep.index))
    out = []
    for name in bm.SCENARIOS:
        f = frames.get(name)
        cov = float(coverage.get(name, 0.0))
        if f is None or f.empty or cov < bm.MIN_COVERAGE:
            out.append({'scenario': name, 'dd': np.nan, 'total': np.nan, 'loss': np.nan,
                        'coverage': cov})
            continue
        total, dd = bm.drawdown(f['depot'])
        out.append({'scenario': name, 'dd': dd, 'total': total, 'loss': dd * depot_value,
                    'coverage': cov})
    return out


def clusters(currencies: pd.Series, sectors: pd.Series, home: str) -> dict:
    """Largest foreign currency and largest sector (weight %, from the review)."""
    out = {'currency': '', 'currency_pct': 0.0, 'sector': '', 'sector_pct': 0.0}
    if currencies is not None and len(currencies):
        foreign = currencies.drop(labels=[home], errors='ignore')
        foreign = foreign[foreign > 0]
        if len(foreign):
            out['currency'], out['currency_pct'] = str(foreign.idxmax()), float(foreign.max())
    if sectors is not None and len(sectors):
        s = sectors[sectors > 0]
        if len(s):
            out['sector'], out['sector_pct'] = str(s.idxmax()), float(s.max())
    return out


def overview(depot_value: float, cash: float, depot_vol: float | None, scen: list[dict],
             clus: dict) -> dict:
    """The block's numbers: wealth, depot share, fluctuation of the whole, worst replay."""
    wealth = max(float(depot_value or 0) + float(cash or 0), 0.0)
    share = float(depot_value) / wealth if wealth > 0 else 0.0
    vol = depot_vol * share if depot_vol is not None and np.isfinite(depot_vol) else np.nan
    known = [s for s in scen if np.isfinite(s.get('loss', np.nan))]
    worst = min(known, key=lambda s: s['loss']) if known else None
    return {'wealth': wealth, 'depot': float(depot_value or 0), 'cash': float(cash or 0),
            'depot_share': share, 'vol_total': vol, 'scenarios': scen, 'worst': worst,
            'worst_of_wealth': (worst['loss'] / wealth) if worst and wealth > 0 else np.nan,
            **clus}
