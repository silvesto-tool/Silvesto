import os as _os
import re

# Overrides the hardcoded light-mode styles inside the HELP/*.html files.
# Injected AFTER the page's own <style> block would load, and uses !important,
# so it wins regardless of source order. Toggled deterministically from Python
# via set_dark_mode() — no browser-side theme guessing.
_DARK_MODE_CSS = """<style>
body { background: transparent !important; color: #d6dbe4 !important; }
h1 { color: #6fb1ff !important; border-bottom-color: #6fb1ff !important; }
h2 { color: #6fb1ff !important; }
h3 { color: #b8bfc9 !important; }
a  { color: #6fb1ff !important; }
b, strong { color: #f0f3f7 !important; }
code, pre { background: #1c2433 !important; border-color: #3a4560 !important; color: #d8e2f0 !important; }
table { color: #d6dbe4 !important; }
th { background: #1c3252 !important; color: #a8c8f0 !important; border-color: #3a4560 !important; }
td { border-color: #3a4560 !important; background: transparent !important; }
tr:nth-child(even) td { background: #161d2b !important; }
.info { background: #12291b !important; border-left-color: #34a853 !important; color: #c8e6c9 !important; }
.warn { background: #2e2612 !important; border-left-color: #fbbc04 !important; color: #f5e9c0 !important; }
.alert { background: #3a1614 !important; border-left-color: #f28b82 !important; color: #f6d4d1 !important; }
.hero { background: linear-gradient(135deg,#14263f 0%,#0f1c30 100%) !important; border-color: #2a4a7f !important; color: #d6dbe4 !important; }
.step { background: #151c2a !important; border-color: #2e3c58 !important; color: #d6dbe4 !important; }
.step b { color: #6fb1ff !important; }
.tag { background: #1c2c4a !important; border-color: #4a6aba !important; color: #a8c8f0 !important; }
</style>"""

# Module-level flag, set once per render pass (e.g. in system_config.render_help)
# before the load_help calls. Defaults to dark since that is the app default.
DARK_MODE = True


def set_dark_mode(enabled: bool) -> None:
    """Set whether load_help() prepends the dark-mode override CSS."""
    global DARK_MODE
    DARK_MODE = bool(enabled)


def help_exists(module_name: str) -> bool:
    """True when a help page for ``module_name`` exists in any language.

    Lets menus drop entries whose page is not part of this installation (for
    example the help of an extension module that is not installed).
    """
    _help_dir = _os.path.join(_os.path.dirname(__file__), '..', 'HELP')
    try:
        names = _os.listdir(_help_dir)
    except OSError:
        return False
    return any(n == f'{module_name}.html' or
               (n.startswith(f'{module_name}_') and n.endswith('.html')
                and len(n) == len(module_name) + 8)
               for n in names)


def load_help(module_name: str, lang: str | None = None) -> str:
    """Load a help HTML file from the HELP/ folder next to the Trading root.

    Language-aware: prefers ``<module>_<lang>.html`` (e.g. market_map_en.html) and
    falls back to the base ``<module>.html`` when no localised variant exists. The
    base files are German; add ``_en.html`` siblings to provide English versions.
    ``lang`` defaults to the active i18n language. Explicit calls that already carry
    a language suffix (e.g. ``scalable_de``) still resolve via the fallback.
    """
    if lang is None:
        try:
            from tradinglib import i18n
            lang = i18n.current_language()
        except Exception:
            lang = None

    _help_dir = _os.path.join(_os.path.dirname(__file__), '..', 'HELP')
    candidates = []
    if lang:
        candidates.append(f'{module_name}_{lang}.html')
    candidates.append(f'{module_name}.html')

    content = None
    for _name in candidates:
        try:
            with open(_os.path.join(_help_dir, _name), encoding='utf-8') as _f:
                content = _f.read()
            break
        except FileNotFoundError:
            continue
    if content is None:
        try:
            from tradinglib.i18n import t
            text = t('help.missing', module=module_name)
        except Exception:
            text = f'No help available for: {module_name}'
        return f'<p style="color:#888">{text}</p>'
    return (_DARK_MODE_CSS + content) if DARK_MODE else content


# ── Contents of the help dialog ──────────────────────────────────────────────
# One entry per outer tab: (label, pages) with pages = [(page label, module)],
# or (label, module) for a tab that shows one page. system_config.render_help
# draws these; locate() finds where a page sits so ❓ can open it directly.

SCALABLE_TAB = "Scalable"

