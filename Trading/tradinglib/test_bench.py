"""One test bench for every strategy idea: the same checks, one verdict list.

The Strategy Finder computes each check on its own (benchmark, years, training/test
split, random order, after tax). This module turns them into one list with fixed
thresholds, plus the check that was missing: **how many variants were tried**.

Multiple testing. Try twenty formulas on the same data and the best one looks
good by luck alone. The *deflated Sharpe ratio* (Bailey & López de Prado, 2014)
asks: is the Sharpe ratio of this run above what the best of N random trials
would reach? It returns a probability; 0.95 is the usual bar. N comes from the run
history (``strategy_reports``: every distinct setting of every saved strategy of
the user) plus the distinct runs of the current session -- an undercount when
ideas were tried elsewhere, never an overcount.

Thresholds are fixed here, not per strategy, so the bar does not move with the
result:

* beats the index (CAGR, whole period)          pass > 0 pp
* years ahead of the index                      pass >= 60 % of years, at least 3 years
* test period (after the split) ahead            pass > 0 pp
* random order percentile                       pass >= 75, fail < 50
* deflated Sharpe                               pass >= 0.95, fail < 0.5
* ahead of the index after tax                  pass > 0 (money)
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

EULER = 0.5772156649
TRADING_DAYS = 252
DSR_PASS, DSR_FAIL = 0.95, 0.5
RANDOM_PASS, RANDOM_FAIL = 75.0, 50.0
YEARS_PASS, MIN_YEARS = 0.6, 3
CHECKS = ('index', 'years', 'test', 'random', 'dsr', 'tax')


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Inverse standard normal (Acklam's rational approximation, |error| < 1.2e-9)."""
    if not 0.0 < p < 1.0:
        raise ValueError('p must be in (0, 1)')
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00)
    lo, hi = 0.02425, 1 - 0.02425
    if p < lo:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > hi:
        return -_norm_ppf(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def _fourth_moment(x: np.ndarray) -> float:
    """Standardised fourth moment, bias-corrected (pandas' excess value + 3; normal = 3)."""
    n = len(x)
    if n < 4:
        return 3.0
    d = x - x.mean()
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return 3.0
    g2 = float(np.mean(d ** 4)) / (m2 * m2) - 3.0
    return ((n + 1) * g2 + 6) * (n - 1) / ((n - 2) * (n - 3)) + 3.0


def sharpe_stats(equity: pd.Series) -> dict:
    """Per-day Sharpe ratio (no risk-free rate), skewness, fourth moment ('tail', normal = 3) and
    the number of daily returns of an equity curve."""
    r = pd.Series(equity).dropna().pct_change().dropna()
    r = r[np.isfinite(r)]
    if len(r) < 20 or r.std() <= 0:
        return {'sr': np.nan, 'skew': 0.0, 'tail': 3.0, 'n': len(r)}
    return {'sr': float(r.mean() / r.std()), 'skew': float(r.skew()),
            'tail': _fourth_moment(r.to_numpy(float)), 'n': len(r)}


def expected_max_sharpe(n_trials: int, sr_var: float) -> float:
    """Expected best per-day Sharpe of *n_trials* trials without skill whose Sharpe
    ratios vary with variance *sr_var*."""
    n = max(int(n_trials), 1)
    if n == 1 or sr_var <= 0:
        return 0.0
    return math.sqrt(sr_var) * ((1 - EULER) * _norm_ppf(1 - 1 / n)
                                + EULER * _norm_ppf(1 - 1 / (n * math.e)))


def deflated_sharpe(sr: float, n_obs: int, n_trials: int, skew: float = 0.0, tail: float = 3.0,
                    sr_var: float | None = None) -> float:
    """Probability that the true per-day Sharpe exceeds the best of *n_trials* lucky
    ones. *sr_var*: variance of the per-day Sharpe across the trials; without it, the
    sampling variance of a Sharpe estimate over *n_obs* days (a lower bound)."""
    if sr is None or not np.isfinite(sr) or n_obs < 20:
        return np.nan
    if sr_var is None or not np.isfinite(sr_var) or sr_var <= 0:
        sr_var = (1 + 0.5 * sr * sr) / (n_obs - 1)
    sr0 = expected_max_sharpe(n_trials, sr_var)
    denom = 1 - skew * sr + (tail - 1) / 4 * sr * sr
    if denom <= 0:
        return np.nan
    return _norm_cdf((sr - sr0) * math.sqrt(n_obs - 1) / math.sqrt(denom))


def universe_key(label) -> frozenset:
    """Indices of a universe label ('^GDAXI + ^MDAXI') as a set, so the order does not matter."""
    return frozenset(p.strip() for p in str(label or '').split('+') if p.strip())


def trials(user: str, db_path: str = 'database', session_sigs=(), universe=None) -> tuple[int, list]:
    """(number of distinct settings tried, their annual return/volatility values) from
    the run history of all saved strategies of *user*, plus *session_sigs* (hashes of
    the runs of this session). With *universe* (label like '^GDAXI + ^MDAXI') only runs
    on the same set of indices count -- the deflated Sharpe ratio is about trials on the
    same data. Read-only; (len(session_sigs) or 1, []) without history."""
    sigs, ret_vols = set(session_sigs or ()), []
    want = universe_key(universe) if universe else None
    try:
        import json
        import os
        import sqlite3
        from tradinglib import strategy_reports as sr
        path = sr._path(db_path)
        if os.path.exists(path):
            con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
            try:
                rows = con.execute('SELECT sig, payload FROM reports WHERE user = ?',
                                   (user,)).fetchall()
            finally:
                con.close()
            seen = set()
            for sig, payload in rows:
                try:
                    data = json.loads(payload)
                except Exception:
                    data = {}
                if want is not None and universe_key(data.get('universe')) != want:
                    continue
                sigs.add(sig)
                if sig in seen:
                    continue
                seen.add(sig)
                v = data.get('ret_vol')
                if v is not None and np.isfinite(float(v)):
                    ret_vols.append(float(v))
    except Exception:
        pass
    return max(len(sigs), 1), ret_vols


def sr_var_from(ret_vols) -> float | None:
    """Variance of the per-day Sharpe across trials from their annual return/vol (needs 3)."""
    v = [x for x in ret_vols or () if x is not None and np.isfinite(x)]
    if len(v) < 3:
        return None
    return float(np.var(np.asarray(v) / math.sqrt(TRADING_DAYS), ddof=1))


def _status(value, passed, failed=None) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return 'na'
    if passed(value):
        return 'pass'
    if failed is not None and not failed(value):
        return 'warn'
    return 'fail'


def verdicts(m: dict) -> list[dict]:
    """One row per check: key, status ('pass'/'warn'/'fail'/'na'), value.

    *m* keys (all optional): vs_index (pp CAGR), years_ahead, years, test_edge (pp),
    random_pct, dsr, trials, tax_edge (money)."""
    years, ahead = m.get('years'), m.get('years_ahead')
    share = (ahead / years) if years and years >= MIN_YEARS and ahead is not None else None
    return [
        {'key': 'index', 'value': m.get('vs_index'),
         'status': _status(m.get('vs_index'), lambda v: v > 0)},
        {'key': 'years', 'value': share, 'ahead': ahead, 'years': years,
         'status': _status(share, lambda v: v >= YEARS_PASS, lambda v: v < 0.5)},
        {'key': 'test', 'value': m.get('test_edge'),
         'status': _status(m.get('test_edge'), lambda v: v > 0)},
        {'key': 'random', 'value': m.get('random_pct'),
         'status': _status(m.get('random_pct'), lambda v: v >= RANDOM_PASS,
                           lambda v: v < RANDOM_FAIL)},
        {'key': 'dsr', 'value': m.get('dsr'), 'trials': m.get('trials'),
         'status': _status(m.get('dsr'), lambda v: v >= DSR_PASS, lambda v: v < DSR_FAIL)},
        {'key': 'tax', 'value': m.get('tax_edge'),
         'status': _status(m.get('tax_edge'), lambda v: v > 0)},
    ]


def score(rows: list[dict]) -> tuple[int, int]:
    """(passed, checked) -- 'na' rows do not count."""
    checked = [r for r in rows if r['status'] != 'na']
    return sum(r['status'] == 'pass' for r in checked), len(checked)


ICONS = {'pass': '✅', 'warn': '⚠️', 'fail': '❌', 'na': '–'}
OVERALL_ICONS = {'green': '🟢', 'yellow': '🟡', 'red': '🔴'}
MIN_CHECKED_GREEN = 4


def overall(rows: list[dict]) -> str:
    """One verdict for the whole bench: 'red' when more checks fail than pass or the
    multiple-testing check fails (then everything may be luck), 'green' when at least
    MIN_CHECKED_GREEN checks ran and none failed or sits in the warning zone, else 'yellow'."""
    status = {r['key']: r['status'] for r in rows}
    passed, checked = score(rows)
    failed = sum(r['status'] == 'fail' for r in rows)
    if failed > passed or status.get('dsr') == 'fail':
        return 'red'
    if checked >= MIN_CHECKED_GREEN and not any(r['status'] in ('fail', 'warn') for r in rows):
        return 'green'
    return 'yellow'


def render(container, rows: list[dict], t, currency: str = '') -> None:
    """Verdict list as a small table (*t* = i18n function, *currency* for money values)."""
    passed, checked = score(rows)
    verdict = overall(rows)
    container.markdown(f"#### {OVERALL_ICONS[verdict]} {t('bench.overall_' + verdict)}")
    note = t('bench.overall_' + verdict + '_note')
    if verdict == 'yellow' and checked < MIN_CHECKED_GREEN:
        note = t('bench.overall_few', n=MIN_CHECKED_GREEN)
    container.caption(note)
    container.markdown(f"**{t('bench.title')}** — {t('bench.score', passed=passed, checked=checked)}")
    out = []
    for r in rows:
        v = r['value']
        if v is None or (isinstance(v, float) and not np.isfinite(v)):
            shown = t('bench.na')
        elif r['key'] == 'years':
            shown = f"{r['ahead']} / {r['years']}"
        elif r['key'] == 'dsr':
            shown = t('bench.dsr_value', p=f"{v * 100:.0f}", n=r.get('trials') or 1)
        elif r['key'] == 'random':
            shown = f"{v:.0f}"
        elif r['key'] == 'tax':
            shown = f"{v:+,.0f} {currency}".strip()
        else:
            shown = f"{v:+.1f} pp"
        out.append({t('bench.col_check'): t(f'bench.check_{r["key"]}'),
                    t('bench.col_result'): shown,
                    t('bench.col_status'): ICONS[r['status']],
                    t('bench.col_rule'): t(f'bench.rule_{r["key"]}')})
    container.dataframe(pd.DataFrame(out), hide_index=True, use_container_width=True)
    container.caption(t('bench.caption'))
