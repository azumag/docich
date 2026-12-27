"""Owner 2026-12-26: whoever may retreat leaves a boss once his egg has lost (v2340, v2342)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku import month_audit
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.judgment import retreat
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
from docich.hanjuku_speedrun.hanjuku_bot import decide
from docich.hanjuku_speedrun.hanjuku_policy import pad
from docich.hanjuku_speedrun.hanjuku_screen import parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
PAGES = [FIXTURES / f'g1874-zeus-egg-lost-{n}.png' for n in (1, 2, 3, 4)]
BOTTOM = FIXTURES / 'sim-ch11-summon-box-bottom.png'


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def note(cur, rows, mem=None, *, lethal_card=False):
    return retreat.note_egg_lost_retreat(cur, rows, lethal_card=lethal_card)


def _fight(**now):
    battle = {'ally': 'ゼウス', 'enemy': 'クイーン', 'ally_hp': 85, 'start_ally_hp': 85,
              'enemy_hp': 70, 'start_enemy_hp': 70, 'castle': 'けっかい', 'side': 'attack',
              'step': 'A:x', 'entry_evidence': 'measured_boss_entry', 'started': 1,
              'ally_egg_summoned': True, 'egg_battle': True, 'summon_scene': True,
              'enemy_transform_observed': True, 'planned_cards': ['クースカン', 'ゼンマイン'],
              'carried_cards': ['クースカン', 'ゼンマイン'],
              'card_flow': {'card': 'クースカン', 'stage': 'menu'}, **now}
    return {'policy': {'chapter': 1, 'battle': battle, 'egg_battle': True, 'egg_action': 'use_egg',
                       'plan': {'attack': {'side': 'attack', 'castle': 'けっかい',
                                           'general': 'ゼウス', 'step': 'A:x'}}}}


def _walk(state, pages):
    sent = []
    for page in pages:
        actions, state = decide(read_png(page).resized(), state)[:2]
        sent.append([a.get('buttons') for a in actions if a.get('type') == 'pad'])
    return sent, state


@pytest.mark.parametrize('looks', [1, 2])
def test_zeus_walks_past_the_grey_egg_row_and_the_cards_to_the_retreat(monkeypatch, looks):
    # Seen twice, a page's last down is not drawn yet: one look, no press.
    sent, state = _walk(_fight(), [page for page in PAGES for _ in range(looks)])
    assert sent == ([[['down']]] + [[]] * (looks - 1)) * 4
    assert retreat.egg_lost_retreat(state['policy']['battle'])
    # The recorded bottom page belongs to キャロット; he stands in for ゼウス here.
    monkeypatch.setattr(retreat, 'retreat_allowed_general', lambda name: name == 'キャロット')
    monkeypatch.setattr(battle_menus, 'retreat_allowed_general', lambda name: name == 'キャロット')
    state['policy']['battle'].update(ally='キャロット', ally_hp=30, start_ally_hp=30)
    state['policy']['plan']['attack']['general'] = 'キャロット'
    sent, state = _walk(state, [BOTTOM])
    assert sent == [[['a']]]
    assert state['policy']['battle']['hero_retreat']['selected'] == 1


@pytest.mark.parametrize('scrolling', [None, {'active': True, 'ups': 0}])
def test_chapter_12_judges_the_egg_before_its_own_scroll_attacks(scrolling):
    # The first page read after the egg fell shows no egg row: the ch12 command
    # scroll owned it and went up to こうげき.
    state = _fight(human_command_scroll=scrolling)
    state['policy']['chapter'] = 12
    sent, state = _walk(state, [PAGES[3]])
    assert sent == [[['down']]]
    battle = state['policy']['battle']
    assert battle['ally_egg_lost'] and retreat.egg_lost_retreat(battle)
    assert battle['hero_retreat']['scrolls'] == 1


def test_only_who_may_retreat_after_an_attack_battle_egg_loss():
    row = type('Row', (), {'hp': 396})()
    lost = {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'side': 'attack'}
    for name in ('ゼウス', 'ヴィーナス', NAME):
        assert note({**lost, 'ally': name}, [row])
    for change in ({'ally': 'ココット'}, {'ally': None}, {'side': 'defense'}, {'ally_egg_lost': False}):
        assert not note({**lost, **change}, [row])
    row.hp = 9
    assert not note(dict(lost), [row])


def _lost(tick=7, **now):
    return {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': tick, 'side': 'attack', **now}


def _rows(*hps):
    return [type('Row', (), {'hp': hp})() for hp in hps]


def test_a_second_egg_starts_a_new_retreat():
    cur = _lost()
    assert note(cur, _rows(396))
    retreat.retreat_walk(cur).update(unavailable=True, scrolls=4)
    assert retreat.retreat_walk(cur)['unavailable']
    cur['ally_egg_lost'] = False
    assert not retreat.egg_lost_retreat(cur)
    # The second egg falls to a general: no summon was seen, so nothing is latched.
    cur.update(ally_egg_lost=True, ally_egg_lost_tick=20)
    assert not retreat.egg_lost_retreat(cur)
    assert note(cur, _rows(396))
    assert retreat.retreat_walk(cur) == {'egg_tick': 20}


def test_a_flicker_of_either_panel_keeps_the_walk():
    cur = _lost()
    assert not note(cur, [])
    # Our own row unread: the older summon retreat walks first, on the same record.
    retreat.retreat_walk(cur).update(scrolls=2, scroll_cursor=192)
    for rows in (_rows(396), [], _rows(396, 396), _rows(None)):
        assert note(cur, rows)
        assert retreat.retreat_walk(cur) == {'egg_tick': 7, 'scrolls': 2, 'scroll_cursor': 192}
    assert not note(cur, _rows(9))
    assert note(cur, _rows(396))
    assert retreat.retreat_walk(cur)['scrolls'] == 2


def test_only_a_live_choice_outlasts_the_egg():
    assert retreat.retreat_walk(_lost(hero_retreat={'selected': 1, 'wait': 0}))['selected'] == 1
    for spent in ({'exhausted': True}, {'unavailable': True}):
        assert retreat.retreat_walk(_lost(hero_retreat={'selected': 2, **spent})) == {'egg_tick': 7}
    assert retreat.retreat_walk({'hero_retreat': {'unavailable': True}}) == {'unavailable': True}


def test_a_grey_retreat_row_climbs_back_to_the_top_page():
    screen = parse(read_png(BOTTOM).resized())
    grey = SimpleNamespace(**{name: getattr(screen, name) for name in dir(screen) if not name.startswith('__')})
    grey.menu_cursor = None
    grey.lines = [line for line in screen.lines if line.y != 208]
    grey.menu_rows = [line for line in screen.menu_rows if line.y != 208]
    cur = _fight()['policy']['battle']
    cur.update(ally_egg_lost=True, ally_egg_lost_tick=7, egg_lost_retreat=7, card_flow=None,
               hero_retreat={'egg_tick': 7, 'scrolls': 4, 'menu_ticks': 4, 'scroll_cursor': 208})
    mem = {'chapter': 1, 'battle': cur}
    assert battle_menus._hero_retreat_menu(grey, mem, cur) == [pad('up')] * 4
    assert battle_menus._hero_retreat_menu(grey, mem, cur) is None


def test_the_ordered_retreat_is_not_reported_as_wasted_cards():
    record = {'decision': 'battle_hero_retreat_select', 'choice': 'たいきゃく', 'general': 'ゼウス',
              'observed_metric': {'ally_hp': 85, 'cards_selected': ['クースカン']}}
    assert month_audit._battle_resource_event(record)['resources'] == ['card']
    record['observed_metric']['egg_lost_retreat'] = True
    assert month_audit._battle_resource_event(record) is None


def test_an_unread_cursor_elsewhere_is_not_followed():
    grey = parse(read_png(PAGES[2]).resized())
    assert grey.menu_cursor is None
    assert battle_menus._retreat_hidden_row_move(grey, {'scrolls': 1, 'scroll_cursor': 176}) is None
    assert battle_menus._retreat_hidden_row_move(grey, {'scrolls': 2, 'scroll_cursor': 192}) == pad('down')


def test_the_same_frame_twice_on_the_grey_row_waits_then_gives_up():
    grey = parse(read_png(PAGES[2]).resized())
    assert grey.frame_sha256
    flow = {'scrolls': 2, 'scroll_cursor': 192, 'scroll_frame': 'before'}
    moves = [battle_menus._retreat_hidden_row_move(grey, flow) for _ in range(3)]
    assert moves == [pad('down'), [], None]
    assert flow['scrolls'] == 3


def test_an_ordinary_castle_also_leaves_after_the_egg_falls():
    state = _fight(enemy='シュガー', castle='スペンソニア', entry_evidence=None)
    state['policy']['plan']['attack']['castle'] = 'スペンソニア'
    _, state = _walk(state, PAGES[:1])
    battle = state['policy']['battle']
    assert battle['ally_egg_lost'] is True and retreat.egg_lost_retreat(battle)


def test_a_boss_battle_menu_after_the_egg_falls_latches_retreat():
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    labels = ('たまごをつかう', 'きりふだ', 'たいきゃく')
    rows = [TextLine(175 + 16 * i, ((160, label),)) for i, label in enumerate(labels)]
    screen = Screen(lines=rows, hand=(138, 169, 156, 181),
                    text=''.join(labels), kind='battle_menu')
    screen.egg_rows = [
        EggRow('ヴィーナス', 50, 'ally', 16),
        EggRow('ノブナーガ', 100, 'enemy', 80),
    ]
    battle = {
        'ally': 'ヴィーナス', 'enemy': 'ノブナーガ', 'ally_hp': 50, 'enemy_hp': 100,
        'start_ally_hp': 82, 'start_enemy_hp': 100, 'castle': 'ボス', 'side': 'attack',
        'step': 'A:x', 'ally_egg_summoned': True, 'ally_egg_lost': True,
        'ally_egg_lost_tick': 7,
    }
    mem = {'chapter': 8, 'tick': 10, 'battle': battle, 'egg_battle': False, '_records': []}
    actions = battle_menus.battle_menu_step(screen, mem)
    assert retreat.egg_lost_retreat(battle)
    assert actions and actions[0].get('buttons') == ['down']


def test_an_ordinary_castle_battle_menu_after_the_egg_falls_latches_retreat():
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    labels = ('たまごをつかう', 'きりふだ', 'たいきゃく')
    rows = [TextLine(175 + 16 * i, ((160, label),)) for i, label in enumerate(labels)]
    screen = Screen(lines=rows, hand=(138, 169, 156, 181),
                    text=''.join(labels), kind='battle_menu')
    screen.egg_rows = [
        EggRow('ヴィーナス', 50, 'ally', 16),
        EggRow('シュガー', 100, 'enemy', 80),
    ]
    battle = {
        'ally': 'ヴィーナス', 'enemy': 'シュガー', 'ally_hp': 50, 'enemy_hp': 100,
        'start_ally_hp': 82, 'start_enemy_hp': 100, 'castle': 'スペンソニア',
        'side': 'attack', 'step': 'A:x', 'ally_egg_summoned': True,
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7,
    }
    mem = {'chapter': 8, 'tick': 10, 'battle': battle, 'egg_battle': False, '_records': []}
    actions = battle_menus.battle_menu_step(screen, mem)
    assert retreat.egg_lost_retreat(battle)
    assert actions and actions[0].get('buttons') == ['down']


def test_two_digit_enemy_finishable_by_card_uses_the_card_before_retreat():
    cur = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'side': 'attack', 'step': 'A:x',
        'castle': 'ひめじ', 'planned_cards': ['ミックミー'], 'cards_used': [],
        'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'card_evidence_version': 1,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
        'card_summon_observed': True,
    }
    mem = {'chapter': 8, 'tick': 10, 'card_stock': {'ミックミー': 1}, '_records': []}
    row = type('Row', (), {'hp': 60, 'name': 'キャロット'})()
    assert battle_menus._egg_lost_lethal_card(mem, cur, 60) == 'ミックミー'
    assert not battle_menus._note_egg_lost_retreat(mem, cur, [row])
    assert not retreat.egg_lost_retreat(cur)

    cur['enemy_soldiers'] = 6
    assert battle_menus._egg_lost_lethal_card(mem, cur, 60) is None
    assert battle_menus._note_egg_lost_retreat(mem, cur, [row])


def test_lethal_card_is_rejected_for_boss_defense_event_duel_and_monster_rows():
    cur = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'side': 'attack', 'step': 'A:x',
        'castle': 'ひめじ', 'planned_cards': ['ミックミー'], 'cards_used': [],
        'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'card_evidence_version': 1,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
    }
    mem = {'chapter': 8, 'tick': 10, 'card_stock': {'ミックミー': 1}, '_records': []}
    row = type('Row', (), {'hp': 60, 'name': 'キャロット'})()
    assert battle_menus._egg_lost_lethal_card(mem, cur, 60, 'さすらいマンボー') is None
    for changes in ({'side': 'defense'}, {'event_duel': True}):
        probe = {**cur, **changes}
        assert battle_menus._egg_lost_lethal_card(mem, probe, 60, probe['enemy']) is None
        assert battle_menus._note_egg_lost_retreat(mem, probe, [row]) is False
    for changes in ({'enemy': 'クイーン', 'entry_evidence': 'measured_boss_entry'},
                    {'enemy': 'クイーン', 'castle': 'ボス'}):
        probe = {**cur, **changes}
        assert battle_menus._egg_lost_lethal_card(mem, probe, 60, probe['enemy']) is None
        assert battle_menus._note_egg_lost_retreat(mem, probe, [row]) is True
    assert battle_menus._egg_lost_lethal_card(mem, cur, 60, 'キャロット') == 'ミックミー'


def test_lethal_card_hp_boundaries_and_mock_battle():
    cur = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'side': 'attack', 'step': 'A:x',
        'castle': 'ひめじ', 'planned_cards': ['ミックミー'], 'cards_used': [],
        'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'card_evidence_version': 1,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
    }
    mem = {'chapter': 8, 'tick': 10, 'card_stock': {'ミックミー': 1}, '_records': []}
    row = type('Row', (), {'hp': 10, 'name': 'キャロット'})()
    assert battle_menus._egg_lost_lethal_card(mem, cur, 9, 'キャロット') is None
    assert battle_menus._egg_lost_lethal_card(mem, cur, 10, 'キャロット') == 'ミックミー'
    assert battle_menus._egg_lost_lethal_card(mem, cur, 99, 'キャロット') is None
    assert battle_menus._egg_lost_lethal_card(mem, cur, 100, 'キャロット') is None
    assert battle_menus._note_egg_lost_retreat(mem, cur, [row]) is False  # HP 10 lethal
    row.hp = 99
    assert battle_menus._note_egg_lost_retreat(mem, cur, [row]) is True   # not lethal -> retreat
    row.hp = 9
    assert battle_menus._note_egg_lost_retreat(mem, cur, [row]) is False  # single digit attack
    mock = {**cur, 'enemy': 'だいじん', 'ally': 'どうし',
            'start_ally_hp': 90, 'start_enemy_hp': 90, 'step': None}
    assert retreat.note_egg_lost_retreat(mock, [type('Row', (), {'hp': 60})()]) is False
    assert battle_menus._egg_lost_lethal_card(mem, mock, 60, 'だいじん') is None
    exhausted = {**cur, 'summon_card_open_counts': {'ミックミー': 2}}
    assert battle_menus._egg_lost_lethal_card(mem, exhausted, 60, 'キャロット') is None
    row.hp = 60
    assert battle_menus._note_egg_lost_retreat(mem, exhausted, [row]) is True


def test_battle_menu_opens_the_lethal_card_for_a_two_digit_enemy():
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    labels = ('たまごをつかう', 'きりふだ', 'たいきゃく')
    rows = [TextLine(175 + 16 * i, ((160, label),)) for i, label in enumerate(labels)]
    screen = Screen(lines=rows, hand=(138, 169, 156, 181),
                    text=''.join(labels), kind='battle_menu')
    screen.egg_rows = [
        EggRow('ヴィーナス', 50, 'ally', 16),
        EggRow('キャロット', 60, 'enemy', 80),
    ]
    battle = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'castle': 'ひめじ',
        'side': 'attack', 'step': 'A:x', 'planned_cards': ['ミックミー'],
        'cards_used': [], 'cards_selected': [], 'cards_missing': [],
        'cards_unclassified': [], 'ally_egg_summoned': True,
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'egg_battle': True,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
        'card_summon_observed': True,
        'card_evidence_version': 1,
    }
    mem = {'chapter': 8, 'tick': 10, 'battle': battle,
           'card_stock': {'ミックミー': 1}, '_records': []}
    actions = battle_menus.battle_menu_step(screen, mem)
    assert not retreat.egg_lost_retreat(battle)
    assert (battle.get('card_flow') or {}).get('card') == 'ミックミー'
    assert actions and actions[0].get('buttons') == ['down']


@pytest.mark.parametrize('egg_battle', [False, True])
def test_battle_menu_opens_lethal_card_even_after_egg_battle_flag_clears(egg_battle):
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    labels = ('たまごをつかう', 'きりふだ', 'たいきゃく')
    rows = [TextLine(175 + 16 * i, ((160, label),)) for i, label in enumerate(labels)]
    screen = Screen(lines=rows, hand=(138, 169, 156, 181),
                    text=''.join(labels), kind='battle_menu')
    screen.egg_rows = [
        EggRow('ヴィーナス', 50, 'ally', 16),
        EggRow('キャロット', 60, 'enemy', 80),
    ]
    battle = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'castle': 'ひめじ',
        'side': 'attack', 'step': 'A:x', 'planned_cards': ['ミックミー'],
        'cards_used': [], 'cards_selected': [], 'cards_missing': [],
        'cards_unclassified': [], 'ally_egg_summoned': True,
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'egg_battle': egg_battle,
        'card_summon_observed': True,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
        'card_evidence_version': 1,
    }
    mem = {'chapter': 8, 'tick': 10, 'battle': battle,
           'card_stock': {'ミックミー': 1}, '_records': []}
    actions = battle_menus.battle_menu_step(screen, mem)
    assert not retreat.egg_lost_retreat(battle)
    assert (battle.get('card_flow') or {}).get('card') == 'ミックミー'
    assert actions


def _encounter(**now):
    """ヴィーナス meets アポロン on the road: no castle and no side (g1906 01:15:09)."""
    state = _fight(ally='ヴィーナス', enemy='アポロン', ally_hp=71, start_ally_hp=82,
                   enemy_hp=74, start_enemy_hp=74, castle=None, side=None,
                   context='unclassified_location', march_purpose='attack',
                   entry_evidence=None, planned_cards=[], carried_cards=[],
                   card_flow=None, **now)
    state['policy']['chapter'] = 3
    state['policy']['plan']['attack'] = {}
    return state


def test_an_encounter_on_the_road_also_leaves_after_the_egg_falls():
    # g1906 2026-12-28 01:16:49: she attacked コーヒービート 172 from here until she died.
    sent, state = _walk(_encounter(), [FIXTURES / 'g1906-venus-encounter-egg-lost.png'] * 2)
    battle = state['policy']['battle']
    assert battle['side'] is None and battle['ally_egg_lost']
    assert retreat.egg_lost_retreat(battle)
    assert [['down']] in sent and [['a']] not in sent


def test_only_a_defense_and_an_event_duel_keep_him_in_the_fight():
    for side in ('attack', None):
        cur = _lost(ally='ヴィーナス', side=side)
        assert note(cur, _rows(172)) and retreat.egg_lost_retreat(cur)
        assert not note(cur, _rows(9))
        assert note(cur, _rows(172))
        cur['event_duel'] = True
        assert not retreat.egg_lost_retreat(cur)
        assert not note(cur, _rows(172))
    assert not note(_lost(ally='ヴィーナス', side='defense'), _rows(172))
    assert not note(_lost(ally='ココット', side=None), _rows(172))


def test_an_encounter_spends_the_lethal_card_before_the_retreat():
    cur = {
        'ally': 'ヴィーナス', 'enemy': 'キャロット', 'ally_hp': 50, 'enemy_hp': 60,
        'start_ally_hp': 82, 'start_enemy_hp': 60, 'side': None, 'step': 'A:x',
        'castle': None, 'planned_cards': ['ミックミー'], 'cards_used': [],
        'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
        'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'card_evidence_version': 1,
        'enemy_soldiers': 0, 'card_soldiers_current': True,
    }
    mem = {'chapter': 8, 'tick': 10, 'card_stock': {'ミックミー': 1}, '_records': []}
    row = type('Row', (), {'hp': 60, 'name': 'キャロット'})()
    assert battle_menus._egg_lost_lethal_card(mem, cur, 60, 'キャロット') == 'ミックミー'
    assert not battle_menus._note_egg_lost_retreat(mem, cur, [row])
    cur['enemy_soldiers'] = 6
    assert battle_menus._note_egg_lost_retreat(mem, cur, [row])
