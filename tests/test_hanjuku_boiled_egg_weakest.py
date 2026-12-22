"""Owner 2026-12-23: ボイルドには卵を使える将軍を弱い順に送る。主人公は出撃させない。

クーモンとスーモンは切り札で削るため、従来の弱い順（卵なしが先）のまま。
"""
from types import SimpleNamespace

import pytest

from docich import hanjuku_reference as reference
from docich.hanjuku.os_layer import boss_form
from docich.hanjuku.os_layer.world import NAME
from docich.hanjuku.state import egg_memory
from docich.hanjuku.strategy import final_boss, orders

BOSS = {'step': '12-B1', 'general': NAME, 'target': 'ボス', 'purpose': 'attack'}
NAMES = [NAME, 'キャラウェイ', 'タピオカ', 'バトウラ', 'ブカティーニ']


def memory(form=None):
    mem = {'chapter': 12, 'tick': 100, '_records': [], 'general_statuses': {'statuses': {
        'キャラウェイ': {'hp': 40, 'egg': None},
        'タピオカ': {'hp': 40, 'egg': 'カラフル', 'uses': 3},
        'バトウラ': {'hp': 60, 'egg': 'カラフル', 'uses': 3},
        'ブカティーニ': {'hp': 50, 'egg': 'カラフル', 'uses': 3, 'broken': True}}}}
    if form:
        final_boss.note(mem, boss_form.read(panel(form, 900)))
    return mem


def panel(name, hp, side='enemy'):
    return SimpleNamespace(egg_rows=[SimpleNamespace(name=name, hp=hp, side=side)], text='')


def message(text):
    return SimpleNamespace(egg_rows=[], text=text)


def keys(mem, names):
    return orders._sortie_ordered(mem, names, weakest_first=True)


@pytest.mark.parametrize('form', [None, 'クーモン', 'スーモン'])
def test_earlier_forms_keep_the_plain_weak_first_order(form):
    ordered = keys(memory(form), NAMES[1:])
    assert ordered[:2] in (['キャラウェイ', 'ブカティーニ'], ['ブカティーニ', 'キャラウェイ'])


@pytest.mark.parametrize('form', ['サナギボイルド', 'ボイルド'])
def test_boiled_gets_usable_eggs_first_and_weakest_among_them(form):
    ordered = orders._order_hero_alternatives(BOSS, memory(form), NAMES)
    current = {'タピオカ': 40, 'バトウラ': 60}
    eggs = sorted(current, key=lambda g: current[g] * reference.general_strength(g)[1])
    assert ordered[:2] == eggs
    assert set(ordered[2:]) == {'キャラウェイ', 'ブカティーニ'}
    assert NAME not in ordered


def test_the_hero_alone_is_never_offered_against_boiled():
    assert orders._order_hero_alternatives(BOSS, memory('ボイルド'), [NAME]) == []
    assert not orders.hero_attack_sortie_allowed(BOSS, memory('ボイルド'))


def test_a_general_at_zero_hp_is_not_an_egg_user():
    mem = memory('ボイルド')
    mem['general_statuses']['statuses']['タピオカ']['hp'] = 0
    assert keys(mem, NAMES[1:])[0] == 'バトウラ'


def test_an_egg_broken_in_battle_outranks_the_older_status_row():
    mem = memory('ボイルド')
    egg_memory.observe(mem, 'タピオカ', present=False, broken=True,
                       source=egg_memory.BATTLE_BROKEN)
    assert keys(mem, NAMES[1:])[0] == 'バトウラ'


def test_other_sorties_are_unchanged_by_the_stage():
    assert (orders._sortie_ordered(memory('ボイルド'), NAMES[1:])
            == orders._sortie_ordered(memory(), NAMES[1:]))


def test_the_form_only_moves_forward_and_ignores_summons():
    mem = memory('クーモン')
    mem['boss_no_damage'] = ['タピオカ']
    final_boss.note(mem, boss_form.read(panel('アマゾン', 324)))
    assert mem['final_boss_form']['form'] == 'クーモン'
    final_boss.note(mem, boss_form.read(message('ボスモンスター\u3000サナギボイルド\u3000しゅつげん!')))
    assert mem['final_boss_form']['form'] == 'サナギボイルド'
    assert 'boss_no_damage' not in mem
    final_boss.note(mem, boss_form.read(message('ボスモンスター ボイルド しゅつげん!')))
    final_boss.note(mem, boss_form.read(panel('ボイルド', 1455)))
    assert mem['final_boss_form'] == {'form': 'ボイルド', 'hp': 1455, 'tick': 100}
    final_boss.note(mem, boss_form.read(panel('スーモン', 469)))
    assert mem['final_boss_form']['form'] == 'ボイルド'
    assert final_boss.egg_first(mem)
    seen = [r['enemy'] for r in mem['_records'] if r['decision'] == 'final_boss_form_seen']
    assert seen == ['クーモン', 'サナギボイルド', 'ボイルド']


def test_only_the_final_chapter_and_the_enemy_side_count():
    mem = {'chapter': 11, '_records': []}
    final_boss.note(mem, boss_form.read(panel('ボイルド', 900)))
    assert 'final_boss_form' not in mem
    mem = {'chapter': 12, '_records': []}
    final_boss.note(mem, boss_form.read(panel('ボイルド', 900, side='ally')))
    final_boss.note(mem, boss_form.read(message('ボイルド「な……なぜだああッ!?')))
    assert 'final_boss_form' not in mem and not final_boss.egg_first(mem)
