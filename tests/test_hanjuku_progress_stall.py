"""#5885 follow-up: 30分間の進捗ゼロを「実際に前進した証拠」だけで判定する。"""
import importlib.util
import io
import json
import os
import sys
from pathlib import Path

from docich.hanjuku import month_audit as audit

ROOT = Path(__file__).resolve().parents[1]
DIALOGUE = ROOT / 'tests' / 'fixtures' / 'hanjuku' / 'g1075-omedetori-kyuu-dialogue.png'
_DEFAULT_IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1-aaaaaa',
                     'generation': 1, 'lease_id': 'lease'}


def _after(playing=True, seen=True, identity=_DEFAULT_IDENTITY):
    after = {'playing': playing, 'gameplay_seen': seen, 'phase': 'field', 'bot_version': 'test'}
    if identity is not None:
        after['decision_trace'] = dict(identity)
    return after


def _mem(chapter=6, captured=('アルマムーン',), month='1-1', orders=None, step=None):
    mem = {'chapter': chapter, 'captured': list(captured), 'month': month}
    if orders is not None:
        mem['plan'] = {'orders': dict(orders)}
    if step is not None:
        mem['battle'] = {'step': step}
    return mem


def _sample(runtime, mem, *, now, playing=True, seen=True,
            identity=_DEFAULT_IDENTITY, run=None):
    return audit._progress_stall_observe(
        runtime, mem, _after(playing, seen, identity), now, None, run)


def _state(runtime):
    return json.loads(audit._progress_state_path(runtime).read_text(encoding='utf-8'))


def _runtime(tmp_path, runtime_id):
    directory = tmp_path / 'runtimes' / runtime_id
    directory.mkdir(parents=True)
    return directory


def _identity(runtime_id, generation):
    return {'game': 'hanjuku-hero', 'runtime_id': runtime_id,
            'generation': generation, 'lease_id': 'lease'}


def test_progress_key_uses_chapter_captured_and_chart_step():
    # 診断用のキーとしては残すが、進捗判定には使わない。
    assert audit._progress_key(_mem()) == [6, 1, None]


def test_thirty_minutes_of_play_without_progress_fires_once(tmp_path):
    mem = _mem()
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]          # 15 * 120s = 1800s


def test_a_captured_castle_resets_the_timer(tmp_path):
    mem = _mem()
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['captured'].append('タオ')
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    assert _state(tmp_path)['last_progress']['kind'] == 'castle'


def test_losing_and_retaking_a_castle_does_not_reset_the_timer(tmp_path):
    # 城を失って取り返すと len(captured) は増えるが、同じ名前は前進ではない。
    mem = _mem(captured=('アルマムーン', 'タオ'))
    _sample(tmp_path, mem, now=1000.0)
    fires = []
    for step in range(1, 20):
        if step == 5:
            mem['captured'] = ['アルマムーン']
        if step == 8:
            mem['captured'] = ['アルマムーン', 'タオ']
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]


def test_an_attack_side_battle_win_resets_the_timer(tmp_path):
    # g1546 ch9 2026-12-08: カラの攻城は複数の守備将軍を順に倒す必要があり、
    # 城の奪取前にも攻撃側の勝利自体が前進証拠だった。
    mem = _mem()
    mem['stats'] = {'attack_wins': 0}
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['stats']['attack_wins'] = 1
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    assert _state(tmp_path)['last_progress']['kind'] == 'attack_win'
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_total_wins_without_an_attack_win_do_not_reset_the_timer(tmp_path):
    mem = _mem()
    mem['stats'] = {'wins': 5, 'attack_wins': 0}
    fires = []
    for step in range(20):
        mem['stats']['wins'] += 1
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]


def test_retaking_the_home_castle_is_not_a_new_name(tmp_path):
    # 本城は最初から自軍で captured に載らない。奪還しても新しい名前ではない。
    mem = _mem(captured=())
    _sample(tmp_path, mem, now=1000.0)
    fires = []
    for step in range(1, 20):
        if step == 10:
            mem['captured'] = ['アルマムーン']
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]
    assert 'アルマムーン' in _state(tmp_path)['chapters']['6']['castles']


def test_chapter_advance_resets_the_timer_through_policy_cleared(tmp_path):
    # 章の前進は policy_cleared の増加で判定する（章 2 以降・証拠あり）。
    mem = _mem(chapter=3)
    mem['chapter_evidence'] = 'resume_source_boundary'
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['chapter'] = 4
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['cleared_max'] == 3
    assert state['chapter_max'] == 4
    # 章の前進と cleared 増加が同時なら cleared を優先する。
    assert state['last_progress']['kind'] == 'cleared'


def test_a_new_chapter_resets_even_without_cleared_evidence(tmp_path):
    mem = _mem(chapter=6)                          # policy_cleared は None
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['chapter'] = 7
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['chapter_max'] == 7
    assert state['last_progress']['kind'] == 'chapter'


def test_a_defeated_chapter_boss_resets_the_timer(tmp_path):
    # ボス撃破は城名・章番号より先に確定する章末の前進証拠である。
    mem = _mem(chapter=6)
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['boss_defeated'] = 6
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['last_progress']['kind'] == 'boss_defeated'
    progressed_at = state['last_progress']['at']
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert _state(tmp_path)['last_progress']['at'] == progressed_at  # 一度だけ数える
    assert not audit.load_incidents(tmp_path)


