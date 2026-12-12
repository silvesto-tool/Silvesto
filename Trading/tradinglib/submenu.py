"""Shared layout for pages with a left sub-menu next to the main content.

Used by Edge Scores, Strategy Finder, Scheduler, SQLite editor, File Explorer and
the Excel executor. ``submenu_layout()`` splits the page into a narrow menu column
and the main column and wraps the menu in a keyed container. The container's CSS
class (``st-key-submenu_<name>``) scopes the styling: only buttons inside a
sub-menu are left-aligned (icon + text at the left edge); every other button of
the app keeps Streamlit's centred label.

The CSS only changes alignment, never colours, so it works with the light and the
dark theme alike (theme toggle at runtime, see asset_analyzer).
"""
from __future__ import annotations

import streamlit as st

# Menu | gap | main. Was [1, 0.1, 4] (menu ~20 % of the width); the menu is now
# ~12 % so the main page gets more room.
SUBMENU_RATIO = [0.6, 0.05, 4.35]

KEY_PREFIX = "submenu_"

# Streamlit 1.55 button DOM: button > div (label, flex centred) > span (main label,
# flex centred) > [icon] + stMarkdownContainer > p. Each level centres on its own,
# so each one is set to start. Restricted to st.button / st.download_button /
# st.link_button inside a sub-menu container.
_CSS = """<style>
[class*="st-key-submenu_"] :is(.stButton, .stDownloadButton, .stLinkButton) :is(button, a) {
    justify-content: flex-start;
    text-align: left;
}
[class*="st-key-submenu_"] :is(.stButton, .stDownloadButton, .stLinkButton) :is(button, a) > div,
[class*="st-key-submenu_"] :is(.stButton, .stDownloadButton, .stLinkButton) :is(button, a) > div > span {
    justify-content: flex-start;
}
[class*="st-key-submenu_"] :is(.stButton, .stDownloadButton, .stLinkButton) [data-testid="stMarkdownContainer"],
[class*="st-key-submenu_"] :is(.stButton, .stDownloadButton, .stLinkButton) [data-testid="stMarkdownContainer"] p {
    text-align: left;
}
</style>"""


def submenu_layout(name: str, parent=None):
    """Split the page into (menu, main) for a page with a left sub-menu.

    Args:
        name: Short page id, makes the container key unique (``submenu_<name>``).
        parent: Where to create the columns (e.g. an ``st.empty()`` placeholder);
            defaults to the current container.

    Returns:
        ``(menu, main)``: the keyed menu container (left) and the main column.
    """
    parent = st if parent is None else parent
    menu_col, _gap, main_col = parent.columns(SUBMENU_RATIO)
    # Style-only HTML goes to Streamlit's event container: no layout space, and it
    # does not replace the content of an st.empty() parent.
    st.html(_CSS)
    menu = menu_col.container(key=f"{KEY_PREFIX}{name}")
    return menu, main_col
