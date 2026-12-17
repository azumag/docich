import json
from types import SimpleNamespace

from docich import hanjuku_reference as reference
from docich import soren_corner_text as text_render
from docich.hanjuku.flows.battle import _clear_active_summon_state
from docich.hanjuku.judgment import battle as judgment_battle
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.flows.battle_menus import observe_summon_state
from docich.hanjuku.os_layer.screen import EggRow
from docich.soren_corner_stats import _hanjuku_duel


def test_effective_hanjuku_level_applies_exact_game_seasons_and_clamps():
    spring = reference.effective_hanjuku_level(14, '春+1', 3)
    assert spring['season'] == '春'
    assert spring['season_active'] is True
    assert spring['correction'] == 1
    assert (spring['unclamped_level'], spring['effective_level']) == (15, 15)

    inactive = reference.effective_hanjuku_level(14, '春+1', 6)
    assert inactive['season'] == '夏'
    assert inactive['season_active'] is False
    assert inactive['correction'] == 0
    assert inactive['effective_level'] == 14

    clamped = reference.effective_hanjuku_level(16, '2', 12)
    assert (clamped['unclamped_level'], clamped['effective_level'], clamped['clamped']) == (18, 15, True)


def test_effective_hanjuku_level_is_fail_closed_for_unknown_inputs():
    unknown_base = reference.effective_hanjuku_level(None, '1', 3)
    assert unknown_base['effective_level'] is None
    assert unknown_base['unknown_reason'] == 'base_level_unknown'

    unknown_month = reference.effective_hanjuku_level(10, '春+1', None)
    assert unknown_month['correction'] is None
    assert unknown_month['effective_level'] is None
    assert unknown_month['unknown_reason'] == 'correction_unknown'


def test_enemy_egg_level_uses_chapter_and_three_battle_uses():
    value = reference.egg_monster_table_for_general(
        'アルファルファ', base_level=9, month=3, remaining_uses=None,
        side='enemy', chapter=4)
    assert value['base_level'] == 4
    assert value['correction'] == 1       # 春+1
    assert value['effective_level'] == 5
    assert (value['remaining_uses'], value['initial_uses'], value['max_uses']) == (3, 3, 3)

    inactive = reference.egg_monster_table_for_general(
        'アルファルファ', base_level=9, month=6, remaining_uses=None,
        side='enemy', chapter=4)
    assert (inactive['base_level'], inactive['correction'], inactive['effective_level']) == (4, 0, 4)


def test_observed_enemy_summon_spends_one_of_the_three_enemy_egg_uses():
    mem = {'hanjuku_level': 9, 'month': 3, 'chapter': 4,
           'battle': {'enemy_transform_observed': True}}
    value = judgment_battle._battle_egg_table(mem, 'アルファルファ', 'enemy')
    assert (value['remaining_uses'], value['initial_uses'], value['max_uses']) == (2, 3, 3)
    current = next(row for row in value['table'] if row['current'])
    assert current['remaining_uses'] == 2


def test_deterministic_egg_table_marks_current_use_and_zero_use_eggman():
    value = reference.egg_monster_table_for_general(
        'ココット', base_level=3, month=3, remaining_uses=5, side='ally', chapter=2)
    assert value['egg_type'] == 'カラフルエッグ'
    assert value['correction'] == 3
    assert value['effective_level'] == 6
    assert value['expected_monster'] == 'ワラワラ'
    assert value['expected_stats']['hp'] == 689
    assert len(value['table']) == 6
    current = next(row for row in value['table'] if row['current'])
    assert (current['remaining_uses'], current['monster']) == (5, 'ワラワラ')
    zero = next(row for row in value['table'] if row['remaining_uses'] == 0)
    assert zero['monster'] == 'エッグマン'

    assert reference.eggman_variant('ally', 7) == 'エッグマンナイト'
    assert reference.eggman_variant('ally', 11) == 'しんエッグマン'
    assert reference.eggman_variant('enemy', None) == 'ダークエッグマン'


