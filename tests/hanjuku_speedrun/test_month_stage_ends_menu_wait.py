"""The month's stage ends the wait for a castle menu (g2025 2027-01-01 09:32:01, v2563)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows.map import MENU_OPEN_GRACE_READS
from docich.hanjuku_speedrun.hanjuku.orchestrator import (
    boss_stage_page, field_find_notice, house_found_notice, month_stage_page)
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g-test', 'generation': 1, 'lease_id': 'month-stage'}


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _play(name, count, chapter=10):
    """Repeat one real frame while the castle menu is awaited."""
    state = {'policy': {'chapter': chapter, 'expect_menu': True, 'expect_menu_reads': 5,
                        'castle_verified': True}}
    frame, sent, seen = read_png(FRAMES / name).resized(), [], []
    for _ in range(count):
        actions, state = decide(frame, state, run_identity=IDENTITY)
        sent.append(actions)
        seen += [r['decision'] for r in state['_records']]
    return sent, seen, state['policy']


def test_the_real_month_dialogue_is_advanced_before_the_grace_runs_out():
    sent, seen, mem = _play('g2025-month-stage-after-battle-4.png', 3)
    assert any(a.get('buttons') == ['a'] for actions in sent for a in actions)
    assert 'menu_open_wait' not in seen and 'castle_menu_open_expired' not in seen
    assert 'expect_menu' not in mem and 'castle_verified' not in mem


@pytest.mark.parametrize('name', [
    'g2025-month-stage-after-battle-2.png',      # the curtain: nothing readable yet
    'g1874-castle-list-ch4.png',                 # the field's own list: dated with the chapter
    'g1190-ch4-castle-status-panel.png',         # a general's status: dated with the chapter
    'g2059-ch8-boss-castle-stage-opening.png',   # the boss castle's stage before anyone speaks
])
def test_other_frames_keep_the_bounded_wait(name):
    _, _, mem = _play(name, 3, chapter=4)
    assert mem.get('expect_menu') is True
    assert mem['expect_menu_reads'] == 8 < MENU_OPEN_GRACE_READS


def test_a_general_who_finds_the_house_ends_the_wait():
    """16:04:20-16:04:28: the notice of エシャロット was held until the limit."""
    sent, seen, mem = _play('g2025-house-found-over-castle-menu.png', 2, chapter=12)
    assert [[a['buttons'] for a in actions] for actions in sent] == [[['a']], [['a']]]
    assert seen == ['house_found_notice'] * 2
    assert 'expect_menu' not in mem and 'castle_verified' not in mem


def test_our_own_errand_to_the_house_still_checks_who_arrived():
    state = {'policy': {'chapter': 12, 'month': '9-3', 'gold': 1334, 'tick': 500,
                        'expect_menu': True, 'expect_menu_reads': 5,
                        'house': {'phase': 'travel', 'chapter': 12, 'age': 0, 'total': 0, 'general': 'ゼウス',
                                  'pending': [], 'seen': [], 'inspected': []}}}
    frame = read_png(FRAMES / 'g2025-house-found-over-castle-menu.png').resized()
    _, state = decide(frame, state)
    seen = [r['decision'] for r in state['_records']]
    assert 'house_found_notice' not in seen
    assert 'expect_menu' not in state['policy']
    assert any('派遣対象と異なる' in str(r.get('reason')) for r in state['_records'])


def test_a_general_who_finds_a_hot_spring_ends_the_wait():
    """g2059 2027-01-02 16:32:33-16:32:41: the same page was held until the limit."""
    sent, seen, mem = _play('g2059-hot-spring-found-over-castle-menu.png', 2, chapter=8)
    assert [[a['buttons'] for a in actions] for actions in sent] == [[['a']], [['a']]]
    assert seen == ['field_find_notice'] * 2
    assert 'expect_menu' not in mem and 'castle_verified' not in mem


def test_the_boss_castle_speaking_ends_the_wait():
    """g2059 2027-01-02 16:35:43: the lord's first page was waited on as an opening menu."""
    sent, seen, mem = _play('g2059-ch8-boss-castle-first-page.png', 3, chapter=8)
    assert any(a.get('buttons') == ['a'] for actions in sent for a in actions)
    assert 'menu_open_wait' not in seen and 'castle_menu_open_expired' not in seen
    assert 'expect_menu' not in mem and 'castle_verified' not in mem


def test_a_hot_spring_is_not_the_arrival_of_our_errand_to_the_house():
    state = {'policy': {'chapter': 12, 'month': '9-3', 'gold': 1334, 'tick': 500,
                        'house': {'phase': 'travel', 'chapter': 12, 'age': 0, 'total': 0, 'general': 'ゼウス',
                                  'pending': [], 'seen': [], 'inspected': []}}}
    frame = read_png(FRAMES / 'g2059-hot-spring-found-over-castle-menu.png').resized()
    actions, state = decide(frame, state)
    assert [a['buttons'] for a in actions] == [['a']]
    assert [r['decision'] for r in state['_records']] == ['field_find_notice']
    assert state['policy']['flow']['house']['phase'] == 'travel'


@pytest.mark.parametrize('text', ['エシャロットしょうぐんがあたし♥のいえを', 'ミルフィーユしょうぐんがおんせんを'])
def test_a_notice_still_being_written_is_waited_for(text):
    screen = SimpleNamespace(kind='text', hand=None, battle=None, text=text)
    assert not house_found_notice(screen) and not field_find_notice(screen)


def test_the_emergency_switch_keeps_the_old_wait(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    sent, _, mem = _play('g2025-month-stage-after-battle-4.png', 3)
    assert sent == [[], [], []]
    assert mem.get('expect_menu') is True


@pytest.mark.parametrize(('over', 'stage'), [
    ({}, True),
    ({'red_curtain_scene': False}, False),      # a field panel whose chapter digit was not read
    ({'header': {'chapter': 4, 'year': 47, 'month': 3, 'gold': 7089}}, False),
    ({'header': None}, False),
    ({'hand': (34, 41, 52, 54)}, False),
    ({'kind': 'month_menu'}, False),
])
def test_the_stage_needs_its_curtain_and_a_header_without_a_chapter(over, stage):
    screen = SimpleNamespace(**{'kind': 'text', 'hand': None, 'battle': None, 'text': '「おまたせしました!',
                                'red_curtain_scene': True,
                                'header': {'chapter': None, 'year': 7, 'month': 7, 'gold': 2578}, **over})
    assert month_stage_page(screen) is stage


@pytest.mark.parametrize('over', [
    {'red_curtain_scene': False},
    {'header': {'chapter': 8, 'year': 6, 'month': 7, 'gold': 602}},
    {'text': 'しゅつげきステータス'},
    {'hand': (34, 41, 52, 54)},
    {'battle': object()},
])
def test_the_boss_stage_needs_its_curtain_a_spoken_line_and_no_header(over):
    page = {'kind': 'text', 'hand': None, 'battle': None, 'text': '「ざんねんじゃったなここはわがが',
            'red_curtain_scene': True, 'header': None}
    assert boss_stage_page(SimpleNamespace(**page))
    assert not boss_stage_page(SimpleNamespace(**{**page, **over}))
