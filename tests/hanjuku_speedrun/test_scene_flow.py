"""The speedrun narrator tells the flow of the run, not every battle (owner 2026-12-24)."""
import json
from pathlib import Path
import tomllib

import pytest

from docich.game_switch import atomic_write_json
from docich.hanjuku_speedrun import hanjuku_scene as scene, hanjuku_scene_flow as flow
from docich.hanjuku_speedrun import hanjuku_scene_worker as worker

ROOT = Path(__file__).resolve().parents[2]
IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g1-abc123', 'generation': 1, 'lease_id': 'lease-1'}
CFG = scene.settings({'enabled': True, 'digest_s': 480, 'moment_gap_s': 240, 'max_age_s': 60})


class Run:
    def __init__(self, tmp_path, chapter=4):
        self.path = tmp_path / IDENTITY['runtime_id']
        self.path.mkdir()
        self.now, self.policy = 1000.0, {'chapter': chapter}

    def see(self, *records, after=1):
        self.now += after
        return scene.publish(self.path, {'policy': self.policy, 'screen_kind': 'map'}, list(records),
                             {'hanjuku': IDENTITY}, CFG, now=self.now)

    def spoken(self, seq):
        atomic_write_json(self.path / scene.WORKER_FILE,
                          {**IDENTITY, 'last_request_seq': seq, 'status': 'deliver_enqueued'})


@pytest.fixture
def run(tmp_path):
    return Run(tmp_path)


def fight(ally, enemy, before, left, outcome='unclassified', side='attack'):
    return ({'decision': 'battle_start', 'ally': ally, 'enemy': enemy,
             'observed_metric': {'ally_hp': 40, 'enemy_hp': before}},
            {'decision': 'battle_result', 'ally': ally, 'enemy': enemy, 'side': side, 'outcome': outcome,
             'observed_metric': {'ally_hp': 40, 'enemy_hp': left}})


def test_the_speedrun_config_turns_the_flow_on_and_the_default_keeps_single_battles():
    doc = tomllib.loads((ROOT / 'config/games/hanjuku-speedrun.toml').read_text())
    cfg = scene.settings(doc['hanjuku']['scene_commentary'])
    assert cfg['digest_s'] >= 300 and cfg['moment_gap_s'] >= 150
    assert scene.settings({'enabled': True})['digest_s'] == 0


def test_ordinary_battles_are_counted_and_told_once_per_digest(run):
    run.see()
    for _ in range(3):
        assert run.see(*fight('ゼウス', 'アテナ', 30, 0, 'win', 'defense'), after=60)['request'] is None
    value = run.see(after=400)
    request = value['request']
    assert request['facts'] == [{'id': 'f1', 'kind': 'flow', 'topic': 'digest'}]
    assert '前の実況のあと、城を守る戦いは3戦して3勝' in request['points']
    assert sum(text.startswith('作戦の解説') for text in request['points']) == 1
    assert worker.checked_request(value) is request or worker.checked_request(value) == request
    run.spoken(request['seq'])
    assert run.see(after=30)['flow']['counts'] == {}
    assert run.see(after=60)['request'] is None


def test_an_unspoken_digest_keeps_its_news_and_is_asked_again(run):
    run.see()
    run.see(*fight('ゼウス', 'アテナ', 30, 0, 'win', 'defense'))
    first = run.see(after=600)['request']
    assert run.see(after=65)['request'] is None
    again = run.see(after=60)['request']
    assert again['seq'] == first['seq'] + 1 and again['points'] == first['points']


def test_a_boss_is_a_serial_and_its_fall_does_not_wait(run):
    run.see()
    assert run.see(*fight('ポワソン', 'フォーリシア', 249, 217))['request'] is None     # too soon
    assert run.see(*fight('ガルバンゾー', 'フォーリシア', 217, 49))['request'] is None
    request = run.see(*fight('ヘーゼル', 'フォーリシア', 49, 0, 'win'))['request']
    assert request['facts'][0]['topic'] == 'moment'
    assert request['points'][1:4] == [
        'ポワソンが四季王のフォーリシアに挑み、相手のHPを249から217まで削った',
        'ガルバンゾーが四季王のフォーリシアに挑み、相手のHPを217から49まで削った',
        'ヘーゼルが四季王のフォーリシアを倒した']
    assert any(flow.TACTICS['king_chip'] in text for text in request['points'])


def test_an_old_challenge_returns_only_with_a_sequel_and_with_its_real_damage(run):
    run.see()
    first = run.see(*fight('ポワソン', 'フォーリシア', 249, 249), after=300)['request']
    assert 'ポワソンが四季王のフォーリシアに挑み、最後に見えた相手のHPは249' in first['points']
    run.spoken(first['seq'])
    run.see(*fight('ゼウス', 'アテナ', 30, 0, 'win', 'defense'))
    quiet = run.see(after=600)['request']
    assert not any('フォーリシア' in text for text in quiet['points'])
    run.spoken(quiet['seq'])
    run.see()
    sequel = run.see(*fight('ガルバンゾー', 'フォーリシア', 217, 49), after=300)['request']
    assert sequel['points'][1:3] == [
        'ポワソンが四季王のフォーリシアに挑み、相手のHPを249から217まで削った',
        'ガルバンゾーが四季王のフォーリシアに挑み、相手のHPを217から49まで削った']


