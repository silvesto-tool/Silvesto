""""My plan": the five questions a new user answers once, and their status.

The app has many pages; this module does not add a new calculation. It reads
what the user has already stored on the existing pages and says, per question,
whether it is answered, answered but needs a look, or still open:

1. ``wealth``   -- Where do I stand?            (depot + fixed deposits)
2. ``risk``     -- How much loss can I bear?    (risk profile)
3. ``split``    -- How do I split my money?     (asset allocation + band)
4. ``lifetime`` -- Does it last a lifetime?     (withdrawal simulator)
5. ``routine``  -- What do I do regularly and in a crisis? (briefing + band rule + crisis plan)

Every reader is tolerant: a missing table or setting makes a step "open", it
never breaks the page. Read-only, no Streamlit.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field

import pandas as pd

logger = logging.getLogger(__name__)

STEPS = ('wealth', 'risk', 'split', 'lifetime', 'routine')
DONE, CHECK, TODO = 'done', 'check', 'todo'
ICONS = {DONE: '✅', CHECK: '⚠️', TODO: '⬜'}

# route params of the page that answers each question (router in asset_analyzer)
ROUTES = {
    'wealth': {'own_trades': 'true'},
    'risk': {'risk_profile': 'true'},
    'split': {'asset_allocation': 'true'},
    'lifetime': {'withdrawal': 'true'},
    'routine': {'briefing': 'true'},
}

BRIEFING_MAX_AGE = 8          # days; an older newest briefing means the routine has stopped


@dataclass
class Step:
    key: str
    state: str
    facts: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# pure rules (unit-tested)
# ---------------------------------------------------------------------------

def wealth_step(positions: pd.DataFrame, cash: float, sample: bool = False) -> Step:
    """Depot (``value``, ``cls`` per position) plus deposits."""
    values = pd.to_numeric(positions.get('value', pd.Series(dtype=float)), errors='coerce').fillna(0.0) \
        if positions is not None and not positions.empty else pd.Series(dtype=float)
    depot = float(values.clip(lower=0).sum())
    cash = max(float(cash or 0), 0.0)
    wealth = depot + cash
    if wealth <= 0:
        return Step('wealth', TODO, {'sample': sample})
    shares = {}
    if depot > 0:
        by_cls = values.groupby(positions['cls']).sum()
        shares = {str(c): float(v) / wealth * 100 for c, v in by_cls.items() if v > 0}
    if cash > 0:
        shares['cash'] = cash / wealth * 100
    return Step('wealth', DONE, {'wealth': wealth, 'depot': depot, 'cash': cash,
                                 'positions': int((values > 0).sum()), 'shares': shares, 'sample': sample})


def risk_step(stored, profile_name: str, target_vol: float, stocks_for_profile: float) -> Step:
    """Answered once the user saved a profile; until then the preset is only a default."""
    facts = {'profile': profile_name, 'target_vol': float(target_vol), 'stocks': float(stocks_for_profile)}
    return Step('risk', DONE if isinstance(stored, dict) and stored.get('profile') else TODO, facts)


def split_step(stored, opt: dict, want: dict, plan: pd.DataFrame | None, due: bool,
               gap: dict | None) -> Step:
    """Allocation saved? Then: outside the band (rebalancing due) or against the profile?"""
    facts = {'want': dict(want), 'band': float(opt.get('band', 0)), 'mode': opt.get('mode', 'fixed'),
             'due': [], 'gap': gap, 'compared': plan is not None and not plan.empty}
    if not isinstance(stored, dict):
        return Step('split', TODO, facts)
    if facts['compared'] and due:
        off = plan[plan['gap'].abs() > facts['band'] + 1e-9]
        facts['due'] = [(str(c), float(r['share']), float(r['target'])) for c, r in off.iterrows()]
    return Step('split', CHECK if facts['due'] or gap else DONE, facts)


def lifetime_step(settings, deposits: int) -> Step:
    """The simulator keeps its inputs once the user pressed "save"; results are not stored."""
    # "My profile" writes household and tax into the same dict; that alone is no simulation run
    from tradinglib.my_profile import SHARED_WD_KEYS
    saved = isinstance(settings, dict) and bool(set(settings) - set(SHARED_WD_KEYS))
    return Step('lifetime', DONE if saved else TODO, {'deposits': int(deposits)})


def routine_step(archive: pd.DataFrame | None, band: float, split_saved: bool,
                 today: dt.date | None = None, crisis: str = 'done', crisis_date: str | None = None) -> Step:
    """A recent briefing, a stored band (the rule for falling markets) and a confirmed crisis plan.

    *crisis*: status of the crisis plan ('done', 'stale', 'todo', see :mod:`tradinglib.crisis_plan`).
    """
    today = today or dt.date.today()
    facts = {'band': float(band), 'split_saved': bool(split_saved), 'last': None, 'age': None, 'count': 0,
             'crisis': crisis, 'crisis_date': crisis_date}
    if archive is None or archive.empty or 'date' not in archive:
        return Step('routine', TODO, facts)
    days = pd.to_datetime(archive['date'], errors='coerce').dropna()
    if days.empty:
        return Step('routine', TODO, facts)
    last = days.max().date()
    facts.update(last=last, age=(today - last).days, count=int(len(days)))
    fresh = facts['age'] <= BRIEFING_MAX_AGE
    return Step('routine', DONE if fresh and split_saved and crisis == 'done' else CHECK, facts)


def progress(steps: list[Step]) -> tuple[int, str | None]:
    """(answered steps, key of the step to do next): first open one, else first to check."""
    done = sum(s.state != TODO for s in steps)
    nxt = next((s.key for s in steps if s.state == TODO), None) \
        or next((s.key for s in steps if s.state == CHECK), None)
    return done, nxt


def verdict(steps: list[Step]) -> str:
    """'green' all answered and nothing to check, 'yellow' otherwise; never red -- open is not wrong."""
    return 'green' if all(s.state == DONE for s in steps) else 'yellow'


# ---------------------------------------------------------------------------
# readers (tolerant)
# ---------------------------------------------------------------------------

def _config_value(username: str, key: str):
    try:
        from tradinglib.system_config import SystemConfig
        return SystemConfig(username=username or 'admin').get_value(key, None)
    except Exception:
        logger.debug('my_plan: %s not readable', key, exc_info=True)
        return None


def read_positions(username: str, db_path: str, currency: str) -> pd.DataFrame:
    try:
        import tradinglib.asset_allocation as al
        return al.positions(username, db_path, currency)
    except Exception:
        logger.debug('my_plan: positions not readable', exc_info=True)
        return pd.DataFrame(columns=['ticker', 'name', 'value', 'cls'])


def read_steps(username: str, db_path: str = 'database', currency: str = 'EUR', is_admin: bool = False,
               positions: pd.DataFrame | None = None, decision=None) -> list[Step]:
    """All five steps for *username*. *positions* / *decision* can be passed in (cached by the page).

    *decision* is a callable returning ``asset_allocation.decision(...)``; it is only
    called for the variable allocation mode, which needs the risk barometer.
    """
    import tradinglib.asset_allocation as al
    import tradinglib.bond_maturity as mat
    from tradinglib import bond_mix as bm, depot_risk as dr, risk_profile as rp

    pos = positions if positions is not None else read_positions(username, db_path, currency)
    steps = [wealth_step(pos, dr.cash_total(username), sample=not is_admin)]   # deposits apart, not as bonds

    name = rp.settings(username)['profile']
    target_vol = float(bm.settings(username, name)['target_vol'])
    steps.append(risk_step(_config_value(username, rp.CONFIG_KEY), name, target_vol,
                           mat.PROFILE_STOCKS.get(name, mat.PROFILE_STOCKS['balanced'])))

    stored = _config_value(username, al.CONFIG_KEY)
    opt = al.clean(stored)
    alert = None
    if opt['mode'] == 'variable' and decision is not None:
        try:
            alert = decision().get('alert')
        except Exception:
            logger.debug('my_plan: risk barometer not readable', exc_info=True)
    want = al.target(opt, alert)
    cash = dr.cash_total(username)
    whole = al.with_deposits(pos, cash)            # deposits count as bonds, as on the allocation page
    split = whole[whole['cls'] != al.OTHER] if not whole.empty else whole
    plan, due = al.plan(split, want, opt['band']) if not split.empty else (None, False)
    gap = mat.profile_gap(opt['stocks'], target_vol) if isinstance(stored, dict) else None
    steps.append(split_step(stored, opt, want, plan, due, gap))
    steps[-1].facts['deposits'] = float(cash)

    banks = _config_value(username, dr.BANKS_KEY)
    steps.append(lifetime_step(_config_value(username, 'wd_settings'),
                               len(banks) if isinstance(banks, list) else 0))

    try:
        from tradinglib import briefing
        archive = briefing.archive(db_path, briefing.owner(username, is_admin))
    except Exception:
        logger.debug('my_plan: briefing archive not readable', exc_info=True)
        archive = None
    from tradinglib import crisis_plan as cp
    crisis = cp.load(username)
    steps.append(routine_step(archive, opt['band'], isinstance(stored, dict),
                              crisis=cp.status(crisis, want, opt['band']),
                              crisis_date=(crisis or {}).get('confirmed')))
    return steps
