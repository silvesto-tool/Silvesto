"""
tradinglib/first_run.py — detects and runs the first-time setup.

Called by asset_analyzer.py before the actual app code runs. Shows a Streamlit
setup wizard while no database exists yet. Texts: locale keys ``setup.*``; the
wizard runs before login, so it has its own language switch.

Steps:
  0. Welcome     — short explanation, disclaimer
  1. Ticker DB   — run seed_db.py (creates yf_tickers.db)
  2. Price data  — get_asset_data.py for a first daily data set
  3. Done        — start the app

Use in asset_analyzer.py:

  # At the top of the module (BEFORE TradingApp()):
  from tradinglib.first_run import ensure_config_yaml
  ensure_config_yaml()

  # At the top of render():
  from tradinglib.first_run import maybe_show_setup
  if maybe_show_setup():
      st.stop()
"""

import sys
import os
import subprocess
import threading
import time
import logging
from pathlib import Path
from typing import Optional

import streamlit as st

from tradinglib import i18n

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def _app_root() -> Path:
    """Return the app root directory containing asset_analyzer.py.

    Searches the current working directory first, then falls back to the
    parent of this file's tradinglib/ package directory.
    """
    # 1. Current working directory (the normal case with `streamlit run`)
    cwd = Path(os.getcwd())
    if (cwd / "asset_analyzer.py").exists():
        return cwd

    # 2. Relative to this file (tradinglib/ is a subfolder of the app)
    here = Path(__file__).resolve().parent.parent
    if (here / "asset_analyzer.py").exists():
        return here

    return cwd


def _db_dir() -> Path:
    """Return the database directory, respecting the TradingDB environment variable."""
    tdb = os.environ.get("TradingDB", "")
    if tdb:
        return Path(tdb)
    return _app_root() / "database"


def _find_python() -> str:
    """Return the Python executable that is currently running the app."""
    return sys.executable


# ---------------------------------------------------------------------------
# State checks
# ---------------------------------------------------------------------------

def _tickers_db_exists() -> bool:
    """Return True when yf_tickers.db exists in the database directory."""
    return (_db_dir() / "yf_tickers.db").exists()


def _price_data_exists() -> bool:
    """True when at least one yf_*.db price file exists."""
    db_dir = _db_dir()
    if not db_dir.exists():
        return False
    return any(db_dir.glob("yf_*.db"))


def setup_needed() -> bool:
    """True while the base data does not exist yet."""
    return not _tickers_db_exists()


# ---------------------------------------------------------------------------
# Welcome page marker (shown once on the first app start)
# ---------------------------------------------------------------------------

_WELCOME_FLAG = "welcome_shown"          # file name in the database folder


def welcome_shown() -> bool:
    """True when the WelcomePage has been shown once already."""
    return (_db_dir() / _WELCOME_FLAG).exists()


def mark_welcome_shown() -> None:
    """Create the welcome_shown marker file so the WelcomePage is not shown again."""
    flag = _db_dir() / _WELCOME_FLAG
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    except OSError as exc:
        logger.warning("Could not create the welcome_shown marker: %s", exc)


# ---------------------------------------------------------------------------
# Background task tracking via st.session_state
# ---------------------------------------------------------------------------

_KEY_STEP       = "first_run_step"          # current step (int)
_KEY_LOG        = "first_run_log"           # list of log lines
_KEY_RUNNING    = "first_run_running"       # bool: task is running
_KEY_SUCCESS    = "first_run_success"       # bool: last task succeeded
_KEY_DONE       = "first_run_done"          # bool: whole setup finished


def _init_state():
    """Initialise all first-run wizard keys in st.session_state with default values."""
    defaults = {
        _KEY_STEP:    0,
        _KEY_LOG:     [],
        _KEY_RUNNING: False,
        _KEY_SUCCESS: None,
        _KEY_DONE:    False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def _append_log(line: str):
    """Append a log line to the session-state log buffer."""
    st.session_state[_KEY_LOG].append(line)


def _run_script_in_thread(script_path: str, args: list[str]):
    """Run a Python script in a background thread, streaming output to the session-state log.

    Sets _KEY_RUNNING=False and _KEY_SUCCESS=True/False when the process finishes.
    """
    python = _find_python()
    cmd = [python, script_path] + args

    def _worker():
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(_app_root()),
            )
            for line in proc.stdout:
                _append_log(line.rstrip())
            proc.wait()
            st.session_state[_KEY_SUCCESS] = (proc.returncode == 0)
        except Exception as e:
            _append_log(f"ERROR: {e}")
            st.session_state[_KEY_SUCCESS] = False
        finally:
            st.session_state[_KEY_RUNNING] = False

    st.session_state[_KEY_RUNNING] = True
    st.session_state[_KEY_SUCCESS] = None
    t = threading.Thread(target=_worker, daemon=True)
    t.start()


