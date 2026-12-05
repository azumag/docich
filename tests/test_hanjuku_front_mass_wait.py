"""A repelled chapter-9 front waits until two attackers can march together.

g1163 2026-11-13 09:3x-10:5x: every attack on ナッテ went in alone (ally 0 vs
enemy 32/39/46 HP) while the next general was still walking. The one-general
front guard is needed to keep the castle, but with two residents it leaves only
one attacker, so the defender recovers between waves. Waiting for two extra
residents (``_keep + 2``) lets two march in consecutive observations; it is not
the "wait for six" the owner ruled out.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku import orchestrator  # noqa: F401
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import corridor

ROAD = chart.corridor(9)
A, B, C, D = ROAD[0], ROAD[1], ROAD[2], ROAD[3]


def memory(residents, enemy_hp=39, tick=5000, lost=(), defender_hp=None):
    garrison = {A: ['リーキ'], B: ['ベーグル'], C: list(residents)}
    mem = {'chapter': 9, 'tick': tick, 'month': '36-6',
           'captured': [c for c in (A, B, C) if c != chart.home_castle(9)],
           'lost': list(lost), 'orders': {},
           'world': {'garrison': garrison, 'sorties': {}, 'launched_orders': {}},
           'sortie_history': [{'target': D, 'outcome': 'lost', 'enemy_hp': enemy_hp,
                               'tick': tick - 100}],
           '_records': []}
    if defender_hp is not None:
        mem['castle_defenders'] = {D: {'hp': defender_hp, 'general': 'マサラ'}}
    return mem


def attacks(mem):
    with chart.map_context(mem):
        return [o for o in corridor.orders(mem) if o.get('source') == C
                and o.get('target') == D and o.get('purpose') == 'attack']


def decided(mem, name):
    return [rec for rec in mem.get('_records') or [] if rec.get('decision') == name]


def test_a_repelled_front_with_two_residents_waits_for_a_second_attacker():
    mem = memory(['ローズマリー', 'ベーグル'])
    assert attacks(mem) == []
    records = decided(mem, 'front_wait_mass')
    assert records and records[-1]['observed_metric']['need'] == 3


def test_three_residents_let_two_attackers_march():
    mem = memory(['ローズマリー', 'ベーグル', 'キャロット'])
    assert attacks(mem), 'two residents over the guard can march together'


def test_the_hero_is_not_counted_as_a_front_attacker_for_the_pair_wait():
    """Hero + two generals is two movable residents, not three attackers."""
    mem = memory([chart.HERO, 'ローズマリー', 'ベーグル'])
    assert attacks(mem) == []
    records = decided(mem, 'front_wait_mass')
    assert records and records[-1]['observed_metric']['need'] == 3
    assert mem['front_mass_count'][C] == 2


def test_the_pair_wait_is_bounded():
    mem = memory(['ローズマリー', 'ベーグル'])
    assert attacks(mem) == []
    mem['tick'] += corridor.FRONT_MASS_WAIT
    assert attacks(mem), 'a front that cannot refill must still attack'
    assert decided(mem, 'front_mass_timeout')
    release = (mem.get('front_mass_release') or {}).get(C)
    assert release and release['count'] == 2
    assert release['step'].startswith(f'I:c9:{C}>{D}:')


def test_a_nearly_dead_defender_is_attacked_alone():
    mem = memory(['ローズマリー', 'ベーグル'], defender_hp=5)
    assert attacks(mem), 'a finish beats the pair wait'


def test_a_retake_also_waits_for_a_pair():
    """Solo retakes lost (マフィン/カシス vs a 30/48-HP defender)."""
    mem = memory(['ローズマリー', 'ベーグル'], lost=[D])
    with chart.map_context(mem):
        assert [o for o in corridor.orders(mem) if o.get('purpose') == 'retake'] == []
    assert decided(mem, 'front_wait_mass')


def test_three_residents_retake_together():
    mem = memory(['ローズマリー', 'ベーグル', 'キャロット'], lost=[D])
    with chart.map_context(mem):
        assert any(o.get('purpose') == 'retake' for o in corridor.orders(mem))


def test_a_healthy_win_does_not_wait():
    mem = memory(['ローズマリー', 'ベーグル'], enemy_hp=0)
    mem['sortie_history'][-1]['outcome'] = 'won'
    assert attacks(mem), 'no repelled defender means no pair wait'


def test_a_just_defended_front_keeps_two_home():
    """g1163 2026-11-13: オオキク was counter-attacked right after capture.

    The attack on ナッテ left one defender and the castle was lost again. A
    front with a measured せめこまれました keeps two residents.
    """
    mem = memory(['ローズマリー', 'ベーグル'], enemy_hp=0)
    mem['sortie_history'][-1]['outcome'] = 'won'
    assert attacks(mem), 'without a defence the second general still leaves'
    mem['_records'] = []
    mem['defense_seen'] = {C: mem['tick'] - 10}
    assert attacks(mem) == []
    assert decided(mem, 'front_guard_held')


def test_an_expired_front_guard_stays_expired_within_the_observation():
    """g1163 2026-11-13 15:49: timeout then hold for ドンドン in one second.

    ``orders`` runs several times per decision; the first expiry allowed the
    attack and the next call re-armed the hold, so the minted order vanished.
    """
    mem = memory(['ローズマリー'])
    mem['front_guard_hold'] = {C: mem['tick'] - corridor.FRONT_GUARD_WAIT}
    assert corridor._front_guard_expired(mem, C) is True
    assert corridor._front_guard_expired(mem, C) is True


def test_an_expired_mass_wait_stays_expired_within_the_observation():
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['front_mass_hold'] = {C: mem['tick'] - corridor.FRONT_MASS_WAIT}
    assert corridor._front_mass_expired(mem, C) is True
    assert corridor._front_mass_expired(mem, C) is True


def test_a_new_resident_restarts_the_mass_wait():
    """g1163 2026-11-13 17:5x: four were walking in, the timer expired anyway."""
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['front_mass_hold'] = {C: mem['tick'] - corridor.FRONT_MASS_WAIT - 1}
    mem['front_mass_count'] = {C: 2}
    assert corridor._front_mass_expired(mem, C, 3) is False
    assert C not in (mem.get('front_mass_expired_tick') or {})
    assert mem['front_mass_hold'][C] == mem['tick']


def test_an_unchanged_front_still_expires():
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['front_mass_hold'] = {C: mem['tick'] - corridor.FRONT_MASS_WAIT - 1}
    mem['front_mass_count'] = {C: 2}
    assert corridor._front_mass_expired(mem, C, 2) is True


def test_a_queued_attack_is_stopped_when_the_pair_wait_rearms():
    """g1163 2026-11-13 18:33: front_wait_mass, yet マフィン and シェーブル marched.

    A sortie already opened from the front kept executing. The pair wait must
    stop it so the move orders refill the castle.
    """
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    plan = _plan_region(mem)
    plan['active'] = step
    plan['orders'] = {step: 'pending'}
    assert attacks(mem) == []
    plan = _plan_region(mem)
    assert plan.get('active') is None
    assert plan['orders'][step] == 'pending'
    assert decided(mem, 'front_mass_retracted')


def test_front_marks_for_a_castle_no_longer_ours_are_dropped():
    """A retaken castle must not inherit its old hold timer."""
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['front_guard_hold'] = {'イソ': 100}
    mem['front_mass_hold'] = {'イソ': 100}
    mem['front_mass_count'] = {'イソ': 1}
    arms = attacks(mem)
    assert arms is not None
    assert 'イソ' not in mem['front_guard_hold']
    assert 'イソ' not in mem['front_mass_hold']
    assert 'イソ' not in mem['front_mass_count']


def test_an_empty_front_drops_its_old_wait_clocks():
    """A refill must start a fresh wait, not inherit the empty castle's old tick."""
    mem = memory([])
    mem['front_guard_hold'] = {C: 100}
    mem['front_mass_hold'] = {C: 100}
    mem['front_mass_count'] = {C: 1}
    attacks(mem)
    assert C not in mem['front_guard_hold']
    assert C not in mem['front_mass_hold']
    assert C not in mem['front_mass_count']


