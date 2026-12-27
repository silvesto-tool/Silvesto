"""test_bench: deflated Sharpe, trial count from the run history, verdicts, texts."""
import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tradinglib import test_bench as tb

ROOT = Path(__file__).resolve().parents[1]


def test_norm_ppf_matches_scipy():
    from scipy.stats import norm
    for p in (0.001, 0.02, 0.3, 0.5, 0.8, 0.99, 0.9999):
        assert tb._norm_ppf(p) == pytest.approx(norm.ppf(p), abs=1e-7)


def test_expected_max_sharpe_grows_with_trials():
    v = 0.0004
    assert tb.expected_max_sharpe(1, v) == 0
    vals = [tb.expected_max_sharpe(n, v) for n in (2, 10, 100, 1000)]
    assert vals == sorted(vals) and vals[0] > 0
    # Bailey & López de Prado: about sqrt(2 ln N) standard deviations for large N
    assert vals[-1] / math.sqrt(v) == pytest.approx(math.sqrt(2 * math.log(1000)), rel=0.15)


def test_deflated_sharpe_falls_with_more_trials():
    rng = np.random.default_rng(1)
    eq = pd.Series(np.cumprod(1 + rng.normal(0.002, 0.01, 1000)))
    s = tb.sharpe_stats(eq)
    assert s['n'] == 999 and s['sr'] > 0
    one = tb.deflated_sharpe(s['sr'], s['n'], 1, s['skew'], s['tail'])
    many = tb.deflated_sharpe(s['sr'], s['n'], 500, s['skew'], s['tail'], sr_var=0.0009)
    assert one > 0.95 and many < one
    assert np.isnan(tb.deflated_sharpe(np.nan, 1000, 5))
    assert np.isnan(tb.sharpe_stats(pd.Series([1.0, 1.0]))['sr'])


def test_trials_count_distinct_settings(tmp_path):
    from tradinglib import strategy_reports as sr
    sr.upsert('u', 'A', 'sig-1', {'ret_vol': 1.2}, db_path=str(tmp_path))
    sr.upsert('u', 'B', 'sig-2', {'ret_vol': 0.4}, db_path=str(tmp_path))
    sr.upsert('u', 'B', 'sig-3', {'ret_vol': 0.9}, db_path=str(tmp_path))
    sr.upsert('other', 'C', 'sig-9', {'ret_vol': 2.0}, db_path=str(tmp_path))
    n, rv = tb.trials('u', str(tmp_path), session_sigs={'session-x'})
    assert n == 4 and sorted(rv) == [0.4, 0.9, 1.2]
    assert tb.sr_var_from(rv) == pytest.approx(np.var(np.array(rv) / math.sqrt(252), ddof=1))
    assert tb.sr_var_from([1.0]) is None
    assert tb.trials('nobody', str(tmp_path / 'missing')) == (1, [])


def test_verdicts_thresholds_and_score():
    rows = tb.verdicts({'vs_index': 2.0, 'years': 5, 'years_ahead': 2, 'test_edge': -1.0,
                        'random_pct': 60.0, 'dsr': 0.97, 'trials': 12, 'tax_edge': 500.0})
    st = {r['key']: r['status'] for r in rows}
    assert st == {'index': 'pass', 'years': 'fail', 'test': 'fail', 'random': 'warn',
                  'dsr': 'pass', 'tax': 'pass'}
    assert tb.score(rows) == (3, 6)
    few = {r['key']: r['status'] for r in tb.verdicts({'years': 2, 'years_ahead': 2})}
    assert few['years'] == 'na' and few['random'] == 'na'       # too few years, not run
    assert tb.score(tb.verdicts({})) == (0, 0)


