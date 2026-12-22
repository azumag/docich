"""The half-hour recap tells the chapter's plot, not one isolated win.

Evidence: g1754 chapter 12, 2026-12-22.  The 14:15 recap said 拠点を守り切った
while three castles had fallen, and it had counted 6 of 13 battles.
"""
from __future__ import annotations

import json

import pytest

from docich import hanjuku_periodic as periodic, hanjuku_periodic_story as story_of
from test_hanjuku_periodic_commentary import (IDENTITY, RUN, _bot, _decision, _runtime,
                                              _write)

T0 = 1_797_900_000.0


def battle(at, outcome, ally, enemy, castle=None, side=None, ally_hp=50, enemy_hp=0):
    row = {'decision': 'battle_result', 'outcome': outcome, 'ally': ally, 'enemy': enemy,
           'observed_metric': {'ally_hp': ally_hp, 'enemy_hp': enemy_hp},
           'at': T0 + at, 'step': int(at), 'chapter': 12}
    if castle:
        row.update(castle=castle, side=side or 'defense')
    return row


def lost(at, castle, **metric):
    return {'decision': 'castle_lost_observed', 'castle': castle, 'at': T0 + at,
            'step': int(at), 'chapter': 12, 'observed_metric': metric}


def owned(at, castle):
    return {'decision': 'castle_owned_observed', 'castle': castle, 'at': T0 + at,
            'step': int(at), 'chapter': 12}


#: アファニア: held, lost on the panel without a castle name, retaken, held at 3 HP.
WAR = [
    battle(100, 'win', 'リディア', 'ライム', 'アファニア'),
    battle(200, 'win', 'リディア', 'セルリアク', 'アファニア'),
    battle(300, 'loss', 'リディア', 'フェットチーネ', ally_hp=0, enemy_hp=67),
    lost(350, 'アファニア'),
    battle(900, 'win', 'マフィン', 'サムソー', 'アファニア', 'attack', ally_hp=15),
    battle(1200, 'win', 'マフィン', 'マリボー', 'アファニア', ally_hp=3),
]
POLICY = {'chapter': 12, 'boss_staging': {'chapter': 12, 'phase': 'ready'}}


def build(rows, start=0, end=1800, ours=('アファニア', 'ヘリオポリス'), theirs=('ファンゴル',)):
    return story_of.build(rows, POLICY, 12, T0 + start, T0 + end, periodic._name,
                          owned=ours, enemy=theirs)


def test_a_castle_thread_is_told_in_order_with_the_general_who_lost_it():
    story = build(WAR)
    thread = story['threads'][0]
    assert thread == {'castle': 'アファニア', 'fall_count': 1, 'now': '味方の城', 'flow': [
        'リディアがアファニアを2回続けて守った（最後の相手はセルリアク）',
        'リディアがフェットチーネに敗れ、アファニアが陥落',
        'マフィンがサムソーに勝ってアファニアを奪還',
        'マフィンがマリボーからアファニアを守った。終了時の体力はわずか3']}
    assert story['_counts'] == {'captures': ['アファニア'], 'falls': ['アファニア']}


def test_plan_names_the_boss_and_the_staging_castle():
    plan = '\n'.join(build(WAR)['plan'])
    assert '第12話（最終話）' in plan and 'クーモン' in plan and 'ヘリオポリス' in plan


def test_an_unrecovered_fall_outranks_a_later_defence_elsewhere():
    rows = [*WAR[:4], battle(500, 'win', 'マスカット', 'ブラウニー', 'ディランダ')]
    story = build(rows, ours=('ディランダ',), theirs=('アファニア',))
    assert story['headline'] == 'リディアがフェットチーネに敗れ、アファニアが陥落'
    assert story_of.focus(story)['feature'] == '城の陥落'
    assert build(WAR)['headline'] == 'マフィンがサムソーに勝ってアファニアを奪還'


def test_a_misread_loss_without_an_assault_is_not_a_fall():
    rows = [WAR[0], lost(400, 'アファニア'), owned(500, 'アファニア')]
    assert build(rows)['_counts'] == {'captures': [], 'falls': []}
    # The current ownership settles it even before the correction is logged.
    assert build(rows[:2])['_counts']['falls'] == []
    assert build(rows[:2], ours=(), theirs=('アファニア',))['_counts']['falls'] == ['アファニア']


def test_a_gate_win_is_a_capture_only_once_the_castle_is_ours():
    gate = [battle(100, 'win', 'アポロン', 'エシャロット', 'ファンゴル', 'attack')]
    assert build(gate)['_counts']['captures'] == []
    assert build(gate, ours=('ファンゴル',), theirs=())['_counts']['captures'] == ['ファンゴル']
    both = [*gate, battle(160, 'win', 'アポロン', 'マラスキーノ', 'ファンゴル', 'attack'),
            owned(200, 'ファンゴル')]
    assert build(both, ours=('ファンゴル',), theirs=())['_counts']['captures'] == ['ファンゴル']


def test_boss_entry_without_a_result_never_claims_one():
    rows = [{'decision': 'boss_battle_seeded', 'at': T0 + 10, 'step': 1, 'chapter': 12,
             'observed_metric': {'general': 'タルタル', 'castle': 'ボス'}}]
    story = build(rows)
    assert '勝敗の記録なし' in story['headline']
    assert not [fact for fact in story['_facts'] if fact['kind'] == 'battle_result']


def test_other_chapters_are_not_mixed_in():
    assert 'threads' not in build([{**row, 'chapter': 11} for row in WAR])


