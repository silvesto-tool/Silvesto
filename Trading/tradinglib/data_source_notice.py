"""Start-up notice about the data source.

Shown once per browser session at app start while no API key for a keyed
market data provider (FMP or EODHD) is configured and no own source (e.g. the
CSV files) is set up: the app needs one of them. Installations with a key or
an own source in the provider order do not see it.
"""
import streamlit as st

from tradinglib import i18n

_SHOWN_KEY = "_fmp_notice_shown"


def _has_provider_key() -> bool:
    """True when a keyed provider has an API key or an own source in the order is usable."""
    try:
        from tradinglib import providers as pv
        if any(pv._read_provider_key(p) for p in pv.KEYED_PROVIDERS):
            return True
        return any(pv._usable_provider(p) is not None
                   for p in pv.provider_order() if p in pv.plugin_providers())
    except Exception:
        return False


def show_once() -> None:
    """Show the data source notice on the first render of a session (only without a key)."""
    if st.session_state.get(_SHOWN_KEY):
        return
    st.session_state[_SHOWN_KEY] = True
    if _has_provider_key():
        return
    st.info(i18n.t("start.fmp_notice"), icon="ℹ️")