# ---------------------------------------------------------------------------
# Wizard steps
# ---------------------------------------------------------------------------

# Locale keys of the step names, in order (progress bar).
_STEPS = ["setup.step_welcome", "setup.step_seed", "setup.step_prices", "setup.step_done"]


def _browser_language() -> str:
    """'de' when the browser asks for German, else 'en' (the i18n default)."""
    try:
        loc = (st.context.locale or "").lower()
    except Exception:
        loc = ""
    return "de" if loc.startswith("de") else "en"


def _choose_language(col) -> None:
    """Language switch at the top of the wizard.

    There is no user and no config.db yet, so the choice lives in the session
    (``_i18n_lang``); i18n.init_from_session keeps it once the app starts.
    """
    current = st.session_state.get("_i18n_lang") or _browser_language()
    langs = list(i18n.SUPPORTED_LANGUAGES)
    lang = col.radio(i18n.t("setup.lang_label"), langs,
                     index=langs.index(current) if current in langs else 0,
                     format_func=lambda c: i18n.SUPPORTED_LANGUAGES[c],
                     horizontal=True, key="_setup_lang")
    if lang != i18n.current_language() or st.session_state.get("_i18n_lang") != lang:
        i18n.load_language(lang)


def _render_install_guide(col):
    """Show the installation guide (HELP/installation*.html) in a collapsed expander.

    The regular help dialog is not reachable while the wizard blocks the app,
    so the guide is offered here directly.
    """
    try:
        from tradinglib import help_text
        help_text.set_dark_mode(st.get_option("theme.base") != "light")
        with col.expander(i18n.t("setup.guide")):
            st.html(help_text.load_help("installation"))
    except Exception as exc:
        logger.warning("Installation guide could not be loaded: %s", exc)


def _step_welcome(col):
    """Render the welcome/disclaimer step of the setup wizard."""
    col.title(i18n.t("setup.title"))
    col.markdown(i18n.t("setup.intro_md"))

    col.divider()
    col.subheader(i18n.t("setup.legal_header"))
    col.markdown(i18n.t("setup.legal_md"))
    col.warning(i18n.t("setup.terms_md"))

    accepted = col.checkbox(i18n.t("setup.accept"), key="_disclaimer_accepted")
    col.divider()

    if col.button(i18n.t("setup.start"), type="primary",
                  use_container_width=True, disabled=not accepted):
        st.session_state[_KEY_STEP] = 1
        st.rerun()


def _step_seed_db(col):
    """Render step 1: run seed_db.py in the background and show live log output."""
    col.subheader(i18n.t("setup.seed_header"))

    root = _app_root()
    seed_script = str(root / "seed_db.py")

    # Start automatically when not started yet
    if not st.session_state[_KEY_RUNNING] and st.session_state[_KEY_SUCCESS] is None:
        st.session_state[_KEY_LOG] = []
        _run_script_in_thread(seed_script, [])
        st.rerun()

    log_text = "\n".join(st.session_state[_KEY_LOG]) or i18n.t("setup.wait")
    col.code(log_text, language="text")

    if st.session_state[_KEY_RUNNING]:
        col.info(i18n.t("setup.seed_running"))
        time.sleep(1)
        st.rerun()
    elif st.session_state[_KEY_SUCCESS] is True:
        col.success(i18n.t("setup.seed_ok"))
        if col.button(i18n.t("setup.next"), type="primary", use_container_width=True):
            # The first bulk download covers every index member; per-ticker sources
            # (FMP, EODHD, CSV) have no key yet and too small a quota for that.
            from tradinglib.ticker_tools import provider_supports_batch
            st.session_state[_KEY_STEP] = 2 if provider_supports_batch() else 3
            st.session_state[_KEY_SUCCESS] = None
            st.rerun()
    else:
        col.error(i18n.t("setup.seed_failed"))
        if col.button(i18n.t("setup.retry"), use_container_width=True):
            st.session_state[_KEY_SUCCESS] = None
            st.rerun()