def test_a_full_front_drops_the_one_general_hold():
    """The old one-general tick must not fire when the front later drops to one."""
    mem = memory(['ローズマリー', 'ベーグル', 'キャロット'])
    mem['front_guard_hold'] = {C: 100}
    attacks(mem)
    assert C not in mem['front_guard_hold']


def test_a_pair_ready_front_drops_the_mass_clocks():
    mem = memory(['ローズマリー', 'ベーグル', 'キャロット'])
    mem['front_mass_hold'] = {C: 100}
    mem['front_mass_expired_tick'] = {C: 100}
    mem['front_mass_count'] = {C: 2}
    attacks(mem)
    assert C not in mem['front_mass_hold']
    assert C not in mem['front_mass_count']


def test_defense_seen_for_a_castle_no_longer_ours_is_dropped():
    """A retaken castle must not inherit its old defence window."""
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['defense_seen'] = {'イソ': 100, C: 4000}
    attacks(mem)
    assert 'イソ' not in mem['defense_seen']
    assert mem['defense_seen'].get(C) == 4000


def test_finish_pending_reads_the_current_panel():
    mem = memory(['ローズマリー'])
    mem['castle_defenders'] = {D: {'hp': 3, 'general': 'グリッシーニ'}}
    assert corridor.finish_pending(mem) is True
    mem['castle_defenders'] = {D: {'hp': 60, 'general': 'グリッシーニ'}}
    assert corridor.finish_pending(mem) is False


