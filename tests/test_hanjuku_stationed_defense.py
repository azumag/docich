"""同じ城で続けて攻められた将軍を防衛戦として扱う (v2143, owner 2026-12-22)。

g1754-c1b5d282: マフィン(14:04:26)・ビシソワーズ(14:19:39)・クミン(14:29:17) は、
勝ったばかりの自城で次の敵に攻められた。「せめこまれました」を読めず場所不明の
戦闘になり、卵が使えないのに おくのて を開かないまま倒れた。
"""
import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.flows.battle_menus import _note_egg_row_missing, _safer_rescue_available
from docich.hanjuku.flows.map import _commit_departure
from docich.hanjuku.judgment.battle import _battle_context, _defender_summon_preempt
from docich.hanjuku.state.regions import KEY_OWNERSHIP, world
from docich.hanjuku_screen import Battle, Screen

CASTLE = 'ヘリオポリス'


def memory(**battle):
    return {'chapter': 12, 'tick': 1000, 'captured': [CASTLE, 'アファニア'],
            'battle': {'enemy': 'キャンディー', 'ally': 'クミン', 'enemy_hp': 0, 'ally_hp': 27,
                       'start_enemy_hp': 26, 'start_ally_hp': 27, 'castle': CASTLE, 'side': 'defense',
                       'step': None, 'cards_used': [], 'planned_cards': [], **battle}}


def panel(enemy, enemy_hp, ally='クミン', ally_hp=27):
    return Screen(lines=[], hand=None, text='', battle=Battle(enemy, enemy_hp, ally, ally_hp),
                  kind='battle')


def won(**battle):
    mem = memory(**battle)
    for _ in range(2):
        policy.battle_end(mem, 'map')
    assert mem.get('battle') is None
    mem.pop('attack', None)
    return mem


def fight_again(mem, after, ally='クミン'):
    mem['tick'] += after
    for _ in range(2):
        policy.battle_step(panel('ヴィーナス', 82, ally), mem)
    return mem['battle']


def test_the_key_has_an_owner():
    assert KEY_OWNERSHIP['general_station']['lifetime'] == 'chapter'


def test_the_next_attacker_at_the_defended_castle_is_a_defence():
    cur = fight_again(won(), 1)
    assert (cur['side'], cur['castle'], cur['context']) == ('defense', CASTLE, 'stationed_defense')


def test_the_defender_can_answer_a_summon_once_his_egg_row_is_grey():
    mem = won()
    cur = fight_again(mem, 1)
    cur.update(enemy_summon_observed=True, egg_battle=True, summon_egg_unavailable=True)
    assert _defender_summon_preempt(mem, cur)['reason'] == 'enemy_summon_present'


def test_a_captured_castle_is_defended_only_after_the_assault_has_settled():
    battle = {'castle': 'アファニア', 'side': 'attack'}
    assert fight_again(won(**battle), 5)['side'] is None          # maybe its next defender
    cur = fight_again(won(**battle), 300)
    assert (cur['side'], cur['castle']) == ('defense', 'アファニア')


@pytest.mark.parametrize('change', ['launched', 'retired', 'castle_lost', 'expired', 'other_general', 'lost_fight'])
def test_no_station_is_invented(change):
    mem = won(**({'ally_hp': 0, 'enemy_hp': 26} if change == 'lost_fight' else {}))
    mem['tick'] += 100
    if change == 'launched':
        world(mem).setdefault('sorties', {})['A:x'] = {
            'general': 'クミン', 'status': 'overdue', 'target': 'ラグナグ', 'tick': 1050}
    elif change == 'retired':
        world(mem)['retired_sorties'] = {'A:x': [{'general': 'クミン', 'tick': 1050}]}
    elif change == 'castle_lost':
        mem['captured'].remove(CASTLE)
    elif change == 'expired':
        mem['tick'] += 5000
    ally = 'マフィン' if change == 'other_general' else 'クミン'
    assert _battle_context(mem, ally)['side'] is None


def egg_battle():
    return ({'chapter': 12, 'egg_uses': {'ビシソワーズ': 4}},
            {'ally': 'ビシソワーズ', 'egg_plan': {'ally_profile': {'has_egg': True}, 'cards': []}})


def test_a_missing_egg_row_needs_two_reads_before_the_lottery():
    mem, cur = egg_battle()
    menu = Screen(lines=[], hand=None, text='きりふだ たいきゃく', kind='battle_menu')
    assert _safer_rescue_available(mem, cur) is True
    _note_egg_row_missing(menu, cur)
    assert _safer_rescue_available(mem, cur) is True         # maybe one dropped label
    _note_egg_row_missing(menu, cur)
    assert _safer_rescue_available(mem, cur) is False


def test_a_measured_grey_box_is_enough_at_once():
    mem, cur = egg_battle()
    menu = Screen(lines=[], hand=None, text='', kind='battle_menu')
    menu.disabled_item_box = True
    _note_egg_row_missing(menu, cur)
    assert _safer_rescue_available(mem, cur) is False


def test_a_departure_forgets_the_station_even_if_its_row_is_dropped():
    mem = won()
    mem['tick'] += 100
    order = {'step': 'A:x', 'target': 'アファニア', 'general': 'クミン', 'source': CASTLE}
    _commit_departure(mem, order, {'general': 'クミン'}, {'general': 'クミン', 'source': CASTLE, 'purpose': 'move'})
    world(mem)['sorties'].clear()
    assert _battle_context(mem, 'クミン')['side'] is None


def status(**row):
    """No remembered win, but his status page said he is in the castle."""
    mem = memory()
    mem.pop('battle')
    mem['general_statuses'] = {'scope': [12, 5], 'identity': None, 'complete': True, 'dirty': {}, 'statuses': {
        'クミン': {'castle': CASTLE, 'location': 'castle', 'location_observed': True,
                   'tick': 900, **row}}}
    return mem


def test_a_status_page_in_an_own_castle_is_a_defence():
    context = _battle_context(status(), 'クミン')
    assert (context['side'], context['castle']) == ('defense', CASTLE)


@pytest.mark.parametrize('row', [
    {'location': 'camp'}, {'location_observed': False}, {'castle': 'ブラックランド'}, {'tick': -900},
    {'castle_pending': True}, {'castle_evidence': 'previous_named_roster'}])
def test_a_status_page_that_proves_nothing_leaves_the_place_unread(row):
    assert _battle_context(status(**row), 'クミン')['side'] is None


def test_a_departure_after_the_status_page_leaves_the_place_unread():
    mem = status()
    world(mem)['sorties'] = {'A:x': {'general': 'クミン', 'tick': 950, 'state': 'done'}}
    assert _battle_context(mem, 'クミン')['side'] is None
    mem = status()
    mem['general_statuses']['dirty'] = {'クミン': ['location']}
    assert _battle_context(mem, 'クミン')['side'] is None


def test_a_dropped_departure_row_never_restores_the_status_castle():
    mem = status()
    order = {'step': 'A:x', 'target': 'アファニア', 'general': 'クミン', 'source': CASTLE}
    _commit_departure(mem, order, {'general': 'クミン'}, {'general': 'クミン', 'source': CASTLE, 'purpose': 'move'})
    world(mem)['sorties'].clear()
    assert _battle_context(mem, 'クミン')['side'] is None


def test_a_status_book_that_cannot_be_marked_stale_is_not_trusted():
    mem = status()
    mem['general_statuses']['complete'] = False
    assert _battle_context(mem, 'クミン')['side'] is None
