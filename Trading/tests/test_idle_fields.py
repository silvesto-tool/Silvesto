"""Settings of the candidate list that do nothing with the chosen rule are greyed out."""
import pytest

from tradinglib import asset_allocation_candidates as ac
import tradinglib.asset_allocation_page as p


def test_idle_fields_follow_rule_selection_and_split():
    assert ac.idle_fields(ac.clean({'style': 'quality', 'amount': 1000})) == {}
    assert ac.idle_fields(ac.clean({'style': 'quality'})) == {'min_position': 'amount'}
    assert set(ac.idle_fields(ac.clean({'style': 'momentum', 'amount': 1000}))) == {
        'min_yield', 'max_payout', 'per_sector', 'count', 'min_home'}
    assert ac.idle_fields(ac.clean({'style': 'quality', 'balanced': 2, 'amount': 1000})) == {
        'per_sector': 'balanced', 'count': 'balanced', 'min_home': 'balanced'}
    assert ac.idle_fields(ac.clean({'style': 'quality', 'region_mix': True, 'amount': 1000})) == {
        'min_home': 'regions'}
    assert 'min_cap' not in ac.idle_fields(ac.clean({'style': 'trend', 'balanced': 3, 'region_mix': True}))


def test_page_greys_out_idle_fields(tmp_path, monkeypatch):
    from tradinglib import risk_profile as rp
    from tradinglib.i18n import t
    from tests.test_stock_styles import _candidates_app, _prices_db
    db = _prices_db(tmp_path)
    monkeypatch.setenv('TradingDB', str(db))
    rp.save_settings('alex', {'profile': 'offensive'})
    ac.save_settings('alex', {'style': 'momentum', 'amount': 0, 'balanced': 2, 'min_home': 30})
    at = _candidates_app(db, [])
    assert not at.exception
    box = {n.label: n for n in at.number_input}
    assert not box[p._tag(t('al.opt_min_cap', cur='EUR'), 'all')].disabled
    for key in ('min_yield', 'max_payout', 'per_sector', 'count', 'min_home'):
        assert box[t(f'al.opt_{key}', cur='EUR')].disabled, key
    assert any(t('al.idle_note')[:20] in c.value for c in at.caption)
    at.button[0].click().run()                          # saving keeps the greyed-out values
    assert ac.settings('alex')['min_home'] == 30
    assert box[p._tag(t('al.opt_min_position', cur='EUR'), 'rule')].disabled           # no amount
    ac.save_settings('alex', {'style': 'quality', 'amount': 1000})
    at = _candidates_app(db, [])
    assert not any(n.disabled for n in at.number_input)