def test_a_page_for_a_castle_no_longer_ours_is_dropped():
    """g1163 2026-11-13 22:3x: ドンドン's page outlived its fall."""
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['world']['garrison_partial'] = {'イソ': ['キャロット'], C: ['ローズマリー']}
    mem['world']['garrison_partial_tick'] = {'イソ': 100, C: 4000}
    attacks(mem)
    assert 'イソ' not in mem['world']['garrison_partial']
    assert 'イソ' not in mem['world']['garrison_partial_tick']
    assert mem['world']['garrison_partial'].get(C) == ['ローズマリー']


def test_a_stale_front_roster_starts_the_attack_to_reread_the_list():
    """g1190 2026-11-16 ch9: サヌト's list was last read 16000 ticks earlier.

    Transfers whose ▲ was missed (sortie_launch_failed) had in fact arrived:
    the castle menu listed アンディーブ/ヘラ/カシュー/ショコラ/▼ while the
    garrison still said two, so the pair wait held the wave and nothing ever
    re-read the front (the front is never drained, so the tour skips it).
    An old reading must not hold the attack: starting it opens the castle's
    sortie list, which refreshes the residents.
    """
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['world']['garrison_tick'] = {C: mem['tick'] - corridor.FRONT_ROSTER_STALE_TICKS - 1}
    assert attacks(mem), 'a stale reading must not keep the wave home'
    assert decided(mem, 'front_roster_stale')
    assert not decided(mem, 'front_wait_mass')


def test_a_fresh_front_roster_still_waits_for_the_pair():
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['world']['garrison_tick'] = {C: mem['tick'] - 10}
    assert attacks(mem) == []
    assert decided(mem, 'front_wait_mass')


