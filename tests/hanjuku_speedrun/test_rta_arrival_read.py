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


@pytest.mark.parametrize('outcome, hp', [('unclassified', 0), ('unclassified', None)])
def test_a_defender_who_was_not_read_stays_on_the_road(outcome, hp):
    mem = _marching()
    rta_chart.observe(mem, [_defended(outcome, hp)])
    assert 'アテナ' in rta_chart.marches(mem) and not mem.get('roster_read_due')


def test_a_defender_measured_at_zero_is_off_the_road():
    # v2560: he used to stay "marching" until the march limit (g2025 2027-01-01 07:10-07:25).
    mem = _marching()
    rta_chart.observe(mem, [_defended('loss', 0)])
    assert list(rta_chart.marches(mem)) == ['ミント'] and not mem.get('roster_read_due')
    assert mem['world']['sorties'] == {}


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


def _relay(general, **extra):
    return {'step': 'r', 'general': general, 'source': 'ドンダム', 'target': 'イーピヨル', 'purpose': 'move',
            'cards': [], 'after': None, 'note': '暫定: グリンへの中継としてイーピヨルへ移動', **extra}


def _stranded(lost=('グリン',), **extra):
    """g1874 2026-12-26 14:24: ヴィーナス and アテナ at ドンダム, the fighting four castles away."""
    mem = memory(chapter=3, tick=6000, captured=['ドンダム', 'コラダイン', 'イーピヨル'], lost=list(lost),
                 **{'world': {'garrison': {'ドンダム': ['ヴィーナス', 'アテナ']}}, **extra})
    rta_chart.note_departure(mem, 'ポセイドン', 'アルマムーン', 'グリン')
    return mem


def _arranged(mem, order, there):
    request = {'chapter': 3, 'owned': ['アルマムーン', 'ドンダム', 'コラダイン', 'イーピヨル'], 'lost': mem['lost'],
               'garrison': {'アルマムーン': ['どうし'], 'ドンダム': there, 'コラダイン': [], 'イーピヨル': []}}
    return [(o['general'], o['source'], o['target'])
            for o in rta_chart.arrange(mem, {'r': order}, request).values() if o['source'] == 'ドンダム']


def test_the_general_beside_the_one_who_stays_walks_back_to_the_front():
    walk = _relay('ヴィーナス')
    assert _arranged(_stranded(), walk, ['ヴィーナス', 'アテナ']) == [('アテナ', 'ドンダム', 'イーピヨル')]
    assert walk['general'] == 'ヴィーナス'                                   # the planner's own order is untouched
    assert _arranged(_stranded(), walk, ['ヴィーナス', 'ココット']) == []       # both stay
    assert _arranged(_stranded(lost=()), walk, ['ヴィーナス', 'アテナ']) == [('アテナ', 'ドンダム', 'イーピヨル')]
    boss = _relay('ヴィーナス', note='暫定: ボスへの中継としてイーピヨルへ移動')
    assert _arranged(_stranded(), boss, ['ヴィーナス', 'アテナ']) == []


def test_a_walk_back_does_not_wait_for_the_other_armies_while_a_castle_is_lost():
    assert not rta_chart.hands_off(_stranded(), _relay('アテナ'))
    assert rta_chart.hands_off(_stranded(lost=()), _relay('アテナ'))
    crowd = {'garrison': {'ドンダム': ['ヴィーナス', 'アテナ', 'ライム']}}
    assert not rta_chart.hands_off(_stranded(lost=(), world=crowd), _relay('アテナ'))
    assert rta_chart.hands_off(_stranded(rta_boss_open=3), _relay('アテナ'))
    assert rta_chart.hands_off(_stranded(), _relay('—', source_probe=True))
    assert rta_chart.hands_off(_stranded(), _relay('アテナ', note='暫定: ボスへの中継としてイーピヨルへ移動'))
    assert rta_chart.hands_off(_stranded(), _relay('アテナ', note='暫定: イーピヨルへ移動'))


