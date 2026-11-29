from docich.hanjuku.state.regions import flow as _state_flow
"""Chapter 9 marches in squads of at most six, and its step ids never collide.

Owner 2026-11-11: ３２人全員移動させると大変だから、先発隊６人を敵城にいかせ、
しろがとれたら将軍とプラス６人（どちらも６人待つという意味ではなく、６人がMAX
という意味）をいかせる. Also: 月次の将軍チェックもとばしていいんじゃないか.
"""
from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy
from docich.hanjuku import orchestrator  # noqa: F401
from docich.hanjuku.flows import house
from docich.hanjuku.state.regions import plan as _plan_region, sorties as _sorties
from docich.hanjuku.strategy import corridor
from docich.hanjuku.strategy import orders as O

from test_hanjuku_chapter9_mechanical_march import FRONT, HOME, NEXT, _deploy, _mem, _orders

HERO = chart.HERO


def _send(mem, source, target, n, *, purpose='move', status='en_route', general=None, tick=None):
    for i in range(n):
        step = f'{corridor.PREFIX}{source}>{target}:{100 + len(_sorties(mem))}'
        _sorties(mem)[step] = {'general': general or f'将軍{len(_sorties(mem))}', 'source': source,
                               'target': target, 'purpose': purpose, 'status': status,
                               'tick': int(mem['tick']) if tick is None else tick}
        _plan_region(mem).setdefault('orders', {})[step] = 'launched'


def _by(mem, purpose):
    return [o for o in _orders(mem) if o['purpose'] == purpose and not o.get('corridor_hero')]


def test_a_settled_id_above_a_pending_hole_gives_a_fresh_step():
    """g1163 15:41-17:34: タオ>サヌト 0-3,6 done, 4,7 pending, 5 launched -> :6 (done)."""
    mem = _mem()
    attack = _orders(mem)[0]
    prefix = attack['step'].rsplit(':', 1)[0] + ':'
    status = _plan_region(mem).setdefault('orders', {})
    status.update({prefix + str(i): s for i, s in enumerate(
        ['done', 'done', 'done', 'done', 'pending', 'launched', 'done', 'pending'])})
    fresh = _orders(mem)[0]['step']
    assert fresh == prefix + '8'
    with chart.map_context(mem):
        order = O.next_order(mem)
    assert order is not None and order['step'] == fresh


def test_the_vanguard_is_at_most_six_and_never_waits_for_six():
    mem = _mem()
    _send(mem, FRONT, NEXT, 1, purpose='retake')
    assert _by(mem, 'retake')                # one marching: another may go
    _send(mem, FRONT, NEXT, 5, purpose='retake')
    assert not _by(mem, 'retake')            # six marching: the vanguard is full
    for sortie in _sorties(mem).values():
        sortie['status'] = 'arrived'
    assert _by(mem, 'retake')                # settled: room again


def test_each_capture_moves_at_most_six_per_hop():
    mem = _mem()
    _orders(mem)                             # opens the wave for NEXT
    _send(mem, HOME, FRONT, 5)
    assert _by(mem, 'move')
    _send(mem, HOME, FRONT, 1)
    assert not _by(mem, 'move')              # this capture's six have left
    mem['tick'] += 50
    mem['captured'] = [FRONT, NEXT]          # a capture opens the next wave
    mem['lost'] = []
    assert {o['source'] for o in _by(mem, 'move')} == {HOME, FRONT}   # fresh budget on every hop


def test_a_wiped_vanguard_opens_a_new_budget():
    mem = _mem()
    mem['garrison'][FRONT] = ['リーキ', 'ベーグル']   # staffed: not thin
    _orders(mem)
    _send(mem, HOME, FRONT, 6, status='arrived')
    # #3944: the old retake (``I:old``) now counts as marching at NEXT, so
    # settle it for the wiped premise (nobody marching at the target).
    _sorties(mem)['I:old']['status'] = 'arrived'
    assert not _by(mem, 'move')
    mem['tick'] += 30
    corridor.mark_drained(mem, FRONT, 'empty')   # the front's list was empty
    assert [o['source'] for o in _by(mem, 'move')] == [HOME]
    assert mem[corridor.WAVE]['refill'] == 1


