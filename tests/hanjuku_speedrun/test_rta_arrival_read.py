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


def test_a_defender_left_standing_has_arrived_and_the_list_says_who_is_left():
    mem = _marching()
    assert not orders._ready(PROBE, mem)                              # still on the road: it can wait
    rta_chart.observe(mem, [_defended('unclassified', 66)])
    assert list(rta_chart.marches(mem)) == ['ミント'] and mem['roster_read_due'] == {'ドンダム': 5400}
    assert mem['world']['garrison']['ドンダム'] == ['ヴィーナス']      # not from the fight alone
    assert orders._ready(PROBE, mem)
    mem['roster_read_due'].clear()                                    # the list was read
    assert not orders._ready(PROBE, mem)


@pytest.mark.parametrize('outcome, hp', [('loss', 0), ('unclassified', 0), ('unclassified', None)])
def test_a_defender_who_fell_or_was_not_read_stays_on_the_road(outcome, hp):
    mem = _marching()
    rta_chart.observe(mem, [_defended(outcome, hp)])
    assert 'アテナ' in rta_chart.marches(mem) and not mem.get('roster_read_due')


def test_a_read_only_order_does_not_drop_the_plan():
    mem = _marching()
    assert not replan._plan_has_foreign_source(mem, {'orders': [PROBE]})
    march = {**PROBE, 'roster_probe': False}
    assert replan._plan_has_foreign_source(mem, {'orders': [march]})
    assert replan._plan_has_foreign_source(mem, {'orders': [{**PROBE, 'source': 'コラダイン'}]})


def _long_march(age, due):
    mem = memory(chapter=3, tick=4674 + age, captured=['グリン'], world={'sorties': {'r': {
        'general': 'アルテミス', 'source': 'グリン', 'target': 'リグア', 'purpose': 'attack',
        'status': 'en_route', 'tick': 4674, 'launch_confirmed': True}}},
        plan={'orders': {'r': 'launched'}})
    mem['rta_marches'] = {'アルテミス': {'target': 'リグア', 'due': due}} if due else {}
    orders._relaunch_overdue_march(mem)
    return mem['world']['sorties']['r']['status']


def test_a_march_is_overdue_by_the_field_clock_not_by_observations():
    # g1874 2026-12-26 14:07:19: 942 observations, most of them battles and menus.
    assert _long_march(942, 127) == 'en_route'
    assert _long_march(942, 0) == 'overdue'         # the road was long enough: she is lost
    assert _long_march(9000, 127) == 'overdue'      # never forever


def test_a_road_of_chapter_three_leads_back_to_a_castle_lost_behind_the_army():
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    mem = memory(chapter=3, captured=['ドンダム'], lost=['イーピヨル', 'グリン'])
    assert routes.order_allowed(mem, {'purpose': 'retake', 'target': 'イーピヨル'}, 'ドンダム')
    assert not routes.order_allowed(mem, {'purpose': 'retake', 'target': 'グリン'}, 'ドンダム')     # no road there
