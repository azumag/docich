"""A march to a king someone else already beat ends with that king (g1874 2026-12-26, v2375)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders as O

SITE = '四季王城(南東)'


def _memory(**extra):
    return {'chapter': 4, 'tick': 14560, 'captured': ['ビクトリア'], 'garrison': {'ビクトリア': ['どうし']},
            'orders': {'4-B2': 'launched'}, 'launched_orders': {'4-B2': {'step': '4-B2', 'target': SITE}},
            'sorties': {'4-B2': {'general': 'ゼウス', 'source': 'ビクトリア', 'target': SITE,
                                 'status': 'en_route', 'tick': 13872}},
            'rta_marches': {'ゼウス': {'due': 65, 'target': SITE}, 'ココット': {'due': 9, 'target': 'x'}},
            'boss_victories': {'ウイナッツォ': {'chapter': 4, 'site': SITE, 'tick': 14553}}, **extra}


def _decisions(mem):
    return [r['decision'] for r in mem.get('_records', [])]


def test_the_march_ends_as_soon_as_the_king_is_down(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem = _memory()
    O._settle_marches_to_fallen_kings(mem)
    O._relaunch_overdue_boss(mem)
    assert O._sorties(mem)['4-B2']['status'] == 'overdue'
    assert O._plan_region(mem)['orders']['4-B2'] == 'done'
    assert list(mem['rta_marches']) == ['ココット']
    assert O._world(mem)['general_location_unknown'] == ['ゼウス']
    assert 'boss_march_king_down' in _decisions(mem) and 'boss_sortie_overdue' not in _decisions(mem)


@pytest.mark.parametrize('switch, extra', [
    ('1', {'boss_victories': {}}), ('1', {'battle': {'step': '4-B2'}}), ('0', {})])
def test_other_marches_keep_going(monkeypatch, switch, extra):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', switch)
    mem = _memory(**extra)
    O._settle_marches_to_fallen_kings(mem)
    assert O._sorties(mem)['4-B2']['status'] == 'en_route' and 'ゼウス' in mem['rta_marches']


def test_his_newer_march_to_another_site_stays(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem = _memory(rta_marches={'ゼウス': {'due': 65, 'target': '四季王城(北西)'}})
    O._settle_marches_to_fallen_kings(mem)
    assert O._sorties(mem)['4-B2']['status'] == 'overdue' and 'ゼウス' in mem['rta_marches']
