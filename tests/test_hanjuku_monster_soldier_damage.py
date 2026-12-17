"""Enemy soldier loss counts as damage in summon-vs-general battles."""
from types import SimpleNamespace

from docich import hanjuku_reference as reference
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.flows.battle_menus import MONSTER_STALL_TURNS
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku.os_layer.screen import _enemy_field_soldiers, _field_soldiers, parse

from test_hanjuku_chart_bot import monster_menu_frame
from test_hanjuku_egg_hold import BAND_TONES, ENEMIES
from docich.hanjuku.os_layer.screen import SOLDIER_TEAM_COLORS


def view(*, enemy='ラズベリー', enemy_hp=45, soldiers=None, cursor=160):
    ally = SimpleNamespace(name='なると', hp=300, side='ally')
    other = SimpleNamespace(name=enemy, hp=enemy_hp, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate(['ぎざぎざ', 'うずまき', 'たまごにもどれ'])],
        egg_rows=[ally, other], menu_cursor=cursor,
        field_soldiers=(None, soldiers + (0 if enemy in reference.MONSTER_SKILLS else 1)) if soldiers is not None else None,
    )


def step(sc, mem, observations=20):
    mem['tick'] += observations
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    return mem.get('monster_menu_choice'), [r.get('decision') for r in mem['_records']]


def test_hp_flat_enemy_soldier_loss_clears_no_damage_and_resets_the_stall_count():
    sc = view(soldiers=6)
    mem = {'chapter': 3, 'tick': 1, 'battle': {}}
    choices = []
    for soldiers in (7, 6, 5):  # raw units: logical soldiers plus the human general
        sc.field_soldiers = (None, soldiers)
        choice, records = step(sc, mem)
        choices.append(choice)
        assert 'monster_skill_no_damage' not in records
    assert choices == ['skill1', 'skill1', 'skill1']
    assert mem['monster_no_damage'] == {}
    assert mem['monster_stall']['enemy_soldiers'] == 4
    assert mem['monster_stall']['turns'] == {'skill1': 1}


def test_enemy_soldier_source_and_raw_field_are_stamped_for_evidence():
    # 今フレーム実測なら 'frame'＋生タプル、未読なら保持値 'cached'（v1966）。
    sc = view(soldiers=6)
    mem = {'chapter': 3, 'tick': 1, 'battle': {}}
    step(sc, mem)
    assert mem['battle']['enemy_soldiers_source'] == 'frame'
    assert mem['battle']['enemy_soldiers_field'] == [None, 7]

    sc.field_soldiers = None
    step(sc, mem)
    assert mem['battle']['enemy_soldiers'] == 6
    assert mem['battle']['enemy_soldiers_source'] == 'cached'
    assert mem['battle']['enemy_soldiers_field'] is None


def test_direct_stall_count_restarts_when_enemy_soldiers_decrease():
    mem = {'tick': 0}
    ally = SimpleNamespace(name='なると', hp=300)
    for soldiers in (6, 5, 4):
        mem['tick'] += 20
        assert menus._monster_stall_switch(
            mem, 'ally', ally, SimpleNamespace(name='ラズベリー', hp=45),
            'skill1', 2, enemy_soldiers=soldiers) == 'skill1'
        assert mem['monster_stall']['turns'] == {'skill1': 1}
        assert mem['monster_stall']['enemy_soldiers'] == soldiers


def test_flat_hp_and_flat_soldiers_still_count_no_damage_and_switch_after_the_bound():
    sc = view(soldiers=6)
    mem = {'chapter': 3, 'tick': 1, 'battle': {}}
    step(sc, mem)
    step(sc, mem)
    choice, records = step(sc, mem)
    assert mem['monster_no_damage']['skill1'] == 2
    assert 'monster_skill_no_damage' in records

    direct = {'tick': 0}
    ally = SimpleNamespace(name='なると', hp=300)
    enemy = SimpleNamespace(name='ラズベリー', hp=45)
    for _ in range(MONSTER_STALL_TURNS):
        direct['tick'] += 20
        assert menus._monster_stall_switch(
            direct, 'ally', ally, enemy, 'skill1', 2, enemy_soldiers=6) == 'skill1'
    direct['tick'] += 20
    assert menus._monster_stall_switch(
        direct, 'ally', ally, enemy, 'skill1', 2, enemy_soldiers=6) == 'skill2'
    stall_record = next(r for r in direct['_records'] if r['decision'] == 'monster_skill_stall')
    assert stall_record['observed_metric']['enemy_soldiers'] == 6


