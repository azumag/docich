"""v2288: a defence with a grey きりふだ row, and the margin before his line (g1841 10:57)."""
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad

from .test_hanjuku_survival import menu


def _mem(**flow):
    return {'chapter': 10, 'tick': 100, '_records': [], 'battle': {
        'enemy': 'ビシソワーズ', 'ally': 'チコリ', 'side': 'defense', 'step': None,
        'enemy_hp': 27, 'ally_hp': 18, 'start_enemy_hp': 27, 'start_ally_hp': 18, 'enemy_soldiers': 6,
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [], 'card_evidence_version': 1,
        'planned_cards': [], 'defense_egg_kit_read': {'opens': 1},
        'card_flow': {'card': None, 'stage': 'menu', 'read_kit': True, **flow}}}


def test_a_grey_card_row_closes_the_menu_on_the_third_read(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem, grey = _mem(), menu(('たまごをつかう',))
    moves = [battle_menus.battle_menu_step(grey, mem) for _ in range(3)]
    assert moves[2] == [pad('b')] and pad('b') not in moves[0] + moves[1]
    assert mem['battle']['card_flow'] is None
    assert mem['battle']['defense_egg_kit_read']['read_done'] is True


def test_a_white_card_row_is_still_read(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem, white = _mem(), menu()
    for _ in range(3):
        battle_menus.battle_menu_step(white, mem)
    assert not any(r['decision'] == 'battle_defense_kit_read_unread' for r in mem['_records'])


def test_nine_dots_before_his_line_is_too_close():
    assert 81 <= 10 * 4 + 32 + battle.CLASH_ZONE_MARGIN
