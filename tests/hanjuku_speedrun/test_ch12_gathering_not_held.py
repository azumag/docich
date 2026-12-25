"""第12話の集結は、行軍中の将軍がいても待たない。

g1841 2026-12-25 21:29-21:46: ボス出撃は拠点への集結を待ち、集結の移動は行軍中の2名を
待っていた。本城には20名が残り、誰も出なかった。
"""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart


@pytest.fixture
def mem(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'marches', lambda _mem: {'マサラ': {'target': 'アトランテ'}})
    monkeypatch.setattr(rta_chart, 'param',
                        lambda _mem, name, default=None: True if name == 'hold_moves' else default)
    return {'chapter': 12, 'boss_staging': {'chapter': 12, 'phase': 'gathering'}}


def _move(target, **extra):
    return {'step': 'x', 'purpose': 'move', 'source': 'アルマムーン', 'target': target, **extra}


@pytest.mark.parametrize('phase', ['gathering', 'ready'])
@pytest.mark.parametrize('extra', [{}, {'hero_escort_move': True}, {'hero_hub_move': True}])
def test_moves_to_the_staging_castle_go_while_others_march(mem, phase, extra):
    mem['boss_staging']['phase'] = phase
    assert rta_chart.hands_off(mem, _move('ヘリオポリス', **extra)) is False


def test_a_move_back_home_still_waits(mem):
    assert rta_chart.hands_off(mem, _move('アルマムーン', source='ディランダ')) is True


@pytest.mark.parametrize('phase', ['idle', 'abandoned'])
def test_before_the_boss_only_the_walk_to_the_hub_goes(mem, phase):
    """オーナー 2026-12-25: ヘリオポリスを取れたら移動する。"""
    mem['boss_staging']['phase'] = phase
    assert rta_chart.hands_off(mem, _move('ヘリオポリス')) is False
    assert rta_chart.hands_off(mem, _move('ワフェルダ')) is True


def test_other_chapters_still_wait(mem):
    mem.update(chapter=8, boss_staging={})
    assert rta_chart.hands_off(mem, _move('ヘリオポリス')) is True
