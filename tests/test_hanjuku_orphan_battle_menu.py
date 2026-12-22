"""Ended g741 native parent menus; no emulator or production input."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_bot import decide
from docich.hanjuku_pixels import Frame, read_png
from docich.hanjuku_screen import Screen, parse, resume_battle_menu_panel
from docich.hanjuku.flows.battle_menus import egg_choice_step, monster_menu_step, orphan_battle_menu_step
from test_hanjuku_chart_bot import egg_choice_frame

ROOT = Path(__file__).parent / 'fixtures/hanjuku'
IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g741-defa2f9a',
            'generation': 741, 'lease_id': 'f7d03327-28e1-417f-a011-e7a7fdf5cdb0'}


def native(uid):
    return read_png(ROOT / f'g741-orphan-menu-{uid}.png').resized()


def screen(kind, **kwargs):
    return Screen([], None, '', kind=kind, **kwargs)


@pytest.mark.parametrize('uid', [8819, 8820])
def test_native_gray_menu_has_no_actor_or_hp_and_only_cancels(uid):
    frame = native(uid)
    metadata = json.loads((ROOT / 'g741-orphan-menu-evidence.json').read_text())
    proof = next(e for e in metadata['images'] if e['decision_id'].endswith(f':{uid}'))
    assert frame.digest() == proof['rgb_sha256']
    assert proof['planned_actions'] == [] and proof['matching_input_receipts'] == 0
    parsed = parse(frame)
    assert parsed.kind == 'battle_menu' and parsed.hidden_battle_commands
    assert parsed.menu_cursor == 176 and parsed.battle is None
    assert resume_battle_menu_panel(parsed)
    actions, result = decide(frame, {'policy': {'chapter': 2, 'month': '2-3',
                    'name': {'done': True}, 'battle': None}}, run_identity=IDENTITY)
    assert actions[0]['buttons'] == ['b'] and len(actions) == 1
    assert result['policy'].get('battle') is None
    assert result['_records'][-1]['decision'] == 'battle_menu_context_recheck'


def test_animated_parent_cannot_refill_budget_or_borrow_generic_a():
    a, b = native(8819), native(8820)
    # A synthetic third animation image changes no command glyph/cursor.
    rgb = bytearray(a.rgb); rgb[:3] = b'\x00\x00\x00'
    c = Frame(a.width, a.height, bytes(rgb))
    assert len({a.digest(), b.digest(), c.digest()}) == 3
    state = {'policy': {'chapter': 2, 'month': '2-3', 'name': {'done': True}}}
    inputs = []; records = []
    for n in range(45):
        actions, state = decide((a, b, c)[n % 3], json.loads(json.dumps(state)),
                                run_identity=IDENTITY)
        inputs += [action['buttons'] for action in actions if action.get('type') == 'pad']
        records += [record['decision'] for record in state['_records']]
    assert inputs == [['b'], ['b'], ['b']]
    assert records.count('battle_menu_recheck_unconfirmed') == 1
    assert 'no_input_fallback' not in records
    assert state['policy']['orphan_battle_menu']['attempts'] == 3


def test_fades_and_irreversible_lists_keep_close_budget_without_input():
    parent = parse(native(8819))
    mem = {'_run_identity': IDENTITY, '_records': []}
    assert orphan_battle_menu_step(parent, mem)[0]['buttons'] == ['b']
    for kind in ('unknown', 'text', 'battle_menu_pending', 'okunote_menu',
                 'monster_menu', 'egg_choice_menu', 'egg_battle_menu'):
        assert orphan_battle_menu_step(screen(kind), mem) == []
        assert mem['orphan_battle_menu']['attempts'] == 1
    assert orphan_battle_menu_step(parent, mem)[0]['buttons'] == ['b']
    assert mem['orphan_battle_menu']['attempts'] == 2


def test_exact_frozen_parent_cannot_borrow_generic_confirm_after_budget():
    frame = native(8820)
    state = {'policy': {'chapter': 2, 'name': {'done': True},
             'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 3}}}
    for _ in range(90):
        actions, state = decide(frame, json.loads(json.dumps(state)), run_identity=IDENTITY)
        assert actions == []
        assert 'no_input_fallback' not in [r['decision'] for r in state['_records']]
    assert state['policy']['orphan_battle_menu']['attempts'] == 3


@pytest.mark.parametrize('bad', [None, True, -1, 4, 3.0, '1'])
def test_corrupt_persisted_budget_does_not_get_more_cancels(bad):
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': bad}}
    assert orphan_battle_menu_step(parse(native(8819)), mem) == []
    assert mem['orphan_battle_menu']['attempts'] == 3


def test_foreign_receipt_does_not_get_more_cancels():
    other = {**IDENTITY, 'lease_id': 'other'}
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': other, 'attempts': 0}}
    assert orphan_battle_menu_step(parse(native(8819)), mem) == []


def test_real_new_foreground_releases_owner_without_inventing_a_chapter():
    mem = {'_run_identity': IDENTITY, '_records': [], 'resume_chapter_pending': True,
           'resume_battle_menu': {'readings': 0}}
    assert orphan_battle_menu_step(parse(native(8819)), mem)[0]['buttons'] == ['b']
    assert orphan_battle_menu_step(screen('battle'), mem) is None
    assert 'resume_battle_menu' not in mem and 'orphan_battle_menu' not in mem
    assert 'chapter' not in mem and mem['resume_chapter_pending'] is True


def test_bound_battle_retains_existing_menu_strategy():
    battle = {'ally': 'ゼウス', 'ally_hp': 85, 'enemy': 'クミン', 'enemy_hp': 27}
    mem = {'_records': [], 'battle': deepcopy(battle),
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 3}}
    assert orphan_battle_menu_step(parse(native(8819)), mem) is None
    assert mem['battle'] == battle


@pytest.mark.parametrize('kind', ['unknown', 'text', 'okunote_menu', 'egg_battle_menu'])
def test_unowned_other_foreground_is_not_claimed(kind):
    mem = {'_records': []}
    assert orphan_battle_menu_step(screen(kind), mem) is None
    assert 'orphan_battle_menu' not in mem


@pytest.mark.parametrize('change', [{'kind': 'okunote_menu'}, {'menu_cursor': None},
                                  {'menu_cursor': True}, {'hidden_battle_commands': False},
                                  {'header': {'chapter': 2}}])
def test_resume_cue_requires_the_measured_disabled_parent(change):
    parsed = parse(native(8819))
    for key, value in change.items():
        setattr(parsed, key, value)
    assert not resume_battle_menu_panel(parsed)


def _monster_screen(skills=('だいじしん', 'ハルマゲドン', 'たまごに もどれ'),
                    ally=('ally', 'ちきゅうちゃん', 9999),
                    enemy=('enemy', 'ミュスカデ', 57)):
    menu_rows = [SimpleNamespace(known=text, y=176 + i * 16) for i, text in enumerate(skills)]
    egg_rows = [SimpleNamespace(side=side, name=name, hp=hp)
                for row in (ally, enemy) if row is not None
                for side, name, hp in (row,)]
    return Screen([], 176, '', kind='monster_menu', menu_rows=menu_rows, egg_rows=egg_rows)


def test_readable_monster_menu_releases_orphan_owner():
    # g1740 ch10 9-12: battle_opening_b_preempt left mem['battle'] unset while
    # the summon event transitioned into a readable ちきゅうちゃん menu.
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 2},
           'resume_battle_menu': {'readings': 0}}
    menu = _monster_screen()
    assert orphan_battle_menu_step(menu, mem) is None
    assert 'orphan_battle_menu' not in mem and 'resume_battle_menu' not in mem
    assert mem['_records'][-1]['decision'] == 'battle_menu_reobserved'
    assert mem['_records'][-1]['observed_metric'] == {'screen': 'monster_menu'}
    actions = monster_menu_step(menu, mem)
    assert actions == [{'type': 'pad', 'buttons': ['down'], 'hold_ms': 67}]


@pytest.mark.parametrize('kwargs', [
    {'skills': ('たまごに もどれ',)},
    {'skills': ()},
    {'ally': None},
    {'enemy': None},
    {'ally': ('ally', '', 9999)},
    {'ally': ('ally', 'ちきゅうちゃん', 0)},
    {'ally': ('ally', 'ちきゅうちゃん', True)},
    {'enemy': ('enemy', 'ミュスカデ', None)},
])
def test_partial_monster_menu_keeps_orphan_owner(kwargs):
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 2}}
    assert orphan_battle_menu_step(_monster_screen(**kwargs), mem) == []
    assert mem['orphan_battle_menu']['attempts'] == 2


def test_readable_slot_egg_choice_releases_orphan_owner():
    # g1747 ch12 2026-12-22: orphan attempts=2 held a complete slot reel
    # (ハズレ/デス/ハズレ) forever, so the reel never received its stop A.
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 2},
           'resume_battle_menu': {'readings': 0}}
    menu = parse(egg_choice_frame(('ハズレ', 'デス', 'ハズレ'), cursor=1))
    assert menu.kind == 'egg_choice_menu'
    assert orphan_battle_menu_step(menu, mem) is None
    assert 'orphan_battle_menu' not in mem and 'resume_battle_menu' not in mem
    assert mem['_records'][-1]['decision'] == 'battle_menu_reobserved'
    assert mem['_records'][-1]['observed_metric'] == {'screen': 'egg_choice_menu'}
    actions = egg_choice_step(menu, mem)
    assert actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]


def _held_egg_battle_policy():
    # g1754 ch12 2026-12-22 14:09: one opening panel was seen, the B sent over
    # it opened the gray parent, and the enemy summoned before a second panel.
    return {'chapter': 12, 'tick': 8740, 'month': '12-1', 'name': {'done': True},
            'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 1},
            'battle_opening_panel': {'enemy': 'カシュー', 'ally': 'ビシソワーズ',
                                     'enemy_hp': 39, 'ally_hp': 27, 'army': None,
                                     'tick': 8735}}


def test_readable_egg_battle_menu_releases_orphan_owner_and_opens_the_battle():
    frame = read_png(ROOT / 'g1754-orphan-egg-battle-menu.png').resized()
    assert parse(frame).kind == 'egg_battle_menu'
    actions, result = decide(frame, {'policy': _held_egg_battle_policy()},
                             run_identity=IDENTITY)
    decisions = [record.get('decision') for record in result['_records']]
    assert 'battle_menu_reobserved' in decisions
    assert 'battle_opening_panel_adopted' in decisions
    assert 'orphan_battle_menu' not in result['policy']
    assert result['policy']['battle']['ally'] == 'ビシソワーズ'
    assert result['policy']['battle']['enemy'] == 'カシュー'
    assert actions


def test_readable_egg_battle_menu_gets_input_without_an_opening_panel():
    frame = read_png(ROOT / 'g1754-orphan-egg-battle-menu.png').resized()
    policy = _held_egg_battle_policy()
    del policy['battle_opening_panel']
    state, inputs = {'policy': policy}, []
    for _ in range(3):
        actions, state = decide(frame, json.loads(json.dumps(state)), run_identity=IDENTITY)
        inputs += actions
    assert inputs


@pytest.mark.parametrize('change', [
    {'menu_rows': []},
    {'egg_rows': []},
    {'egg_rows': [SimpleNamespace(side='enemy', name='とうめいにんげん', hp=44)]},
    {'egg_rows': [SimpleNamespace(side='ally', name='ビシソワーズ', hp=0),
                  SimpleNamespace(side='enemy', name='とうめいにんげん', hp=44)]},
])
def test_partial_egg_battle_menu_keeps_orphan_owner(change):
    menu = parse(read_png(ROOT / 'g1754-orphan-egg-battle-menu.png').resized())
    for key, value in change.items():
        setattr(menu, key, value)
    mem = {'_run_identity': IDENTITY, '_records': [],
           'orphan_battle_menu': {'identity': IDENTITY, 'attempts': 1}}
    assert orphan_battle_menu_step(menu, mem) == []
    assert mem['orphan_battle_menu']['attempts'] == 1


def _opening_observations(policy):
    """The panel, then the box the held B opened (chapter 12, replayed)."""
    state, seen = {'policy': policy}, []
    for name in ('g1754-opening-panel.png', 'g1754-opening-menu.png'):
        actions, state = decide(read_png(ROOT / name).resized(),
                                json.loads(json.dumps(state)), run_identity=IDENTITY)
        seen.append((actions, [r.get('decision') for r in state['_records']]))
    return seen, state['policy']


def test_opening_menu_is_used_for_the_egg_instead_of_being_closed():
    # g1754 ch12 2026-12-22 19:05: エダム entered at 4 HP, the 67 ms B was lost
    # in the fade, and the first clash ended the fight with the egg unused.
    seen, policy = _opening_observations(
        {'chapter': 12, 'tick': 8740, 'month': '12-1', 'name': {'done': True}})
    (panel_actions, _), (menu_actions, decisions) = seen
    assert panel_actions == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 1000}]
    assert 'battle_opening_menu_adopted' in decisions
    assert 'battle_menu_context_recheck' not in decisions
    assert [a['buttons'] for a in menu_actions] == [['a']]
    assert policy['battle']['ally'] == 'チコリ'
    assert policy['battle']['survival']['egg_attempted'] is True


@pytest.mark.parametrize('change', [
    lambda mem: mem.pop('opening_menu_b_sent'),
    lambda mem: mem.pop('battle_opening_panel'),
    lambda mem: mem.update(tick=200),
    lambda mem: mem['battle_opening_panel'].update(enemy_hp=0),
    lambda mem: mem.update(battle_seen=['リディア', 'エダム']),
])
def test_opening_menu_is_not_adopted_without_a_fresh_matching_panel(change):
    from docich.hanjuku.flows.battle import adopt_opening_menu
    mem = {'_records': [], 'tick': 101, 'battle_seen': ['カミュ', 'エダム'],
           'opening_menu_b_sent': {'reading': ['カミュ', 'エダム'], 'issued_at': 0.0},
           'battle_opening_panel': {'enemy': 'カミュ', 'ally': 'エダム', 'enemy_hp': 73,
                                    'ally_hp': 4, 'army': None, 'tick': 100}}
    kept = deepcopy(mem)
    assert adopt_opening_menu(screen('battle_menu'), kept)['ally'] == 'エダム'
    assert kept['battle']['command_open_pending']['owner'] == 'survival'
    change(mem)
    assert adopt_opening_menu(screen('battle_menu'), mem) is None
    assert 'battle' not in mem


def test_a_garbled_opening_name_does_not_open_a_record():
    from docich.hanjuku.flows.battle import adopt_opening_menu
    mem = {'_records': [], 'tick': 101, 'battle_seen': ['カミュ', 'エタム'],
           'opening_menu_b_sent': {'reading': ['カミュ', 'エタム'], 'issued_at': 0.0},
           'battle_opening_panel': {'enemy': 'カミュ', 'ally': 'エタム', 'enemy_hp': 73,
                                    'ally_hp': 4, 'army': None, 'tick': 100}}
    assert adopt_opening_menu(screen('battle_menu'), mem) is None
    assert 'battle' not in mem


def test_only_a_single_b_is_held_open():
    from docich.hanjuku.os_layer.commands import hold_a, hold_battle_open, pad
    from docich.hanjuku_screen import Battle
    from docich.hanjuku_font import TextLine
    panel = Screen([], None, '', kind='battle', battle=Battle('カミュ', 73, 'エダム', 4))
    assert hold_battle_open([pad('b')], panel) == [pad('b', 60)]
    for other in ([], None, [hold_a()], [pad('b'), pad('a')]):
        assert hold_battle_open(other, panel) == other
    # A card list over the panel: this B closes the list.
    row = TextLine(176, tuple((176 + 8 * i, ch) for i, ch in enumerate('クースカン')))
    listed = Screen([], None, '', kind='battle', battle=panel.battle, menu_rows=[row])
    assert hold_battle_open([pad('b')], listed) == [pad('b')]
    assert hold_battle_open([pad('b')], Screen([], None, '', kind='battle')) == [pad('b')]