def test_a_measured_chapter_end_save_resets_the_timer(tmp_path):
    # 「セーブをしゅうりょうして…」は実画面で読んだ章末確認であり、
    # 次章番号の実測を待たなくても前進証拠である。
    mem = _mem(chapter=6)
    mem['tick'] = 100
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['chapter_end_save'] = {'chapter': 6, 'tick': 100}
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    assert _state(tmp_path)['last_progress']['kind'] == 'chapter_end_save'
    assert not audit.load_incidents(tmp_path)


def test_a_starter_party_chapter_transition_resets_the_timer(tmp_path):
    # docich#6775 / g1639 ch5: ボス撃破後の演奏会・先発隊選択は章を進める
    # 正常な forward work だったが、章番号の実測前に transition 完了だけが
    # 観測され、30分停滞として誤起票された。
    mem = _mem(chapter=5)
    mem['battle'] = {'enemy': 'だいまおう', 'ally': 'カシス', 'enemy_hp': 1, 'ally_hp': 20}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)       # 戦闘中は結果を待つ
    mem.pop('battle')
    mem['chapter_transition_pending'] = True
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120 + 2) is None
    state = _state(tmp_path)
    assert state['last_progress']['kind'] == 'chapter_transition'
    assert _sample(tmp_path, mem, now=1000.0 + 17 * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_unknown_cleared_is_baselined_when_it_becomes_readable(tmp_path):
    mem = _mem(chapter=2)                          # cleared はまだ None
    _sample(tmp_path, mem, now=1000.0)
    assert _state(tmp_path)['cleared_max'] is None   # 0 で埋めない
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['chapter_evidence'] = 'resume_source_boundary'   # 同じ章で初めて整数
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['cleared_max'] == 1
    assert 'last_progress' not in state            # 基準化だけでは前進にしない
    mem['chapter'] = 3                             # 2 > 1 で cleared 前進
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert _state(tmp_path)['last_progress']['kind'] == 'cleared'


def test_a_chapter_rewind_does_not_reset_the_timer(tmp_path):
    mem = _mem(chapter=3)
    mem['chapter_evidence'] = 'resume_source_boundary'
    _sample(tmp_path, mem, now=1000.0)
    fires = []
    for step in range(1, 20):
        if step == 14:
            mem['chapter'] = 2
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]
    assert _state(tmp_path)['cleared_max'] == 2


def test_month_and_losses_do_not_reset_the_timer(tmp_path):
    mem = _mem()
    fires = []
    for step in range(20):
        if step == 5:
            mem['month'] = '2-1'
            mem['tally'] = {'battles_started': 5, 'battles_judged': 5, 'battles_lost': 5}
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]


def test_chart_step_cycling_does_not_reset_the_timer(tmp_path):
    mem = _mem()
    mem['plan'] = {'active': 'A'}
    fires = []
    for step in range(20):
        mem['plan']['active'] = 'B' if step % 2 else 'A'
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]


def test_defense_battle_time_does_not_accumulate_no_progress_time(tmp_path):
    # docich#6866 / g1639 ch12 17-6→17-7: ten battles (mostly castle defense)
    # occupied the 30-minute window while the month advanced. The bot could not
    # walk the next sortie during those forced fights, so that occupancy is not
    # idle no-progress time even though defensive wins do not themselves count
    # as forward progress.
    mem = _mem(chapter=12)
    assert _sample(tmp_path, mem, now=1000.0) is None
    mem['battle'] = {'enemy': '敵将', 'ally': 'ヘルメス', 'side': 'defense',
                     'castle': 'アファニア', 'enemy_hp': 30, 'ally_hp': 40}
    for step in range(1, 20):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert _state(tmp_path)['accum'] == 0.0
    assert not audit.load_incidents(tmp_path)


def test_a_battle_at_an_owned_castle_is_defense_even_without_a_side(tmp_path):
    # The measured side can be absent in an unclassified opening, while the
    # battle's castle is already owned. That is still forced defense; unlike a
    # road battle on the way to an attack, it cannot be the next capture push.
    mem = _mem(chapter=12)
    mem['castle_ownership'] = {'アファニア': {'chapter': 12, 'owner': 'own', 'tick': 10}}
    assert _sample(tmp_path, mem, now=1000.0) is None
    mem['battle'] = {'enemy': '敵将', 'ally': 'ヘルメス', 'castle': 'アファニア',
                     'enemy_hp': 30, 'ally_hp': 40}
    for step in range(1, 20):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert _state(tmp_path)['accum'] == 0.0
    assert not audit.load_incidents(tmp_path)


def test_a_battle_at_the_home_castle_is_defense_even_without_a_side(tmp_path):
    mem = _mem(chapter=12, captured=())
    assert _sample(tmp_path, mem, now=1000.0) is None
    mem['battle'] = {'enemy': '敵将', 'ally': 'ヘルメス', 'castle': 'アルマムーン',
                     'enemy_hp': 30, 'ally_hp': 40}
    for step in range(1, 20):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert _state(tmp_path)['accum'] == 0.0
    assert not audit.load_incidents(tmp_path)


def test_a_home_castle_battle_after_home_loss_is_forward_work(tmp_path):
    mem = _mem(chapter=12, captured=())
    mem['home_lost'] = True
    assert _sample(tmp_path, mem, now=1000.0) is None
    mem['battle'] = {'enemy': '敵将', 'ally': 'ヘルメス', 'castle': 'アルマムーン',
                     'enemy_hp': 30, 'ally_hp': 40}
    assert _sample(tmp_path, mem, now=1120.0) is None
    assert _state(tmp_path)['accum'] == 120.0
    assert not audit.load_incidents(tmp_path)


