""""My profile": every input the other pages calculate with, read and written in one place.

The settings themselves stay where they always were (``config.db``, one key per
page); this module only collects them, so a user sees in one view what the app
assumes about them, and writes the few basic ones back under the same keys.

Also the menu level: ``simple`` shows the pages of the guided path, ``workshop``
every page. Without a stored choice, existing users (admins, or anybody who
already picked a start page) keep the full menu; new users start simple. The
resolved default is stored once, so it does not flip later when the user saves
a start page.

No Streamlit here.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

MENU_KEY = 'menu_mode'
SIMPLE, WORKSHOP = 'simple', 'workshop'
MENU_MODES = (SIMPLE, WORKSHOP)

# sidebar item keys (system_config.DEFAULT_SIDEBAR_ITEMS) shown in the simple menu
SIMPLE_ITEMS = frozenset({'my_plan', 'my_profile', 'crisis_plan', 'briefing', 'asset_allocation',
                          'risk_profile', 'own_trades', 'withdrawal', 'asset'})

TAX_KEYS = ('de', 'de_kist8', 'de_kist9', 'es', 'off')
HOUSEHOLDS = ('single', 'couple')

# keys of the withdrawal simulator's settings that this page writes as well; they are no
# sign that the user has run the simulator (my_plan.lifetime_step ignores them)
SHARED_WD_KEYS = ('tax', 'hh')
WD_SETTINGS = 'wd_settings'

# parts of the "calculated with" line
PARTS = ('profile', 'split', 'tax', 'cash', 'household')


def _config(username: str):
    from tradinglib.system_config import SystemConfig
    return SystemConfig(username=username or 'admin')


def _get(username: str, key: str, default=None):
    try:
        v = _config(username).get_value(key, None)
    except Exception:
        logger.debug('my_profile: %s not readable', key, exc_info=True)
        return default
    return default if v is None else v


# ---------------------------------------------------------------------------
# menu level
# ---------------------------------------------------------------------------

def default_menu_mode(is_admin: bool, has_start_page: bool) -> str:
    """Existing users keep the full menu; a user who never chose anything starts simple."""
    return WORKSHOP if is_admin or has_start_page else SIMPLE


def menu_mode(username: str, is_admin: bool = False, persist: bool = True) -> str:
    """The user's menu level; the default is resolved once and then stored."""
    stored = _get(username, MENU_KEY)
    if stored in MENU_MODES:
        return stored
    mode = default_menu_mode(is_admin, _get(username, 'start_page') not in (None, ''))
    if persist and username:
        try:
            _config(username).set_value(MENU_KEY, mode)
        except Exception:
            logger.debug('my_profile: menu mode not stored', exc_info=True)
    return mode


def save_menu_mode(username: str, mode: str) -> None:
    if mode in MENU_MODES:
        _config(username).set_value(MENU_KEY, mode)


def visible_in(mode: str, item: str) -> bool:
    """Is sidebar item *item* in the menu of level *mode*? Hidden items stay routable."""
    return mode != SIMPLE or item in SIMPLE_ITEMS


# ---------------------------------------------------------------------------
# snapshot of all inputs
# ---------------------------------------------------------------------------

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def household_inputs(wd: dict) -> dict:
    """Household, ages, pensions and spending as the withdrawal simulator keeps them."""
    wd = wd if isinstance(wd, dict) else {}
    couple = wd.get('hh') == 'couple'
    n = 2 if couple else 1
    return {'household': wd.get('hh') if wd.get('hh') in HOUSEHOLDS else None,
            'ages': [_num(wd.get(f'p{i}_age')) for i in range(n)],
            'pensions': [_num(wd.get(f'p{i}_pension')) for i in range(n)],
            'spend': _num(wd.get('spend'))}


def monthly_gap(inputs: dict) -> float | None:
    """Spending minus pensions per month (what the wealth has to pay); None if unknown."""
    spend = inputs.get('spend')
    if spend is None:
        return None
    pensions = sum(p for p in inputs.get('pensions', []) if p)
    return max(spend - pensions, 0.0)


def snapshot(username: str) -> dict:
    """Everything the pages calculate with, plus whether the user stored it or a default applies."""
    from tradinglib import asset_allocation as al, bond_mix as bm, depot_risk as dr
    from tradinglib import risk_profile as rp, tax_trades as tx

    out: dict = {}
    stored_rp = _get(username, rp.CONFIG_KEY)
    out['profile'] = rp.settings(username)['profile']
    out['profile_saved'] = isinstance(stored_rp, dict) and bool(stored_rp.get('profile'))
    stored_al = _get(username, al.CONFIG_KEY)
    out['split'] = al.clean(stored_al)
    out['split_saved'] = isinstance(stored_al, dict)
    out['tax'] = tx.setup_of(username)
    wd = _get(username, WD_SETTINGS, {})
    out['tax_saved'] = isinstance(wd, dict) and bool(wd.get('tax'))
    out.update(household_inputs(wd))
    out['gap'] = monthly_gap(out)
    out['cash'] = dr.cash_total(username)
    banks = _get(username, dr.BANKS_KEY, [])
    out['banks'] = len(banks) if isinstance(banks, list) else 0
    bonds = bm.settings(username, out['profile'])
    out['bond_horizon'] = float(bonds['horizon'])
    out['bond_region'] = bonds['region']
    out['target_vol'] = float(bonds['target_vol'])
    return out


# ---------------------------------------------------------------------------
# writers (same keys and formats as the pages that own the settings)
# ---------------------------------------------------------------------------

def save_profile(username: str, name: str) -> None:
    """Change the preset; overrides and sizing belong to the old preset and are dropped."""
    from tradinglib import risk_profile as rp
    stored = rp.settings(username)
    if name == stored['profile']:
        rp.save_settings(username, stored)
    else:
        rp.save_settings(username, {'profile': name, 'custom': {}, 'sizing': False,
                                    'weighting': stored.get('weighting')})


def save_split(username: str, stocks: float, bonds: float, commodities: float, band: float) -> str:
    """Store the target split; returns '' or the reason it was not stored ('sum' / 'max')."""
    from tradinglib import asset_allocation as al
    values = {**al.settings(username), 'stocks': float(stocks), 'bonds': float(bonds),
              'commodities': float(commodities), 'band': float(band)}
    why = al.problem(values)
    if not why:
        al.save_settings(username, values)
    return why


def save_tax(username: str, regime: str, household: str, shared: bool, joint: bool) -> dict:
    """Tax regime and household into the withdrawal simulator's settings; returns what changed there."""
    from tradinglib import tax_trades as tx
    sc = _config(username)
    wd = sc.get_value(WD_SETTINGS, None)
    wd = dict(wd) if isinstance(wd, dict) else {}
    changed = {}
    if regime in TAX_KEYS:
        changed['tax'] = regime
    if household in HOUSEHOLDS:
        changed['hh'] = household
    wd.update(changed)
    sc.set_value(WD_SETTINGS, wd)
    sc.set_value(tx.HOUSEHOLD_KEY, {'shared': bool(shared), 'joint': bool(joint)})
    return changed
