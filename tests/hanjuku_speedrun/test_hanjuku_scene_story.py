"""The narrator tells why a fight is worth watching, not both HP values (2026-12-24)."""
import json

import pytest

from docich.hanjuku_speedrun import hanjuku_scene as scene, hanjuku_scene_story as story
from docich.hanjuku_speedrun import hanjuku_scene_worker as worker
from docich.llm import providers

IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g1-abc123', 'generation': 1, 'lease_id': 'lease-1'}
CFG = scene.settings({'enabled': True})


@pytest.fixture
def tell(tmp_path):
    runtime = tmp_path / IDENTITY['runtime_id']
    runtime.mkdir()
    clock = [1000.0]

    def publish(record, battle=None, castles=None):
        clock[0] += 60
        state = {'screen_kind': 'battle', 'policy': {
            'chapter': 3, 'month': '2-6', 'battle': battle or {}, 'castle_ownership': castles or {}}}
        return scene.publish(runtime, state, [record], {'hanjuku': IDENTITY}, CFG, now=clock[0])
    return publish


def start(ally='ガルバンゾー', ally_hp=30, enemy='ミルフィーユ', enemy_hp=39, soldiers=6):
    return {'decision': 'battle_start', 'ally': ally, 'enemy': enemy, 'castle': 'イーピヨル',
            'observed_metric': {'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
                                'ally_soldiers': soldiers, 'enemy_soldiers': soldiers}}


def result(ally='ガルバンゾー', ally_hp=30, enemy='ミルフィーユ', enemy_hp=0, outcome='win'):
    return {'decision': 'battle_result', 'ally': ally, 'enemy': enemy, 'outcome': outcome,
            'castle': 'イーピヨル', 'side': 'attack',
            'observed_metric': {'ally_hp': ally_hp, 'enemy_hp': enemy_hp}}


def accepted(snapshot, text):
    try:
        return worker.parse_output(json.dumps({'text': text, 'fact_ids': ['f1']}, ensure_ascii=False), snapshot)
    except worker.SceneError:
        return None


def test_an_upset_is_told_with_its_odds_damage_and_streak(tell):
    tell(start(enemy='キッシュ', enemy_hp=26))
    tell(result(enemy='キッシュ'))
    tell(start(), battle={'side': 'attack'})
    snapshot = tell(result())
    points = snapshot['request']['points']
    assert 'イーピヨルへの攻城戦' in points
    assert 'ガルバンゾーはこの章で2連勝' in points
    assert 'ガルバンゾーは開戦時のHPを減らさずに終えた' in points
    assert '戦力の不利をひっくり返した' in points
    assert '開戦時の戦力: ガルバンゾーが大きく不利' in worker.build_prompt(snapshot)
    good = 'HP30のガルバンゾーがミルフィーユに勝ちました！ 大きく不利な一戦をひっくり返して、この章2連勝です。'
    assert accepted(snapshot, good) == good


@pytest.mark.parametrize('text', [
    'ミルフィーユがガルバンゾーに勝ちました！',
    'ガルバンゾーをミルフィーユが破りました！',
    'ガルバンゾーがミルフィーユに勝ちました。HP39のガルバンゾー、見事です。',
    'ガルバンゾーがミルフィーユに勝ちました。この章で5連勝です。',
    'ガルバンゾーが有利な一戦で、ミルフィーユに勝ちました。',
    'ガルバンゾーがミルフィーユに勝ち、イーピヨルを占領しました。',
])
def test_a_livelier_style_still_cannot_reverse_or_invent(tell, text):
    tell(start())
    assert accepted(tell(result()), text) is None


def test_an_opening_cannot_announce_a_winner(tell):
    snapshot = tell(start())
    assert accepted(snapshot, 'ガルバンゾーがミルフィーユに勝ちました！') is None
    assert accepted(snapshot, 'HP30のガルバンゾーが、HP39のミルフィーユに挑んでいます。戦力では大きく劣る相手です。')


@pytest.mark.parametrize('text,ok', [
    ('ガルバンゾーがミルフィーユに勝った。', False),
    ('コラダインの喪失が観測された。', False),
    ('戦闘終了時のガルバンゾーのHPは30でした。', False),
    ('ガルバンゾーが、傷を負わずに勝ちました！', True),
])
def test_the_report_style_goes_to_the_next_model(text, ok):
    assert story.lively(text) is ok


def test_castles_left_are_told_only_when_the_map_agrees(tell):
    lost = {'decision': 'castle_lost_observed', 'castle': 'メガパタ'}
    own = {'chapter': 3, 'owner': 'own'}
    enemy = {'chapter': 3, 'owner': 'enemy'}
    agreed = tell(lost, castles={'メガパタ': enemy, 'グリン': own, 'リグア': enemy})
    assert '残りの内訳は、味方の城が1城、敵の城が2城' in agreed['request']['points']
    late = tell({**lost, 'castle': 'グリン'}, castles={'メガパタ': enemy, 'グリン': own})
    assert not any('内訳' in text for text in late['request']['points'])


def test_a_receipt_neither_speaks_nor_cancels_a_battle(tell, tmp_path):
    receipt = {'decision': 'soldier_refill_receipt', 'resulting_event': 'paid',
               'observed_metric': {'qty': 20, 'soldiers_after': 70, 'basis': 'screen_total'}}
    alone = tell(receipt)
    assert not scene.start_worker(tmp_path, tmp_path, alone, CFG, popen=lambda *a, **k: pytest.fail())
    assert story.routine(alone['request']['facts'])


def test_a_slow_scene_does_not_silence_other_corners(tmp_path):
    env = worker._scene_env(tmp_path)
    assert env['DOCICH_LLM_FAILURE_BACKOFF_DIR'].startswith(str(tmp_path))
    assert env['AI_FAIL_STREAK_DIR'].startswith(str(tmp_path))
    assert 'CORNER:hanjuku-scene' in providers._LOW_REASONING_LABELS
