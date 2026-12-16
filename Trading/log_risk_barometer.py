"""
log_risk_barometer.py — scheduler entry point for the weekly risk barometer.

Loads the warning signs behind the variable asset allocation from FRED, evaluates them
together with the local S&P 500 closes and stores the reading in ``macro.db`` /
``risk_signals`` (see ``tradinglib.asset_allocation``).

    python log_risk_barometer.py          # load, evaluate, store
    python log_risk_barometer.py /quiet   # no stdout summary
"""
import sys

if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    from tradinglib import asset_allocation as al, logging_config as lgc
    lgc.enable_logging(to_console=True, level='INFO')

    res = al.measure()
    if not any(a.lower() in ('/quiet', '--quiet') for a in sys.argv[1:]):
        print(f"risk barometer: {res['warnings']} warning(s) of {res['readable']} readable signs on {res['day']}."
              + (f" Not loaded: {', '.join(res['failed'])}" if res['failed'] else ''))
    sys.exit(1 if res['failed'] else 0)