def test_hp_scaled_and_fixed_special_eggs_use_measured_use_count():
    machine = reference.egg_monster_table_for_general(
        'カミュ', base_level=3, month=3, remaining_uses=1, side='ally', chapter=2)
    assert machine['expected_monster'] == 'マシンナイト'
    assert machine['expected_stats']['hp'] == 620
    assert machine['expected_stats']['hp_scaled'] is True

    pumpkin = reference.egg_monster_table_for_general(
        'ランプータン', base_level=3, month=3, remaining_uses=5, side='ally', chapter=2)
    assert pumpkin['expected_monster'] == 'ランプキン'
    assert pumpkin['expected_stats']['hp'] == 225

    colorful = reference.egg_monster_table_for_general(
        'ココット', base_level=1, month=3, remaining_uses=2, side='ally', chapter=2)
    ordinary = next(row for row in colorful['table'] if row['remaining_uses'] == 2)
    assert ordinary['monster'] == 'ランプキン'
    assert ordinary['stats']['hp'] == 100

    king = reference.egg_monster_table_for_general(
        'ハバティー', base_level=3, month=3, remaining_uses=1, side='ally', chapter=2)
    assert king['expected_monster'] == 'キングエッグマン'
    assert king['initial_uses'] == king['max_uses'] == 1


def test_random_and_unknown_eggs_do_not_claim_one_deterministic_monster():
    erabel = reference.egg_monster_table_for_general(
        'しゅじんこう', base_level=3, month=3, remaining_uses=4, side='ally', chapter=2)
    assert erabel['egg_kind'] == 'erabel_choice'
    assert erabel['expected_monster'] is None
    assert len(erabel['expected_candidates']) > 4
    assert all(row['monster'] is None for row in erabel['table'] if row['remaining_uses'] in (1, 2, 3, 4, 5))

    ippatsu = reference.egg_monster_table_for_general(
        'キャンディー', base_level=3, month=3, remaining_uses=1, side='ally', chapter=2)
    assert ippatsu['egg_kind'] == 'ippatsu_random'
    assert ippatsu['expected_monster'] is None
    assert len(ippatsu['expected_candidates']) == 4

    eggless = reference.egg_monster_table_for_general(
        'キャラウェイ', base_level=3, month=3, remaining_uses=4, side='ally', chapter=2)
    assert eggless['unknown_reason'] == 'egg_none_or_unknown'
    assert eggless['table'] == []


def test_monster_reference_exposes_stats_and_skill_properties():
    dark = reference.monster_reference('ダークエッグマン')
    assert dark['hp'] == 1
    assert dark['reference_name'] == 'エッグマン'
    assert [skill['name'] for skill in dark['skills']] == ['エッグチョップ', 'エッグキック']

    wood = reference.monster_reference('ウッドボール')
    assert (wood['hp'], wood['attack']) == (233, 9)
    assert any(skill['self_damage'] for skill in wood['skills'])
    assert all(set(('vs_monster', 'vs_general', 'hits', 'all')) <= set(skill)
               for skill in wood['skills'])


def test_summon_state_tracks_visible_monsters_and_clears_returned_generals():
    mem = {'tick': 7, 'battle': {}}
    screen = SimpleNamespace(egg_rows=[
        EggRow('ダークエルフ', 240, 'enemy', 148),
        EggRow('ココット', 24, 'ally', 164),
    ])
    observe_summon_state(screen, mem)
    battle = mem['battle']
    assert battle['summon_active'] is True
    assert type(battle['hp_observed_at']) is float
    assert (battle['enemy_monster'], battle['enemy_monster_hp']) == ('ダークエルフ', 240)
    assert 'ally_monster' not in battle

    screen = SimpleNamespace(egg_rows=[
        EggRow('ダークエルフ', 240, 'enemy', 148),
        EggRow('ワラワラ', 600, 'ally', 164),
    ])
    observe_summon_state(screen, mem)
    assert (battle['ally_monster'], battle['ally_monster_hp']) == ('ワラワラ', 600)

    screen = SimpleNamespace(egg_rows=[
        EggRow('キッシュ', 20, 'enemy', 148),
        EggRow('ココット', 24, 'ally', 164),
    ])
    observe_summon_state(screen, mem)
    assert battle['summon_active'] is False
    assert 'enemy_monster' not in battle
    assert 'ally_monster' not in battle

    battle.update(enemy_monster='ダークエルフ', enemy_monster_hp=240,
                  ally_monster='ワラワラ', ally_monster_hp=600, summon_active=True)
    _clear_active_summon_state(battle)
    assert battle['summon_active'] is False
    assert 'enemy_monster' not in battle and 'ally_monster' not in battle


class _MenuRow:
    def __init__(self, y, x, known):
        self.y = y
        self.x = x
        self.known = known

    def spans(self):
        return [(self.x, self.known)]