def _step_price_data(col):
    """Render step 2: run get_asset_data.py for initial daily price data."""
    col.subheader(i18n.t("setup.prices_header"))
    col.markdown(i18n.t("setup.prices_md"))

    root = _app_root()
    data_script = str(root / "get_asset_data.py")

    if not st.session_state[_KEY_RUNNING] and st.session_state[_KEY_SUCCESS] is None:
        st.session_state[_KEY_LOG] = []
        # index_member = index members only, 1d:1mo = daily bars, one month
        _run_script_in_thread(data_script, ["/index_member", "1d:1mo"])
        st.rerun()

    log_lines = st.session_state[_KEY_LOG]
    # Show only the last 20 lines (the log can get very long)
    log_text = "\n".join(log_lines[-20:]) or i18n.t("setup.wait")
    col.code(log_text, language="text")
    if log_lines:
        col.caption(i18n.t("setup.lines_total", n=len(log_lines)))

    if st.session_state[_KEY_RUNNING]:
        col.info(i18n.t("setup.prices_running"))
        time.sleep(2)
        st.rerun()
    elif st.session_state[_KEY_SUCCESS] is True:
        col.success(i18n.t("setup.prices_ok"))
        if col.button(i18n.t("setup.next"), type="primary", use_container_width=True):
            st.session_state[_KEY_STEP] = 3
            st.session_state[_KEY_SUCCESS] = None
            st.rerun()
    else:
        col.error(i18n.t("setup.prices_failed"))
        c1, c2 = col.columns(2)
        if c1.button(i18n.t("setup.retry"), use_container_width=True):
            st.session_state[_KEY_SUCCESS] = None
            st.rerun()
        if c2.button(i18n.t("setup.skip"), use_container_width=True):
            # Price data can be loaded later through the scheduler
            st.session_state[_KEY_STEP] = 3
            st.session_state[_KEY_SUCCESS] = None
            st.rerun()


def _step_done(col):
    """Render the final step: success message and 'Start app' button."""
    col.title(i18n.t("setup.done_title"))
    col.markdown(i18n.t("setup.done_md"))
    if col.button(i18n.t("setup.start_app"), type="primary", use_container_width=True):
        st.session_state[_KEY_DONE] = True
        # Clean up the wizard's session state
        for k in [_KEY_STEP, _KEY_LOG, _KEY_RUNNING, _KEY_SUCCESS]:
            st.session_state.pop(k, None)
        st.rerun()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def maybe_show_setup() -> bool:
    """Check whether first-time setup is needed and show the wizard if so.

    Returns True when the wizard was rendered (caller should call st.stop()),
    or False when setup is complete and the app can proceed normally.
    """
    _init_state()

    # Already finished in this session?
    if st.session_state.get(_KEY_DONE, False):
        return False

    # Database present -> no setup needed
    if _tickers_db_exists():
        return False

    # --------------- render the wizard ---------------
    # Centred column (40 % width)
    _, col, _ = st.columns([0.3, 0.4, 0.3])

    _choose_language(col)

    step = st.session_state[_KEY_STEP]
    total = len(_STEPS) - 1
    col.progress(step / total, text=i18n.t("setup.progress", step=step, total=total,
                                            name=i18n.t(_STEPS[min(step, total)])))

    if step == 0:
        _step_welcome(col)
    elif step == 1:
        _step_seed_db(col)
    elif step == 2:
        _step_price_data(col)
    elif step >= 3:
        _step_done(col)

    _render_install_guide(col)

    return True  # wizard active -> caller should call st.stop()


# ---------------------------------------------------------------------------
# config.yaml — muss VOR TradingApp().__init__() existieren
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG_YAML = """\
# Silvesto Tool - authentication configuration
# Default login: admin / changeme
# Please change the password after the first login!
#
# Create a new password hash:
#   python -c "import bcrypt; print(bcrypt.hashpw(b'NEWPASSWORD', bcrypt.gensalt()).decode())"

credentials:
  usernames:
    admin:
      email: admin@localhost
      name: Administrator
      password: {pw_hash}
      admin: true

cookie:
  expiry_days: 30
  key: {cookie_key}
  name: trading_app_auth

preauthorized:
  emails: []
"""


def ensure_config_yaml() -> bool:
    """Create a default config.yaml if one does not exist yet.

    Must be called before TradingApp() is instantiated because TradingApp.__init__
    opens the file immediately. Uses the same path resolver as TradingApp.load_config()
    so the TradingDB environment variable is handled consistently.

    Returns True when the file was newly created, False when it already existed.
    """
    try:
        from tradinglib.tools import Tools
        config_path = Path(Tools().get_path('', 'config.yaml'))
    except Exception:
        # Fallback when tools cannot be imported
        config_path = _app_root() / "config.yaml"

    if config_path.exists():
        return False

    try:
        import bcrypt
        pw_hash = bcrypt.hashpw(b"changeme", bcrypt.gensalt()).decode()
    except ImportError:
        # bcrypt not available: fixed hash of "changeme" (works with
        # streamlit-authenticator only if it calls bcrypt internally)
        pw_hash = "$2b$12$BpqOS0p/5FOARlHbxZ3rWuyciiZYtqSWmzXwD/yLcpfzGMn3YzQeG"

    # A random cookie signing key per installation. The key signs the auth JWT
    # (HS256); a fixed default in the public repository would let anyone forge
    # valid admin cookies.
    import secrets
    cookie_key = secrets.token_hex(32)

    content = _DEFAULT_CONFIG_YAML.format(pw_hash=pw_hash, cookie_key=cookie_key)

    try:
        config_path.write_text(content, encoding="utf-8")
        logger.info("config.yaml created: %s", config_path)
        return True
    except OSError as e:
        logger.error("Could not create config.yaml: %s", e)
        return False
