"""Page table of the top navigation: which page a route belongs to."""
from tradinglib import navigation as nav

N = nav.NavPage
PAGES = [
    N('asset', {'asset': 'true'}, 'nav.asset_viewer', nav.ASSETS),
    N('performance', {'performance': 'true'}, 'nav.performance', nav.ASSETS),
    N('perf_all', {'performance': 'true', 'tab': 'all_assets'}, 'nav.perf_tab_all', nav.ASSETS),
    N('summary', {'summary': 'true'}, 'nav.asset_summary', nav.ASSETS),
    N('regime_flow', {'summary': 'true', 'tab': 'flow'}, 'nav.summary_tab_flow', nav.MARKET),
    N('admin_ticker', {'admin': 'true', 'section': 'ticker'}, 'nav.admin_ticker', nav.ADMIN),
    *nav.HIDDEN_ROUTES,
]


def _key(parms):
    p = nav.match_page(parms, PAGES)
    return p.key if p else None


def test_most_specific_page_wins():
    assert _key({'performance': 'true', 'tab': 'all_assets'}) == 'perf_all'
    assert _key({'performance': 'true'}) == 'performance'
    assert _key({'summary': 'true', 'tab': 'flow'}) == 'regime_flow'
    assert _key({'summary': 'true'}) == 'summary'


def test_extra_params_do_not_change_the_page():
    assert _key({'asset': 'true', 'symbol': 'SAP.DE', 'interval': '1d'}) == 'asset'
    assert _key({'admin': 'true', 'section': 'ticker'}) == 'admin_ticker'


def test_symbol_only_is_the_asset_viewer():
    # Old links '/?symbol=X' ended in the router's else branch = Asset Viewer.
    assert _key({'symbol': 'SAP.DE'}) == 'asset'


def test_hidden_routes_are_reachable():
    assert _key({'fear_greed': 'true'}) == 'fear_greed'
    assert _key({'rotation': 'true'}) == 'rotation'


def test_unknown_route_has_no_page():
    # A route key without a page stays on the current page (router decides).
    assert _key({'briefing': 'true'}) is None
    assert _key({}) is None


def test_extras_drop_what_the_path_encodes():
    asset = PAGES[0]
    assert nav.extras({'asset': 'true', 'symbol': 'SAP.DE'}, asset) == {'symbol': 'SAP.DE'}
    perf_all = PAGES[2]
    assert nav.extras({'performance': 'true', 'tab': 'all_assets'}, perf_all) == {}


def test_url_paths_are_unique():
    paths = [p.url_path for p in PAGES]
    assert len(paths) == len(set(paths))


def test_link_opened_before_login_keeps_its_page():
    pages = PAGES + [N('briefing', {'briefing': 'true'}, 'nav.briefing', nav.PORTFOLIO),
                     N('dashboard', {'dashboard': 'true'}, 'nav.dashboard', '')]
    parms = nav.pending_params('briefing', {'date': '2026-12-08', 'kind': 'daily'}, pages)
    assert parms == {'briefing': 'true', 'date': '2026-12-08', 'kind': 'daily'}
    # Without the path only date/kind would be left -> Asset Viewer (the bug)
    assert _key({'date': '2026-12-08', 'kind': 'daily'}) == 'asset'
    assert nav.match_page(parms, pages).key == 'briefing'
    assert nav.pending_params('perf-all', {}, pages) == {'performance': 'true', 'tab': 'all_assets'}
    assert nav.pending_params('/briefing/', None, pages) == {'briefing': 'true'}
    assert nav.pending_params('dashboard', {'x': '1'}, pages) is None
    assert nav.pending_params('nope', {}, pages) is None
    assert nav.pending_params('', {}, pages) is None
