import time
_RUN_STARTED = time.perf_counter()  # opening of this script run, see tradinglib/app_theme.py
import os
import re
import streamlit as st
from tradinglib import app_theme
# Before the slow imports, so a restarted server does not show the dark default
# first. A tick request has no page to redraw and must not be interrupted.
app_theme.restore_last(_RUN_STARTED, rerun=st.query_params.get('stream') != 'api')
import datetime as dt
import yaml
from yaml.loader import SafeLoader
import json
import pandas
import numpy as np

from streamlit_authenticator import Authenticate
from tradinglib import auth_config_io
# The library rewrites config.yaml on every cookie login; with several tabs
# reconnecting after a restart a reader caught the truncated file. See module.
auth_config_io.install()
from tradinglib import (
    portfolio as po, tiny_chart as tc, tools as ts, admin, market_map as mm, ticker_tools as tt,
    main_page as mp,
    multi_select as ms, search as sr, system_config as sysconf, banner_page as bp,
    graph_tools as gt,
    performance_details as perfdetails, all_assets as aa,
    option_calculator as op, parity as pr, earnings_calendar as ec,
)
from tradinglib.ext_availability import (STRATEGY_ENGINE_AVAILABLE, PAPER_TRADING_AVAILABLE, AI_AVAILABLE,
                                         LIVETICKER_AVAILABLE)
if LIVETICKER_AVAILABLE:  # live ticker extension: page, tick ingest, collector download
    from tradinglib.ext import live_ticker as lt, file_provider as fp, tick_ingest
from tradinglib import app_edition as appedition

# Extension modules — only imported when the files are present
ass = None
mu = None
if STRATEGY_ENGINE_AVAILABLE:
    try:
        from tradinglib.ext import asset_simulator as ass
        from tradinglib.ext import multi_transaction as mu
    except Exception as _e:
        import logging as _log
        _log.getLogger(__name__).warning("Strategy extension modules could not be loaded: %s", _e)
from tradinglib.indicator import indicator
from tradinglib.tiny_chart_grid import ChartsGridRenderer

import pandas as pd
from tradinglib import market_data as md
from tradinglib.fetch_data import FetchData
from concurrent.futures import ThreadPoolExecutor, as_completed
import plotly.express as px
import logging
from tradinglib import logging_config as lgc
from tradinglib import i18n
from tradinglib.i18n import t

# Enable debug logging to the console so module debug statements (e.g. tiny_chart)
# are visible when running Streamlit. Adjust level if too verbose.
lgc.enable_logging(to_console=False, level='DEBUG')


# Entry-page routing: maps the user-facing 'start_page' config value (config.db)
# to the query-param route dict the router in TradingApp.render() understands.
# Keys double as the option list of the ⚙-config selectbox.
_START_PAGE_ROUTES = {
    'my_plan':         {'my_plan': 'true'},
    'my_profile':      {'my_profile': 'true'},
    'crisis_plan':     {'crisis_plan': 'true'},
    'dashboard':       {'dashboard': 'true'},
    'asset':           {'asset': 'true'},
    'summary':         {'summary': 'true'},
    'performance':     {'performance': 'true'},
    'own_trades':      {'own_trades': 'true'},
    'market_overview': {'market_overview': 'true'},
    'marketmap':       {'marketmap': 'true'},
    'rotation':        {'rotation': 'true'},
    'fear_greed':      {'fear_greed': 'true'},
    'edge_scores':     {'edge': 'true'},
    'global_rotation': {'global_rotation': 'true'},
    'asset_search':    {'asset_search': 'true'},
    'four_ps':         {'four_ps': 'true'},
    'candidates':      {'candidates': 'true'},
    'risk_profile':    {'risk_profile': 'true'},
    'sector_compare':  {'sector_compare': 'true'},
    'briefing':        {'briefing': 'true'},
    'asset_allocation': {'asset_allocation': 'true'},
}

# Server-side mobile detection via the request User-Agent. Not 100 % (recent
# iPadOS reports as desktop Safari), but dependency-free and good enough to send
# phones to the compact Asset Viewer on first load.
_MOBILE_UA_RE = re.compile(r'Android|iPhone|iPad|iPod|IEMobile|Opera Mini|Windows Phone', re.I)


def _is_mobile_client() -> bool:
    """True when the request User-Agent looks like a phone/tablet browser."""
    try:
        ua = st.context.headers.get('User-Agent', '') or ''
    except Exception:
        ua = ''
    return bool(_MOBILE_UA_RE.search(ua))


from tradinglib import loading_overlay

_tab_overlay = loading_overlay.tab_overlay


from tradinglib import route_url  # noqa: E402
from tradinglib import navigation as nav  # noqa: E402
from tradinglib import data_ready  # noqa: E402


class PortfolioOptimizer:
    def __init__(self, tickers, investment_per_asset=2000):
        """Set up the optimizer with a ticker list and a per-asset investment budget."""
        self.tickers = tickers
        self.total_budget = len(tickers) * investment_per_asset
        self.results = None
        # When allow_network is False we use only local sqlite data (FetchData)
        # When True we allow network fallbacks via the centralized market_data wrapper
        self.allow_network = True

    def set_allow_network(self, allow: bool):
        """Enable or disable remote provider fallback when local data is unavailable."""
        self.allow_network = bool(allow)

    def fetch_and_calculate(self, period="1y"):
        """Download close prices for all tickers and compute inverse-volatility weights.

        Prefers local SQLite data via FetchData; falls back to the data provider when allow_network=True.
        Returns a DataFrame with Ticker, Gewichtung (%), and Anlagebetrag (€) columns.
        """
        # Use threaded per-ticker local reads to avoid blocking Streamlit main thread
        def _load_series_for_ticker(ticker_symbol: str):
            try:
                # create a fresh FetchData per thread to ensure separate sqlite connections
                fd_thread = FetchData(database_path='database')
                df_t = fd_thread.load_price_data(ticker_symbol, period=period, interval='1d', aggregate=False)
                if df_t is None or df_t.empty:
                    # No local data available.
                    # If network usage is allowed, use the centralized market_data wrapper to fetch remote data.
                    if self.allow_network:
                        df_remote = md.ticker_history(ticker_symbol, period=period, interval='1d')
                        if df_remote is None or df_remote.empty:
                            return None
                        if 'Close' in df_remote.columns:
                            s = df_remote['Close']
                        else:
                            s = df_remote
                    else:
                        # Network disallowed and no local data -> skip this ticker
                        return None
                else:
                    try:
                        df_t.index = pd.to_datetime(df_t.index)
                    except Exception:
                        pass
                    if 'Close' in df_t.columns:
                        s = df_t['Close']
                    else:
                        return None
                # Normalize timezone using a central helper to ensure consistent behavior
                try:
                    from tradinglib.utils import DataUtils
                    DataUtils.normalize_index_to_utc_naive(s)
                except Exception:
                    try:
                        s.index = pd.to_datetime(s.index)
                    except Exception:
                        pass
                s = s.rename(ticker_symbol)
                return s
            except Exception:
                return None

        series_list = []
        max_workers = min(8, max(1, len(self.tickers)))
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = {ex.submit(_load_series_for_ticker, t): t for t in self.tickers}
            for fut in as_completed(futures):
                try:
                    res = fut.result()
                    if res is not None:
                        series_list.append(res)
                except Exception:
                    # ignore individual failures
                    pass

        if series_list:
            df = pd.concat(series_list, axis=1)
        else:
            # fallback: try a bulk remote download only when network use is allowed
            if self.allow_network:
                df = md.download(self.tickers, period=period, interval='1d')
            else:
                # No data available locally and network is disabled -> empty
                df = pd.DataFrame()
        
        # Sicherer Zugriff auf die Schlusskurse (Close)
        # Provider liefern bei mehreren Tickern meist einen MultiIndex (z.B. ['Close', 'AAPL'])
        if isinstance(df, pd.DataFrame) and 'Close' in df.columns:
            data = df['Close']
        else:
            # Fallback falls die Struktur anders ist
            data = df

        # Falls ein Ticker keine Daten hat, wird er hier entfernt, um dropna() nicht zu leeren
        data = data.dropna(axis=1, how='all')
        
        # Tägliche Renditen berechnen
        returns = data.pct_change().dropna()
        
        if returns.empty:
            raise ValueError("Der Dataframe ist leer. Prüfen Sie die Ticker oder den Zeitraum.")

        # Inverse Volatilität berechnen
        volatility = returns.std()
        inv_vol = 1 / volatility
        
        # Gewichtung berechnen (Summe = 1)
        weights = inv_vol / inv_vol.sum()
        
        # Ergebnis-Dataframe bauen
        self.results = pd.DataFrame({
            'Ticker': weights.index,
            'Gewichtung (%)': (weights.values * 100).round(2),
            'Anlagebetrag (€)': (weights.values * self.total_budget).round(2)
        })
        
        return self.results

    def plot_portfolio(self):
        """Build a Plotly donut chart from self.results and store it in self.fig."""
        if self.results is None:
            return
        
        self.fig = px.pie(
            self.results, 
            values='Gewichtung (%)', 
            names='Ticker',
            title=f"Optimierte Portfolio-Verteilung (Gesamtbudget: {self.total_budget} €)",
            hole=0.4,
            template="plotly_white"
        )
        self.fig.update_traces(textinfo='percent+label')
        
