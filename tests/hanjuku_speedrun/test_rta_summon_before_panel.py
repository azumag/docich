"""The enemy summons before any battle panel was read (g1841 2026-12-25 23:51)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen


def meet(monkeypatch, chart='1', ally=('ブリオッシュ', 60), text='こうげきもうこうげきたまごをつかう'):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', chart)
    order = {'step': 'A:1', 'general': 'ブリオッシュ', 'source': 'ヘリオポリス', 'target': 'ボス',
             'purpose': 'attack', 'cards': ['ファバード'] * 3}
    mem = {'chapter': 12, 'tick': 100, 'captured': ['ヘリオポリス'], '_records': [],
           'plan': {'card_override': {'A:1': ['ファバード'] * 3}},
           'world': {'launched_orders': {'A:1': {**order, 'confirmation_tick': 60}},
                     'sorties': {'A:1': {'general': 'ブリオッシュ', 'source': 'ヘリオポリス', 'target': 'ボス',
                                         'status': 'en_route', 'purpose': 'attack', 'tick': 60}}}}
    screen = Screen([], None, text, kind='egg_battle_menu')
    screen.egg_rows = [EggRow(*ally, 'ally', 191), EggRow('ラビットサタン', 513, 'enemy', 207)]
    return mem, B.egg_battle_step(screen, mem)


def test_the_menu_opens_the_record_and_the_carried_cards_come_first(monkeypatch):
    mem, actions = meet(monkeypatch)
    battle = mem['battle']
    assert (battle['ally'], battle['ally_hp'], battle['enemy']) == ('ブリオッシュ', 60, None)
    assert battle['step'] == 'A:1'
    decisions = [r['decision'] for r in mem['_records']]
    assert 'battle_summon_menu_adopted' in decisions and 'battle_summon_card_scroll' in decisions
    assert [a['buttons'] for a in actions if a['type'] == 'pad'][0] == ['down']


@pytest.mark.parametrize('kwargs', [{'chart': '0'}, {'ally': ('ブリオッシュ', 600)}, {'ally': ('あけまつ', 81)}])
def test_nothing_is_opened_on_a_monster_or_a_misread(monkeypatch, kwargs):
    mem, _ = meet(monkeypatch, **kwargs)
    assert not mem.get('battle')