def test_positive_attack_side_keeps_the_clock_running_at_an_owned_castle(tmp_path):
    # Positive attack evidence wins over possibly stale ownership: a retake or
    # chart attack is forward-work time even if the last roof read still says own.
    mem = _mem(chapter=12)
    mem['castle_ownership'] = {'アファニア': {'chapter': 12, 'owner': 'own', 'tick': 10}}
    assert _sample(tmp_path, mem, now=1000.0) is None
    mem['battle'] = {'enemy': '敵将', 'ally': 'ヘルメス', 'castle': 'アファニア',
                     'side': 'attack', 'enemy_hp': 30, 'ally_hp': 40}
    assert _sample(tmp_path, mem, now=1120.0) is None
    assert _state(tmp_path)['accum'] == 120.0
    assert not audit.load_incidents(tmp_path)


def test_an_active_battle_defers_the_incident_until_its_outcome(tmp_path):
    # g1546 ch9 2026-12-08: the 30-minute boundary arrived while the decisive
    # オオキク battle was still open; the issue was sealed seconds before the
    # win moved the chart to ナッテ.  A non-defense battle (including an
    # unclassified road battle on an attack march) is still forward-work time,
    # so the clock keeps moving but the incident waits for the outcome.
    mem = _mem()
    for step in range(15):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    mem['battle'] = {'enemy': 'オレガノ', 'ally': 'カペリーニ',
                     'enemy_hp': 11, 'ally_hp': 59}
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert not audit.load_incidents(tmp_path)
    mem.pop('battle')
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120 + 2) is not None
    incidents = audit.load_incidents(tmp_path)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch6'


def test_a_live_attack_march_defers_the_incident_until_its_window_expires(tmp_path):
    # g1635 ch12 24-10: two attack waves were still inside the measured long
    # march window when the 30-minute clock fired. Their outcome, not a
    # duplicate progress issue, is the next evidence boundary.
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'sorties': {'A:live:M1': {
        'general': 'マサラ', 'source': 'アルマムーン', 'target': 'ファンゴル',
        'purpose': 'attack', 'status': 'en_route', 'tick': 990,
    }}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)

    mem['tick'] = 100000
    mem['world']['sorties']['A:live:M1']['tick'] = 0
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120) is not None
    incidents = audit.load_incidents(tmp_path)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch12'


