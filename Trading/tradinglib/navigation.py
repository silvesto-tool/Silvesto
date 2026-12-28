"""Page table for the top navigation (st.navigation, position='top').

Every page of the app is one entry: its URL path, the route params the router
in asset_analyzer.TradingApp.render() understands, its menu section and label.
The router itself is unchanged -- st.navigation only decides which route is
active and draws the menu; render() still dispatches on the params.

Pages that are not in the menu (sub-routes, disabled sidebar items, legacy
links) are registered as hidden pages, so a URL or a programmatic switch can
still reach them.

Pure Python apart from build(): match_page()/extras() are unit-tested.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Section keys (locale keys of the menu groups).
MARKET = 'nav.group_market'
ASSETS = 'nav.group_assets'
PORTFOLIO = 'nav.group_portfolio'
ADMIN = 'nav.group_admin'


@dataclass(frozen=True)
class NavPage:
    key: str                      # unique id, also the URL path
    params: dict = field(default_factory=dict)
    label_key: str = ''           # locale key of the menu label
    section: str | None = None    # None = hidden page (not in the menu)

    @property
    def url_path(self) -> str:
        return self.key.replace('_', '-')


# Routes that never appear in the menu but must stay reachable
# (links inside pages, old bookmarks).
HIDDEN_ROUTES = (
    NavPage('rotation', {'rotation': 'true'}),
    NavPage('correlation', {'correlation': 'true'}),
    NavPage('fear_greed', {'fear_greed': 'true'}),
    NavPage('global_rotation', {'global_rotation': 'true'}),
    NavPage('live_chart', {'live_chart': 'true'}),
    NavPage('option_calc', {'option_calc': 'true'}),
    NavPage('cot', {'cot': 'true'}),
)

# Every route key the router knows; a param set containing one of them is a
# route on its own and not an "extra" (symbol, tab, card, ...).
ROUTE_KEYS = frozenset({
    'admin', 'live_chart', 'performance', 'multi', 'own_trades', 'strategy_finder',
    'trading', 'rotation', 'rotation_hub', 'market_overview', 'correlation',
    'fear_greed', 'edge', 'cot', 'global_rotation', 'four_ps', 'risk_profile',
    'sector_compare', 'candidates', 'asset_allocation', 'asset_search', 'compound', 'briefing',
    'withdrawal', 'marketmap', 'summary', 'option_calc', 'dashboard', 'asset', 'my_plan',
    'my_profile', 'crisis_plan',
})


def match_page(parms: dict, pages) -> NavPage | None:
    """The page whose params are all contained in *parms*, most specific first.

    {'performance': 'true', 'tab': 'all_assets'} matches the "all assets" page,
    not plain performance. A param set without any route key (e.g. only
    {'symbol': 'SAP.DE'}) is the Asset Viewer -- the router's else branch.
    None for an empty param set.
    """
    if not parms:
        return None
    best, best_n = None, -1
    for p in pages:
        if not p.params:
            continue
        if all(str(parms.get(k)) == str(v) for k, v in p.params.items()):
            if len(p.params) > best_n:
                best, best_n = p, len(p.params)
    if best is None and not (set(parms) & ROUTE_KEYS):
        best = next((p for p in pages if p.params == {'asset': 'true'}), None)
    return best


def page_by_path(path: str | None, pages) -> NavPage | None:
    """The page served under URL path *path* ('briefing', 'perf-all', ...), None if unknown."""
    path = (path or '').strip('/')
    if not path:
        return None
    return next((p for p in pages if p.url_path == path), None)


def pending_params(path: str | None, query: dict | None, pages) -> dict | None:
    """Route params for a link that was opened before login.

    Without a session the app renders the login page without st.navigation, so
    the rerun after login falls back to the home page and the URL path (e.g.
    /briefing?date=...) would be lost -- only the extra params would survive.
    Returns the page's params plus the link's query params, None for the home
    page or an unknown path.
    """
    page = page_by_path(path, pages)
    if page is None or page.key == 'dashboard' or not page.params:
        return None
    return {**page.params, **(query or {})}


def extras(parms: dict, page: NavPage | None) -> dict:
    """The params that the page's URL path does not already encode."""
    own = page.params if page else {}
    return {k: v for k, v in (parms or {}).items() if k not in own}


def build(items, hidden, home_label: str, t):
    """Create the st.Page objects. Returns (sections dict, {key: (NavPage, StreamlitPage)}).

    *items*: visible NavPage entries in menu order; *hidden*: additional
    NavPage entries routed but not shown. The home page (Dashboard) is the
    default page at '/'.
    """
    import streamlit as st

    def _noop():
        return None

    registry = {}
    home = NavPage('dashboard', {'dashboard': 'true'}, 'nav.dashboard', '')
    home_page = st.Page(_noop, title=home_label, url_path='dashboard', default=True)
    registry[home.key] = (home, home_page)
    sections = {'': [home_page]}
    for p in items:
        if p.key in registry:
            continue
        title = t(p.label_key)
        sp = st.Page(_noop, title=title, url_path=p.url_path)
        registry[p.key] = (p, sp)
        sections.setdefault(t(p.section), []).append(sp)
    for p in hidden:
        if p.key in registry:
            continue
        sp = st.Page(_noop, title=t(p.label_key) if p.label_key else p.key,
                     url_path=p.url_path, visibility='hidden')
        registry[p.key] = (p, sp)
        # Hidden pages still need a section entry to be routable.
        sections.setdefault('', []).append(sp)
    return sections, registry
