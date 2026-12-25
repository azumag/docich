"""The narrator and the stalemate clock follow the last boss's form (g1841 2026-12-25 23:45)."""
from docich.hanjuku_speedrun import hanjuku_scene_flow as flow, hanjuku_scene_story as story
from docich.hanjuku_speedrun.rta import stalemate


def test_the_goal_names_the_form_being_fought():
    text = '。'.join(flow._goal({'policy': {'chapter': 12, 'final_boss_form': {
        'form': 'ボイルド', 'hp': 650, 'tick': 5}}}))
    assert 'いまの相手はボイルドで、クーモン、スーモン、サナギボイルドはもう倒した' in text
    assert '最後に見えたボイルドのHPは650' in text
    assert '目標は、ボスのクーモン' not in text
    assert flow._boss('ボイルド', 12) and not flow._boss('ウッドボール', 12)


def test_before_the_first_look_the_first_form_is_the_goal():
    assert 'クーモンを倒すこと' in flow._goal({'policy': {'chapter': 12}})[0]


def test_wearing_the_form_down_is_progress():
    data = {'stages': 0, 'chapters': {}}
    mem = {'chapter': 12, 'final_boss_form': {'form': 'ボイルド', 'hp': 3141, 'tick': 5}}
    assert stalemate.advance(data, mem, []) == ['chapter', 'boss']
    assert stalemate.advance(data, mem, []) == []
    mem['final_boss_form']['hp'] = 650
    assert stalemate.advance(data, mem, []) == ['boss_hp']


def test_the_single_battle_story_names_it_too():
    fight = {'ally': 'ゼウス', 'enemy': 'ボイルド', 'ally_hp': 40, 'enemy_hp': 650}
    out = story.points([{'kind': 'battle_start'}],
                       {'policy': {'chapter': 12, 'final_boss_form': {'form': 'ボイルド', 'hp': 650}}},
                       {'opening': fight, 'results': []}, None)[0]
    assert 'ボイルド（この章のボス）' in out[0]