def test_a_live_chart_attack_march_without_a_purpose_field_defers_the_incident(tmp_path):
    # docich#6764 / g1639 ch4: boss retry evidence left 4-B2 en route to an
    # unowned season-king site with purpose=None. The wave itself was still
    # the forward work the month was waiting for, so the audit must use the
    # unowned target as attack evidence instead of filing at 30 minutes.
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'sorties': {'A:live:M1': {
        'general': 'マサラ', 'source': 'アルマムーン', 'target': 'ファンゴル',
        'status': 'en_route', 'tick': 990,
    }}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_an_unpurposed_march_to_an_owned_castle_does_not_defer_progress(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'sorties': {'A:move:M1': {
        'general': 'コンポート', 'source': 'ワフェルダ', 'target': 'アルマムーン',
        'status': 'en_route', 'tick': 990,
    }}}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_an_unpurposed_attack_order_start_defers_during_launch_preparation(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['order_start_tick'] = {'A:live:M1': 990}
    mem['plan'] = {
        'active': 'A:live:M1',
        'orders': {'A:live:M1': 'pending'},
        'chart_plan': {'orders': [{
            'step': 'A:live:M1', 'general': 'ランプータン', 'source': 'アルマムーン',
            'target': 'アファニア',
        }]},
    }
    mem['world'] = {'sorties': {}, 'launched_orders': {}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_fresh_attack_order_start_defers_during_launch_preparation(tmp_path):
    # g1635 ch12 25-6 (2026-12-11 05:55-05:58Z): after the unverified launch
    # was re-armed, the bot was actively walking the retake's source/cards/
    # target path when the 30-minute boundary arrived. No world march exists
    # yet in this phase, but the preparation itself is bounded forward work.
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['order_start_tick'] = {'A:live:M1': 990}
    mem['plan'] = {
        'active': 'A:live:M1',
        'orders': {'A:live:M1': 'pending'},
        'chart_plan': {'orders': [{
            'step': 'A:live:M1', 'general': 'ランプータン', 'source': 'アルマムーン',
            'target': 'アファニア', 'purpose': 'retake',
        }]},
    }
    mem['world'] = {'sorties': {}, 'launched_orders': {}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_confirmed_sortie_attempt_defers_during_target_walk(tmp_path):
    # The confirmation at step 27180 was followed by a multi-minute target
    # walk before ``sortie_departure_requested`` at step 27638. The live
    # procedure state, not a world-map row, is the evidence in this gap.
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['flow'] = {'sortie_attempt': {'step': 'A:live:M1', 'confirmation_tick': 990}}
    mem['plan'] = {
        'orders': {'A:live:M1': 'pending'},
        'chart_plan': {'orders': [{
            'step': 'A:live:M1', 'general': 'ランプータン', 'source': 'アルマムーン',
            'target': 'アファニア', 'purpose': 'retake',
        }]},
    }
    mem['world'] = {'sorties': {}, 'launched_orders': {}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_departure_request_defers_until_the_commit_boundary(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['flow'] = {'departure_request': {
        'step': 'A:live:M1', 'requested_tick': 990,
        'snapshot': {'purpose': 'retake', 'source': 'アルマムーン', 'target': 'アファニア'},
    }}
    mem['plan'] = {'orders': {'A:live:M1': 'pending'}}
    mem['world'] = {'sorties': {}, 'launched_orders': {}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_stale_attack_order_start_does_not_defer_progress(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['order_start_tick'] = {'A:live:M1': 100}
    mem['plan'] = {
        'active': 'A:live:M1',
        'orders': {'A:live:M1': 'pending'},
        'chart_plan': {'orders': [{
            'step': 'A:live:M1', 'general': 'ランプータン', 'source': 'アルマムーン',
            'target': 'アファニア', 'purpose': 'retake',
        }]},
    }
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_a_move_order_start_does_not_defer_progress(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['order_start_tick'] = {'A:move:M1': 990}
    mem['plan'] = {
        'active': 'A:move:M1',
        'orders': {'A:move:M1': 'pending'},
        'chart_plan': {'orders': [{
            'step': 'A:move:M1', 'general': 'コンポート', 'source': 'アルマムーン',
            'target': 'ワフェルダ', 'purpose': 'move',
        }]},
    }
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_a_move_march_does_not_defer_the_progress_incident(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'sorties': {'A:move:M1': {
        'general': 'コンポート', 'source': 'アルマムーン', 'target': 'ワフェルダ',
        'purpose': 'move', 'status': 'en_route', 'tick': 990,
    }}}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def _attack_staging_move_mem():
    mem = _mem(chapter=11)
    mem['tick'] = 1000
    mem['order_start_tick'] = {'A:move:M1': 990}
    mem['plan'] = {
        'active': 'A:move:M1',
        'orders': {'A:move:M1': 'pending', 'A:attack:M2': 'pending'},
        'chart_plan': {'orders': [
            {'step': 'A:move:M1', 'general': 'グレイ', 'source': 'アルマムーン',
             'target': 'タタール', 'purpose': 'move'},
            {'step': 'A:attack:M2', 'general': 'ショコラ', 'source': 'タタール',
             'target': 'クラボニア', 'purpose': 'attack'},
        ]},
    }
    mem['world'] = {'sorties': {}, 'launched_orders': {}}
    return mem


def test_an_attack_staging_move_defers_the_alarm_once_without_restarting_grace(tmp_path):
    # docich#6850 / g1639 ch11: the adjusted chart sent several bounded
    # アルマムーン→タタール transfers immediately before the トリフェ/
    # クラボニア/ジャンセニア attack rows.  Such a transfer is not progress,
    # but it is the measured staging work for a pending attack; the alarm gets
    # one bounded grace window instead of firing in the middle of it.
    mem = _attack_staging_move_mem()
    for step in range(15):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert 'move_prep_grace' not in _state(tmp_path)      # only armed at the alarm boundary
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert not audit.load_incidents(tmp_path)
    grace = _state(tmp_path)['move_prep_grace']
    assert grace['tick'] == 1000
    assert grace['step'] == 'A:move:M1'
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120) is None
    assert not audit.load_incidents(tmp_path)

    # A fresh-looking next transfer must not restart the grace.  When the one
    # window expires, the accumulated no-progress clock files normally.
    mem['tick'] = 1801
    mem['order_start_tick']['A:move:M1'] = 1790
    assert _sample(tmp_path, mem, now=1000.0 + 17 * 120) is not None
    incidents = audit.load_incidents(tmp_path)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch11'


def test_the_staging_grace_covers_the_handoff_to_a_pending_attack(tmp_path):
    mem = _attack_staging_move_mem()
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)

    # Launch/menu handoff can leave a few observations with no active move row.
    # The already-armed bounded grace still covers that transition while the
    # chart's attack row is pending; it does not become an unbounded suppression.
    mem['plan'].pop('active')
    mem['order_start_tick'].pop('A:move:M1')
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120 + 2) is None
    assert not audit.load_incidents(tmp_path)


def test_a_battle_win_that_captures_before_the_outcome_resets_the_clock(tmp_path):
    mem = _mem()
    for step in range(15):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['battle'] = {'enemy': 'オレガノ', 'ally': 'カペリーニ',
                     'enemy_hp': 1, 'ally_hp': 59}
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    mem.pop('battle')
    mem['captured'].append('タオ')
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120 + 2) is None
    assert not audit.load_incidents(tmp_path)
    assert _state(tmp_path)['last_progress']['kind'] == 'castle'


def test_first_launched_chart_step_resets_the_timer(tmp_path):
    # 第4話は speedrun_enabled が真。orders の step が初めて launched で前進。
    mem = _mem(chapter=4, orders={'4-C1': 'pending'})
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['plan']['orders']['4-C1'] = 'launched'
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['last_progress']['kind'] == 'chart_step'
    assert '4-C1' in state['chapters']['4']['orders']


def test_launched_changes_alone_do_not_reset_the_timer(tmp_path):
    # 既に記録済みの step の launched/pending 往復や、チャート外の機械 step
    # ID の増減は前進ではない。
    mem = _mem(chapter=4, orders={'4-C1': 'launched'})
    fires = []
    for step in range(20):
        mem['plan']['orders']['4-C1'] = 'pending' if step % 2 else 'launched'
        mem['plan']['orders'][f'machine-{step}'] = 'launched'
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]


def test_launched_orders_are_not_counted_when_the_chart_is_disabled(tmp_path, monkeypatch):
    # 第6話は speedrun_enabled が偽（conftest の既定 env も外す）。
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)
    mem = _mem(chapter=6, orders={'6-C1': 'pending'})
    fires = []
    for step in range(20):
        if step == 14:
            mem['plan']['orders']['6-C1'] = 'launched'
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]
    assert _state(tmp_path)['chapters']['6']['orders'] == []


def test_not_playing_does_not_accumulate(tmp_path):
    mem = _mem()
    _sample(tmp_path, mem, now=1000.0)
    assert _sample(tmp_path, mem, now=1000.0 + 5000, playing=False, seen=False) is None
    assert _state(tmp_path)['last_at'] is None
    assert _sample(tmp_path, mem, now=1000.0 + 5001) is None


def test_a_pause_gap_is_not_added_after_resuming(tmp_path):
    mem = _mem()
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 6):                          # accum = 600s
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    _sample(tmp_path, mem, now=3600.0, playing=False, seen=False)
    assert _state(tmp_path)['last_at'] is None
    assert _sample(tmp_path, mem, now=3601.0) is None  # 復帰の起点だけ取る
    fires = [step for step in range(1, 12)
             if _sample(tmp_path, mem, now=3601.0 + step * 120) is not None]
    assert fires == [10]                              # 600 + 10 * 120 = 1800