HELP_TABS = [
    (SCALABLE_TAB, None),            # drawn by system_config._render_scalable_help
    ("Hauptansichten", [
        ("Mein Plan", "my_plan_page"),
        ("Mein Profil", "my_profile_page"),
        ("Krisenplan", "crisis_plan_page"),
        ("Asset Details", "main_page"),
        ("Asset-Suche", "asset_search_page"),
        ("Kandidaten", "candidates_page"),
        ("Risikoprofil", "risk_profile_page"),
        ("Aufteilung", "asset_allocation_page"),
        ("4PS Methode", "four_ps_page"),
        ("Sektorvergleich", "sector_compare_page"),
        ("Dashboard", "banner_page"),
        ("Market Map", "market_map"),
        ("Marktübersicht", "market_overview_page"),
        ("Sektorrotation", "sector_rotation_page"),
        ("Korrelationsindex", "correlation_index_page"),
        ("Fear & Greed Index", "fear_greed_page"),
        ("Global Rotation", "global_rotation_page"),
        ("Edge Scores: COT", "cot_page"),
        ("Edge Scores: Makro", "macro_page"),
        ("Edge Scores: Trend", "trend_page"),
        ("Edge Scores: Gesamt", "total_page"),
        ("Edge Scores: Asset-Scorecard", "asset_card_page"),
        ("Edge Scores: Übersicht", "edge_overview_page"),
        ("Asset Viewer: Scorecard", "ticker_scorecard"),
        ("Regime Flow", "regime_flow_page"),
        ("Performance", "performance_details"),
        ("Asset-Übersicht", "all_assets"),
        ("Eigene Transaktionen", "own_trades_analysis"),
    ]),
    ("Werkzeuge", [
        ("Einstellungen (⚙)", "system_config"),
        ("Zinseszins-Simulation", "compound_simulation"),
        ("Entnahme-Simulator", "withdrawal_simulation"),
        ("Earnings-Kalender", "earnings_calendar"),
        ("Pine Script Export", "pine_exporter"),
        ("KI-Integration", "ai_client"),
        ("Signal-Benachrichtigung", "signal_notifier"),
        ("Datenquellen (FMP / EODHD / CSV)", "providers"),
    ]),
    ("📖 Börsenlexikon", "glossary"),
    ("Strategien & Trading", [
        ("Strategie-Suche", "asset_simulator"),
        ("Multi-Strategien", "multi_transaction"),
        ("Paper / Live Trading", "trading_page"),
    ]),
    ("Administration", [
        ("Übersicht", "admin"),
        ("Scheduler", "admin_scheduler"),
    ]),
    ("CLI-Skripte", [
        ("Kommandozeile (silvesto.py)", "silvesto"),
        ("Performance-Simulation (asset_perf2.py)", "asset_perf2"),
        ("Trading-Agent (run_agent.py)", "run_agent"),
        ("Stop-Loss-Prüfung (check_stoploss.py)", "check_stoploss"),
        ("Datenabruf (get_asset_data.py)", "get_asset_data"),
        ("Asset-Info laden (get_asset_info.py)", "get_asset_info"),
        ("Datenbank initialisieren (seed_db.py)", "seed_db"),
        ("ISIN-Befüllung (backfill_isin.py)", "backfill_isin"),
        ("Scheduler-Daemon (schedserver.py)", "schedserver"),
        ("Anwendung starten (launcher.py)", "launcher"),
        ("Installationsanleitung", "installation"),
        ("Setup & Scheduler (Empfehlungen)", "setup_scheduler"),
    ]),
    ("⚖️ Rechtliches / Legal", "third_party_terms"),
]

# The labels above are German and double as ids (locate, tests). What the dialog
# shows comes from the locale: help.page.<module> for a page, help.group.<id>
# for a tab with several pages; a missing key shows the German label.
_GROUP_IDS = {
    "Hauptansichten": "main",
    "Werkzeuge": "tools",
    "Strategien & Trading": "strategies",
    "Administration": "admin",
    "CLI-Skripte": "cli",
}


def display_label(label: str, pages) -> str:
    """Label of a help tab or page in the active language.

    *pages* is what HELP_TABS holds next to *label*: a module name (one page),
    a list of pages (a group) or None (the Scalable tab, shown as is).
    """
    if isinstance(pages, list):
        key = f"help.group.{_GROUP_IDS.get(label, '')}"
    elif isinstance(pages, str):
        key = f"help.page.{pages}"
    else:
        return label
    try:
        from tradinglib.i18n import t
        text = t(key)
    except Exception:
        return label
    if not text or text == key:
        return label
    # The script name of a CLI page comes from the id, not from the locale:
    # the public locale files must not name scripts that are not exported.
    script = re.search(r" \((\w+\.py)\)$", label)
    if script and script.group(1) not in text:
        text = f"{text} ({script.group(1)})"
    return text


