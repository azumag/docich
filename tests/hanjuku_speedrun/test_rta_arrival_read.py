"""An army that reached one of our castles is not on the road (g1874 2026-12-26 14:01-14:06, v2350)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, rta_chart
from .test_rta_chart import memory

PROBE = {'step': 'p', 'general': '—', 'source': 'ドンダム', 'target': 'ボス', 'purpose': 'move',
         'cards': [], 'source_probe': True, 'roster_probe': True}


def _marching(**extra):
    """アテナ marched on ドンダム, ヴィーナス took it first; ミント is on another road."""
    mem = memory(chapter=3, tick=5400, captured=['グリン', 'ドンダム'], lost=['コラダイン'],
                 world={'garrison': {'アルマムーン': ['どうし'], 'ドンダム': ['ヴィーナス']}, 'sorties': {
                     'a': {'general': 'アテナ', 'source': 'イーピヨル', 'target': 'ドンダム',
                           'purpose': 'attack', 'status': 'en_route', 'tick': 5102}}}, **extra)
    rta_chart.note_departure(mem, 'アテナ', 'イーピヨル', 'ドンダム')
    rta_chart.note_departure(mem, 'ミント', 'アルマムーン', 'メガパタ')
    return mem


def _defended(outcome, hp):
    return {'decision': 'battle_result', 'side': 'defense', 'outcome': outcome, 'ally': 'アテナ',
            'castle': 'ドンダム', 'observed_metric': {'ally_hp': hp, 'enemy_hp': None}}


def test_a_defender_left_standing_has_arrived():
    mem = _marching()
    rta_chart.observe(mem, [_defended('unclassified', 66)])
    assert not mem['world']['sorties'] and list(rta_chart.marches(mem)) == ['ミント']
    assert mem['world']['garrison']['ドンダム'] == ['ヴィーナス', 'アテナ']


@pytest.mark.parametrize('outcome, hp', [('loss', 0), ('unclassified', 0), ('unclassified', None)])
def test_a_defender_who_fell_or_was_not_read_stays_on_record(outcome, hp):
    mem = _marching()
    rta_chart.observe(mem, [_defended(outcome, hp)])
    assert 'a' in mem['world']['sorties'] and mem['world']['garrison']['ドンダム'] == ['ヴィーナス']


def test_the_list_that_shows_the_arrival_is_read_at_once():
    mem = _marching()
    assert rta_chart.param(mem, 'hold_checks', False) is True
    assert orders._ready(PROBE, mem)
    assert not orders._ready({**PROBE, 'source': 'グリン'}, mem)      # nobody marched there: it can wait


def test_a_read_only_order_does_not_drop_the_plan():
    mem = _marching()
    assert not replan._plan_has_foreign_source(mem, {'orders': [PROBE]})
    march = {**PROBE, 'source_probe': False, 'general': 'アテナ'}
    assert replan._plan_has_foreign_source(mem, {'orders': [march]})
    assert replan._plan_has_foreign_source(mem, {'orders': [{**PROBE, 'source': 'コラダイン'}]})