def test_run_state_supplies_play_time_when_bot_state_lacks_the_keys(tmp_path):
    # 本番の after は bot 状態で playing/gameplay_seen を持たない。
    # run（meta['hanjuku']）だけが実プレイ時間の根拠になる。
    mem = _mem()
    run = {**_DEFAULT_IDENTITY, 'playing': True, 'gameplay_seen': True, 'phase': 'field'}
    assert _sample(tmp_path, mem, now=1000.0, playing=False, seen=False, run=run) is None
    assert _sample(tmp_path, mem, now=1120.0, playing=False, seen=False, run=run) is None
    state = _state(tmp_path)
    assert state['last_at'] == 1120.0
    assert state['accum'] == 120.0


def test_a_terminal_run_state_is_not_playing(tmp_path):
    mem = _mem()
    playing_run = {**_DEFAULT_IDENTITY, 'playing': True, 'gameplay_seen': True, 'phase': 'field'}
    _sample(tmp_path, mem, now=1000.0, run=playing_run)
    terminal_run = {**playing_run, 'phase': 'title', 'terminal_reason': 'game_over'}
    assert _sample(tmp_path, mem, now=5000.0, run=terminal_run) is None
    state = _state(tmp_path)
    assert state['last_at'] is None
    assert state['accum'] == 0.0


def test_run_phase_is_used_by_the_incident(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    mem = _mem()
    run = {**_DEFAULT_IDENTITY, 'playing': True, 'gameplay_seen': True, 'phase': 'field'}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120, run=run) is not None]
    assert fires == [15]
    incident = audit.load_incidents(tmp_path)[0]
    assert incident['progress']['phase'] == 'field'
    assert incident['evidence']['runtime_dir'] == tmp_path.name


def test_the_accumulation_survives_a_run_restart(tmp_path):
    mem = _mem()
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    # 状態は JSON に残るため、プロセスが入れ替わっても同じ合計で発火する
    assert fires == [15]
    assert audit._progress_state_path(tmp_path).exists()


def test_the_cooldown_prevents_a_second_issue(tmp_path):
    mem = _mem()
    fires = [step for step in range(40)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def _write_source_state(runtime, **overrides):
    state = {
        'key': [6, 1, None],
        'accum': 1700.0,
        'last_at': 123.0,
        'reported_at': None,
        'cleared_max': 5,
        'chapters': {'6': {'castles': ['アルマムーン'], 'orders': []}},
        'last_progress': {'kind': 'cleared', 'at': 100.0},
    }
    state.update(overrides)
    path = audit._progress_state_path(runtime)
    path.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    return path


def _write_receipt(runtime, *, start_mode='resume', new_game=False,
                   source_id='g2-aaaaaa', generation=2, **extra):
    receipt = {
        'start_mode': start_mode,
        'new_game': new_game,
        'source_boundary': {'runtime_id': source_id, 'generation': generation},
    }
    receipt.update(extra)
    (runtime / 'hanjuku_resume.json').write_text(
        json.dumps(receipt, ensure_ascii=False), encoding='utf-8')


def test_resume_carries_the_accumulation_into_the_new_generation(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, runtime_id='g3-bbbbbb', status='verified')
    identity = _identity('g3-bbbbbb', 3)
    mem = _mem()
    assert _sample(target, mem, now=5000.0, identity=identity) is None
    state = _state(target)
    assert state['carried_from'] == 'g2-aaaaaa'
    assert state['accum'] == 1700.0
    assert state['last_at'] == 5000.0     # 起点だけ取り直す
    # 100秒で合計1800秒に達し、incident が1件記録される。
    assert _sample(target, mem, now=5100.0, identity=identity) is not None
    incidents = audit.load_incidents(target)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch6'


def _assert_not_carried(tmp_path, target, identity):
    mem = _mem()
    assert _sample(target, mem, now=2000.0, identity=identity) is None
    state = _state(target)
    assert 'carried_from' not in state
    assert state['accum'] == 0.0


def test_fresh_start_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, start_mode='fresh')
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_explicit_new_game_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, new_game=True)
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_no_receipt_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_a_source_generation_not_older_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g3-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g2-bbbbbb')
    _write_receipt(target, source_id='g3-aaaaaa', generation=3)
    _assert_not_carried(tmp_path, target, _identity('g2-bbbbbb', 2))


