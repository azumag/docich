"""Speech must not turn intended inputs into completed game outcomes."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_commentary as commentary, hanjuku_narration as narration
from docich.game_switch import atomic_write_json


@pytest.mark.parametrize('record', [
    {'decision':'buy','card':'クースカン','qty':2},
    {'decision':'prompt','strategy_variant':'accept_duel'},
    {'decision':'battle_card','card':'クースカン','enemy':'クイーン','enemy_hp':60},
])
def test_intentions_do_not_claim_completion(record):
    text = commentary.compose(record)[1]
    assert commentary.evidence_kind(record) == 'plan'
    assert '予定' in text
    assert '買いました' not in text and '受けた。' not in text


def test_battle_win_does_not_claim_castle_ownership():
    record = {'decision':'battle_result','outcome':'win','ally':'どうし',
              'enemy':'クイーン','castle':'ボス','side':'attack'}
    assert commentary.compose(record)[1] == 'どうし将軍がクイーンに勝ちました。'
    owned = {'decision':'castle_owned_observed','castle':'ジョンリギ'}
    assert '確認しました' in commentary.compose(owned)[1]
    assert owned['decision'] in commentary.SPOKEN
    assert commentary.evidence_kind(owned) == 'observation'


def test_okunote_risk_accepted_speaks_only_observed_values():
    observed = {'decision': 'battle_okunote_risk_accepted',
                'observed_metric': {'ally_hp': 12, 'safe_candidates': ['a', 'b']}}
    assert commentary.compose(observed)[1] == '味方HP12、安全候補2体を観測したため、おくのてを開きます。'
    unread = {'decision': 'battle_okunote_risk_accepted',
              'observed_metric': {'ally_hp': None, 'safe_candidates': ['a']}}
    assert commentary.compose(unread)[1] == '味方HPは読めず、安全候補1体を観測したため、おくのてを開きます。'


@pytest.mark.parametrize('plan,age,same,expected', [
    (True,0,True,'enqueued'), (True,6,True,'skipped:stale'),
    (True,0,False,'skipped:plan_superseded'),
    (False,6,False,'enqueued'),
])
def test_plan_age_and_current_decision_checked_before_enqueue(tmp_path, monkeypatch, plan, age, same, expected):
    identity = {'game':'hanjuku-hero','runtime_id':'g1-test','generation':1,'lease_id':'lease-1'}
    monkeypatch.setattr(narration.time, 'time', lambda:1000)
    monkeypatch.setattr('docich.agent.fence.read_canonical', lambda _: {'active':identity})
    monkeypatch.setattr('docich.agent.fence.shared_section', lambda _, fn, **kw: fn())
    atomic_write_json(tmp_path / 'hanjuku_run.json', identity)
    atomic_write_json(tmp_path / 'hanjuku_bot.json', {'decision_trace':{
        **identity, 'decision_id':'current' if same else 'newer'}})
    item = {**identity,'seq':1,'key':'test','text':'切り札を使う予定です。','at':1000-age,
            'decision_id':'current','evidence_kind':'plan' if plan else 'observation'}
    calls=[]
    narration._deliver(SimpleNamespace(state_dir=tmp_path),tmp_path,item,'',
                       lambda *args, **kw:calls.append(kw),20)
    result=json.loads((tmp_path/'hanjuku_narration.jsonl').read_text())
    assert result['status'] == expected
    assert bool(calls) == (expected == 'enqueued')
    if calls:
        assert calls[0]['runtime_fence']['expires_at'] == item['at']+(5 if plan else 20)


def test_writer_keeps_plan_identity_without_emitting_fixed_speech(tmp_path, monkeypatch):
    import importlib.util
    path = Path(__file__).resolve().parents[1] / 'brains/hanjuku/bot.py'
    spec = importlib.util.spec_from_file_location('commentary_writer_evidence', path)
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)
    monkeypatch.setattr('docich.hanjuku_scene.observe', lambda *args: None)
    identity = {'game':'hanjuku-hero','runtime_id':'g1-test','generation':1,'lease_id':'lease-1'}
    state = {'step':3,'screen_kind':'battle'}
    writer.persist(tmp_path,state,[{'decision':'battle_card','card':'クースカン',
                                  'enemy':'クイーン','enemy_hp':60}],
                   {'hanjuku':identity},actions=[],frame_sha256='a'*64)
    item = json.loads((tmp_path/'hanjuku_decisions.jsonl').read_text().splitlines()[-1])
    assert item['decision'] == 'battle_card'
    assert item['decision_id'] == state['decision_trace']['decision_id']
    assert not (tmp_path/'hanjuku_commentary.jsonl').exists()


def test_a_read_only_roster_probe_is_not_spoken_as_a_sortie_plan():
    # Owner 2026-11-08: a castle recorded with one general must not produce a
    # spoken "出撃準備の予定" when the order only reads its list.
    record = {'decision': 'order_start', 'chart_step': 'A:x:M1',
              'general': 'しょうぐん', 'source': 'メガパタ',
              'target': 'アルマムーン', 'cards': [], 'roster_probe': True}
    text = commentary.compose(record)[1]
    assert '出撃' not in text
    assert '一覧' in text and 'メガパタ' in text


def test_plan_summary_names_a_probe_as_a_list_check():
    record = {'decision': 'chart_adjust_applied',
              'order_digest': [
                  {'general': 'しょうぐん', 'source': 'メガパタ',
                   'target': 'アルマムーン', 'roster_probe': True},
                  {'general': 'ピオーネ', 'source': 'イーピヨル',
                   'target': 'ドンダム', 'roster_probe': False}]}
    text = commentary.compose(record)[1]
    assert 'しょうぐん→' not in text
    assert 'メガパタの一覧確認' in text and 'ピオーネ→ドンダム' in text


def _write_recap_decisions(runtime_dir, rows):
    with (runtime_dir / 'hanjuku_decisions.jsonl').open('w', encoding='utf-8') as stream:
        for row in rows:
            stream.write(json.dumps({'event': 'decision', **row}, ensure_ascii=False) + '\n')


def test_game_over_recap_prefers_the_final_chapters_terminal_hero_loss(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'castle_lost_observed', 'castle': 'ココット', 'chapter': 1, 'at': 1000},
        {'decision': 'chapter_seen', 'chapter': 2, 'at': 1500},
        {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'どうし',
         'enemy': 'クイーン', 'at': 2000},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert 'どうし将軍がクイーンとの戦闘に敗れた' in text
    assert '直接の敗因' in text
    assert 'ココット城' not in text


def test_game_over_recap_uses_an_unresolved_terminal_hero_battle_without_inventing_defeat(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'castle_lost_observed', 'castle': 'ココット', 'chapter': 1, 'at': 1000},
        {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'ピオーネ',
         'enemy': 'ベネット', 'chapter': 1, 'at': 1100},
        {'decision': 'battle_start', 'ally': 'どうし', 'enemy': 'クイーン',
         'chapter': 2, 'at': 2000},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert 'どうし将軍とクイーンの戦闘開始' in text
    assert '敗北と断定はできません' in text
    assert 'ピオーネ' not in text
    assert 'ベネット' not in text
    assert 'ココット城' not in text


def test_game_over_recap_uses_terminal_screen_battle_evidence_without_inventing_defeat(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'ピオーネ',
         'enemy': 'ベネット', 'chapter': 1, 'at': 1100},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 2000},
    ])
    (tmp_path / 'hanjuku_bot.json').write_text(json.dumps({'policy': {
        'battle': {'ally': 'どうし', 'enemy': 'クイーン'},
    }}, ensure_ascii=False), encoding='utf-8')
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '終了直前の画面状態' in text
    assert '味方「どうし」' in text and '敵「クイーン」' in text
    assert '勝敗は未確認' in text
    assert 'ピオーネ' not in text and 'ベネット' not in text


def test_game_over_recap_does_not_call_a_recovered_castle_the_defeat_cause(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'castle_lost_observed', 'castle': 'ココット', 'chapter': 2, 'at': 1700},
        {'decision': 'castle_owned_observed', 'castle': 'ココット', 'chapter': 2, 'at': 1800},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 1900},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '終了直前の直接の敗因はこの記録からは特定できません' in text
    assert '奪回' not in text
    assert 'ココット城の失陥' not in text
    assert '反省点' not in text


def test_game_over_recap_ignores_terminal_evidence_outside_the_recent_window(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'どうし',
         'enemy': 'クイーン', 'chapter': 2, 'at': 1600},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 2000},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '終了直前の直接の敗因はこの記録からは特定できません' in text
    assert 'クイーン' not in text


def test_game_over_recap_prefers_terminal_screen_battle_over_a_castle_loss(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'castle_lost_observed', 'castle': 'ココット', 'chapter': 2, 'at': 1900},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 1950},
    ])
    (tmp_path / 'hanjuku_bot.json').write_text(json.dumps({'policy': {
        'battle': {'ally': 'どうし', 'enemy': 'クイーン'},
    }}, ensure_ascii=False), encoding='utf-8')
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '終了直前の画面状態' in text
    assert 'ココット城を喪失' not in text


def test_game_over_recap_does_not_use_a_defense_that_already_has_a_result(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'defense_observed', 'castle': 'ココット', 'chapter': 2, 'at': 1900},
        {'decision': 'battle_result', 'outcome': 'win', 'ally': 'どうし',
         'enemy': 'クイーン', 'chapter': 2, 'at': 1910},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 1950},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '攻め込まれたことが記録され' not in text
    assert '終了直前の直接の敗因はこの記録からは特定できません' in text


def test_game_over_recap_uses_the_custom_hero_name_from_bot_memory(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'アレク',
         'enemy': 'クイーン', 'chapter': 2, 'at': 2000},
    ])
    (tmp_path / 'hanjuku_bot.json').write_text(json.dumps({'policy': {
        'name': {'done': True, 'typed': 'アレク'},
    }}, ensure_ascii=False), encoding='utf-8')
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert 'アレク将軍がクイーンとの戦闘に敗れた' in text
    assert '主人公戦の敗北が今回の直接の敗因です' in text


def test_game_over_recap_keeps_chapterless_rows_ordered_inside_the_terminal_window(tmp_path):
    _write_recap_decisions(tmp_path, [
        {'decision': 'chapter_seen', 'chapter': 2, 'at': 1800},
        {'decision': 'castle_lost_observed', 'castle': 'ココット'},
        {'decision': 'month_seen', 'month': '7-3', 'chapter': 2, 'at': 1950},
    ])
    text = commentary.recap_body(tmp_path, {'terminal_reason': 'game_over'})
    assert '終了直前にココット城を喪失したことが確認されており' in text