def test_a_thin_front_opens_a_new_budget_without_an_empty_reading():
    """g1163 2026-11-12 20:2x: ドンドン was taken and lost while it sat at one."""
    mem = _mem()
    mem['garrison'][FRONT] = ['リーキ']      # measured down to one
    _orders(mem)
    _send(mem, HOME, FRONT, 6, status='arrived')
    _sorties(mem)['I:old']['status'] = 'arrived'
    mem['tick'] += 30
    assert [o['source'] for o in _by(mem, 'move')] == [HOME]
    assert mem[corridor.WAVE]['refill'] == 1


def test_the_hero_walks_forward_to_the_front():
    """Owner 2026-11-24: 9話では取り立ての最前線へ主人公を進める.

    With HOME and FRONT ours, the post is FRONT itself, so the hero in HOME
    walks forward as soon as the front is held.
    """
    mem = _mem(garrison={HOME: [HERO, 'バトウラ'], FRONT: []})
    hero = [o for o in _orders(mem) if o.get('corridor_hero')]
    assert len(hero) == 1 and (hero[0]['source'], hero[0]['target']) == (HOME, FRONT)
    mem = _mem(garrison={HOME: [HERO, 'バトウラ'], FRONT: ['リーキ']})
    mem['captured'] = [FRONT, NEXT]          # NEXT taken: the front is NEXT
    mem['lost'] = []
    mem['tick'] += 50
    hero = [o for o in _orders(mem) if o.get('corridor_hero')]
    assert len(hero) == 1 and (hero[0]['source'], hero[0]['target']) == (HOME, FRONT)
    assert hero[0]['step'].endswith(':h0')
    _send(mem, HOME, FRONT, 1, general=HERO)
    assert not [o for o in _orders(mem) if o.get('corridor_hero')]


def _hero_forward(mem):
    """Three castles ours: the post is FRONT, so the hero in HOME must walk."""
    mem['captured'] = [FRONT, NEXT]
    mem['lost'] = []
    mem['tick'] += 50
    return mem


def test_the_hero_order_steers_the_cursor_to_him():
    mem = _hero_forward(_mem(garrison={HOME: ['バトウラ', HERO], FRONT: ['リーキ']}))
    hero = next(o for o in _orders(mem) if o.get('corridor_hero'))
    assert _deploy(mem, hero, ['バトウラ', HERO]) == [policy.pad('down')]
    mem = _hero_forward(_mem(garrison={HOME: [HERO, 'バトウラ'], FRONT: ['リーキ']}))
    hero = next(o for o in _orders(mem) if o.get('corridor_hero'))
    assert _deploy(mem, hero, [HERO, 'バトウラ']) == [policy.pad('a')]
    assert _plan_region(mem)['general_override'][hero['step']] == HERO


def test_a_hero_order_without_the_hero_ends_for_this_capture():
    mem = _hero_forward(_mem(garrison={HOME: [HERO], FRONT: ['リーキ']}))
    hero = next(o for o in _orders(mem) if o.get('corridor_hero'))
    assert _deploy(mem, hero, ['バトウラ']) == [policy.pad('b'), policy.pad('b')]
    assert not [o for o in _orders(mem) if o.get('corridor_hero')]


def test_an_attack_keeps_the_heros_last_companion():
    mem = _mem()
    attack = _orders(mem)[0]
    assert _deploy(mem, attack, [HERO, 'バトウラ']) == [policy.pad('b'), policy.pad('b')]
    assert mem[corridor.DRAINED][FRONT]['kind'] == 'hero'
    mem = _mem()
    attack = _orders(mem)[0]
    assert _deploy(mem, attack, [HERO, 'バトウラ', 'ミント']) == [policy.pad('down')]


def test_no_egg_survey_or_repair_trip_starts_during_the_march():
    from docich.hanjuku.os_layer.screen import Screen
    mem = _mem(goals={})
    screen = Screen(lines=[], hand=None, kind='map', text='')
    with chart.map_context(mem):
        assert house.step(screen, mem, None) is None
    assert 'house' not in mem


def test_an_open_survey_is_closed_through_its_own_exit():
    from docich.hanjuku.os_layer.screen import Screen
    mem = _mem()
    _state_flow(mem)['house'] = {'phase': 'castle_check_next', 'age': 0, 'total': 0, 'chapter': 9,
                    'seen': [], 'pending': ['ブラウニー'], 'month_scan': False}
    screen = Screen(lines=[], hand=None, kind='map', text='')
    with chart.map_context(mem):
        house.step(screen, mem, None)
    assert _state_flow(mem).get('house') is None or _state_flow(mem)['house']['phase'] == 'close'
    assert [r for r in mem['_records'] if r.get('decision') == 'house_deferred']


