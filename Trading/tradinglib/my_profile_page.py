"""Page "My profile" (``?my_profile=true``) and the "calculated with" line of the other pages.

The basic choices (risk profile, target split, household and tax, menu level) can be
changed here directly; they are written under the same keys the owning pages use.
Everything else is listed with its value and a button to the page where it is set.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import tradinglib.asset_allocation as al
import tradinglib.my_profile as mf
from tradinglib.i18n import t

ROUTE = {'my_profile': 'true'}
_FLASH = '_prof_flash'


def _num(x, digits: int = 0) -> str:
    if x is None or pd.isna(x):
        return '–'
    s = f'{x:,.{digits}f}'
    return s.translate(str.maketrans(',.', '.,')) if t('al.decimal') == ',' else s


def _go(route: dict) -> None:
    st.session_state['_nav_params'] = dict(route)


def _tax_label(setup: dict) -> str:
    from tradinglib.backtest_widgets import tax_label
    return tax_label(setup)


# ---------------------------------------------------------------------------
# "calculated with" line
# ---------------------------------------------------------------------------

def basis_text(snap: dict, parts, currency: str = 'EUR') -> str:
    """'Risk profile Dynamic · Target stocks 50 / … · Tax …' for the chosen *parts*."""
    out = []
    for p in parts:
        if p == 'profile':
            name = t(f"risk.name_{snap['profile']}")
            out.append(t('prof.basis_profile', name=name)
                       + ('' if snap['profile_saved'] else f" ({t('prof.default')})"))
        elif p == 'split':
            s = snap['split']
            split = ' / '.join(f"{t(f'al.cls_{c}')} {_num(s[c])}" for c in al.CLASSES)
            out.append(t('prof.basis_split', split=split, band=_num(s['band']))
                       + ('' if snap['split_saved'] else f" ({t('prof.default')})"))
        elif p == 'tax':
            out.append(t('prof.basis_tax', tax=_tax_label(snap['tax'])))
        elif p == 'cash':
            out.append(t('prof.basis_cash', cash=_num(snap['cash']), cur=currency) if snap['cash'] > 0
                       else t('prof.basis_no_cash'))
        elif p == 'household' and snap.get('household'):
            ages = '/'.join(_num(a) for a in snap['ages'] if a)
            out.append(t(f"prof.basis_hh_{snap['household']}", ages=ages or '–'))
    return ' · '.join(out)


def render_basis(username: str, parts=mf.PARTS, currency: str = 'EUR', key: str = 'page',
                 region=None) -> None:
    """One caption line with what the page calculates with, and a button to change it."""
    region = region or st
    try:
        snap = mf.snapshot(username)
    except Exception:
        return
    text = basis_text(snap, parts, currency)
    if not text:
        return
    with region.container(horizontal=True, vertical_alignment='center', gap='small'):
        st.caption(f"{t('prof.basis_lead')} {text}")
        st.button(t('prof.basis_change'), key=f'_prof_basis_{key}', type='tertiary',
                  on_click=_go, args=(ROUTE,), help=t('prof.basis_change_help'))


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------

def _sync_withdrawal_session(changed: dict) -> None:
    """The withdrawal simulator restores its inputs from a session copy and saves them
    automatically; without this the old values would be written back on the next visit."""
    for key in ('_wd_shadow', '_wd_saved_snapshot'):
        d = st.session_state.get(key)
        if isinstance(d, dict):
            d.update(changed)
    st.session_state.pop('_wd_tax_hh_saved', None)


def _form(username: str, snap: dict, is_admin: bool) -> None:
    from tradinglib import risk_profile as rp
    names = sorted(rp.PROFILES, key=lambda n: rp.PROFILES[n]['order'])
    split = snap['split']
    tax = snap['tax']
    mode = mf.menu_mode(username, is_admin)
    with st.form('_prof_form'):
        st.markdown(f"##### {t('prof.sec_risk')}")
        a, b = st.columns([2, 3])
        profile = a.selectbox(t('prof.profile'), names, index=names.index(snap['profile']),
                              format_func=lambda n: t(f'risk.name_{n}'), help=t('prof.profile_help'))
        b.caption(t('prof.profile_note', page=t('nav.risk_profile')))

        st.markdown(f"##### {t('prof.sec_split')}")
        cols = st.columns(4)
        new = {c: col.number_input(f"{t(f'al.cls_{c}')} (%)", 0, 100, int(split[c]), step=5)
               for col, c in zip(cols, al.CLASSES)}
        band = cols[3].number_input(t('al.band'), 1, 20, int(split['band']), help=t('al.band_help'))
        st.caption(t('prof.split_note', page=t('nav.asset_allocation')))

        st.markdown(f"##### {t('prof.sec_tax')}")
        a, b = st.columns(2)
        hh_now = snap['household'] or ('couple' if tax['persons'] > 1 else 'single')
        hh = a.radio(t('wd.household_label'), mf.HOUSEHOLDS, index=mf.HOUSEHOLDS.index(hh_now),
                     format_func=lambda h: t(f'wd.household.{h}'), horizontal=True)
        regime = b.selectbox(t('wd.tax_label'), mf.TAX_KEYS,
                             index=mf.TAX_KEYS.index(tax['regime']) if tax['regime'] in mf.TAX_KEYS else 0,
                             format_func=lambda k: t(f'wd.tax.{k}'))
        a, b = st.columns(2)
        shared = a.toggle(t('wd.tax_shared'), value=bool(tax.get('shared', True)), help=t('wd.tax_shared_help'))
        joint = b.toggle(t('wd.tax_joint'), value=bool(tax.get('joint', False)), help=t('wd.tax_joint_help'))
        st.caption(t('prof.tax_note', page=t('nav.withdrawal_simulation')))

        st.markdown(f"##### {t('prof.sec_menu')}")
        menu = st.radio(t('prof.menu'), mf.MENU_MODES, index=mf.MENU_MODES.index(mode), horizontal=True,
                        format_func=lambda m: t(f'prof.menu_{m}'), help=t('prof.menu_help'))
        saved = st.form_submit_button(t('prof.save'), type='primary')
    if not saved:
        return

    split_changed = any(abs(new[c] - split[c]) > 1e-9 for c in al.CLASSES) or abs(band - split['band']) > 1e-9
    why = al.problem({**new, 'band': band}) if split_changed else ''
    if why:                        # nothing is stored when one part is invalid
        st.error(t(f'al.problem_{why}', total=_num(sum(new.values())), max=al.MAX_CLASS))
        return
    done = []
    if profile != snap['profile']:
        mf.save_profile(username, profile)
        done.append(t('prof.sec_risk'))
    if split_changed:
        mf.save_split(username, new['stocks'], new['bonds'], new['commodities'], band)
        done.append(t('prof.sec_split'))
    tax_changed = (regime != tax['regime'] or hh != hh_now
                   or bool(shared) != bool(tax.get('shared', True)) or bool(joint) != bool(tax.get('joint', False)))
    if tax_changed:
        _sync_withdrawal_session(mf.save_tax(username, regime, hh, shared, joint))
        done.append(t('prof.sec_tax'))
    if menu != mode:
        mf.save_menu_mode(username, menu)
        done.append(t('prof.sec_menu'))
    st.session_state[_FLASH] = ', '.join(done) if done else ''
    st.rerun()                     # the menu and every cached line read the new values


def _row(label: str, value: str, route: dict | None, page_key: str, key: str) -> None:
    with st.container(border=False):
        a, b, c = st.columns([3, 5, 2], vertical_alignment='center')
        a.markdown(f"**{label}**")
        b.markdown(value)
        if route:
            c.button(t(page_key), key=f'_prof_go_{key}', on_click=_go, args=(route,), width='stretch')
        else:
            c.caption(t(page_key))


def _elsewhere(username: str, snap: dict, currency: str) -> None:
    from tradinglib import risk_profile as rp
    st.markdown(f"#### {t('prof.sec_more')}")
    st.caption(t('prof.more_note'))
    wd = {'withdrawal': 'true'}
    if snap.get('household'):
        ages = ', '.join(_num(a) for a in snap['ages'] if a) or '–'
        pens = ' + '.join(_num(p) for p in snap['pensions'] if p) or '0'
        hh = t('prof.hh_value', hh=t(f"wd.household.{snap['household']}"), ages=ages, pensions=pens, cur=currency)
    else:
        hh = t('prof.not_set')
    _row(t('prof.row_household'), hh, wd, 'nav.withdrawal_simulation', 'hh')
    spend = (t('prof.spend_value', spend=_num(snap['spend']), gap=_num(snap['gap']), cur=currency)
             if snap.get('spend') is not None else t('prof.not_set'))
    _row(t('prof.row_spend'), spend, wd, 'nav.withdrawal_simulation', 'spend')
    cash = (t('prof.cash_value', cash=_num(snap['cash']), cur=currency, n=snap['banks'])
            if snap['banks'] else t('prof.not_set'))
    _row(t('prof.row_cash'), cash, wd, 'nav.withdrawal_simulation', 'cash')
    _row(t('prof.row_tax_detail'), _tax_label(snap['tax']), wd, 'nav.withdrawal_simulation', 'taxd')
    prof = rp.resolve(username)
    _row(t('prof.row_risk_detail'),
         t('prof.risk_detail_value', stop=_num(prof.get('stop_loss_pct'), 0),
           vol=_num(float(prof.get('target_position_vol', 0)) * 100, 0)),
         {'risk_profile': 'true'}, 'nav.risk_profile', 'riskd')
    s = snap['split']
    _row(t('prof.row_split_mode'),
         t(f"al.mode_{s['mode']}") + (f" · {t('al.shift')} {_num(s['shift'])} %" if s['mode'] == 'variable' else ''),
         {'asset_allocation': 'true'}, 'nav.asset_allocation', 'mode')
    _row(t('prof.row_bonds'),
         t('prof.bonds_value', horizon=_num(snap['bond_horizon']), region=t(f"bm.region.{snap['bond_region']}"),
           vol=_num(snap['target_vol'] * 100)),
         {'own_trades': 'true'}, 'nav.own_transactions', 'bonds')
    _row(t('prof.row_app'), t('prof.app_value', cur=currency), None, 'prof.app_where', 'app')


def render(username: str = '', currency: str = 'EUR', is_admin: bool = False) -> None:
    st.title(t('prof.title'))
    st.caption(t('prof.subtitle'))
    flash = st.session_state.pop(_FLASH, None)
    if flash is not None:
        st.success(t('prof.saved', what=flash) if flash else t('prof.nothing_changed'))
    snap = mf.snapshot(username)
    st.markdown(f"**{t('prof.basis_lead')}** {basis_text(snap, mf.PARTS, currency)}")
    _form(username, snap, is_admin)
    st.divider()
    _elsewhere(username, snap, currency)
    st.divider()
    st.caption(t('prof.footer'))