# ChartsGridRenderer provided by tradinglib.tiny_chart_grid

class TradingApp:

    login_dialog = st.session_state.get('login', "Login....")
    config_file = 'config.yaml'
    url="/asset?symbol="

    def __init__(self):
        """Configure Streamlit page layout, load config.yaml, and initialize the authenticator."""
        self.title = "Silvesto, your portal for growth."
        if 'title' not in st.session_state:
            st.set_page_config(self.title, page_icon=bp.FAVICON_SVG,
                               initial_sidebar_state='collapsed', layout="wide")
        else:
            st.set_page_config(st.session_state.title, page_icon=bp.FAVICON_SVG,
                               initial_sidebar_state='collapsed', layout="wide")
        self.authentication_status = None
        self.is_admin = False
        self.config = self.load_config()
        self.authenticator = self.init_authenticator()
        self.msg_text = st.empty()
        self.markdown_main() 
        self.lt = None
        self.logger = logging.getLogger(__name__)

    def markdown_main(self):
        """Inject global CSS overrides (transparent header, reduced top padding)."""
        st.markdown(
            """
            <style>
                    .stAppHeader {
                        background-color: rgba(255, 255, 255, 0.0);  /* Transparent background */
                        visibility: visible;  /* Ensure the header is visible */
                    }

                   /* The top navigation lives in the header (3.75rem): content starts
                      right below it; slim side margins instead of Streamlit's 5rem. */
                   .block-container {
                        padding-top: 4rem !important;
                        padding-left: 1.5rem !important;
                        padding-right: 1.5rem !important;
                    }
                    /* Style-only markdown blocks and the login cookie manager show
                       nothing, but each took a 1rem flex gap at the top of every page. */
                    [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style):not(:has([data-testid="stMarkdownContainer"] > :not(style))) {
                        display: none;
                    }
                    [data-testid="stElementContainer"]:has(iframe[title*="CookieManager"]) {
                        position: absolute; height: 0; overflow: hidden;
                    }
                    /* Help / theme / settings / account sit in the header, top right. */
                    [data-testid="stLayoutWrapper"]:has(> .st-key-app_toolbar) { display: contents; }
                    .st-key-app_toolbar {
                        position: fixed; top: 0.6rem; right: 3.25rem; z-index: 999991;
                        width: auto !important;
                    }
                    [data-testid="stAppDeployButton"] { display: none; }
                    @media (max-width: 900px) {
                        /* z-index also applies to static flex items: without the reset the
                           toolbar covers the first entry of the opened mobile menu. */
                        .st-key-app_toolbar { position: static; z-index: auto; }
                    }
                    /* Pull sidebar logo to top — remove Streamlit's default gap */
                    section[data-testid="stSidebar"] > div:first-child {
                        padding-top: 0 !important;
                    }
                    [data-testid="stSidebarContent"] {
                        padding-top: 0 !important;
                    }
                    [data-testid="stSidebarUserContent"] {
                        padding-top: 0.75rem !important;
                    }
            </style>
            """,
            unsafe_allow_html=True,
        )
        # Always one element here, on or off: a changing element count at the top
        # would shift everything below between reruns.
        # The user's setting is read from the session's username, i.e. before the
        # login of this run is processed; on the very first load the overlay is on.
        _on = loading_overlay.read_setting(st.session_state.get('username'))
        st.markdown(loading_overlay.SPINNER_CSS if _on else '<style></style>',
                    unsafe_allow_html=True)

        
    def load_config(self):
        """Parse config.yaml and return the configuration dict."""
        config = auth_config_io.read_config(ts.Tools().get_path('', self.config_file))
        self._warn_insecure_defaults(config)
        return config

    def _warn_insecure_defaults(self, config):
        """Log a loud warning if config.yaml still uses the placeholder cookie key.

        Older installs were created with a fixed cookie signing key
        (`trading_app_secret_key_change_me`) baked into the public repo. Anyone
        who knows it can forge valid auth JWTs, so an unchanged key is a full
        auth bypass on a network-reachable deployment.
        """
        try:
            cookie_key = config.get('cookie', {}).get('key', '')
        except AttributeError:
            return
        if cookie_key == 'trading_app_secret_key_change_me':
            logging.getLogger(__name__).warning(
                "SECURITY: config.yaml uses the default cookie signing key — "
                "anyone with the public repo can forge admin sessions. "
                "Replace cookie.key with a random value, e.g. "
                "python -c \"import secrets; print(secrets.token_hex(32))\""
            )

    def local_css(self, file_name):
        """Inject a local CSS file into the Streamlit app via st.markdown."""
        with open(file_name) as f:
            st.markdown(f"<style>{f.read()}</style>", unsafe_allow_html=True)

    def init_authenticator(self):
        """Create and return a streamlit-authenticator Authenticate instance from config.yaml."""
        return Authenticate(
            ts.Tools().get_path('', self.config_file),
            self.config['cookie']['name'],
            self.config['cookie']['key'],
            self.config['cookie']['expiry_days'],
        )
    
    def init_session(self):
        """Read username, auth status, and admin flag from session_state and build SystemConfig."""
        self.username = st.session_state.get("username", 'api_key')
        self.authentication_status = st.session_state.get("authentication_status", None)
        self.is_admin = st.session_state.get("is_admin", False)
        self.sys_config = sysconf.SystemConfig(username=self.username, is_admin=self.is_admin)
#        if self.rt_prices and sys.platform == 'win32':
    
    def _render_sample_depot_bar(self):
        """Note + reset for users on an own sample depot (non-admins)."""
        from tradinglib import depot
        if not depot.uses_own_db(self.username, self.is_admin):
            return
        done = st.session_state.pop('_sample_depot_reset', None)
        if done is not None:
            st.success(t('own_trades.sample_reset_done', n=done))
        c1, c2 = st.columns([0.8, 0.2], vertical_alignment='center')
        c1.info(t('own_trades.sample_info'))
        with c2.popover(t('own_trades.sample_reset_btn'), use_container_width=True):
            st.write(t('own_trades.sample_reset_confirm'))
            if st.button(t('own_trades.sample_reset_go'), type='primary',
                         key='sample_depot_reset'):
                st.session_state['_sample_depot_reset'] = depot.reset(self.username, self.is_admin)
                st.rerun()

    def set_page_title(self, title=None, icon=None):
        """Update the sidebar header with the active page title."""
        if title:
            st.session_state['title'] = title
        if icon:
            st.session_state['icon'] = icon
        if getattr(self, 'sidebar_header', None) is not None:
            self.sidebar_header.markdown(f"""<h2>{t('page.selected_view', title=title)}</h2>""", unsafe_allow_html=True)
