"""Crisis plan: what the user's own split means when stocks fall, decided before it happens.

No forecast and no new signal. The plan applies the rule the user already chose on
the allocation page (target split plus band) to three stock drawdowns and says, in
money, what is lost, when the band is crossed and how much to move back into stocks.

Deliberate simplifications, stated on the page as well:

- only stocks fall; bonds, commodities and deposits stay where they are. In 2022
  bonds fell together with stocks, in other crises they rose -- neither is assumed;
- deposits count as bonds (as on the allocation page); they are the reserve that
  pays the spending, so no stock has to be sold at the low.

The user confirms the plan once; a later change of target or band asks for a new
confirmation. No Streamlit here.
"""
from __future__ import annotations

import datetime as dt
import logging

import pandas as pd

logger = logging.getLogger(__name__)

STAGES = (20, 35, 50)                # stock drawdowns in percent
CONFIG_KEY = 'crisis_plan'           # {'confirmed': 'YYYY-MM-DD', 'target': {...}, 'band': x, 'note': str}
DONE, STALE, TODO = 'done', 'stale', 'todo'


def class_values(positions: pd.DataFrame, cash: float) -> dict[str, float]:
    """Value per class (stocks, bonds, commodities); deposits as bonds, crypto/FX left out."""
    import tradinglib.asset_allocation as al
    out = {c: 0.0 for c in al.CLASSES}
    if positions is not None and not positions.empty:
        vals = pd.to_numeric(positions['value'], errors='coerce').fillna(0.0).clip(lower=0)
        for c, v in vals.groupby(positions['cls']).sum().items():
            if c in out:
                out[c] = float(v)
    out['bonds'] += max(float(cash or 0), 0.0)
    return out


def _due_after(values: dict, want: dict, band: float, drop: float) -> bool:
    import tradinglib.asset_allocation as al
    after = dict(values)
    after['stocks'] = float(values.get('stocks', 0)) * (1 - drop / 100.0)
    frame = pd.DataFrame({'cls': list(after), 'value': list(after.values())})
    return al.plan(frame, want, band)[1]


def band_trigger(values: dict, want: dict, band: float) -> float | None:
    """Stock drawdown in percent at which any class leaves its band (the rule then acts).

    0 = outside the band already today; None = not even a total loss of the stocks
    crosses it (no stocks, or an empty depot). Falling stocks move every share in one
    direction only, so once crossed the band stays crossed -- a bisection finds the point.
    """
    if float(values.get('stocks', 0)) <= 0 or float(sum(values.values())) <= 0:
        return None
    if _due_after(values, want, band, 0.0):
        return 0.0
    if not _due_after(values, want, band, 100.0):
        return None
    lo, hi = 0.0, 100.0
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if _due_after(values, want, band, mid) else (mid, hi)
    return float(hi)


def stage(values: dict, want: dict, band: float, drop: float, depot_bonds: float = 0.0) -> dict:
    """The split after stocks fell by *drop* percent and what the band rule then asks for.

    *depot_bonds*: the part of ``values['bonds']`` held in the depot (sellable any day);
    the rest are deposits.
    """
    import tradinglib.asset_allocation as al
    before = float(sum(values.values()))
    after = dict(values)
    after['stocks'] = float(values.get('stocks', 0)) * (1 - drop / 100.0)
    total = float(sum(after.values()))
    frame = pd.DataFrame({'cls': list(after), 'value': list(after.values())})
    plan, due = al.plan(frame, want, band)
    buy = float(plan.loc['stocks', 'move']) if due else 0.0
    sell = {c: float(-plan.loc[c, 'move']) for c in ('bonds', 'commodities')
            if due and plan.loc[c, 'move'] < 0}
    from_deposits = max(sell.get('bonds', 0.0) - max(float(depot_bonds), 0.0), 0.0)
    return {'drop': float(drop), 'loss': before - total,
            'loss_pct': (before - total) / before * 100 if before > 0 else 0.0,
            'total': total, 'share': {c: float(plan.loc[c, 'share']) for c in al.CLASSES},
            'due': bool(due), 'buy': max(buy, 0.0), 'sell': sell, 'from_deposits': from_deposits}


def months_covered(values: dict, gap: float | None) -> float | None:
    """How many months of spending (net of pensions) the bonds and deposits pay."""
    if gap is None or gap <= 0:
        return None
    return float(values.get('bonds', 0)) / gap


def build(positions: pd.DataFrame, cash: float, want: dict, band: float, gap: float | None) -> dict:
    """Everything the page shows; pure apart from the class rule of the allocation page.

    A depot already outside its band today would turn every stage into "rebalance to the
    target first"; then the stages are worked out for the target split (``from_target``),
    i.e. for the depot after that rebalancing, with the deposits kept as they are.
    """
    cash = max(float(cash or 0), 0.0)
    values = class_values(positions, cash)
    total = float(sum(values.values()))
    trigger_now = band_trigger(values, want, band)
    base, from_target = values, False
    if trigger_now == 0.0 and total > 0:
        base = {c: total * float(want[c]) / 100.0 for c in values}
        from_target = True
    depot_bonds = max(base['bonds'] - cash, 0.0)
    return {'values': values, 'base': base, 'from_target': from_target, 'total': total, 'cash': cash,
            'share': {c: (v / total * 100 if total > 0 else 0.0) for c, v in values.items()},
            'trigger': band_trigger(base, want, band),
            'stages': [stage(base, want, band, d, depot_bonds) for d in STAGES],
            'months': months_covered(base, gap), 'gap': gap, 'want': dict(want), 'band': float(band)}


# ---------------------------------------------------------------------------
# confirmation
# ---------------------------------------------------------------------------

def status(stored, want: dict, band: float) -> str:
    """'done' confirmed for today's target, 'stale' confirmed for another one, 'todo' never."""
    if not isinstance(stored, dict) or not stored.get('confirmed'):
        return TODO
    tgt = stored.get('target') or {}
    same = all(abs(float(tgt.get(c, -1)) - float(want[c])) < 0.5 for c in want) \
        and abs(float(stored.get('band', -1)) - float(band)) < 0.5
    return DONE if same else STALE


def load(username: str):
    try:
        from tradinglib.system_config import SystemConfig
        v = SystemConfig(username=username or 'admin').get_value(CONFIG_KEY, None)
        return v if isinstance(v, dict) else None
    except Exception:
        logger.debug('crisis_plan: not readable', exc_info=True)
        return None


def confirm(username: str, want: dict, band: float, note: str = '', today: dt.date | None = None) -> dict:
    from tradinglib.system_config import SystemConfig
    value = {'confirmed': (today or dt.date.today()).isoformat(),
             'target': {c: float(v) for c, v in want.items()}, 'band': float(band),
             'note': str(note or '')[:2000]}
    SystemConfig(username=username or 'admin').set_value(CONFIG_KEY, value)
    return value


def save_note(username: str, note: str) -> None:
    """Keep the user's own note without touching the confirmation."""
    from tradinglib.system_config import SystemConfig
    stored = load(username) or {}
    stored['note'] = str(note or '')[:2000]
    SystemConfig(username=username or 'admin').set_value(CONFIG_KEY, stored)