def test_bench_texts_exist_in_both_languages():
    src = (ROOT / 'tradinglib' / 'test_bench.py').read_text(encoding='utf-8')
    keys = set(re.findall(r"t\('(bench\.[a-z_]+)'", src))
    keys = {k for k in keys if not k.endswith('_')}  # prefixes of built keys
    keys |= {f'bench.{p}_{k}' for p in ('check', 'rule') for k in tb.CHECKS}
    keys |= {f'bench.overall_{v}{s}' for v in tb.OVERALL_ICONS for s in ('', '_note')}
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not sorted(k for k in keys if k not in loc), lang


def test_render_shows_currency_for_tax_edge():
    class _Box:
        def __init__(self):
            self.frames = []

        def markdown(self, *_a, **_k):
            pass

        def caption(self, *_a, **_k):
            pass

        def dataframe(self, df, **_k):
            self.frames.append(df)

    box = _Box()
    rows = tb.verdicts({'tax_edge': -1234.0})
    tb.render(box, rows, lambda k, **kw: k, currency='EUR')
    shown = box.frames[0]['bench.col_result'].tolist()
    assert '-1,234 EUR' in shown


def test_trials_only_same_universe(tmp_path):
    from tradinglib import strategy_reports as sr
    sr.upsert('u', 'A', 'sig-1', {'ret_vol': 1.2, 'universe': '^GDAXI'}, db_path=str(tmp_path))
    sr.upsert('u', 'B', 'sig-2', {'ret_vol': 0.4, 'universe': '^GDAXI + ^MDAXI'}, db_path=str(tmp_path))
    sr.upsert('u', 'C', 'sig-3', {'ret_vol': 0.9, 'universe': '^MDAXI + ^GDAXI'}, db_path=str(tmp_path))
    sr.upsert('u', 'D', 'sig-4', {'ret_vol': 0.7, 'universe': '^SPX'}, db_path=str(tmp_path))
    n, rv = tb.trials('u', str(tmp_path), universe='^GDAXI')
    assert n == 1 and rv == [1.2]
    # order of the indices does not matter
    n, rv = tb.trials('u', str(tmp_path), session_sigs={'s'}, universe='^GDAXI + ^MDAXI')
    assert n == 3 and sorted(rv) == [0.4, 0.9]
    assert tb.trials('u', str(tmp_path))[0] == 4


def test_overall_verdict():
    def rows(**st):
        return [{'key': k, 'status': v} for k, v in st.items()]
    assert tb.overall(rows(index='pass', years='pass', test='pass', random='pass', dsr='pass', tax='na')) == 'green'
    assert tb.overall(rows(index='pass', years='na', test='pass', random='na', dsr='pass', tax='pass')) == 'green'
    # too few checks for green
    assert tb.overall(rows(index='pass', years='na', test='pass', random='na', dsr='na', tax='na')) == 'yellow'
    # a warning keeps it yellow
    assert tb.overall(rows(index='pass', years='pass', test='pass', random='warn', dsr='pass')) == 'yellow'
    # failed multiple-testing check is red even when the rest passes
    assert tb.overall(rows(index='pass', years='pass', test='pass', random='pass', dsr='fail')) == 'red'
    # more failed than passed
    assert tb.overall(rows(index='fail', years='na', test='fail', random='na', dsr='pass', tax='na')) == 'red'
    assert tb.overall(rows(index='pass', test='fail', dsr='warn', tax='pass')) == 'yellow'


def test_render_shows_overall_line():
    class _Box:
        def __init__(self):
            self.md, self.caps = [], []

        def markdown(self, s, **_k):
            self.md.append(s)

        def caption(self, s, **_k):
            self.caps.append(s)

        def dataframe(self, *_a, **_k):
            pass

    box = _Box()
    tb.render(box, tb.verdicts({'vs_index': 12.0, 'test_edge': -29.9, 'dsr': 0.44, 'trials': 83,
                                'tax_edge': 20927.0}), lambda k, **kw: k)
    assert box.md[0].startswith('#### 🔴') and 'bench.overall_red' in box.md[0]
    assert box.caps[0] == 'bench.overall_red_note'