#        self.sidebar_header.write(f"{title}\n")    
        
    def set_page_config(self, title):
        """Attempt to set the Streamlit page config and update the sidebar header title."""
        try:
            st.set_page_config(title, page_icon=bp.FAVICON_SVG, layout="wide",
                               initial_sidebar_state='collapsed')
        except Exception:
            pass
        self.set_page_title(title)

        
    def _shared_route(self, parms: dict) -> bool:
        """Handle ``?shared=<token>``; True when the read-only guest view was rendered.

        Logged in: the link becomes the normal Asset Viewer route (token left unused).
        Guest: the token is redeemed once, the view is kept in the session for
        reruns -- and only this one asset is reachable; nothing else is rendered.
        """
        from tradinglib import share_links, shared_view
        token = parms.get('shared')
        if self.authentication_status:
            st.session_state.pop('_shared_view', None)
            if token:
                tk = share_links.peek(token)
                route = {'asset': 'true', 'symbol': tk, 'details': 'true'} if tk else {}
                parms.clear()
                parms.update(route)
                if route:
                    st.session_state['_nav_params'] = route
                else:
                    st.session_state.pop('_nav_params', None)
            return False

        view = st.session_state.get('_shared_view')
        if token and (not view or view.get('hash') != share_links._hash(token)):
            got = share_links.redeem(token)
            if got:
                view = {**got, 'hash': share_links._hash(token)}
                st.session_state['_shared_view'] = view
            elif not view:
                # Used, expired or unknown: say so and fall through to the login page.
                st.session_state.pop('_nav_params', None)
                parms.clear()
                st.warning(t('shared.invalid'))
                return False
        if not view:
            return False
        # The link owner's language, not the anonymous session's default.
        try:
            _lang = sysconf.SystemConfig(username=view['username'],
                                         bare_mode=True).get_value('language', '')
            if _lang:
                i18n.load_language(_lang)
        except Exception:
            pass
        self.set_page_config(t('page.shared'))
        shared_view.render(view['username'], view['ticker'])
        return True

    def login_overlay(self):
        """Process the session cookie without rendering any UI widget.

        The visible login widget is rendered by BannerPage / WelcomePage in the
        header row (next to the language selector).
        """
        try:
            self.authenticator.login(location='unrendered')
        except Exception as exc:
            self.logger.warning("Login (unrendered) error: %s", exc)
        self.init_session()
        self.sys_config = sysconf.SystemConfig(username=self.username, is_admin=self.is_admin)

    # get_selectors moved to tradinglib.tiny_chart_grid.ChartsGridRenderer

    @st.fragment(run_every='300s')
    def render_chart(self, index_columns, region=st):
        """Render a tiny trend chart for index_columns, auto-refreshing every 5 minutes."""
        if not index_columns == 'ANY':

                renderer = ChartsGridRenderer()
                (interval, period, overlays, oszilators) = renderer.get_selectors(self.sys_config)

                # Overlays/Oszillatoren, die der User auf "nur berechnen, nicht
                # zeichnen" gestellt hat (⚙-Dialog → overlay_no_plot /
                # oszilator_no_plot), dürfen — wie im Asset Viewer — nicht geplottet
                # werden. Ohne das zeigt die Market-Map-Grafik mehr Linien
                # (z.B. Trend-/Regressionslinien) als die Detailseite für denselben
                # Ticker. Mirrors main_page.py's hide_details path.
                def _no_plot_set(conf_key):
                    raw = self.sys_config.get_value(conf_key, [])
                    return {str(n).lower() for n in raw} if isinstance(raw, list) else set()
                _ov_no_plot = _no_plot_set('overlay_no_plot')
                _oz_no_plot = _no_plot_set('oszilator_no_plot')
                no_plot_overlays = [n for n in overlays if str(n).lower() in _ov_no_plot]
                no_plot_oszilators = [n for n in oszilators if str(n).lower() in _oz_no_plot]

                # username durchreichen, sonst liest tiny_chart die Indikator-Params
                # (z.B. markov forecast_pos/show_matrix) aus der leeren Default-Config
                # statt aus der User-Config → Forecast oben-rechts + Matrix sichtbar.
                fig = tc.tiny_chart( f'{index_columns}',f' {interval}/{period} trend',period,interval,True, True,range_breaks=True,add_sub_plots=oszilators, add_overlays=overlays,no_plot_overlays=no_plot_overlays,no_plot_oszilators=no_plot_oszilators,username=self.username,url=f"{self.url}").fig
                if fig is None:
                    region.info(t('main.no_data', ticker=index_columns))
                    return
                region.plotly_chart(fig,
                    use_container_width = True,
                    theme="streamlit",
                    config = gt.chart_config,
                )
                st.write(f'Last page refresh: {dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    
    @st.fragment(run_every='120s')
    def live_chart(self, region=st):
        """Render the live ticker strip, auto-refreshing every 2 minutes."""
        if self.lt == None:
            
            self.lt = lt.LiveTicker(init=True,username=self.username, is_admin=self.is_admin, days_back=10)
        self.lt.render(region=region)                                       
        pass
    
    def _portfolio_sources(self) -> list:
        """Depots this user may see in portfolio views (market map, regime flow).

        Follows the rights of the portfolio pages: own transactions where the user
        sees that page, the paper account and Multi Strategies only with their feature.
        """
        sources = []
        if self.is_admin or appedition.IS_SCALABLE:
            sources.append('own')
        if self.is_admin and PAPER_TRADING_AVAILABLE:
            sources.append('paper')
        if self.is_admin and STRATEGY_ENGINE_AVAILABLE:
            sources.append('multi')
        return sources

    def render_summary(self):
        """Render the market summary overview. Regime Flow is a separate sidebar entry."""
        self._render_summary_overview()

    @staticmethod
    def _summary_sector_filter(tickers_csv: str) -> str:
        """Sector selectbox of the asset summary; returns the filtered ticker list."""
        from tradinglib.sector_compare import sector_of
        tickers = [x.strip() for x in tickers_csv.split(',') if x.strip()]
        sectors = sector_of(tickers)
        found = {sectors.get(tk, '') for tk in tickers}
        if len(found) < 2:
            return tickers_csv
        options = [None] + sorted(found, key=lambda s: (s == '', s))
        if st.session_state.get('summary_sector') not in options:
            st.session_state['summary_sector'] = None
        sel = st.selectbox(
            t('summary.sector'), options, key='summary_sector',
            # no counts in the labels: the browser keeps the choice by its label
            format_func=lambda s: t('summary.sector_all') if s is None else s or t('summary.sector_none'))
        if sel is None:
            return tickers_csv
        return ', '.join(tk for tk in tickers if sectors.get(tk, '') == sel)

    def _render_summary_overview(self):
        """Original summary content: portfolio optimizer, optional earnings, chart grid."""
        def get_earings():
            past = 1
            future = 1
            eca = ec.EarningsCalendar(tickers=tickers, past_quarters=past, future_quarters=future)
            eca.run_app()

        mkt = sr.MarketSearch(show_market_only=True, hide_render=True)

        results = mkt.get_index_list()
        pos = 1
        selected_ticker = 'INDEX'
        allow_show_earnings = False
        try:
            pos = results.index(selected_ticker)
        except Exception:
            pass

        sel = st.empty()
        (sel_m, _, sel_e, _, sel_a) = sel.columns([0.4,0.05,0.4,0.05,0.1])
        from tradinglib import summary_sources as ss
        # Multi Strategies only for those who see that page.
        _ms_ok = self.is_admin and STRATEGY_ENGINE_AVAILABLE
        source = sel_m.radio(
            t('summary.source'), [s for s in ss.SOURCES if s != 'multi' or _ms_ok], horizontal=True,
            format_func=lambda s: t(f'summary.source_{s}'), key='summary_source',
        )
        show_earnings = sel_e.checkbox(t('summary.earnings_calendar'), allow_show_earnings)
        show_assets = sel_a.button(t('summary.show_assets'))

        monitored_assets = self.sys_config.get_value("monitored_assets",'')
        trade_tickers = None
        start_dates = None
        # Selection handed over by the sector comparison; stays until it is discarded.
        preset = st.session_state.get('_summary_preset')
        if preset:
            _pc1, _pc2 = st.columns([0.8, 0.2])
            _pc1.info(t('summary.preset', label=preset['label'], n=len(preset['tickers'])))
            _pc2.button(t('summary.preset_drop'), key='summary_preset_drop',
                        on_click=lambda: st.session_state.pop('_summary_preset', None))
            trade_tickers = list(preset['tickers'])
        elif source in ('own', 'paper', 'multi'):
            open_only = sel_e.checkbox(t('summary.open_only'), True, key='summary_open_only')
            _user = self.username
            starts = {'own': lambda: ss.own_trade_starts(username=_user),
                      'paper': ss.paper_trade_starts,
                      'multi': ss.multi_strategy_starts}[source]
            if sel_e.checkbox(t('summary.since_buy'), False, key='summary_since_buy',
                              help=t('summary.since_buy_help')):
                start_dates = starts()
            fetch = {'own': lambda open_only: ss.own_trade_tickers(open_only, username=_user),
                     'paper': ss.paper_trade_tickers,
                     'multi': ss.multi_strategy_tickers}[source]
            trade_tickers = fetch(open_only=open_only)
            if not trade_tickers:
                st.info(t('summary.no_trade_assets'))
                return

        if trade_tickers is not None:
            default_tickers = ", ".join(trade_tickers)
        elif source == 'market' or monitored_assets == "":
            if results:
                selected_ticker = st.selectbox(
                    t('summary.select_market'),
                    results,
                    index=pos
                )
            mkt.get_df(index=selected_ticker,q=7)
            # Fresh installation: the group lists its members, but there is nothing to show yet.
            if 'ticker' not in mkt.df.columns or data_ready.missing(('info',)):
                data_ready.require(('prices', 'info'))
                return
            tickers = list(mkt.df['ticker'])
            tickers.sort()
            default_tickers = ", ".join(tickers)
        else:
            default_tickers = monitored_assets

        default_tickers = self._summary_sector_filter(default_tickers)

        # Members and weighting share one collapsed expander; the label carries the
        # count of the default list (the input inside may change it on this run).
        _n_default = len([x for x in default_tickers.split(',') if x.strip()])
        with st.expander(t('summary.members_expander', n=_n_default), expanded=False):
            ti = st.text_input(t('summary.members'), default_tickers)
            tickers = [tck.strip() for tck in ti.split(',') if tck.strip()]

            if tickers:
                # Create optimizer and set whether network access is allowed from system config
                optimizer = PortfolioOptimizer(tickers, investment_per_asset=2000)
                try:
                    allow_net = self.sys_config.get_value('allow_network', True)
                    optimizer.set_allow_network(allow_net)
                except Exception:
                    # keep default if sys_config unavailable
                    pass
                try:
                    df_results = optimizer.fetch_and_calculate(period="1mo")
                    st.dataframe(df_results)
                except ValueError:
                    st.warning(t('summary.no_price_data'))

        if not tickers:
            st.warning(t('summary.empty_group'))
            return
        tst = """
        optimizer.plot_portfolio()
        st.plotly_chart(
            optimizer.fig,
            use_container_width = True,
            theme="streamlit",
            config = gt.chart_config,
        )
        """

        if show_earnings:
            if "^GDAXI" in tickers:
                allow_show_earnings = False
            with st.spinner(t('summary.wait_earnings'), show_time=True):
                try:       
                    get_earings()
                except Exception as e:
                    print(e)
                    pass
        renderer = ChartsGridRenderer()
        (interval, period, overlays, oszilators) = renderer.get_selectors(self.sys_config)
        no_plot_overlays, no_plot_oszilators = renderer.no_plot_overlays, renderer.no_plot_oszilators
        show_score = st.checkbox(t('summary.show_score'), True, key='summary_show_score',
                                 help=t('summary.score_help'))

        # Batch HTML-Reports für die (Monitored-)Assets — sequenziell, resumebar
        # nach AI-Limits. Nur mit der KI-Erweiterung (wie der Einzel-Asset-KI-Tab).
        try:
            from tradinglib.ext import batch_reports as br
            br.render_batch_report_ui(
                st, tickers, self.sys_config, self.username,
                interval, period, overlays, oszilators,
            )
        except Exception as _e:
            logging.getLogger(__name__).debug("batch report UI failed: %s", _e, exc_info=True)

        if show_assets:
            # mkt.df is the name source for the chart titles below. (A risk-parity
            # weighting used to be computed here and never shown -- removed, it
            # only downloaded prices.)
            try:
                if '^GDAXI' not in tickers:
                    mkt.get_df(index=selected_ticker, q=6)
            except Exception:
                pass

            _spin = st.empty()
            _total = len(tickers)

            def _graphs_progress(done, total):
                _spin.markdown(
                    _tab_overlay(f"{t('summary.wait_graphs')} ({done}/{total})"),
                    unsafe_allow_html=True,
                )

            _graphs_progress(0, _total)
            renderer = ChartsGridRenderer(columns=2)
            renderer.render(
                tickers=tickers,
                mkt=mkt,
                tc=tc,
                period=period,
                interval=interval,
                overlays=overlays,
                oszilators=oszilators,
                username=self.username,
                url=self.url,
                chart_config=gt.chart_config,
                progress_callback=_graphs_progress,
                start_dates=start_dates,
                show_signals=True,
                no_plot_overlays=no_plot_overlays,
                no_plot_oszilators=no_plot_oszilators,
                show_score=show_score,
            )
            _spin.empty()

            st.write(t('summary.last_chart_update', ts=dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    
    def _nav_items(self):
        """Menu entries for the top navigation: (visible, hidden) lists of NavPage.

        Same items and conditions as the former sidebar. Entries switched off in
        Admin → System → "Sidebar menu" stay routable as hidden pages.
        """
        N = nav.NavPage
        vis, hid = [], list(nav.HIDDEN_ROUTES)

        def add(cond, page):
            (vis if cond else hid).append(page)

        if appedition.IS_SCALABLE:
            add(True, N('own_trades', {'own_trades': 'true'}, 'nav.own_transactions', nav.PORTFOLIO))
            add(True, N('withdrawal', {'withdrawal': 'true'}, 'nav.withdrawal_simulation', nav.PORTFOLIO))
            add(True, N('asset', {'asset': 'true'}, 'nav.asset_viewer', nav.ASSETS))
            add(True, N('asset_search', {'asset_search': 'true'}, 'nav.asset_search', nav.ASSETS))
            add(True, N('compound', {'compound': 'true'}, 'nav.compound_simulation', nav.ASSETS))
            add(AI_AVAILABLE, N('market_overview', {'market_overview': 'true'}, 'nav.market_overview', nav.MARKET))
            add(True, N('rotation_hub', {'rotation_hub': 'true'}, 'nav.rotation_hub', nav.MARKET))
            add(True, N('marketmap', {'marketmap': 'true'}, 'nav.market_map', nav.MARKET))
            add(True, N('edge', {'edge': 'true'}, 'nav.edge_scores', nav.MARKET))
            return vis, hid

        sb = sysconf.SystemConfig.sidebar_menu_config().get_sidebar_items()
        se = STRATEGY_ENGINE_AVAILABLE
        pt = PAPER_TRADING_AVAILABLE
        adm = self.is_admin
        # Menu level "simple": only the pages of the guided path (plus Admin for admins);
        # the others stay routable as hidden pages, so links inside pages keep working.
        from tradinglib import my_profile as _mf
        simple = _mf.menu_mode(self.username, adm) == _mf.SIMPLE

        def add(cond, page):
            if cond and simple and page.section != nav.ADMIN and not _mf.visible_in(_mf.SIMPLE, page.key):
                cond = False
            (vis if cond else hid).append(page)

        # ── My plan: next to the dashboard, outside the groups (the guided path for new users)
        add(sb.get('my_plan'), N('my_plan', {'my_plan': 'true'}, 'nav.my_plan', ''))
        # ── Markt
        add(sb.get('marketmap'), N('marketmap', {'marketmap': 'true'}, 'nav.market_map', nav.MARKET))
        add(any(sb.get(k) for k in ('rotation', 'correlation', 'fear_greed', 'global_rotation')),
            N('rotation_hub', {'rotation_hub': 'true'}, 'nav.rotation_hub', nav.MARKET))
        add(sb.get('summary'), N('regime_flow', {'summary': 'true', 'tab': 'flow'}, 'nav.summary_tab_flow', nav.MARKET))
        add(AI_AVAILABLE and sb.get('market_overview'), N('market_overview', {'market_overview': 'true'}, 'nav.market_overview', nav.MARKET))
        add(sb.get('edge_scores'), N('edge', {'edge': 'true'}, 'nav.edge_scores', nav.MARKET))
        # ── Assets & Performance
        add(sb.get('asset'), N('asset', {'asset': 'true'}, 'nav.asset_viewer', nav.ASSETS))
        add(sb.get('asset_search'), N('asset_search', {'asset_search': 'true'}, 'nav.asset_search', nav.ASSETS))
        add(sb.get('candidates'), N('candidates', {'candidates': 'true'}, 'nav.candidates', nav.ASSETS))
        add(sb.get('four_ps'), N('four_ps', {'four_ps': 'true'}, 'nav.four_ps', nav.ASSETS))
        add(sb.get('sector_compare'), N('sector_compare', {'sector_compare': 'true'}, 'nav.sector_compare', nav.ASSETS))
        add(sb.get('summary'), N('summary', {'summary': 'true'}, 'nav.asset_summary', nav.ASSETS))
        add(sb.get('performance'), N('performance', {'performance': 'true'}, 'nav.performance', nav.ASSETS))
        if adm:
            add(sb.get('performance'), N('perf_all', {'performance': 'true', 'tab': 'all_assets'}, 'nav.perf_tab_all', nav.ASSETS))
            add(sb.get('performance'), N('perf_etp', {'performance': 'true', 'tab': 'etp_assets'}, 'nav.perf_tab_etp', nav.ASSETS))
        add(sb.get('compound'), N('compound', {'compound': 'true'}, 'nav.compound_simulation', nav.ASSETS))
        # ── Portfolio (admins see the whole group; everybody the briefing, risk
        #    profile, own transactions and the withdrawal simulator). Non-admins work on an own sample depot
        #    (tradinglib.depot), never on the admins' trades.db.
        add(sb.get('my_profile'), N('my_profile', {'my_profile': 'true'}, 'nav.my_profile', nav.PORTFOLIO))
        add(sb.get('crisis_plan'), N('crisis_plan', {'crisis_plan': 'true'}, 'nav.crisis_plan', nav.PORTFOLIO))
        add(sb.get('briefing'), N('briefing', {'briefing': 'true'}, 'nav.briefing', nav.PORTFOLIO))
        add(sb.get('asset_allocation'), N('asset_allocation', {'asset_allocation': 'true'}, 'nav.asset_allocation', nav.PORTFOLIO))
        add(sb.get('risk_profile'), N('risk_profile', {'risk_profile': 'true'}, 'nav.risk_profile', nav.PORTFOLIO))
        add(adm and sb.get('strategy_finder') and se, N('strategy_finder', {'strategy_finder': 'true'}, 'nav.strategy_finder', nav.PORTFOLIO))
        add(adm and sb.get('multi') and se, N('multi', {'multi': 'true'}, 'nav.multi_strategies', nav.PORTFOLIO))
        add(adm and sb.get('trading') and pt, N('trading', {'trading': 'true'}, 'nav.trading', nav.PORTFOLIO))
        add(sb.get('own_trades'), N('own_trades', {'own_trades': 'true'}, 'nav.own_transactions', nav.PORTFOLIO))
        add(sb.get('withdrawal'), N('withdrawal', {'withdrawal': 'true'}, 'nav.withdrawal_simulation', nav.PORTFOLIO))
        # ── Admin (always last, admins only -- not even hidden for others)
        if adm:
            for sec in ('ticker', 'database', 'credentials', 'system', 'scheduler', 'pine'):
                add(sb.get(f'admin_{sec}'), N(f'admin_{sec}', {'admin': 'true', 'section': sec}, f'nav.admin_{sec}', nav.ADMIN))
        return vis, hid

    @staticmethod
    def _remember_link_path():
        """Keep the URL path a session was opened with (e.g. /briefing?date=...).

        Without a session the app runs without st.navigation. That first run is
        often cut short by a rerun (cookie component), and every later run
        carries the home page's script hash instead of the path -- after login
        the app would land on the dashboard with only date/kind left (= Asset
        Viewer). Only the very first run of a session knows the path, so it is
        read before anything else; _resolve_navigation() consumes it once.
        """
        if st.session_state.get('_link_seen'):
            return
        st.session_state['_link_seen'] = True
        try:
            from streamlit.runtime.scriptrunner import get_script_run_ctx
            ctx = get_script_run_ctx()
            name = ctx.pages_manager.intended_page_name if ctx else None
        except Exception:
            name = None
        if name and name.strip('/') not in ('', 'dashboard'):
            st.session_state['_pending_link'] = (name, st.query_params.to_dict())

    def _resolve_navigation(self, parms):
        """Draw the top menu and return the active route params.

        - Menu click or fresh load: params = the page's route + the URL's extra
          params (symbol, tab, ...). On the home page ('/') old links with
          ?asset=true etc. are honoured; without params the entry page applies.
        - Rerun on the same page: the params of the session (widgets, tabs).
        - Code that set st.session_state['_nav_params'] to another route (links
          inside pages) is moved to that route's page, so menu and URL follow.
        """
        vis, hid = self._nav_items()
        sections, registry = nav.build(vis, hid, t('nav.dashboard'), t)
        pg = st.navigation(sections, position='top')
        cur_key = next((k for k, (_, sp) in registry.items() if sp.url_path == pg.url_path), 'dashboard')
        cur_nav = registry[cur_key][0]
        pages = [p for p, _ in registry.values()]

        last = st.session_state.get('_nav_page')
        pending = st.session_state.pop('_pending_link', None)
        pending_parms = nav.pending_params(*pending, pages) if pending else None
        if pending_parms:
            parms = pending_parms                # link opened before login (Pushover)
        elif last != cur_key:
            qp = st.query_params.to_dict()
            if cur_key == 'dashboard':
                # '/' : legacy links (asset?symbol=…) or the entry page
                # Entry page only on a fresh load; a click on "Dashboard" means the dashboard.
                if qp:
                    parms = qp
                elif last is None:
                    parms = parms or self._resolve_entry_route()
                else:
                    parms = {'dashboard': 'true'}
            elif set(qp) & nav.ROUTE_KEYS and nav.match_page(qp, pages) not in (None, cur_nav):
                parms = qp                       # link with another route on this path
            else:
                parms = {**cur_nav.params, **qp}
        else:
            parms = st.session_state.get('_nav_params') or parms or dict(cur_nav.params)

        target = nav.match_page(parms, pages)
        if target is not None and target.key != cur_key:
            st.session_state['_nav_page'] = target.key
            st.session_state['_nav_params'] = parms
            # After the switch the browser shows the bare path; write the extras
            # once more (only when there are any -- each write is a history entry).
            st.session_state['_nav_force_url'] = bool(nav.extras(parms, target))
            st.switch_page(registry[target.key][1], query_params=nav.extras(parms, target))
        st.session_state['_nav_page'] = cur_key
        st.session_state['_nav_params'] = parms
        self._nav_extras = nav.extras(parms, target or cur_nav)
        return parms

    def _render_toolbar(self, parms=None):
        """Slim row above every page: page title (optional) left, icons right.

        Replaces the former sidebar: Help, theme, settings and an account menu
        (external links, logout, session expiry). The account menu is a popover
        filled at the end of render() (self._account_box).
        """
        _theme_mode = self.sys_config.get_value('theme_mode', 'dark')
        _is_dark = _theme_mode != 'light'
        # On every run: the theme is global to the server and another user may have
        # changed it. The first run of a session starts over if it shows the wrong one.
        app_theme.sync_session(_theme_mode, _RUN_STARTED)

        _show_hdr = str(self.sys_config.get_value('show_view_header', False)).lower() in ('true', '1', 'yes', 'on')
        _logo_mode, _, _ = bp.logo_settings(self.sys_config)
        # Logo / page title only when switched on -- an empty row would cost space.
        self.sidebar_header = None
        if _logo_mode in ('sidebar', 'both') or _show_hdr:
            with st.container():
                if _logo_mode in ('sidebar', 'both'):
                    bp.render_logo(region=st, max_width="140px", margin_bottom="0")
                self.sidebar_header = st.empty() if _show_hdr else None
        # Icons: CSS (markdown_main) pins this container into the header.
        with st.container(key='app_toolbar', horizontal=True, horizontal_alignment='right',
                          vertical_alignment='center', gap='small'):
            if not appedition.IS_SCALABLE:
                # Simple menu: say that pages are hidden and offer all of them in one click.
                from tradinglib import my_profile as _mf
                if _mf.menu_mode(self.username, self.is_admin) == _mf.SIMPLE:
                    st.button(t('nav.all_pages'), icon=':material/menu_open:', key='_nav_all_pages',
                              type='tertiary', help=t('nav.all_pages_help'),
                              on_click=_mf.save_menu_mode, args=(self.username, _mf.WORKSHOP))
            if st.button(":material/help:", key='_nav_help', help=t('nav.help'), type='tertiary'):
                # Opens on the help of the page on screen. *parms* is the resolved
                # route: the URL holds it in the path, its ?… only the extras.
                from tradinglib import help_text
                self.sys_config.render_help(help_text.help_for(
                    parms if parms is not None else st.query_params.to_dict(),
                    st.session_state.get('_edge_card')))
            _theme_help = "Zu Light Mode wechseln" if _is_dark else "Zu Dark Mode wechseln"
            if st.button(":material/light_mode:" if _is_dark else ":material/dark_mode:",
                         key='_nav_theme', help=_theme_help, type='tertiary'):
                _new_mode = 'light' if _is_dark else 'dark'
                self.sys_config.set_value('theme_mode', _new_mode)
                app_theme.apply(_new_mode)
                app_theme.remember(_new_mode)
                st.rerun()
            if st.button(":material/settings:", key='_nav_settings', help=t('nav.settings'), type='tertiary'):
                self.sys_config.render()
            self._account_box = st.popover(":material/account_circle:", help=self.username)

    def _fill_account_box(self):
        """External links, logout and session expiry inside the account popover."""
        box = getattr(self, '_account_box', None)
        if box is None:
            self.authenticator.logout('Logout', 'sidebar')
            return
        with box:
            st.caption(self.username)
            if not appedition.IS_SCALABLE:
                # Menu level: the guided pages only or every page (stored per user).
                from tradinglib import my_profile as _mf
                _mode = _mf.menu_mode(self.username, self.is_admin)
                _other = _mf.WORKSHOP if _mode == _mf.SIMPLE else _mf.SIMPLE
                st.button(t(f'prof.menu_switch_{_other}'), key='_menu_mode_switch', type='tertiary',
                          help=t('prof.menu_help'), on_click=_mf.save_menu_mode, args=(self.username, _other))
            _links_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'external_links.json')
            try:
                with open(_links_file, encoding='utf-8') as _f:
                    external_links = {e['label']: e['url'] for e in json.load(_f)}
            except Exception:
                external_links = {}
            if external_links:
                from tradinglib import external_links as _ext
                _ext_url = _ext.link_picker(st, external_links, t('nav.external_links'),
                                            t('nav.external_links_placeholder'))
                if _ext_url:
                    _ext.open_in_new_tab(_ext_url)
            self.authenticator.logout('Logout', 'main')
            try:
                import jwt as _jwt
                _raw = st.context.cookies.get(self.config['cookie']['name'])
                if _raw:
                    _tok = _jwt.decode(_raw, self.config['cookie']['key'], algorithms=['HS256'])
                    _exp = dt.datetime.fromtimestamp(_tok['exp_date'])
                    st.caption(t('session.expires_at', dt=_exp.strftime('%Y-%m-%d %H:%M')))
                else:
                    st.caption(t('session.expires_in', days=self.config['cookie']['expiry_days']))
            except Exception:
                st.caption(t('session.expires_in', days=self.config['cookie']['expiry_days']))

    def show_navigation_links(self):
        """Global CSS for the page chrome (style.css, watermark).

        The menu itself is the top navigation (_resolve_navigation), the icons
        sit in the toolbar (_render_toolbar); the sidebar is no longer used.
        """
        self.local_css("style.css")
        _logo_mode, _wm_size, _wm_opacity = bp.logo_settings(self.sys_config)
        if _logo_mode in ('watermark', 'both'):
            st.markdown('<style>' + bp.watermark_css(_wm_size, _wm_opacity) + '</style>',
                        unsafe_allow_html=True)

    
#    @st.fragment(run_every='30s')
#    def update_price(self, region = st):

#        symbols = self.lt.symbol_list
#        for symbol in symbols:
#            price_line += f"- {symbol} : {df['price']} @ {df['timestamp'][10:]} - "

#        self.lt.render()


    def _resolve_entry_route(self):
        """Pick the entry page for a fresh load without an explicit route.

        Mobile clients always land on the Asset Viewer (compact, touch-first);
        otherwise the user-configured 'start_page' (config.db) decides, falling
        back to the Dashboard. Requires self.sys_config, so call only after login.
        """
        if _is_mobile_client():
            return {'asset': 'true'}
        # New users land on "My plan" (the guided path); the Scalable edition has no such page.
        default = 'dashboard' if appedition.IS_SCALABLE else 'my_plan'
        start = str(self.sys_config.get_value('start_page', default)).strip()
        return dict(_START_PAGE_ROUTES.get(start, {'dashboard': 'true'}))

    def render(self):
        """Route the request to the correct page based on URL query parameters.

        Handles login, all main pages (admin, performance, strategies, own trades,
        sector rotation, market map, summary, …), and the API stream endpoint.
        """
        from tradinglib.first_run import maybe_show_setup
        if maybe_show_setup():
            st.stop()

        # Session state takes priority over URL params (set by _nav() sidebar buttons).
        # _nav_params is NOT popped — it persists across widget-triggered reruns so
        # the current page stays active while the user interacts with dropdowns etc.
        # A new sidebar click overwrites it; a fresh page load initialises from URL.
        if '_nav_params' in st.session_state:
            parms = st.session_state['_nav_params']
        else:
            parms = st.query_params.to_dict()
            # Scalable-Edition: frischer Aufruf ohne explizite Route → Einstieg
            # auf "Own Transactions". (Wählt der Nutzer später die Asset-Ansicht,
            # ist _nav_params bereits gesetzt und dieser Zweig greift nicht mehr.)
            if appedition.IS_SCALABLE and not parms:
                parms = {'own_trades': 'true'}
            # Nicht-Scalable + leere Route: die Einstiegsseite wird erst NACH dem
            # Login aufgelöst (_resolve_entry_route braucht self.sys_config für
            # die konfigurierbare 'start_page' + Mobile-Erkennung). Ein leeres
            # Dict hier NICHT persistieren, sonst läuft der Resolver nie.
            if parms:
                st.session_state['_nav_params'] = parms
        if LIVETICKER_AVAILABLE and parms.get('stream') == "api":
                # Normally handled by the short-circuit in __main__ before this
                # class is even built; kept here for any other entry point that
                # reaches the router with an ingest URL.
                tick_ingest.handle_payload(parms.get('data'))
        elif LIVETICKER_AVAILABLE and parms.get('download'):
            fp.FileProvider()
        else:

            with st.spinner("Silvesto, your portal for growth."):
                self.login_overlay()

                # i18n init happens here — AFTER login_overlay() so the real username
                # is in session_state and sys_config reads the correct language from config.db.
                _username = st.session_state.get("username", "admin")
                _sc = sysconf.SystemConfig(username=_username, bare_mode=True)
                i18n.init_from_session(sys_config=_sc)

            # Start-up notice: the market data source needs an account with an
            # API key (once per session, only while no key is configured).
            from tradinglib import data_source_notice
            data_source_notice.show_once()

            self.authentication_status = st.session_state.get('authentication_status')
            # One-time link from a Pushover alert: read-only view of one asset
            # without login (guests), the normal Asset Viewer for logged-in users.
            if parms.get('shared') or st.session_state.get('_shared_view'):
                if self._shared_route(parms):
                    st.stop()
            if not self.authentication_status:
                from tradinglib.first_run import welcome_shown, mark_welcome_shown
                if not welcome_shown():
                    mark_welcome_shown()
                    bp.WelcomePage(authenticator=self.authenticator)
                else:
                    bp.BannerPage(authenticator=self.authenticator)

            else:
                
                self.is_admin= self.config['credentials']['usernames'].get(self.username, {}).get('admin', False)
                # session_state['is_admin'] is read by init_session()/login_overlay() on
                # every rerun to build self.sys_config — nothing else ever wrote it, so it
                # was always False there (this is the first point the real flag is known).
                # Persist it and sync the already-built sys_config so the ⚙ dialog's
                # admin-only section (logging, license, …) actually renders.
                st.session_state['is_admin'] = self.is_admin
                self.sys_config.is_admin = self.is_admin
                # Non-admins work on an own depot that starts with sample data;
                # create it on the first login (never touches trades.db).
                try:
                    from tradinglib import depot
                    depot.ensure(self.username, self.is_admin)
                except Exception:
                    logging.getLogger(__name__).warning(
                        'sample depot for %s not created', self.username, exc_info=True)
                self.show_navigation_links()

                # Top menu: decides the active route (fresh load → entry page:
                # mobile → Asset Viewer, else the configured 'start_page').
                parms = self._resolve_navigation(parms)
                self._render_toolbar(parms)

                # Keep the current page in the address bar, so a reload (Android
                # discards background tabs) returns here, not to the start page.
                # The route itself is the URL path; only extra params go into ?….
                route_url.sync(self._nav_extras,
                               force=st.session_state.pop('_nav_force_url', False))

                # Edition guard: the Scalable edition only offers selected routes;
                # any other route (old bookmark, typed URL) gets a short notice.
                # No-op in the 'full' edition (default) — every route is allowed.
                _route = appedition.active_route(parms)
                if not appedition.is_route_allowed(_route):
                    self.set_page_config(t('edition.unavailable_title'))
                    st.info(t('edition.unavailable'))
                    self._fill_account_box()
                    st.stop()

                # Page content alternates between two fixed slots. On a route change the
                # page moves to the other slot; the previous page's slot only receives an
                # empty element, so nothing of it (e.g. a button in a column the new page
                # does not fill) stays on screen. Reruns on the same page reuse their slot
                # (no flicker). Emptying and refilling ONE slot does not work: Streamlit's
                # ForwardMsgQueue composes st.empty() and the following .container() at the
                # same path into a single add_block, so the browser kept the old children.
                _page_sig = repr(sorted((str(k), str(v)) for k, v in parms.items()))
                _slot = st.session_state.get('_page_slot', 0)
                if st.session_state.get('_page_sig') != _page_sig:
                    if '_page_sig' in st.session_state:
                        _slot = 1 - _slot
                    st.session_state['_page_sig'] = _page_sig
                    st.session_state['_page_slot'] = _slot
                _page_slots = (st.empty(), st.empty())
                _page_box = _page_slots[_slot].container()
                with _page_box:
                    if self.is_admin and parms.get('admin'):
                        self.set_page_config(t('page.admin'))
                        with st.spinner(t('page.admin') + " …"):
                            admin.Admin(username=self.username, scheduler_db=parms.get('scheduler', 'scheduler.db'), authenticator=self.authenticator, section=parms.get('section'))
                    elif LIVETICKER_AVAILABLE and parms.get('live_chart'):
                        self.set_page_config(t('page.live_chart'))
                        with st.spinner(t('page.live_chart') + " …"):
                            self.live_chart(region=st)
                    elif parms.get('performance'):
                        self.set_page_config(t('page.performance'))
                        with st.spinner(t('page.performance') + " …"):
                            if self.is_admin and parms.get('tab') == 'all_assets':
                                aa.AllAssetsView(username=self.username, is_admin=self.is_admin)
                            elif self.is_admin and parms.get('tab') == 'etp_assets':
                                aa.AllAssetsView(username=self.username, is_admin=self.is_admin,
                                                 db_name='asset_simulation_etp')
                            elif data_ready.require():
                                perfdetails.Performance(username=self.username).render()
                    elif parms.get('multi'):
                        self.set_page_config(t('page.strategies'))
                        with st.spinner(t('page.strategies') + " …"):
                            if mu is None:
                                st.error("Strategy Engine nicht verfügbar.")
                            else:
                                mu.MultiTransactionProcessor(username=self.username, is_admin=self.is_admin).render()
                    elif parms.get('own_trades'):
                        self.set_page_config(t('page.own_transactions'))
                        try:
                            from tradinglib.own_trades_analysis import (
                                render_import_export, render_portfolio_analysis,
                                render_trade_entry, render_scalable_import,
                                render_risk_management,
                            )
                            system_currency = self.sys_config.get_value('system_currency', 'EUR')
                            self._render_sample_depot_bar()
                            st.caption(t('own_trades.scalable_note'))
                            with st.spinner(t('page.own_transactions') + " …"):
                                # on_change='rerun' makes the tabs lazy: only the
                                # review and what-if tabs check `.open` -- they load prices and
                                # signals for every position and must not run
                                # while another tab is shown.
                                (tab_scalable, tab_portfolio, tab_entry, tab_funds, tab_factor, tab_risk, tab_review,
                                 tab_whatif, tab_buys, tab_trades) = st.tabs([
                                    t('own_trades.tab_scalable'),
                                    t('own_trades.tab_portfolio'),
                                    t('own_trades.tab_entry'),
                                    t('own_trades.tab_funds'),
                                    t('own_trades.tab_factor'),
                                    t('own_trades.tab_risk'),
                                    t('own_trades.tab_review'),
                                    t('own_trades.tab_whatif'),
                                    t('own_trades.tab_buys'),
                                    t('own_trades.tab_trades'),
                                ], key='ot_tabs', on_change='rerun')
                                with tab_portfolio:
                                    render_portfolio_analysis(
                                        region=tab_portfolio,
                                        db_path='database',
                                        username=self.username,
                                        system_currency=system_currency,
                                    )
                                with tab_entry:
                                    render_trade_entry(
                                        region=tab_entry,
                                        db_path='database',
                                        system_currency=system_currency,
                                        username=self.username,
                                    )
                                with tab_funds:
                                    from tradinglib.fund_list_page import render as render_funds
                                    render_funds(db_path='database', username=self.username)
                                with tab_factor:
                                    # lazy: the replay downloads the price history of every fund
                                    if tab_factor.open:
                                        from tradinglib.factor_depot_page import render as render_factor
                                        render_factor(username=self.username, db_path='database',
                                                      system_currency=system_currency)
                                with tab_risk:
                                    render_risk_management(
                                        region=tab_risk,
                                        db_path='database',
                                        system_currency=system_currency,
                                        sys_config=self.sys_config,
                                        username=self.username,
                                    )
                                with tab_review:
                                    if tab_review.open:
                                        from tradinglib.portfolio_review_page import render as render_review
                                        render_review(
                                            'own',
                                            username=self.username,
                                            db_path='database',
                                            system_currency=system_currency,
                                        )
                                with tab_whatif:
                                    # lazy like the review: downloads 20 years of prices
                                    if tab_whatif.open:
                                        from tradinglib.depot_whatif_page import render as render_whatif
                                        render_whatif(
                                            username=self.username,
                                            db_path='database',
                                            system_currency=system_currency,
                                        )
                                with tab_buys:
                                    # lazy: reads the price history of every bought title
                                    if tab_buys.open:
                                        from tradinglib.buy_review_page import render as render_buys
                                        render_buys(
                                            username=self.username,
                                            db_path='database',
                                            system_currency=system_currency,
                                        )
                                with tab_scalable:
                                    render_scalable_import(
                                        region=tab_scalable,
                                        db_path='database',
                                        system_currency=system_currency,
                                        username=self.username,
                                    )
                                with tab_trades:
                                    # Trade Import/Export ist fuer alle Nutzer verfuegbar.
                                    # Falls die Strategie-Erweiterung (ass) vorhanden ist, wird
                                    # der Simulator mitgegeben fuer erweiterte Funktionen.
                                    _simulator = None
                                    if ass is not None:
                                        try:
                                            _simulator = ass.AssetSimulator("yf_tickers.db", "asset_simulation_.db", "asset_info.db", db_path='database', username=self.username)
                                        except Exception:
                                            pass
                                    render_import_export(
                                        tab_trades,
                                        simulator=_simulator,
                                        username=self.username,
                                        db_path='database',
                                    )
                        except Exception as e:
                            st.error(t('error.load_own_trades', error=e))
                    elif parms.get('strategy_finder'):
                        self.set_page_config(t('page.finder'))
                        with st.spinner(t('page.finder') + " …"):
                            if ass is None:
                                st.error("Strategy Finder nicht verfügbar.")
                            else:
                                ass.AssetSimulator("yf_tickers.db", "asset_simulation_.db", "asset_info.db", "GDAXI", db_path='database', username=self.username).render(index_filter=1)
                    elif parms.get('trading'):
                        self.set_page_config(t('page.trading'))
                        with st.spinner(t('page.trading') + " …"):
                            if not PAPER_TRADING_AVAILABLE:
                                st.error("Trading nicht verfügbar.")
                            else:
                                try:
                                    from tradinglib.ext.trading_page import TradingPage
                                    TradingPage(username=self.username, db_path='database').render()
                                except Exception as e:
                                    st.error(t('error.load_trading', error=e))
                    elif parms.get('rotation_hub'):
                        self.set_page_config(t('page.rotation_hub'))
                        with st.spinner(t('page.rotation_hub') + " …"):
                            try:
                                from tradinglib.rotation_hub_page import RotationHubPage
                                RotationHubPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_rotation', error=e))
                    elif parms.get('rotation'):
                        self.set_page_config(t('page.sector_rotation'))
                        with st.spinner(t('page.sector_rotation') + " …"):
                            try:
                                from tradinglib.sector_rotation_page import SectorRotationPage
                                SectorRotationPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_rotation', error=e))
                    elif parms.get('market_overview') and AI_AVAILABLE:
                        self.set_page_config(t('page.market_overview'))
                        with st.spinner(t('page.market_overview') + " …"):
                            try:
                                from tradinglib.market_overview_page import MarketOverviewPage
                                MarketOverviewPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_market_overview', error=e))
                    elif parms.get('correlation'):
                        self.set_page_config(t('page.correlation'))
                        with st.spinner(t('page.correlation') + " …"):
                            try:
                                from tradinglib.correlation_index_page import CorrelationIndexPage
                                CorrelationIndexPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_correlation', error=e))
                    elif parms.get('fear_greed'):
                        self.set_page_config(t('page.fear_greed'))
                        with st.spinner(t('page.fear_greed') + " …"):
                            try:
                                from tradinglib.fear_greed_page import FearGreedPage
                                FearGreedPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_fear_greed', error=e))
                    elif parms.get('edge') or parms.get('cot'):
                        # ?cot=true = alter Direktlink; landet wie ?edge=true auf der Start-Karte
                        self.set_page_config(t('page.edge_scores'))
                        with st.spinner(t('page.edge_scores') + " …"):
                            try:
                                from tradinglib.edge_scores_page import EdgeScoresPage
                                EdgeScoresPage(username=self.username,
                                               card=parms.get('card')).render()
                            except Exception as e:
                                st.error(t('error.load_edge_scores', error=e))
                    elif parms.get('global_rotation'):
                        self.set_page_config(t('page.global_rotation'))
                        with st.spinner(t('page.global_rotation') + " …"):
                            try:
                                from tradinglib.global_rotation_page import GlobalRotationPage
                                GlobalRotationPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_global_rotation', error=e))
                    elif parms.get('four_ps'):
                        self.set_page_config(t('page.four_ps'))
                        with st.spinner(t('page.four_ps') + " …"):
                            try:
                                from tradinglib.four_ps_page import FourPsPage
                                FourPsPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_four_ps', error=e))
                    elif parms.get('risk_profile'):
                        self.set_page_config(t('page.risk_profile'))
                        with st.spinner(t('page.risk_profile') + " …"):
                            try:
                                from tradinglib.risk_profile_page import RiskProfilePage
                                RiskProfilePage(username=self.username, db_path='database',
                                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                                is_admin=self.is_admin).render()
                            except Exception as e:
                                st.error(t('error.load_risk_profile', error=e))
                    elif parms.get('sector_compare'):
                        self.set_page_config(t('page.sector_compare'))
                        try:
                            from tradinglib.sector_compare_page import render as render_sector_compare
                            render_sector_compare(
                                username=self.username, db_path='database',
                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                allow_multi=bool(self.is_admin and STRATEGY_ENGINE_AVAILABLE))
                        except Exception as e:
                            self.logger.exception('sector comparison page failed')
                            st.error(t('error.load_sector_compare', error=e))
                    elif parms.get('candidates'):
                        self.set_page_config(t('page.candidates'))
                        with st.spinner(t('page.candidates') + " …"):
                            try:
                                from tradinglib.candidates_page import CandidatesPage
                                CandidatesPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_candidates', error=e))
                    elif parms.get('asset_search'):
                        self.set_page_config(t('page.asset_search'))
                        with st.spinner(t('page.asset_search') + " …"):
                            try:
                                from tradinglib.asset_search_page import AssetSearchPage
                                AssetSearchPage(username=self.username).render()
                            except Exception as e:
                                st.error(t('error.load_asset_search', error=e))
                    elif parms.get('compound'):
                        self.set_page_config(t('page.compound_simulation'))
                        with st.spinner(t('page.compound_simulation') + " …"):
                            try:
                                from tradinglib.compound_simulation import render_compound_simulation
                                render_compound_simulation()
                            except Exception as e:
                                st.error(t('error.load_compound_sim', error=e))
                    elif parms.get('briefing'):
                        # Admins read the shared briefing of their depots, everybody
                        # else the one about the own sample depot (briefing.owner).
                        self.set_page_config(t('page.briefing'))
                        try:
                            from tradinglib.briefing_page import render as render_briefing
                            render_briefing(username=self.username, db_path='database',
                                            date=parms.get('date'), kind=parms.get('kind'),
                                            is_admin=self.is_admin,
                                            currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR')
                        except Exception as e:
                            self.logger.exception('briefing page failed')
                            st.error(t('error.load_briefing', error=e))
                    elif parms.get('my_plan'):
                        self.set_page_config(t('page.my_plan'))
                        try:
                            from tradinglib.my_plan_page import render as render_plan
                            render_plan(
                                username=self.username, db_path='database',
                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                is_admin=self.is_admin)
                        except Exception as e:
                            self.logger.exception('my plan page failed')
                            st.error(t('error.load_my_plan', error=e))
                    elif parms.get('my_profile'):
                        self.set_page_config(t('page.my_profile'))
                        try:
                            from tradinglib.my_profile_page import render as render_profile
                            render_profile(
                                username=self.username,
                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                is_admin=self.is_admin)
                        except Exception as e:
                            self.logger.exception('my profile page failed')
                            st.error(t('error.load_my_profile', error=e))
                    elif parms.get('crisis_plan'):
                        self.set_page_config(t('page.crisis_plan'))
                        try:
                            from tradinglib.crisis_plan_page import render as render_crisis
                            render_crisis(
                                username=self.username, db_path='database',
                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                is_admin=self.is_admin)
                        except Exception as e:
                            self.logger.exception('crisis plan page failed')
                            st.error(t('error.load_crisis_plan', error=e))
                    elif parms.get('asset_allocation'):
                        self.set_page_config(t('page.asset_allocation'))
                        try:
                            from tradinglib.asset_allocation_page import render as render_allocation
                            render_allocation(
                                username=self.username, db_path='database',
                                currency=self.sys_config.get_value('system_currency', 'EUR') or 'EUR',
                                is_admin=self.is_admin)
                        except Exception as e:
                            self.logger.exception('asset allocation page failed')
                            st.error(t('error.load_asset_allocation', error=e))
                    elif parms.get('withdrawal'):
                        self.set_page_config(t('page.withdrawal_simulation'))
                        try:
                            from tradinglib.withdrawal_simulation_page import render_withdrawal_simulation
                            render_withdrawal_simulation(username=self.username)
                        except Exception as e:
                            self.logger.exception('withdrawal simulation page failed')
                            st.error(t('error.load_withdrawal_sim', error=e))
                    elif parms.get('marketmap'):
                        self.set_page_config(t('page.market_map'))
                        if not data_ready.require():
                            self._fill_account_box()
                            st.stop()
                        with st.spinner(t('page.market_map') + " …"):
                            _pf_sources = self._portfolio_sources()
                            visualizer = mm.DataVisualizer("yf_tickers.db", "asset_simulation_.db", "asset_info.db", "GDAXI", db_path='database', username=self.username,
                                                           portfolio_sources=_pf_sources)
                            visualizer.render(index_filter=1)
                        self.render_chart(index_columns=visualizer.index_column)
                    elif parms.get('summary'):
                        self.set_page_config(t('page.summary'))
                        with st.spinner(t('page.summary') + " …"):
                            if parms.get('tab') == 'flow':
                                try:
                                    from tradinglib.regime_flow_page import RegimeFlowPage
                                    RegimeFlowPage(username=self.username, sys_config=self.sys_config,
                                                   portfolio_sources=self._portfolio_sources(),
                                                   system_currency=self.sys_config.get_value('system_currency', 'EUR')
                                                   ).render()
                                except Exception as _rfe:
                                    st.error(f"Regime Flow: {_rfe}")
                            else:
                                self.render_summary()
                    elif parms.get('option_calc'):
                        self.set_page_config(t('page.option_price'))
                        with st.spinner(t('page.option_price') + " …"):
                            op.OptionCalculator()
                    elif parms.get('dashboard') or not parms:
                        self.set_page_config(t('page.dashboard'))
                        bp.BannerPage(username=self.username, dashboard_mode=True)
                    else:
                        self.set_page_config(t('page.asset_details'))
                        tab_details = False
                        if parms.get('details','false').lower() == 'true':
                            tab_details = True
                        with st.spinner(t('page.asset_details') + " …"):
                            mp.render_mainpage(region=st, symbol=parms.get('symbol', ''), search_ticker_only=True, username=self.username, is_admin=self.is_admin, interval=parms.get('interval', None), period=parms.get('period', None), multi_trends=False, tab_details=tab_details)

                self._fill_account_box()


if __name__ == "__main__":
    # Tick ingest short-circuit: answered before the app is constructed, so a
    # tick request pays for neither config.yaml, the authenticator, the CSS
    # injection nor the router — it runs several times per minute.
    if not (LIVETICKER_AVAILABLE and tick_ingest.handle_request()):
        from tradinglib.first_run import ensure_config_yaml
        ensure_config_yaml()
        TradingApp._remember_link_path()
        TradingApp().render()
