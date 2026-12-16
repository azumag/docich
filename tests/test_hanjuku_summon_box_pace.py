"""A summon battle's command boxes are confirmed only when the bot has read them.

g1075-1d5f65e9 2026-10-29 JST:
- 19:16:33 and 19:16:47: デュオニソス (54, egg in hand) defended フヌイヌム against
  キャンディー's マシンナイト (479). Both times his own こうげき/もうこうげき/
  たまごをつかう box was still panning in (こ/も/た at x248, then こうげき/
  もうこうげ/たまごをつ at x216). The frames read 'text', the generic A chose
  こうげき, and the egg battle never saw its menu. He fell and the castle went.
- 19:24:40-19:26:11: four A's decided on the first look at a dialogue page
  reached a summon's skill box (あけまつ twice, はんぎょじん twice); あけまつ then
  greeted again although a second exchange undoes the first. 19:29:11 the
  same kind of A gave おめでとり a third ミカンをおす before あたためる.
"""
from pathlib import Path
from types import SimpleNamespace

from docich import hanjuku_bot
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.judgment.akematsu import akematsu_assessment
from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import Battle, Screen, parse, _card_picker_rows
from docich.hanjuku_font import TextLine

FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'hanjuku'
PAN_EDGE = FIXTURES / 'g1075-dionysus-command-pan-edge.png'   # 19:16:32, こ/も/た at x248
PAN = FIXTURES / 'g1075-dionysus-command-pan.png'             # 19:16:47, こうげき/もうこうげ/たまごをつ
ATTACK = FIXTURES / 'g1075-dionysus-attack-dialogue.png'      # 19:16:33, デュオニソス のこうげ…
KYUU = FIXTURES / 'g1075-omedetori-kyuu-dialogue.png'
SLIDING = FIXTURES / 'g1075-omedetori-menu-sliding-up.png'
ENTRANCE = FIXTURES / 'g1075-excalibur-entrance-dialogue.png'   # 19:00:45, エッグモンスター エクスカリバー たんじょう!
AKEMATSU = FIXTURES / 'g1075-akematsu-first-box.png'            # 19:53:46, the box a stray A reached


def kind(path):
    frame = read_png(path).resized()
    return parse(frame, phase=classify(frame)).kind


def state(ally='デュオニソス', enemy='キャンディー'):
    cur = {'ally': ally, 'enemy': enemy, 'ally_hp': 54, 'enemy_hp': 26,
           'start_ally_hp': 54, 'start_enemy_hp': 26, 'side': 'defense',
           'cards_used': [], 'cards_selected': [], 'cards_missing': [],
           'card_evidence_version': 1, 'card_consumption_complete': True}
    return {'chapter': 4, 'policy': {'chapter': 4, 'battle': cur}, 'screen_kind': 'text'}


def seed_state():
    st = state('ゼウス', 'クイーン')
    mem = st['policy']
    mem.pop('battle', None)
    st['chapter'] = 1
    mem['chapter'] = 1
    battle_flow._boss_entry_seed(mem, 'ゼウス', 'けっかい', '1-B1')
    return st


def run(st, *paths):
    decisions, buttons = [], []
    for path in paths:
        actions, st = hanjuku_bot.decide(read_png(path).resized(), st)
        decisions += [r['decision'] for r in st.get('_records', [])]
        buttons.append([b for a in actions or [] for b in (a.get('buttons') or [])])
    return st, decisions, buttons


def test_the_fixtures_read_as_measured():
    assert kind(PAN_EDGE) == 'egg_battle_menu_pending'
    assert kind(PAN) == 'egg_battle_menu_pending'
    assert kind(ATTACK) == 'text'


def test_our_generals_box_panning_in_is_not_confirmed():
    st, decisions, buttons = run(state(), PAN_EDGE, PAN)
    assert buttons == [[], []]
    assert 'egg_battle_menu_drawing' in decisions
    assert st['policy']['battle']['summon_scene'] is True


