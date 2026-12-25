"""The speedrun spends no turn on ミカンをおす: it never did damage (2026-12-25)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_scene_tactics
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.judgment.omedetori import omedetori_assessment

ALLY = SimpleNamespace(name='おめでとり', hp=1000, side='ally')
KING = SimpleNamespace(name='キングエッグマン', hp=999, side='enemy')


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(menus, '_record', lambda *args, **kw: None)


def test_the_first_turn_moves_to_the_blast(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})
    state = {'battle': {'ally': 'アクアビット', 'enemy': 'マルガリータ'}}

    def view(cursor):
        return SimpleNamespace(egg_rows=[ALLY, KING], menu_cursor=cursor, menu_rows=[
            SimpleNamespace(known=s, y=160 + 16 * i)
            for i, s in enumerate(['ミカンをおす', 'あたためる', 'たまごに もどれ'])])

    assert menus.monster_menu_step(view(160), state) == [menus.pad('down')]
    assert state['monster_menu_choice'] == 'skill2'
    assert menus.monster_menu_step(view(176), state) == [menus.pad('a')]


def test_the_blast_needs_no_battle_record():
    assert omedetori_assessment({}, ALLY, KING)['action'] == 'skill2'


@pytest.mark.parametrize('text, pressed', [
    ('エッグモンスター おめでとり たんじょう!', False),
    ('エッグモンスター おめ', False),
    ('エッグモンスター ローラーキラー たんじょう!', True),
])
def test_his_entrance_page_gets_no_press(text, pressed):
    screen = SimpleNamespace(kind='text', text=text)
    assert menus._summon_fast_forward_text(screen, 'text:エッグモン', f'text:{text}') is pressed


def test_the_normal_game_keeps_its_one_mikan(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    state = {'battle': {'ally': 'アクアビット', 'enemy': 'マルガリータ'}}
    assert omedetori_assessment(state, ALLY, KING)['action'] == 'skill1'


def test_the_recap_tells_why():
    assert 'egg_おそなえ' in hanjuku_scene_tactics.TACTICS
