"""The speedrun narrator tells the flow of the run, not every battle (owner 2026-12-24)."""
import json
from pathlib import Path
import tomllib

import pytest

from docich.game_switch import atomic_write_json
from docich.hanjuku_speedrun import hanjuku_scene as scene, hanjuku_scene_flow as flow, hanjuku_scene_tactics as more
from docich.hanjuku_speedrun import hanjuku_scene_details as details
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
    assert flow.points(memory, state, 10)[1] == ['mash']        # the newest use first
    memory['told'] = {'mash': 10}
    assert flow.points(memory, state, 10 + flow.TACTIC_GAP_S - 1)[1] == []
    assert flow.points(memory, state, 10 + flow.TACTIC_GAP_S)[1] == ['camp']
    memory['tactics'] = ['camp']
    memory['told']['camp'] = 10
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


def test_a_tactic_seen_while_another_is_told_waits_for_its_turn():
    memory = {**flow._fresh(6, 0), 'tactics': ['camp', 'mash']}
    asked = flow.ask(memory, 1, 5, ['mash'])
    assert asked['tactics'] == ['camp']
    told = flow.settle(asked, {'last_request_seq': 1, 'status': 'deliver_enqueued'}, 6)
    assert told['tactics'] == ['camp'] and 'mash' in told['told']


def test_every_trigger_is_a_decision_the_bot_writes_and_every_tactic_can_be_shown():
    source = '\n'.join(path.read_text() for path in (ROOT / 'src/docich/hanjuku_speedrun/hanjuku').rglob('*.py'))
    assert [kind for kind in (*flow.TRIGGERS, *more.TRIGGERS) if f"'{kind}'" not in source] == []
    module = Path(more.__file__).read_text()
    named = set(more.TRIGGERS.values()) | set(more.CARD_KEYS.values())
    assert [key for key in more.TACTICS if key not in named
            and not key.startswith(('chapter_', 'boss_', 'monster_', 'egg_', 'skill_'))
            and f"append('{key}'" not in module and f"'{key}' if" not in module] == []
    assert len(set(flow.TACTICS.values())) == len(flow.TACTICS) >= 150


@pytest.mark.parametrize('record, policy, key', [
    ({'decision': 'battle_card_selected', 'card': 'ハリケーン'}, {}, 'card_ハリケーン'),
    ({'decision': 'order_launched', 'general': 'レモン', 'target': 'ジュアム'}, {}, 'chapter_10'),
    ({'decision': 'order_launched', 'general': 'どうし', 'target': 'ジュアム'}, {}, 'hero_sortie'),
    ({'decision': 'boss_battle_seeded'}, {}, 'boss_10'),
    ({'decision': 'order_start', 'reason': '暫定: 主人公をタタールへ移して将軍募集の拠点にする'}, {}, 'hub'),
    ({'decision': 'rta_chart', 'observed_metric': {'rules': ['10-boss-wait']}}, {}, 'boss_wait'),
    ({'decision': 'battle_enemy_transform_observed', 'enemy': 'ダークエルフ'}, {}, 'monster_ダークエルフ'),
    ({'decision': 'battle_egg_plan', 'observed_metric': {'ally_profile': {'egg_type': 'エラベル'}}}, {}, 'egg_エラベル'),
    ({'decision': 'battle_melee', 'reason': '連打せずに削り合う'}, {'battle': {'side': 'defense'}}, 'defense_idle'),
    ({'decision': 'castle_lost_observed', 'castle': 'ファルゲ'}, {'rta_boss_open': 10}, 'boss_latch'),
    ({'decision': 'monster_menu_choice', 'reason': '召喚獣の技メニューで「ハルマゲドン」を選択: 自爆'}, {},
     'skill_self_destruct'),
    ({'decision': 'monster_menu_choice', 'reason': '召喚獣の技メニューで「オギャー」を選択: 実効ダメージが15対30'}, {},
     'skill_table')])
