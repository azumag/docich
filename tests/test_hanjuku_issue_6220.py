"""docich#6220: a continued ally_hp=0 misread must not become a measurement.

#6212 verified (a) real defect: ``battle_start`` reads ally_hp=0 as a failed
read (#5983) and marks ``ally_hp_unread``, but ``_card_battle_reading`` then
wrote the same raw 0 as ``cur['ally_hp']`` on every later frame. The
``b.ally_hp == 0`` early return ended the fight's input for ~14 s (ch9 27-8,
マフィン vs エストラゴン): zero melee/card/egg records, both the egg ledger
and the carried ブラッキー unused, and ``battle_end`` derived ``loss`` from
the unverified 0.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as p
from docich.hanjuku.judgment.battle import _unreadable_power_mash_ready
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku_screen import Battle, Screen


def screen(enemy_hp=10, ally_hp=0, enemy='ミント', ally='ココット'):
    return Screen([], None, '', kind='battle',
                  battle=Battle(enemy, enemy_hp, ally, ally_hp),
                  field_soldiers=(None, None))


def memory(**extra):
    mem = {'chapter': 1, 'tick': 100, '_records': [], 'captured': []}
    mem.update(extra)
    return mem


def decisions(mem, name):
    return [r for r in mem.get('_records', []) if r.get('decision') == name]


def open_unread_battle(mem):
    """Two identical panels opening on the misread ally_hp=0 (#5983 path)."""
    p.battle_step(screen(), mem)
    actions = p.battle_step(screen(), mem)
    return mem['battle'], actions


def test_the_opening_zero_is_unread_and_inputs_resume():
    mem = memory()
    _world(mem)['general_hp'] = {'ココット': {'hp': 13, 'max': 24, 'tick': 90}}
    cur, actions = open_unread_battle(mem)
    assert cur['ally_hp_unread'] is True
    assert cur['start_ally_hp'] == 13            # last measured HP, not the 0
    # The same frame already runs the battle judgment instead of returning [].
    assert any(a.get('buttons') == ['a'] for a in actions)
    for _ in range(3):
        actions = p.battle_step(screen(), mem)
        assert any(a.get('buttons') == ['a'] for a in actions)
    assert cur.get('ally_hp') is None            # the 0 was never stored
    assert cur['card_hp_unread'] is True
    assert decisions(mem, 'battle_ally_hp_zero_unread')
    assert decisions(mem, 'battle_power') or decisions(mem, 'battle_melee')


def test_a_stored_zero_from_before_the_fix_is_dropped():
    mem = memory()
    cur, _ = open_unread_battle(mem)
    cur['ally_hp'] = 0                            # pre-#6220 hotload artifact
    p.battle_step(screen(), mem)
    assert cur.get('ally_hp') is None
    assert any(a.get('buttons') == ['a']
               for a in p.battle_step(screen(), mem))


def test_a_positive_reading_rearms_the_zero_as_a_real_finish():
    mem = memory()
    cur, _ = open_unread_battle(mem)
    p.battle_step(screen(ally_hp=40), mem)
    assert cur['ally_hp'] == 40 and cur['ally_hp_positive_seen'] is True
    assert p.battle_step(screen(ally_hp=0), mem) == []
    assert cur['ally_hp'] == 0                    # verified this time
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    assert [r['outcome'] for r in decisions(mem, 'battle_result')] == ['loss']


def test_a_normal_battle_still_ends_on_zero():
    mem = memory()
    p.battle_step(screen(ally_hp=20), mem)
    p.battle_step(screen(ally_hp=20), mem)
    assert p.battle_step(screen(ally_hp=0), mem) == []
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    assert [r['outcome'] for r in decisions(mem, 'battle_result')] == ['loss']


def test_an_end_without_any_positive_reading_is_not_a_loss():
    mem = memory()
    cur, _ = open_unread_battle(mem)
    p.battle_step(screen(), mem)
    assert cur.get('ally_hp') is None
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    assert [r['outcome'] for r in decisions(mem, 'battle_result')] == ['unclassified']
    assert mem['stats']['losses'] == 0


def test_a_stored_unverified_zero_is_not_a_defeat_receipt():
    mem = memory()
    cur = {'enemy': 'ミント', 'ally': 'ココット', 'enemy_hp': 10, 'ally_hp': 0,
           'start_enemy_hp': 10, 'start_ally_hp': None, 'ally_hp_unread': True,
           'cards_used': [], 'cards_selected': [], 'cards_missing': [],
           'cards_unclassified': [], 'card_consumption_complete': True,
           'card_evidence_version': 1, 'away': 0}
    mem['battle'] = cur
    p.battle_end(mem, 'map')
    p.battle_end(mem, 'map')
    assert [r['outcome'] for r in decisions(mem, 'battle_result')] == ['unclassified']


def test_the_unreadable_melee_fallback_accepts_the_unverified_zero():
    cur = {'ally_hp_unread': True, 'enemy_hp': 10, 'power_mash': True}
    assert _unreadable_power_mash_ready({}, cur) is True
    assert _unreadable_power_mash_ready({}, dict(cur, ally_hp=0)) is False
    assert _unreadable_power_mash_ready({}, dict(cur, ally_hp_positive_seen=True)) is False
    assert _unreadable_power_mash_ready({}, dict(cur, enemy_hp=0)) is False