def test_a_static_partial_command_box_is_promoted_after_the_draw_cap():
    st, decisions, buttons = run(state(), *([PAN] * (menus.EGG_BATTLE_MENU_PENDING_MAX + 2)))
    assert buttons[:menus.EGG_BATTLE_MENU_PENDING_MAX] == [[]] * menus.EGG_BATTLE_MENU_PENDING_MAX
    assert buttons[menus.EGG_BATTLE_MENU_PENDING_MAX] != []
    assert 'egg_battle_menu_incomplete' in decisions


def test_a_summon_dialogue_page_is_acknowledged_only_once_it_stays():
    # 19:57:14 and 20:14:43: an A on the second look at the last page still
    # met the skill box. Pages advance by themselves; only a lasting one gets A.
    st, decisions, buttons = run(state(), PAN, KYUU, KYUU, ATTACK, ATTACK, *[KYUU] * 5)
    assert buttons[1:] == [[], [], [], [], [], [], [], ['a'], []]
    assert decisions.count('summon_dialogue_paced') == 1
    assert decisions.count('summon_dialogue_advanced') == 1


def test_a_boss_entry_seed_dialogue_uses_the_paced_a():
    st = seed_state()
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74), kind='battle')
    assert battle_flow.battle_step(panel, st['policy']) == []
    assert st['policy']['battle']['panel'] == 'boss_entry_seed'
    st, decisions, buttons = run(st, KYUU, KYUU, KYUU, KYUU)
    assert buttons == [[], [], [], ['a']]
    assert decisions.count('summon_dialogue_paced') == 1
    assert decisions.count('summon_dialogue_advanced') == 1
    assert st['policy']['battle']['panel'] == 'boss_entry_seed'
    assert st['policy']['battle']['summon_scene'] is True