def test_the_fourth_to_sixth_attacker_is_not_held_as_a_duplicate_retake():
    """g1163 20:16-20:37: three retakes marching held every further one (167 holds)."""
    mem = _mem()
    _send(mem, FRONT, NEXT, 3, purpose='retake')
    attack = _by(mem, 'retake')[0]                 # the squad still has room
    with chart.map_context(mem):
        assert O._retake_reserved(attack, mem) is False
        plain = {k: v for k, v in attack.items() if k != 'corridor'}
        assert O._retake_reserved(plain, mem) is True   # other chapters keep the gate


def test_the_hero_post_move_comes_before_the_staging_moves():
    """Owner 2026-11-15: a hero left in the front castle never reached the post."""
    mem = _hero_forward(_mem(garrison={HOME: [HERO, 'バトウラ'], FRONT: ['リーキ'],
                                       NEXT: ['ポセイドン']}))
    orders = _orders(mem)
    hero = [i for i, o in enumerate(orders) if o.get('corridor_hero')]
    staging = [i for i, o in enumerate(orders)
               if o['purpose'] == 'move' and not o.get('corridor_hero')]
    assert hero and staging
    assert hero[0] < staging[0]


def test_castle_check_next_pops_the_target_before_opening_from_main_menu():
    """g1190 98-3: leaving the general list on main_menu re-entered
    castle_check_open without a popped target, so castle_check_pick scrolled
    to the roster limit with name=None and burned a B-exit every cycle
    (house_castle_check_missing with general=None)."""
    from docich.hanjuku.os_layer.screen import Screen
    mem = _mem()
    _state_flow(mem)['house'] = {'phase': 'castle_check_next', 'age': 0, 'chapter': 9,
                    'seen': [], 'castle_queue': ['ブラウニー'], 'month_scan': False}
    screen = Screen(lines=[], hand=(26, 41, 44, 54), kind='main_menu', text='しょうぐん')
    assert house._castle_check_step(screen, mem, None) == []
    assert _state_flow(mem)['house']['phase'] == 'castle_check_open'
    assert _state_flow(mem)['house']['castle_current'] == 'ブラウニー'
    assert _state_flow(mem)['house']['castle_queue'] == []


def test_recall_goal_ignores_visible_but_cliff_blocked_castles():
    """Owner 2026-11-15: a visible castle is not necessarily reachable on a
    cliff chapter — a general sent there marches into the cliff forever.
    Recall goals drop candidates march_blocked reports unreachable from the
    origin's nearest corridor castle."""
    mem = _mem()
    from docich.hanjuku.strategy import orders as O
    owned = O._recall_owned(mem, 9, ['カラ', 'イデ！'], origin=[0, 0])
    assert owned                                   # something is always chosen
    # Without an origin the owned list passes through unchanged.
    assert O._recall_owned(mem, 9, ['カラ', 'イデ！']) == ['カラ', 'イデ！']
    # A corridor-less chapter ignores cliffs entirely.
    assert O._recall_owned(mem, 3, ['a', 'b'], origin=[0, 0]) == ['a', 'b']


def test_hero_with_last_companion_at_front_skips_attack_so_rear_moves_run():
    """Front [HERO, 1] cannot attack; planner must not starve rear moves."""
    mem = _mem(garrison={HOME: ['バトウラ', 'ココット'], FRONT: [HERO, 'ブリオッシュ']})
    orders = _orders(mem)
    assert all(o['source'] != FRONT for o in orders)
    assert [o['source'] for o in orders if o['purpose'] == 'move'] == [HOME]
    stale_mem = _mem(garrison={HOME: ['バトウラ'], FRONT: [HERO, 'ブリオッシュ']})
    corridor._world(stale_mem)['garrison_tick'] = {FRONT: 4000}
    assert any(o['source'] == FRONT for o in _orders(stale_mem))


def test_hero_with_last_companion_makes_front_thin_and_opens_refill_wave():
    mem = _mem(garrison={HOME: ['バトウラ'], FRONT: [HERO, 'ブリオッシュ']})
    assert corridor._front_thin(mem, FRONT) is True
    _orders(mem)
    _send(mem, HOME, FRONT, 6, status='arrived')
    _sorties(mem)['I:old']['status'] = 'arrived'
    mem['tick'] += 30
    assert [o['source'] for o in _by(mem, 'move')] == [HOME]
    assert mem[corridor.WAVE]['refill'] == 1