def test_enemy_command_wait_still_observes_visible_summon_monsters():
    attack = _MenuRow(192, 40, 'こうげき')
    retreat = _MenuRow(208, 40, 'たいきゃく')
    screen = SimpleNamespace(
        kind='egg_battle_menu', text='ネバネバ!!', red_status_message='ネバネバ!!',
        menu_rows=[], grey_menu_rows=[attack, retreat], menu_cursor=192,
        egg_rows=[EggRow('ワラワラ', 600, 'ally', 164),
                  EggRow('ダークエルフ', 240, 'enemy', 148)])
    mem = {'tick': 8, 'battle': {}, 'egg_battle': True}
    assert battle_menus.egg_battle_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_enemy_wait'
    battle = mem['battle']
    assert battle['summon_active'] is True
    assert (battle['ally_monster'], battle['ally_monster_hp']) == ('ワラワラ', 600)
    assert (battle['enemy_monster'], battle['enemy_monster_hp']) == ('ダークエルフ', 240)


def test_duel_projection_and_machine_lines_carry_egg_tables_and_summon_stats():
    plan = {
        'enemy': 'キッシュ', 'ally': 'ココット', 'enemy_max_hp': 26, 'ally_max_hp': 24,
        'max_hp_sum': 50, 'remainder': 2, 'threshold': 3, 'has_egg': True,
        'threat': True, 'egg_state': 'available', 'excluded': None, 'verdict': 'droppable',
        'dropper': 'ブラッキー', 'cards': [],
        'enemy_profile': reference.general_profile('キッシュ'),
        'ally_profile': reference.general_profile('ココット'),
        'enemy_egg_table': reference.egg_monster_table_for_general(
            'キッシュ', 3, 3, None, side='enemy', chapter=2),
        'ally_egg_table': reference.egg_monster_table_for_general(
            'ココット', 3, 3, 5, side='ally', chapter=2),
    }
    battle = {'enemy': 'キッシュ', 'ally': 'ココット', 'egg_plan': plan,
              'summon_active': True, 'enemy_monster': 'ダークエルフ', 'enemy_monster_hp': 240,
              'ally_monster': 'ワラワラ', 'ally_monster_hp': 600}
    duel = _hanjuku_duel(battle)
    assert duel['summon_active'] is True
    assert duel['enemy_egg']['remaining_uses'] == 3
    assert duel['enemy_egg']['initial_uses'] == 3
    assert len(duel['enemy_egg']['table']) == 6
    assert duel['ally_egg']['expected_monster'] == 'ワラワラ'
    assert duel['enemy_monster']['stats']['attack'] == 10
    assert duel['ally_monster']['hp'] == 600

    lines = text_render.render_hanjuku_status({'availability': 'fresh', 'chapter': 2, 'duel': duel})
    egg_lines = [line for line in lines if line.startswith('  HANJUKU_EGG_JSON: ')]
    monster_lines = [line for line in lines if line.startswith('  HANJUKU_MONSTER_JSON: ')]
    assert len(egg_lines) == len(monster_lines) == 2
    eggs = [json.loads(line.split(': ', 1)[1]) for line in egg_lines]
    monsters = [json.loads(line.split(': ', 1)[1]) for line in monster_lines]
    ally_egg = next(row for row in eggs if row['side'] == 'ally')
    assert ally_egg['effective_level'] == 6
    assert ally_egg['expected_monster'] == 'ワラワラ'
    assert ally_egg['expected_stats']['hp'] == 689
    assert len(ally_egg['table']) == 6
    current = next(row for row in ally_egg['table'] if row['current'])
    assert current['remaining_uses'] == 5
    enemy_monster = next(row for row in monsters if row['side'] == 'enemy')
    assert enemy_monster['hp'] == 240
    assert enemy_monster['stats']['skills'][0]['name'] == 'ひとだまくん'


def test_every_static_appearance_name_resolves_to_monster_reference_data():
    names = set()
    for table in reference.MAIN_EGG_APPEARANCE_TABLES.values():
        for row in table.values():
            names.update(row)
    for row in reference.IPPATSU_EGG_APPEARANCE_TABLE.values():
        names.update(row)
    for row in reference.ERABEL_EGG_APPEARANCE_TABLE.values():
        names.update(row)
    missing = [name for name in sorted(names) if reference.monster_reference(name) is None]
    assert missing == []