def test_enemy_summons_keep_hp_only_judgment_even_when_field_counts_change():
    sc = view(enemy='ヒュドラ', soldiers=6)
    mem = {'chapter': 3, 'tick': 1, 'battle': {}}
    step(sc, mem)
    sc.field_soldiers = (None, 5)
    step(sc, mem)
    assert mem['monster_menu_choice_enemy_soldiers'] == 5
    assert mem['monster_no_damage']['skill1'] == 1


def test_unchosen_turns_carry_soldiers_and_a_decrease_restarts_the_count():
    mem = {'tick': 1}
    for soldiers in (6, 5):
        mem['monster_unchosen'] = {'ally': 'なると', 'enemy': 'ラズベリー',
                                   'enemy_hp': 45, 'enemy_soldiers': soldiers}
        menus.count_unchosen_monster_turn(mem)
        assert mem['monster_stall']['enemy_soldiers'] == soldiers
        assert mem['monster_stall']['turns'] == {'skill1': 1}


def field_menu_frame(bodies, *, unknown=False):
    source = monster_menu_frame(['ぎざぎざ', 'うずまき'],
                                ally=('なると', 300), enemy=('ラズベリー', 45), cursor=0)
    rgb = bytearray(source.rgb)

    def put(x, y, color):
        i = (y * 256 + x) * 3
        rgb[i:i + 3] = bytes(color)

    for y in range(40, 150):
        for x in range(256):
            put(x, y, BAND_TONES[x // 64])
    for x, y, w, h, *rest in bodies:
        team = rest[0] if rest else 1
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                put(xx, yy, SOLDIER_TEAM_COLORS[team][(xx + yy) % 2])
    if unknown:
        for yy in range(60, 70):
            for xx in range(20, 30):
                put(xx, yy, (255, 80, 80))
    return Frame(256, 224, bytes(rgb))


def test_monster_menu_enemy_only_soldier_scan_ignores_an_independent_summon_sprite():
    frame = field_menu_frame(ENEMIES, unknown=True)
    screen = parse(frame)
    assert screen.kind == 'monster_menu'
    assert screen.field_soldiers == (None, 1)
    assert _enemy_field_soldiers(frame) == 1
    assert _field_soldiers(frame) == (None, None)


def test_monster_menu_enemy_only_scan_keeps_overlap_fail_closed():
    frame = field_menu_frame(((160, 60, 20, 20),), unknown=True)
    screen = parse(frame)
    assert screen.field_soldiers == (None, None)
    assert _enemy_field_soldiers(frame) is None


def test_monster_menu_enemy_only_scan_keeps_single_ink_clipped_enemy_fail_closed():
    frame = field_menu_frame(ENEMIES)
    rgb = bytearray(frame.rgb)

    def put(x, y, color):
        i = (y * 256 + x) * 3
        rgb[i:i + 3] = bytes(color)

    for y in range(60, 70):
        put(251, y, SOLDIER_TEAM_COLORS[1][0])
    clipped = Frame(256, 224, bytes(rgb))
    assert _enemy_field_soldiers(clipped) is None
    assert parse(clipped).field_soldiers == (None, None)


def test_monster_menu_enemy_only_scan_keeps_body_fragments_fail_closed():
    frame = field_menu_frame(())
    rgb = bytearray(frame.rgb)

    def put(x, y, color):
        i = (y * 256 + x) * 3
        rgb[i:i + 3] = bytes(color)

    # A walking body can split into a 54-pixel body-sized fragment.  It is
    # evidence of an unread soldier, never proof of zero or of a count.
    cells = {(x, y) for y in range(60, 68) for x in range(160, 168)}
    cells -= {(162 + x, 62 + y) for y in range(2) for x in range(4)}
    cells -= {(162, 64), (163, 64)}
    assert len(cells) == 54
    for x, y in cells:
        put(x, y, SOLDIER_TEAM_COLORS[1][(x + y) % 2])
    fragmented = Frame(256, 224, bytes(rgb))
    assert _enemy_field_soldiers(fragmented) is None
    assert parse(fragmented).field_soldiers == (None, None)