# Feature pages of the Scalable edition's own dialog.
SCALABLE_FEATURES = [
    ("Eigene Transaktionen / Own Transactions", "own_trades_analysis"),
    ("Asset-Ansicht / Asset viewer", "main_page"),
    ("Sektorrotation / Sector rotation", "sector_rotation_page"),
    ("Market Map", "market_map"),
    ("Einmalinvestition / Lump sum", "compound_simulation"),
    ("Entnahme-Simulator / Withdrawal simulator", "withdrawal_simulation"),
    ("Datenquellen (FMP / EODHD / CSV)", "providers"),
]

# Page in the URL -> its help page, in the order of the router in
# asset_analyzer.render (the first set parameter wins there as well).
# None = the page has no help of its own; the dialog opens as before.
ROUTE_HELP = (
    ("admin", "admin"),
    ("live_chart", None),
    ("performance", "performance_details"),
    ("multi", "multi_transaction"),
    ("own_trades", "own_trades_analysis"),
    ("strategy_finder", "asset_simulator"),
    ("trading", "trading_page"),
    ("rotation_hub", None),
    ("rotation", "sector_rotation_page"),
    ("market_overview", "market_overview_page"),
    ("correlation", "correlation_index_page"),
    ("fear_greed", "fear_greed_page"),
    ("edge", "edge"),               # resolved per card below
    ("cot", "edge"),
    ("global_rotation", "global_rotation_page"),
    ("four_ps", "four_ps_page"),
    ("risk_profile", "risk_profile_page"),
    ("sector_compare", "sector_compare_page"),
    ("candidates", "candidates_page"),
    ("asset_search", "asset_search_page"),
    ("compound", "compound_simulation"),
    ("briefing", None),
    ("my_plan", "my_plan_page"),
    ("my_profile", "my_profile_page"),
    ("crisis_plan", "crisis_plan_page"),
    ("asset_allocation", "asset_allocation_page"),
    ("withdrawal", "withdrawal_simulation"),
    ("marketmap", "market_map"),
    ("summary", "summary"),         # only the Regime Flow tab has a page
    ("option_calc", None),
    ("dashboard", "banner_page"),
)

EDGE_CARD_HELP = {"overview": "edge_overview_page", "asset": "asset_card_page",
                  "cot": "cot_page", "macro": "macro_page", "trend": "trend_page",
                  "total": "total_page"}


def help_for(parms: dict, edge_card: str | None = None) -> str | None:
    """Help page for the page shown with the query parameters *parms*.

    *edge_card* is the Edge Scores card chosen in the session (it beats the
    ``card`` parameter there, see edge_scores_page.resolve_card).
    """
    parms = {k: v for k, v in (parms or {}).items() if v not in (None, "", "false")}
    if not parms:
        return "banner_page"                # start page without parameters = dashboard
    for key, module in ROUTE_HELP:
        if not parms.get(key):
            continue
        if module == "edge":
            try:
                from tradinglib.edge_scores_page import resolve_card
                card = resolve_card(parms.get("card"), edge_card)
            except Exception:
                card = edge_card or parms.get("card")
            return EDGE_CARD_HELP.get(card)
        if module == "summary":
            return "regime_flow_page" if parms.get("tab") == "flow" else None
        if key == "performance" and parms.get("tab") in ("all_assets", "etp_assets"):
            return "all_assets"
        if key == "admin" and parms.get("section") == "scheduler":
            return "admin_scheduler"
        return module
    return "main_page"                      # any other parameters: the asset viewer


def locate(module: str | None, tabs=None) -> tuple[str | None, str | None]:
    """(outer tab label, page label) of *module* in *tabs* (default HELP_TABS).

    The page label is None for a tab with a single page; (None, None) when the
    module is not in the dialog or its help file is missing.
    """
    if not module or not help_exists(module):
        return None, None
    for label, pages in (HELP_TABS if tabs is None else tabs):
        if pages == module:
            return label, None
        if isinstance(pages, list):
            for page_label, page_module in pages:
                if page_module == module:
                    return label, page_label
    return None, None
