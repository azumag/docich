"""A boss fight with only エンジェリン left and no wound closes the card list."""
from pathlib import Path

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_policy import pad
from docich.hanjuku_speedrun.hanjuku_screen import parse

LIST = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/sim-ch12-boss-angel-only-list.png'


def test_the_kept_angel_closes_the_list_instead_of_crashing():
    screen = parse(read_png(LIST).resized())
    cur = {'ally': 'チコリ', 'enemy': 'アクアビット', 'ally_hp': 18, 'enemy_hp': 69,
           'start_ally_hp': 18, 'entry_evidence': 'measured_boss_entry',
           'survival': {'cards_attempted': [], 'cards_checked': 1, 'menu_ticks': 1}}
    flow = cur['card_flow'] = {'stage': 'list', 'list_ticks': 0, 'survival': True}
    mem = {'chapter': 12, 'battle': cur}
    actions = battle_menus._survival_card_list(screen, mem, cur, flow, ['エンジェリン'] * 3)
    assert actions == [pad('b')]
    assert 'エンジェリン' not in cur.get('cards_selected', [])