def test_a_tactic_is_explained_only_when_used_and_not_repeated(run):
    run.see()
    assert run.see(after=600)['request']['points'][-1].endswith(flow.TACTICS['hero_home'])
    run.spoken(1)
    run.see(after=5)
    # No news and no other tactic was used: silence.
    assert run.see(after=600)['request'] is None
    run.see({'decision': 'battle_angel_egg_restored'})
    assert run.see(after=flow.TACTIC_GAP_S)['request']['points'][-1].endswith(flow.TACTICS['angel'])


def test_every_tactic_fits_one_point():
    assert all(len('作戦の解説: ' + text) <= 120 for text in flow.TACTICS.values())
    assert set(flow.TRIGGERS.values()) <= set(flow.TACTICS)


GOOD = ('ポワソンが先に削ったフォーリシアを、ヘーゼルが倒しました！ 四季王の傷は次の挑戦まで残るので、'
        '弱い将軍から順に送って、強い将軍は仕留め役に残しているんです。')


@pytest.mark.parametrize('text,ok', [
    (GOOD, True),
    (GOOD.replace('ヘーゼル', 'ナポレオン'), False),                      # a name nobody read
    (GOOD.replace('先に', 'HP30まで'), False),                            # a number nobody read
    (GOOD.replace('先に', 'HP217まで'), True),
    (GOOD.replace('ヘーゼルが倒し', 'ヘーゼルが全滅させ'), False),
    ('短い一言です。', False),
])
def test_output_is_bound_to_the_points(run, text, ok):
    run.see()
    run.see(*fight('ポワソン', 'フォーリシア', 249, 217))
    snapshot = run.see(*fight('ヘーゼル', 'フォーリシア', 217, 0, 'win'))
    output = json.dumps({'text': text, 'fact_ids': ['f1']}, ensure_ascii=False)
    if ok:
        assert worker.parse_output(output, snapshot) == text
        # Real models numbered the points themselves (2026-12-24, 6 of 6).
        for ids in ({'fact_ids': ['f1', 'f2', 'f7']}, {}):
            assert worker.parse_output(json.dumps({'text': text, **ids}, ensure_ascii=False), snapshot) == text
        assert '作戦の解説' in worker.build_prompt(snapshot)
    else:
        with pytest.raises(worker.SceneError):
            worker.parse_output(output, snapshot)


def test_a_tactic_is_told_once_a_run_and_never_two_close_together():
    state = {'policy': {'chapter': 6}}
    memory = {**flow._fresh(6, 0), 'tactics': ['hero_home', 'camp', 'mash']}
    assert flow.points(memory, state, 10)[1] == ['camp']
    memory['told'] = {'camp': 10}
    assert flow.points(memory, state, 10 + flow.TACTIC_GAP_S - 1)[1] == []
    assert flow.points(memory, state, 10 + flow.TACTIC_GAP_S)[1] == ['mash']
    memory['tactics'] = ['camp']
    assert flow.points(memory, state, 10**9)[1] == []
    # The next chapter remembers, the next lap starts over.
    assert 'camp' in flow.advance(memory, {'policy': {'chapter': 7}}, [], 20)['told']
    assert flow.advance(memory, {'policy': {'chapter': 1}}, [], 20)['told'] == {}


@pytest.mark.parametrize('record, key', [
    ({'decision': 'battle_card_selected', 'card': 'クースカン'}, 'halve'),
    ({'decision': 'battle_melee', 'observed_metric': {'egg_push': {'risk': 'clash'}}}, 'push_line'),
    ({'decision': 'order_start', 'reason': 'チャート10-relay: レモンでトルストリアへ'}, 'gather'),
    ({'decision': 'castle_lost_observed', 'castle': 'ファルゲ'}, 'all_castles'),
    ({'decision': 'boss_battle_seeded'}, 'boss_chip'),
    ({'decision': 'battle_okunote_select'}, 'okunote')])
def test_new_tactics_need_their_own_evidence(record, key):
    state = {'policy': {'chapter': 10}}
    assert key in flow.advance(flow._fresh(10, 0), state, [record], 5)['tactics']
    assert key not in flow.advance(flow._fresh(10, 0), state, [{'decision': 'battle_melee'}], 5)['tactics']


def test_an_upset_is_not_the_news_of_every_recap():
    state, records = {'policy': {'chapter': 6}}, fight('ピオーネ', 'タピオカ', 99, 0, 'win', 'defense')
    fresh = flow._fresh(6, 0)
    assert flow.advance(fresh, state, records, 5000)['upset'] == ['ピオーネ', 'タピオカ']
    told = {**fresh, 'told': {'upset': 4000}}
    assert flow.advance(told, state, records, 5000)['upset'] is None
    assert flow.advance(told, state, records, 4000 + flow.UPSET_REST_S)['upset']
