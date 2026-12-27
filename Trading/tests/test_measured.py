"""measured: notes for indicators and formula columns measured without edge, look-ahead."""
import json
from pathlib import Path

from tradinglib import i18n, measured

ROOT = Path(__file__).resolve().parents[1]


def test_formula_findings_and_notes():
    i18n.load_language('de')
    f = measured.formula_findings('(mtt_pass == 1) & (mtt_rs >= 70) & (targetMeanPrice > close)',
                                  '(edge_total < 0) | (close < sma50)')
    assert f == {'findings': {'mtt': ['mtt_pass', 'mtt_rs'], 'edge': ['edge_total']},
                 'lookahead': ['targetMeanPrice']}
    notes = measured.formula_notes('(trendScore >= 75)', '(close < sma50)')
    assert len(notes) == 1 and 'trendScore' in notes[0] and 'Ruhe-Filter' in notes[0]
    # a substring of a column name is not the column
    assert measured.formula_notes('(my_trendScore2 > 1) & (close > sma200)', '') == []
    assert measured.formula_notes('', '') == []


def test_indicator_notes_and_labels():
    from tradinglib import multi_select
    i18n.load_language('de')
    assert measured.indicator_note('MTT') and measured.indicator_note('edge')
    assert measured.indicator_note('ewo') == ''
    label = multi_select._measured_label('mtt')
    assert label[0] == 'mtt ⓘ' and 'Minervini' in label[1]
    assert multi_select._measured_label('ewo') == ('ewo',)


def test_catalog_marks_columns():
    from tradinglib import formula_reference as fr
    assert fr._line('mtt_score').startswith('`mtt_score` ⓘ')
    assert fr._line('targetMeanPrice').startswith('`targetMeanPrice` ⚠')
    assert fr._line('close').startswith('`close`') and 'ⓘ' not in fr._line('close')


def test_texts_in_both_languages():
    keys = {f'meas.{k}' for k in set(measured.COLUMNS.values()) | set(measured.INDICATORS.values())}
    keys |= {'meas.lookahead', 'meas.formula', 'meas.catalog_note'}
    for lang in ('de', 'en'):
        loc = json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8'))
        assert not sorted(k for k in keys if k not in loc), lang