def test_the_same_runtime_id_does_not_carry(tmp_path):
    target = _runtime(tmp_path, 'g2-aaaaaa')
    _write_receipt(target, source_id='g2-aaaaaa', generation=2)
    _assert_not_carried(tmp_path, target, _identity('g2-aaaaaa', 3))


def test_a_missing_source_state_does_not_carry(tmp_path):
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target)
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_an_unsafe_source_runtime_id_does_not_carry(tmp_path):
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, source_id='../x', generation=2)
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_a_receipt_for_another_runtime_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, runtime_id='g3-cccccc')
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_an_unconsumed_receipt_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target, status='prepared')
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_a_source_generation_mismatching_its_runtime_id_does_not_carry(tmp_path):
    source = _runtime(tmp_path, 'g3-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g4-bbbbbb')
    _write_receipt(target, source_id='g3-aaaaaa', generation=2)
    _assert_not_carried(tmp_path, target, _identity('g4-bbbbbb', 4))


def test_a_symlinked_source_runtime_directory_does_not_carry(tmp_path):
    real = _runtime(tmp_path, 'g1-ffffff')
    _write_source_state(real)
    os.symlink(real, tmp_path / 'runtimes' / 'g2-aaaaaa')
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target)
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_a_non_play_observation_right_after_carry_keeps_the_accum(tmp_path):
    source = _runtime(tmp_path, 'g2-aaaaaa')
    _write_source_state(source)
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target)
    identity = _identity('g3-bbbbbb', 3)
    mem = _mem()
    # 引き継ぎ直後の非プレイ観測: accum は保持し、last_at は None のまま。
    assert _sample(target, mem, now=5000.0, playing=False, seen=False,
                   identity=identity) is None
    state = _state(target)
    assert state['accum'] == 1700.0
    assert state['last_at'] is None
    assert state['carried_from'] == 'g2-aaaaaa'
    first_mtime = audit._progress_state_path(target).stat().st_mtime_ns
    # 次の非プレイ観測では書き込みを重ねない。
    assert _sample(target, mem, now=5001.0, playing=False, seen=False,
                   identity=identity) is None
    assert audit._progress_state_path(target).stat().st_mtime_ns == first_mtime
    # 復帰は起点だけ取り、100秒後に30分へ到達する。
    assert _sample(target, mem, now=5002.0, identity=identity) is None
    assert _state(target)['accum'] == 1700.0
    assert _sample(target, mem, now=5102.0, identity=identity) is not None


def test_a_symlinked_source_state_is_ignored(tmp_path):
    real = _runtime(tmp_path, 'g1-ffffff')
    real_state = _write_source_state(real)
    source = _runtime(tmp_path, 'g2-aaaaaa')
    os.symlink(real_state, audit._progress_state_path(source))
    target = _runtime(tmp_path, 'g3-bbbbbb')
    _write_receipt(target)
    _assert_not_carried(tmp_path, target, _identity('g3-bbbbbb', 3))


def test_a_symlinked_local_state_is_ignored(tmp_path):
    real = _runtime(tmp_path, 'g1-ffffff')
    real_state = _write_source_state(real)
    before = real_state.read_text(encoding='utf-8')
    target = _runtime(tmp_path, 'g3-bbbbbb')
    os.symlink(real_state, audit._progress_state_path(target))
    mem = _mem()
    assert _sample(target, mem, now=1000.0, identity=_identity('g3-bbbbbb', 3)) is None
    # 指し先は読まず・書き換えず、空状態から通常ファイルを作り直す。
    assert real_state.read_text(encoding='utf-8') == before
    assert not audit._progress_state_path(target).is_symlink()
    assert _state(target)['accum'] == 0.0


