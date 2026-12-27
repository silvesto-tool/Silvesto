"""What was measured about an indicator or formula column -- shown where it is chosen.

Every chart line and formula column invites a decision. Several were measured
without a usable edge (numbers in the measurement notes); the app should say so where
they are picked, not only in a measurement note nobody reads again:

* ``mtt`` -- Minervini trend template (and VCP): not ahead of the equally weighted
  market 2020-2026, per filter and per trade; only ``mtt_rs >= 90`` alone slightly
  and not stably positive.
* ``edge`` -- index edge score: as a buy filter harmful (contrarian on index and
  stock level), the COT part without any forecast power.
* ``quiet`` -- ``trendScore``: higher hit rate and smaller drawdowns, no higher
  return; a calm filter, not a return source.

Plus the look-ahead columns of ``formula_reference.LOOKAHEAD`` (today's snapshot
in every past row). ``formula_notes`` returns both kinds for a buy/sell pair.
Unmeasured is not the same as without edge: only measured findings are listed.
"""
from __future__ import annotations

import re

from tradinglib.i18n import t

# indicator module -> finding
INDICATORS = {'mtt': 'mtt', 'edge': 'edge'}

# formula column -> finding
COLUMNS = {
    'mtt_pass': 'mtt', 'mtt_score': 'mtt', 'mtt_rs': 'mtt', 'mtt_rs_raw': 'mtt',
    'edge_total': 'edge', 'edge_trend': 'edge', 'edge_market': 'edge', 'edge_rs': 'edge',
    'edge_macro': 'edge',
    'trendScore': 'quiet',
}
MARK = 'ⓘ'
_TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def finding_of_indicator(short_name: str) -> str:
    return INDICATORS.get(str(short_name or '').lower(), '')


def indicator_note(short_name: str) -> str:
    """Localised note for an indicator module, '' when nothing was measured against it."""
    key = finding_of_indicator(short_name)
    return t(f'meas.{key}') if key else ''


def column_note(column: str) -> str:
    key = COLUMNS.get(column, '')
    return t(f'meas.{key}') if key else ''


def tokens(*formulas: str) -> set[str]:
    return {m for f in formulas if f for m in _TOKEN.findall(str(f))}


def formula_findings(buy: str, sell: str) -> dict:
    """{'findings': {finding: [columns]}, 'lookahead': [columns]} used by the formulas."""
    from tradinglib.formula_reference import LOOKAHEAD
    used = tokens(buy, sell)
    found: dict[str, list] = {}
    for c in sorted(used):
        if c in COLUMNS:
            found.setdefault(COLUMNS[c], []).append(c)
    return {'findings': found, 'lookahead': sorted(c for c in used if c in LOOKAHEAD)}


def formula_notes(buy: str, sell: str) -> list[str]:
    """Localised warnings for a buy/sell pair: look-ahead columns first, then columns
    whose measurement found no edge."""
    f = formula_findings(buy, sell)
    out = []
    if f['lookahead']:
        out.append(t('meas.lookahead', names=', '.join(f['lookahead'])))
    for key, cols in f['findings'].items():
        out.append(t('meas.formula', names=', '.join(cols), note=t(f'meas.{key}')))
    return out