def test_dialogue_outside_a_summon_battle_uses_the_battle_a_hold():
    st = state()
    expected = [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    for path in (KYUU, ATTACK):
        actions, st = hanjuku_bot.decide(read_png(path).resized(), st)
        assert actions == expected


def test_the_measured_pages_before_a_box_get_no_first_look_a():
    # おめでとり's box slides in, then two new pages each seen once: no A can
    # be in flight when the next box arrives.
    _, _, buttons = run(state('リーキ', 'ライム'), SLIDING, KYUU, ATTACK)
    assert buttons == [[], [], []]


def test_a_stray_greeting_counts_as_akematsus_one_greeting():
    mem = {'battle': {'ally': 'リーキ', 'enemy': 'キャンディー'},
           'monster_unchosen': {'ally': 'あけまつ', 'enemy': 'キャンディー', 'enemy_hp': 26}}
    menus.count_unchosen_monster_turn(mem)
    ally, enemy = SimpleNamespace(name='あけまつ'), SimpleNamespace(name='キャンディー')
    assert akematsu_assessment(mem, ally, enemy)['action'] == 'skill2'      # おもてなし next


def test_an_egg_monster_entrance_starts_the_paced_scene():
    # 19:53:26 たまごをつかう, 19:53:46 あけまつ's first box took the A decided
    # on the page before it: no box had been seen in this battle yet.
    assert kind(ENTRANCE) == 'text' and kind(AKEMATSU) == 'monster_menu'
    st, _, buttons = run(state('リーキ', 'ヴィーナス'), ENTRANCE, KYUU, *[ENTRANCE] * 4)
    assert buttons == [['a'], [], ['a'], ['a'], ['a'], ['a']]
    assert st['policy']['battle']['summon_scene'] is True

def test_field_phase_summon_dialogue_is_owned_and_paced():
    # docich#6361: the live classifier can keep a summon battle's text in the
    # field phase. It is still the same auto-advancing dialogue, so the generic
    # field/text no-input fallback must not reach it first.
    screen = Screen([], None, 'あけまつ が あらわれた!', kind='text')
    mem = {'battle': {'summon_scene': True}, '_records': []}
    for _ in range(menus.SUMMON_DIALOGUE_LOOKS - 1):
        assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', [], 'digest') == []
    assert menus.summon_dialogue_pace(
        screen, mem, 'field', 'text', [], 'digest') == [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert any(r['decision'] == 'summon_dialogue_paced' for r in mem['_records'])
    assert any(r['decision'] == 'summon_dialogue_advanced' for r in mem['_records'])


def test_event_and_concert_phase_boss_entry_dialogue_is_owned_and_paced():
    # docich#6418: a measured boss entry can keep its pre-combat text in the
    # event/concert phase. The scripted-scene default otherwise sends A every
    # observation before the summon menu owner can read the box.
    screen = Screen([], None, 'ハードマン が あらわれた!', kind='text')
    for phase in ('event', 'concert'):
        mem = {'battle': {'summon_scene': True}, '_records': []}
        for _ in range(menus.SUMMON_DIALOGUE_LOOKS - 1):
            assert menus.summon_dialogue_pace(screen, mem, phase, 'text', [], 'digest') == []
        assert menus.summon_dialogue_pace(
            screen, mem, phase, 'text', [], 'digest') == [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
        assert any(r['decision'] == 'summon_dialogue_paced' for r in mem['_records'])
        assert any(r['decision'] == 'summon_dialogue_advanced' for r in mem['_records'])



def test_summon_menu_latch_keeps_changing_empty_dark_frames_fail_closed():
    screen = Screen([], None, '', kind='unknown')
    mem = {'_records': []}
    menus._summon_scene(mem)
    assert mem['summon_scene'] is True
    for index in range(8):
        assert menus.summon_dialogue_pace(
            screen, mem, 'field', 'unknown', [menus.pad('a')], f'changing-{index}') == []
    assert not any(r['decision'] == 'summon_dialogue_advanced' for r in mem['_records'])


def test_a_static_empty_summon_text_frame_gets_a_conservative_paced_advance():
    # docich#7179: OCR cannot read this battle text page, but its unchanged
    # frame is still proof that the typewriter is not moving. Holding every
    # empty page forever let one card-flow battle reach the 101-observation
    # no-input fallback; use a stricter digest-stability bound, then the same
    # reviewed battle-text hold as a readable final page.
    screen = Screen([], None, '', kind='text')
    mem = {'battle': {'summon_scene': True,
                      'card_flow': {'stage': 'announce', 'selection_planned': True,
                                    'card': 'イッテツーン'}},
           '_records': []}
    action = [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    empty_looks = menus.SUMMON_DIALOGUE_EMPTY_LOOKS
    assert empty_looks > menus.SUMMON_DIALOGUE_LOOKS
    for _ in range(empty_looks - 1):
        assert menus.summon_dialogue_pace(screen, mem, 'dialogue', 'text', action, 'stalled') == []
    assert menus.summon_dialogue_pace(screen, mem, 'dialogue', 'text', action, 'stalled') == action
    advanced = next(r for r in mem['_records'] if r['decision'] == 'summon_dialogue_advanced')
    assert advanced['observed_metric']['empty_text'] is True


def test_pending_summon_scene_latch_is_transferred_to_the_battle():
    screen = Screen([], None, ' entrance', kind='text')
    mem = {'_records': []}
    menus._summon_scene(mem)
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', [], 'one') == []
    mem['battle'] = {'ally': 'リーキ'}
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', [], 'two') == []
    assert mem['battle']['summon_scene'] is True
    assert mem['battle']['summon_dialogue_paced'] is True
    assert 'summon_scene' not in mem


def test_summon_pacing_does_not_swallow_a_card_picker_selection():
    # g1639 2026-12-13 11:55/11:56: a text-classified in-battle card picker
    # returned its selection A, but the summon-dialogue pacer treated that
    # same-shaped single A as dialogue input and replaced it with no input.
    # cards_selected had already been mutated, so the unpressed card became
    # selected-but-unconfirmed and the rescue flow wasted the battle retrying it.
    row = TextLine(176, tuple((176 + 8 * i, ch) for i, ch in enumerate('ゼンマイン')))
    screen = Screen([], None, 'ゼンマイン', kind='text')
    screen.menu_rows = [row]
    assert _card_picker_rows(screen) is True
    mem = {'battle': {'summon_scene': True, 'card_flow': {'stage': 'list', 'card': 'ゼンマイン'}}, '_records': []}
    action = [menus.pad('a')]
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', action, 'digest') is action


def test_field_phase_summon_dialogue_does_not_override_another_owner():
    screen = Screen([], None, 'あけまつ が あらわれた!', kind='text')
    mem = {'battle': {'summon_scene': True}, '_records': []}
    other = [menus.pad('b')]
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', other, 'digest') is other


def test_paced_summon_dialogue_records_the_measured_battle_step():
    # Same attribution contract as docich#6703: summon dialogue belongs to the
    # battle record, not to whichever boss-wave order is active in the plan.
    screen = Screen([], None, 'あけまつ が あらわれた!', kind='text')
    mem = {'plan': {'active': 'A:next-order'},
           'battle': {'summon_scene': True, 'step': 'A:boss-entry'},
           '_records': []}
    for _ in range(menus.SUMMON_DIALOGUE_LOOKS - 1):
        assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', [], 'digest') == []
    assert menus.summon_dialogue_pace(
        screen, mem, 'field', 'text', [], 'digest') == [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    paced = next(r for r in mem['_records'] if r['decision'] == 'summon_dialogue_paced')
    assert paced['chart_step'] == 'A:boss-entry'


def test_a_hold_input_is_still_paced_by_the_summon_final_page_guard():
    screen = Screen([], None, 'あけまつ が あらわれた!', kind='text')
    mem = {'battle': {'summon_scene': True}, '_records': []}
    action = [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    for _ in range(menus.SUMMON_DIALOGUE_LOOKS - 1):
        assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', action, 'digest') == []
    assert menus.summon_dialogue_pace(
        screen, mem, 'field', 'text', action, 'digest') == action
    assert any(r['decision'] == 'summon_dialogue_advanced' for r in mem['_records'])


def test_battle_message_and_summon_battle_text_use_bounded_a_holds():
    mem = {'chapter': 1, 'tick': 1, '_records': []}
    encounter = Screen([], None, 'ゼウスしょうぐんがてきとそうぐうしました!!', kind='field_encounter_started')
    assert battle_flow.message_step(encounter, mem) == [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]

    text = Screen([], None, 'エッグモンスター が あらわれた!', kind='text')
    assert menus.egg_battle_step(text, {'_records': []}) == [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]


def test_typewriter_extension_fast_forwards_without_waiting_for_four_identical_reads():
    mem = {'battle': {'summon_scene': True}, '_records': []}
    expected = [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    first = Screen([], None, 'エッグモンスター エクスカリ', kind='text')
    second = Screen([], None, 'エッグモンスター エクスカリバー', kind='text')
    assert menus.summon_dialogue_pace(first, mem, 'field', 'text', [], 'type-1') == []
    assert menus.summon_dialogue_pace(second, mem, 'field', 'text', [], 'type-2') == expected


def test_summon_start_text_fast_forwards_immediately():
    screen = Screen([], None, 'たまごを かえした!', kind='text')
    mem = {'battle': {'summon_scene': True}, '_records': []}
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', [], 'summon-start') == [
        menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]


def test_a_hand_cursor_never_gets_the_summon_fast_forward_hold():
    screen = Screen([], None, 'エッグモンスター エクスカリバー たんじょう!', kind='text')
    screen.hand = object()
    mem = {'battle': {'summon_scene': True}, '_records': []}
    action = [menus.hold_a(menus.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert menus.summon_dialogue_pace(screen, mem, 'field', 'text', action, 'menu-cursor') == []