def test_a_record_shows_its_tactic(record, policy, key):
    policy = {'chapter': 10, **policy}
    shown = flow.advance(flow._fresh(10, 0), {'policy': policy}, [record], 5)['tactics']
    assert key in shown
    if key == 'boss_latch':
        assert 'all_castles' not in shown


def test_every_explanation_can_be_spoken():
    assert len(flow.TACTICS) >= 900
    assert [text for text in flow.TACTICS.values() if not flow.text_valid(text, {'points': [text]}, low=5)] == []


@pytest.mark.parametrize('record, policy, keys', [
    ({'decision': 'order_launched', 'general': 'レモン', 'target': 'ジュアム'}, {},
     {f"gen:{details.GENERALS['レモン']}"}),
    ({'decision': 'order_launched', 'general': 'レモン', 'target': 'コッカーニュ'}, {}, {'road:10:2'}),
    ({'decision': 'battle_start', 'side': 'attack', 'ally': 'レモン', 'enemy': 'ヘスティア',
      'observed_metric': {'ally_hp': 60, 'enemy_hp': 58, 'enemy_soldiers': 6}}, {},
     {f"foe:{details.GENERALS['ヘスティア']}", 'now:near_even', 'now:soldiers_full'}),
    ({'decision': 'sortie_confirm', 'observed_metric': ['クースカン', 'ファバード', 'ブラッキー']}, {},
     {'now:cards_three', 'pair:2-13'}),
    ({'decision': 'buy', 'card': 'ファバード'}, {}, {f"buy:{details.CARDS['ファバード']}"}),
    ({'decision': 'garrison_seen', 'observed_metric': ['レモン']}, {}, {'now:thin'}),
    ({'decision': 'month_seen', 'month': '12-10', 'gold': 3402}, {}, {'now:rich'})])
def test_a_record_shows_its_details(record, policy, keys):
    assert keys <= set(details.shown(record, 10, policy))


def test_a_move_between_our_castles_is_no_attack_and_a_defender_does_not_show_his_habit():
    move = {'decision': 'order_launched', 'general': 'レモン', 'target': 'コッカーニュ'}
    assert details.shown(move, 10, {'captured': ['コッカーニュ']}) == [f"gen:{details.GENERALS['レモン']}"]
    start = {'decision': 'battle_start', 'side': 'defense', 'ally': 'レモン', 'enemy': 'ヘスティア'}
    assert f"foe:{details.GENERALS['ヘスティア']}" not in details.shown(start, 10, {})


def test_groups_take_turns_and_what_an_earlier_lap_told_comes_last():
    state, gap = {'policy': {'chapter': 6}}, flow.TACTIC_GAP_S
    memory = {**flow._fresh(6, 0), 'tactics': ['camp', 'gen:1', 'gen:2'], 'told': {'gen:3': 1}}
    assert flow.points(memory, state, 1 + gap)[1] == ['camp']
    memory['earlier'] = ['camp']
    assert flow.points(memory, state, 1 + gap)[1] == ['gen:2']
    lap = flow.advance({**memory, 'told': {'gen:2': 5}}, {'policy': {'chapter': 1}}, [], 20)
    assert lap['told'] == {} and lap['earlier'] == ['camp', 'gen:2']


def test_the_memory_of_a_long_run_stays_well_under_the_scene_file_limit():
    memory = flow._fresh(6, 0)
    for key in flow.TACTICS:
        flow._tactic(memory, key)
    assert len(memory['tactics']) == flow.WAITING
    # Twelve hours at one explanation per gap, after two earlier laps.
    memory['told'] = {key: 1798175215.59 for key in list(flow.TACTICS)[:36]}
    memory['earlier'] = sorted(flow.TACTICS, key=len)[-flow.EARLIER:]
    assert len(json.dumps(memory, ensure_ascii=False).encode()) < 16384
