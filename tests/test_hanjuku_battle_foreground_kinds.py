"""docich#7603: the battle foreground kind set is canonical and shared.

#7587/#7591 showed that pending/draw kinds belong to the battle menu owners;
each flow carrying its own incomplete copy leaked pending frames into
unrelated handlers. These tests pin the canonical set and the flows that must
compose it instead of duplicating an incomplete copy.
"""
import inspect

from docich.hanjuku.flows import camp_recheck, deploy, house, post_month_status, recall
from docich.hanjuku.os_layer.screen import BATTLE_FOREGROUND_KINDS


def test_canonical_set_covers_every_pending_and_encounter_kind():
    for kind in ('battle', 'battle_menu', 'battle_menu_pending',
                 'egg_battle_menu', 'egg_battle_menu_pending', 'egg_choice_menu',
                 'monster_menu', 'monster_menu_pending', 'okunote_menu',
                 'attack_started', 'defense_started', 'boss_attack_started',
                 'field_encounter_started'):
        assert kind in BATTLE_FOREGROUND_KINDS, kind


def test_flows_compose_the_canonical_set_instead_of_private_copies():
    for module in (camp_recheck, deploy, house, recall, post_month_status):
        src = inspect.getsource(module)
        assert 'BATTLE_FOREGROUND_KINDS' in src, module.__name__
        # A private copy would still inline the pending-kind literals.
        assert "'battle_menu_pending'" not in src or module is post_month_status, module.__name__


def test_post_month_status_reexports_the_same_canonical_object():
    # #7591 callers import the constant from post_month_status; both names
    # must be the identical canonical object so the sets can never drift.
    assert post_month_status.BATTLE_FOREGROUND_KINDS is BATTLE_FOREGROUND_KINDS