def test_a_stale_roster_attack_is_marked_for_recheck():
    """#4498: the sortie exists to re-read the list, not to feed the defender.

    g1270 sent the lone resident 290 times on a stale reading; the flag lets
    the deploy re-judge the pair wait on the fresh list instead.
    """
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['world']['garrison_tick'] = {C: mem['tick'] - corridor.FRONT_ROSTER_STALE_TICKS - 1}
    arms = attacks(mem)
    assert arms and all(a.get('front_roster_recheck') is True for a in arms)


def test_an_attack_on_a_fresh_reading_carries_no_recheck_flag():
    mem = memory(['ローズマリー', 'ベーグル', 'キャロット'])
    arms = attacks(mem)
    assert arms and all(not a.get('front_roster_recheck') for a in arms)


def test_a_full_page_lower_bound_does_not_count_as_a_thin_front():
    """g1502 ch9: カラ's first page was どうし+3 with a scroll arrow.

    The hero took one visible row, so the page showed only three attackers;
    treating that lower bound as the whole roster made need=4 impossible to
    evaluate and the in-flight attack was retracted before departure. A full
    page must instead open a roster-recheck sortie and scan the hidden rows.
    """
    mem = memory(['ローズマリー', 'ベーグル'])
    mem['defense_seen'] = {C: mem['tick'] - 10}       # keep two home: mass is four
    mem['world']['garrison_partial'] = {C: [chart.HERO, 'ローズマリー', 'ベーグル', 'キャロット']}
    mem['world']['garrison_tick'] = {C: mem['tick'] - 20}
    mem['world']['garrison_partial_tick'] = {C: mem['tick'] - 1}
    found = attacks(mem)
    assert found and found[0].get('front_roster_recheck') is True
    assert decided(mem, 'front_roster_uncertain')
    assert not decided(mem, 'front_wait_mass')
    assert not decided(mem, 'front_mass_retracted')


def test_a_released_mass_wait_is_not_retracted_by_the_planner():
    """The planner respects the timeout pinned by the in-flight recheck."""
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    plan = _plan_region(mem)
    plan['active'] = step
    plan['orders'] = {step: 'pending'}
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    assert attacks(mem)
    assert _plan_region(mem).get('active') == step
    assert not decided(mem, 'front_mass_retracted')


def test_a_resident_count_change_discards_the_mass_release():
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    mem['front_mass_count'] = {C: 2}
    assert corridor._front_mass_expired(mem, C, 3) is False
    assert C not in mem['front_mass_release']


def test_a_finished_order_discards_its_mass_release():
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    plan = _plan_region(mem)
    plan['orders'] = {step: 'done'}
    assert corridor._front_mass_release_valid(mem, C, 2) is False
    assert C not in mem['front_mass_release']

def test_an_unconfirmed_order_does_not_lend_its_mass_release_to_the_next_order():
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    plan = _plan_region(mem)
    plan['active'] = f'I:c9:{C}>{D}:6'
    plan['orders'] = {step: 'launched_unconfirmed'}
    assert corridor._front_mass_release_valid(mem, C, 2, step=plan['active']) is False
    assert corridor._front_mass_release_valid(mem, C, 2, step=step) is True


def test_an_unstarted_mass_release_survives_an_unrelated_active_order():
    """A roster probe or refill move may run before the released attack."""
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:0'
    _plan_region(mem)['active'] = f'I:c9:{A}>{B}:0'
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    found = attacks(mem)
    assert found and found[0]['step'] == step
    assert (mem.get('front_mass_release') or {}).get(C, {}).get('step') == step
    assert not decided(mem, 'front_wait_mass')


def test_a_different_unstarted_order_does_not_inherit_the_mass_release():
    mem = memory(['ローズマリー', 'ベーグル'])
    step = f'I:c9:{C}>{D}:5'
    mem['front_mass_release'] = {C: {'step': step, 'count': 2, 'tick': mem['tick']}}
    assert corridor._front_mass_release_valid(mem, C, 2, step=f'I:c9:{C}>{D}:6') is False
    assert (mem.get('front_mass_release') or {}).get(C, {}).get('step') == step