@pytest.fixture
def war(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime / 'hanjuku_run.json', RUN)
    bot = _bot(chapter=12, month='16-2', captured=['アファニア'], lost=[], battle=None, goals=[],
               castle_ownership={'アファニア': {'chapter': 12, 'owner': 'own'},
                                 'ファンゴル': {'chapter': 12, 'owner': 'enemy'}},
               boss_staging=POLICY['boss_staging'])
    _write(runtime / 'hanjuku_bot.json', bot)
    # More than 1 MiB of action plans follow the first battles, as in production.
    filler = [{'event': 'action_plan', 'at': T0 + 1201, 'text': 'x' * 1000}] * 1500
    _decision(runtime / 'hanjuku_decisions.jsonl', *WAR, *filler)
    state = periodic._state(runtime, IDENTITY)
    state['last_delivered_at'] = T0
    return periodic.situation(runtime, RUN, state, T0 + 1700)


def test_the_whole_window_is_counted_behind_a_long_action_log(war):
    assert (war['window']['wins'], war['window']['losses']) == (4, 1)
    assert war['macro']['captures'] == 1 and war['macro']['castle_losses'] == 1
    assert war['focus']['castle'] == 'アファニア'
    assert 'story_facts' not in periodic.build_prompt(war)
    json.dumps(war)


def test_a_retold_chain_is_grounded_and_a_false_one_is_not(war):
    facts = periodic.flatten(war)
    told = ('マフィンがサムソーに勝って、アファニアを奪還しました。'
            '2回続けて守っていたリディアがフェットチーネに敗れ、アファニアが陥落した直後のことです。'
            '第12話の最終目標はクーモンの待つ城で、ヘリオポリスの主力には寄り道が続いています。')
    assert periodic.valid_text(told, facts)
    assert not periodic.valid_text(told.replace('アファニアが陥落', 'ヘリオポリスが陥落'), facts)
    assert not periodic.valid_text(told.replace('リディアがフェットチーネに敗れ',
                                                'マフィンがフェットチーネに敗れ'), facts)


def test_the_repeated_mould_is_rejected():
    mould = ('司令部は攻勢を急がず、兵力を温存する意図がうかがえます。'
             '守りを固めました。次は補給が焦点です。')
    assert not periodic.style_ok(mould)


def test_natural_references_to_a_known_castle_are_accepted(war):
    facts = periodic.flatten(war)
    for text in ('一度失ったアファニアを、マフィンが奪還しました。',
                 'アファニアが陥落しました。この城は奪還にも成功しています。',
                 '取り返すべき城がまた増えました。奪い返した城もあります。',
                 'ほかの城は少人数で守り、将軍の奮闘が光ります。'):
        assert periodic.valid_text(text, facts), text
    for text in ('一度失ったヘリオポリスを、マフィンが奪還しました。',
                 'アファニアが陥落しました。ファンゴルは奪還にも成功しています。',
                 'アファニアが陥落しました。実はほかの城も陥落しました。',
                 'アファニアが陥落しました。別の城も奪還しました。',
                 'アファニアが陥落しました。残る城も陥落しました。',
                 'アファニアが陥落しました。もう一つの城も奪還しました。',
                 'おかざき城がまた増えました。'):
        assert not periodic.valid_text(text, facts), text


def test_a_macro_direction_is_checked_across_a_comma():
    facts = [{'kind': 'macro', 'castle_trend': 'lost', 'owned_castles_delta': -1,
              'gold_delta': 50, 'generals_delta': 1}]
    for text in ('占領城は、一気に増えました。', '軍資金は、減っています。', '将軍数は、減っています。'):
        assert not periodic._macro_claims_match(text, facts), text
    for text in ('城の数は減り、資金は増えました。', '城の数は減ったのに資金は増えました。',
                 '資金が増えたのに城の数は減りました。', 'ほかの城は少人数で守り、負担が増えました。'):
        assert periodic._macro_claims_match(text, facts), text


def test_a_late_ownership_read_does_not_count_the_capture_twice():
    rows = [battle(100, 'win', 'アポロン', 'エシャロット', 'ファンゴル', 'attack'),
            battle(200, 'win', 'アポロン', 'マラスキーノ', 'ファンゴル', 'attack'),
            owned(1500, 'ファンゴル')]
    assert build(rows, ours=('ファンゴル',), theirs=())['_counts']['captures'] == ['ファンゴル']


def test_a_defence_between_two_ownership_reads_is_not_a_second_capture():
    rows = [battle(100, 'win', 'アポロン', 'エシャロット', 'ファンゴル', 'attack'),
            battle(200, 'win', 'アポロン', 'マラスキーノ', 'ファンゴル', 'defense'),
            owned(1500, 'ファンゴル')]
    assert build(rows, ours=('ファンゴル',), theirs=())['_counts']['captures'] == ['ファンゴル']


def test_a_recorded_defence_loss_survives_a_stale_ownership():
    rows = [lost(400, 'アファニア', cause='defense_loss', ally='リディア', enemy='カシス')]
    story = build(rows)                     # ownership still says ours
    assert story['headline'] == 'リディアがカシスに敗れ、アファニアが陥落'


def test_every_form_of_the_final_boss_is_a_boss_fight():
    story = build([battle(100, 'win', 'アテナ', 'スーモン', ally_hp=40)])
    assert story['headline'] == 'ボス戦でアテナがスーモンに勝った'