def test_a_corrupt_state_starts_empty(tmp_path):
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    audit._progress_state_path(runtime).write_text('{not json', encoding='utf-8')
    mem = _mem()
    fires = [step for step in range(20)
             if _sample(runtime, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_an_oversized_state_starts_empty(tmp_path):
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    path = audit._progress_state_path(runtime)
    path.write_text('x' * (audit.PROGRESS_STALL_STATE_LIMIT + 1), encoding='utf-8')
    mem = _mem()
    fires = [step for step in range(20)
             if _sample(runtime, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]
    assert path.stat().st_size < audit.PROGRESS_STALL_STATE_LIMIT


def test_an_incomplete_identity_writes_nothing(tmp_path):
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    # identity なし
    assert _sample(runtime, mem, now=1000.0, identity=None) is None
    # runtime_id が文字列でない
    assert _sample(runtime, mem, now=1001.0, identity={'runtime_id': None,
                                                       'generation': 1}) is None
    # generation が int でない
    assert _sample(runtime, mem, now=1002.0, identity={'runtime_id': 'g1-aaaaaa',
                                                       'generation': '1'}) is None
    assert not audit._progress_state_path(runtime).exists()


def test_a_returning_identity_starts_from_a_clean_state(tmp_path):
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    assert _sample(runtime, mem, now=1000.0, identity=None) is None
    assert _sample(runtime, mem, now=2000.0) is None
    state = _state(runtime)
    assert state['last_at'] == 2000.0
    assert state['accum'] == 0.0


def test_the_incident_keeps_the_last_progress_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    fires = []
    for step in range(40):
        if step == 10:
            mem['captured'].append('タオ')
        if _sample(runtime, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [25]
    incident = audit.load_incidents(runtime)[0]
    assert incident['progress']['last_progress'] == {'kind': 'castle', 'at': 2200.0}


def test_the_real_brain_passes_run_state_to_the_progress_monitor(tmp_path, monkeypatch):
    # bot.py の main() を1観測流し、meta['hanjuku'] の playing/gameplay_seen が
    # month_audit まで届くことを確認する（bot 状態だけでは両キーは無い）。
    from docich.hanjuku.os_layer.pixels import read_png

    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g9-0123abcd',
                'generation': 9, 'lease_id': 'lease-9'}
    run = {**identity, 'playing': True, 'gameplay_seen': True, 'phase': 'field'}
    runtime = tmp_path / 'run' / 'runtimes' / identity['runtime_id']
    runtime.mkdir(parents=True)
    # 章と月は bot 状態から来る。フレームは実在の会話画面で、既存の
    # main() テストと同じ読み取り経路を通す。
    (runtime / 'hanjuku_bot.json').write_text(json.dumps(
        {'policy': {'chapter': 6, 'month': '1-1', 'captured': ['アルマムーン']}},
        ensure_ascii=False), encoding='utf-8')
    spec = importlib.util.spec_from_file_location(
        'progress_brain_entry', ROOT / 'brains/hanjuku/bot.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    frame = read_png(DIALOGUE)
    monkeypatch.setattr(module, 'read_png', lambda _: frame)
    observation = {
        'game': 'hanjuku-hero', 'screenshot': 'latest.png',
        'meta': {'runtime_dir': str(runtime), 'hanjuku': run},
    }
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(observation)))
    monkeypatch.setattr(sys, 'stdout', io.StringIO())
    assert module.main() == 0
    state = _state(runtime)
    assert isinstance(state.get('last_at'), (int, float))
    assert state['accum'] == 0.0
    assert state['chapter_max'] == 6
    assert state['key'][0] == 6


def test_one_incident_is_recorded_and_renderable(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    fires = [step for step in range(20)
             if _sample(runtime, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]
    incidents = audit.load_incidents(runtime)
    assert len(incidents) == 1
    record = incidents[0]
    assert record['kind'] == 'progress_stall'
    assert record['signature'] == 'progress_stalled_30m:ch6'
    assert record['auto_file'] is True
    assert record['progress']['last_progress'] is None
    rendered = audit.render(record)
    assert '30分間の進捗なし' in rendered


# --- Devin review (#5899): month gate and double filer start ---------------

def _run(identity=_DEFAULT_IDENTITY, **extra):
    return {**identity, 'playing': True, 'gameplay_seen': True, 'phase': 'field', **extra}


def _observe(runtime, mem, *, now, on_sealed=None, run=None):
    after = {'policy': mem, 'bot_version': 'test', 'decision_trace': dict(_DEFAULT_IDENTITY)}
    return audit.observe(runtime, {}, after, [], now=now, on_sealed=on_sealed,
                         run=run if run is not None else _run())


def test_the_monitor_runs_when_the_month_is_unreadable(tmp_path, monkeypatch):
    # A checkpoint resume can leave the month unset until a header is read. The
    # progress clock does not use the month, so it must still advance.
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem(month=None)
    for step in range(20):
        _observe(runtime, mem, now=1000.0 + step * 120)
    assert _state(runtime)['accum'] >= audit.PROGRESS_STALL_ALERT_SECONDS
    assert len(audit.load_incidents(runtime)) == 1


def test_the_monitor_carries_a_resumed_run_without_a_month(tmp_path, monkeypatch):
    monkeypatch.setenv('DOCICH_DISABLE_ISSUE_FILER', '1')
    source = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem(month=None)
    for step in range(8):
        _observe(source, mem, now=1000.0 + step * 120)
    carried = _state(source)['accum']
    assert carried > 0
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g2-bbbbbb',
                'generation': 2, 'lease_id': 'lease-2'}
    target = _runtime(tmp_path, identity['runtime_id'])
    (target / 'hanjuku_resume.json').write_text(json.dumps({
        'start_mode': 'resume', 'status': 'claimed', 'runtime_id': identity['runtime_id'],
        'source_boundary': {'runtime_id': 'g1-aaaaaa', 'generation': 1}}), encoding='utf-8')
    after = {'policy': mem, 'bot_version': 'test', 'decision_trace': dict(identity)}
    audit.observe(target, {}, after, [], now=5000.0, run=_run(identity))
    assert _state(target)['carried_from'] == 'g1-aaaaaa'
    assert _state(target)['accum'] == carried


def test_one_stall_starts_the_filer_once_with_the_bot_callback(tmp_path, monkeypatch):
    # The bot passes on_sealed=spawn_issue_filer; the monitor must not start a
    # second filer for the same record.
    spawned = []
    monkeypatch.setattr(audit, 'spawn_issue_filer',
                        lambda runtime, record: spawned.append(record['incident_id']) or True)
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    for step in range(20):
        _observe(runtime, mem, now=1000.0 + step * 120,
                 on_sealed=lambda record: audit.spawn_issue_filer(runtime, record))
    assert len(audit.load_incidents(runtime)) == 1
    assert len(spawned) == 1


def test_one_stall_starts_the_filer_once_without_a_callback(tmp_path, monkeypatch):
    spawned = []
    monkeypatch.setattr(audit, 'spawn_issue_filer',
                        lambda runtime, record: spawned.append(record['incident_id']) or True)
    runtime = _runtime(tmp_path, 'g1-aaaaaa')
    mem = _mem()
    for step in range(20):
        _observe(runtime, mem, now=1000.0 + step * 120)
    assert len(spawned) == 1


def test_a_measured_boss_entry_defers_the_incident_inside_its_bounded_window(tmp_path):
    # docich#7013 / g1639 ch12: カシュー's boss wave arrived at 10:53 and the
    # fight was still inside the measured boss-entry sequence when the 30-minute
    # boundary fired at 10:56. The march had ended, but the same forward work
    # was still resolving; the outcome belongs to the battle/boss-entry audits.
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'boss_entry_last': {'カシュー': {
        'general': 'カシュー', 'castle': 'ボス', 'side': 'attack',
        'entry_evidence': 'measured_boss_entry', 'step': 'A:live:M1', 'tick': 990,
    }}}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)

    mem['tick'] = 100000
    mem['world']['boss_entry_last']['カシュー']['tick'] = 0
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120) is not None
    incidents = audit.load_incidents(tmp_path)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch12'