def test_the_walk_back_is_still_known_once_the_plan_holds_it():
    """The plan drops the planner's own marks; what it keeps must be enough (g1874 2026-12-26 14:24)."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart, hanjuku_chart_adjust as adjust
    kept = adjust._order(_relay('アテナ', interim_relay=True), chart.castles(3), ())
    assert 'interim_relay' not in kept
    assert not rta_chart.hands_off(_stranded(), kept)


def test_a_stand_in_is_somebody_who_can_really_leave():
    walk = _relay('ヴィーナス')
    assert _arranged(_stranded(), walk, ['ヴィーナス', 'ポセイドン']) == []         # already on the road
    assert _arranged(_stranded(), walk, ['アテナ']) == []                        # the one who stays is not there
    assert _arranged(_stranded(), walk, ['ヴィーナス', 'どうし']) == []


def test_the_general_who_walked_back_is_not_sent_out_again_as_a_guard():
    mem = _stranded(lost=())
    mem['rta_marches'] = {}
    assert _arranged(mem, _relay('ヴィーナス'), ['ヴィーナス', 'アテナ']) == [('アテナ', 'ドンダム', 'イーピヨル')]
    mem['world'] = {'garrison': {'ドンダム': ['ヴィーナス'], 'イーピヨル': ['アテナ']}}
    request = {'chapter': 3, 'owned': ['アルマムーン', 'ドンダム', 'コラダイン', 'イーピヨル'], 'lost': [],
               'garrison': {'アルマムーン': [], 'コラダイン': [], **mem['world']['garrison']}}

    def guards():
        return [(o['general'], o['target']) for o in rta_chart.arrange(mem, {}, request).values()
                if o['source'] == 'イーピヨル']
    assert guards() == []
    mem['rta_walked_back'] = {'chapter': 2, 'names': ['アテナ']}        # another chapter's walk
    assert guards() == [('アテナ', 'ドンダム')]


def test_other_chapters_still_wait_for_their_armies():
    mem = _stranded()
    mem['chapter'] = 4
    assert not rta_chart._relays_back(mem, _relay('アテナ'))


def test_the_way_back_to_a_lost_castle_is_a_route():
    """g1874 2026-12-26 14:41: コラダイン fell between ドンダム and the front."""
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    owned = {'アルマムーン', 'イーピヨル', 'グリン', 'ドンダム', 'リグア'}
    mem = memory(chapter=3)
    assert routes.path(mem, 'ドンダム', 'コラダイン', owned) == ('ドンダム', 'イーピヨル', 'コラダイン')
    assert routes.path(mem, 'ドンダム', 'メガパタ', owned) is None             # never through an enemy castle


def test_the_castle_that_keeps_somebody_sends_the_relay():
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    mem = memory(chapter=3, tick=6851, gold=31, captured=['ドンダム', 'リグア', 'イーピヨル', 'グリン'],
                 lost=['コラダイン'], world={'garrison': {
                     'アルマムーン': ['どうし'], 'イーピヨル': [], 'グリン': ['ミュスカデ'],
                     'ドンダム': ['ヴィーナス', 'アテナ'], 'リグア': ['カシュー']}, 'sorties': {}})
    with chart.map_context(mem):
        moves = [(o['general'], o['source'], o['target']) for o in replan.interim_candidates(mem).values()
                 if 'コラダインへの中継' in str(o.get('note'))]
    assert moves == [('アテナ', 'ドンダム', 'イーピヨル')]


def test_the_last_general_of_a_castle_still_waits():
    mem = _stranded(world={'garrison': {'ドンダム': ['アテナ']}})
    assert rta_chart.hands_off(mem, _relay('アテナ'))


def test_leftover_cards_go_along_only_when_the_common_ones_are_gone():
    order = {'general': 'ミント', 'source': 'アルマムーン', 'target': 'メガパタ', 'purpose': 'attack', 'cards': []}
    left = {'ダイチスイム': 2, 'フットバース': 1, 'クースカン': 1}

    def kit(**stock):
        return rta_chart._bare(memory(chapter=3, card_stock={**left, **stock}), [], [order])[0]['cards']
    assert kit() == ['ダイチスイム', 'ダイチスイム', 'フットバース']           # never the boss's クースカン
    assert kit(イッテツーン=1) == ['イッテツーン']


def _betrayed(enemy='ミント', ally='どうし', side='defense'):
    mem = memory(chapter=3, tick=7531, captured=['リグア'], world={
        'garrison': {'アルマムーン': ['どうし'], 'リグア': ['どうし']}, 'garrison_partial': {'リグア': ['どうし']},
        'launched': {'メガパタ': {'general': 'ミント', 'step': 'm'}}, 'launched_orders': {'m': {}},
        'sorties': {'m': {'general': 'ミント', 'source': 'アルマムーン', 'target': 'メガパタ',
                          'purpose': 'attack', 'status': 'en_route', 'tick': 7086}}})
    rta_chart.note_departure(mem, 'ミント', 'アルマムーン', 'メガパタ')
    rta_chart.observe(mem, [{'decision': 'battle_result', 'side': side, 'outcome': 'win', 'ally': ally,
                             'enemy': enemy, 'castle': 'リグア', 'observed_metric': {'ally_hp': 90, 'enemy_hp': 0}}])
    return mem


def test_a_general_who_betrayed_the_hero_is_not_waited_for():
    """g1874 2026-12-26 14:48: しんらいしていた ミントに うらぎられた どうし."""
    mem = _betrayed()
    assert not rta_chart.marches(mem) and not mem['world']['sorties'] and not mem['world']['launched_orders']
    assert mem['world']['garrison'] == {'アルマムーン': ['どうし'], 'リグア': []}
    assert not mem['world']['launched'] and mem['world']['garrison_partial'] == {'リグア': []}


@pytest.mark.parametrize('enemy, ally, side', [
    ('ロックフォール', 'どうし', 'defense'), ('ミント', 'カシュー', 'defense'), (None, 'どうし', 'defense'),
    ('ミント', 'どうし', 'attack')])
def test_any_other_fight_keeps_the_march(enemy, ally, side):
    mem = _betrayed(enemy, ally, side)
    assert 'ミント' in rta_chart.marches(mem) and 'm' in mem['world']['sorties']
    assert mem['world']['garrison']['リグア'] == ['どうし']


def test_the_last_general_of_a_castle_is_not_sent_up_as_a_relay():
    assert _arranged(_stranded(), _relay('アテナ'), ['アテナ']) == []
    assert _arranged(_stranded(), _relay('アテナ'), ['アテナ', 'ミュスカデ']) == [('アテナ', 'ドンダム', 'イーピヨル')]


def test_a_guard_does_not_leave_a_castle_empty_while_castles_fall():
    def guards(lost):
        mem = memory(chapter=3, tick=6000, captured=['コラダイン', 'イーピヨル'], lost=lost,
                     world={'garrison': {'コラダイン': ['ピオーネ'], 'イーピヨル': []}})
        request = {'chapter': 3, 'owned': ['アルマムーン', 'コラダイン', 'イーピヨル'], 'lost': lost,
                   'garrison': {'アルマムーン': ['どうし'], 'コラダイン': ['ピオーネ'], 'イーピヨル': []}}
        return [(o['general'], o['target']) for o in rta_chart.arrange(mem, {}, request).values()
                if o['source'] == 'コラダイン' and o['purpose'] == 'move']
    assert guards([]) == [('ピオーネ', 'イーピヨル')] and guards(['リグア']) == []


def test_an_attack_by_whoever_is_listed_takes_cards_too():
    """g1874 2026-12-26 14:58: ゼウス went to メガパタ with nothing for 「一覧の余剰でメガパタを攻撃」."""
    order = {'general': '—', 'source': 'アルマムーン', 'target': 'メガパタ', 'purpose': 'attack', 'cards': [],
             'source_probe': True}
    stock = {'イッテツーン': 2, 'グリンボー': 2, 'クースカン': 1}

    def kit(**extra):
        return rta_chart._bare(memory(chapter=3, card_stock=dict(stock)), [], [{**order, **extra}])[0]['cards']
    assert kit() == ['イッテツーン', 'イッテツーン', 'グリンボー']
    assert kit(roster_probe=True) == [] and kit(purpose='move') == []


def _walking(purpose='move', captured=('グリン', 'リグア'), chapter=3):
    """g1874 2026-12-26 14:43: カシュー walks to グリン while ゼウス marches on メガパタ."""
    mem = memory(chapter=chapter, tick=7400, gold=11, captured=list(captured), roster_read_due={'リグア': 7300}, world={
        'garrison': {'アルマムーン': ['どうし'], 'グリン': [], 'リグア': ['アルテミス']},
        'sorties': {'k': {'general': 'カシュー', 'source': 'リグア', 'target': None, 'planned_target': 'グリン',
                          'purpose': purpose, 'status': 'en_route', 'tick': 7304},
                    'z': {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'メガパタ',
                          'purpose': 'attack', 'status': 'en_route', 'tick': 7390}}},
        plan={'active': 'k', 'orders': {}, 'sortie_general': {'k': 'カシュー'}, 'chart_plan': {'orders': [
            {'step': 'k', 'general': '—', 'source': 'リグア', 'target': 'グリン', 'purpose': purpose, 'cards': []}]}})
    orders._finish_order(mem, 'launched')
    rta_chart.note_departure(mem, 'ゼウス', 'アルマムーン', 'メガパタ')
    return mem


def test_the_list_of_the_castle_a_move_went_to_is_read_when_its_time_is_up():
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    mem = _walking()
    assert list(rta_chart.moves(mem)) == ['カシュー'] and list(rta_chart.marches(mem)) == ['ゼウス']
    mem['roster_read_due']['グリン'] = 7300
    assert not rta_chart._march_ended(mem, 'グリン')          # still on the road
    del mem['roster_read_due']['グリン']
    mem['rta_marches']['ゼウス']['due'] = 9999
    for _ in range(mem['rta_moves']['カシュー']['due'] - 1):
        rta_chart.tick(mem)
    assert 'グリン' not in mem['roster_read_due']
    rta_chart.tick(mem)
    assert mem['roster_read_due']['グリン'] == 7400 and not rta_chart.moves(mem)
    with chart.map_context(mem):
        reads = [o for o in replan.interim_candidates(mem).values() if o.get('roster_probe') is True]
    assert [o['source'] for o in reads] == ['グリン']          # not behind リグア, which waits for ゼウス
    assert not rta_chart.hands_off(mem, {'step': 'p', **reads[0]})


@pytest.mark.parametrize('purpose, captured', [('attack', ('グリン', 'リグア')), ('move', ('リグア',))])
def test_no_list_is_asked_for_an_attack_or_a_castle_not_ours(purpose, captured):
    mem = _walking(purpose, captured)
    for _ in range(400):
        rta_chart.tick(mem)
    assert 'グリン' not in mem['roster_read_due']


def test_moves_of_other_chapters_have_no_clock():
    mem = memory(chapter=4)
    rta_chart.note_move(mem, 'カシュー', 'アルマムーン', 'ビクトリア')
    assert 'rta_moves' not in mem