def test_fresh_boss_pursuit_defers_the_incident_while_the_wave_is_active(tmp_path):
    # docich#7460 / g1740 ch9: the boss wave was genuinely being placed and
    # re-aimed, but the castle/chapter counters could not move while the boss
    # was still walking its track.  A fresh pursuit probe is forward-work
    # evidence even though it is not itself durable progress.
    mem = _mem(chapter=9)
    mem['tick'] = 1000
    mem['boss_wave_generals'] = {'リースリング': {
        'step': 'A:boss:M1', 'launched': 500, 'pursuit_tick': 990,
    }}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)

    mem['tick'] = 2000
    mem['boss_wave_generals']['リースリング']['pursuit_tick'] = 1000
    assert _sample(tmp_path, mem, now=1000.0 + 16 * 120) is not None
    incidents = audit.load_incidents(tmp_path)
    assert len(incidents) == 1
    assert incidents[0]['signature'] == 'progress_stalled_30m:ch9'


def test_an_active_boss_pursuit_probe_defers_before_the_first_reaim(tmp_path):
    # The probe can spend minutes opening the roster before it writes the
    # entry's pursuit_tick.  While that probe itself is fresh, it is still
    # the measured forward work the wave is waiting for.
    mem = _mem(chapter=9)
    mem['tick'] = 1000
    mem['boss_wave_generals'] = {'リースリング': {
        'step': 'A:boss:M1', 'launched': 500,
    }}
    mem['flow'] = {'boss_pursuit': {'general': 'リースリング', 'step': 'A:boss:M1'},
                   'boss_pursuit_start_tick': 990}
    for step in range(16):
        assert _sample(tmp_path, mem, now=1000.0 + step * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_suspended_or_silent_boss_pursuit_does_not_defer_progress(tmp_path):
    # Repeated roster failures suspend the pursuit precisely because it is not
    # helping the wave.  A fresh-looking pursuit_tick must not hide that state;
    # likewise an entry that was never probed is only a stale wave record.
    mem = _mem(chapter=9)
    mem['tick'] = 1000
    mem['boss_wave_generals'] = {'リースリング': {
        'step': 'A:boss:M1', 'launched': 500, 'pursuit_tick': 990,
    }}
    mem['flow'] = {'boss_pursuit_suspended': 1200}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_an_unmeasured_or_nonboss_entry_does_not_defer_progress(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'boss_entry_last': {'カシュー': {
        'general': 'カシュー', 'castle': 'ボス', 'side': 'attack',
        'entry_evidence': 'message_unverified', 'step': 'A:live:M1', 'tick': 990,
    }}}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]



def test_a_nonboss_entry_does_not_defer_progress(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 1000
    mem['world'] = {'boss_entry_last': {'カシュー': {
        'general': 'カシュー', 'castle': 'アルマムーン', 'side': 'attack',
        'entry_evidence': 'measured_boss_entry', 'step': 'A:live:M1', 'tick': 990,
    }}}
    fires = [step for step in range(20)
             if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None]
    assert fires == [15]


def test_a_measured_boss_hp_drop_resets_the_timer(tmp_path):
    # Summon-only boss rounds can damage the boss without producing the normal
    # two-general battle record or attack_win. A measured HP decrease is the
    # forward evidence itself; the first readable value is only a baseline.
    mem = _mem(chapter=12)
    mem['tick'] = 100
    mem['boss_hp_seen'] = {'monster': 'クーモン', 'hp': 1000, 'general': 'カシュー', 'tick': 100}
    _sample(tmp_path, mem, now=1000.0)
    assert 'last_progress' not in _state(tmp_path)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['tick'] = 200
    mem['boss_hp_seen'] = {'monster': 'クーモン', 'hp': 940, 'general': 'カシュー', 'tick': 200}
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None
    state = _state(tmp_path)
    assert state['last_progress']['kind'] == 'boss_hp'
    assert state['chapters']['12']['boss_hp_min']['クーモン'] == 940
    assert _sample(tmp_path, mem, now=1000.0 + 15 * 120) is None
    assert not audit.load_incidents(tmp_path)


def test_a_boss_hp_increase_or_repeat_does_not_reset_the_timer(tmp_path):
    mem = _mem(chapter=12)
    mem['tick'] = 100
    mem['boss_hp_seen'] = {'monster': 'クーモン', 'hp': 940, 'general': 'カシュー', 'tick': 100}
    fires = []
    for step in range(20):
        if step == 5:
            mem['boss_hp_seen'] = {'monster': 'クーモン', 'hp': 1000, 'general': 'カシュー', 'tick': 101}
        if step == 8:
            mem['boss_hp_seen'] = {'monster': 'クーモン', 'hp': 940, 'general': 'カシュー', 'tick': 102}
        if _sample(tmp_path, mem, now=1000.0 + step * 120) is not None:
            fires.append(step)
    assert fires == [15]
