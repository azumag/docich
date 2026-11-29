"""#5884: 30分間の進捗ゼロを検知する（実プレイ時間のみ・ラン跨ぎで永続）。"""
from docich.hanjuku import month_audit as audit


def _after(playing=True, seen=True):
    return {'playing': playing, 'gameplay_seen': seen, 'phase': 'field', 'bot_version': 'test'}


def _mem(chapter=6, captured=('アルマムーン',), month='1-1'):
    return {'chapter': chapter, 'captured': list(captured), 'month': month}


def _sample(runtime, mem, *, now, playing=True, seen=True):
    return audit._progress_stall_observe(runtime, mem, _after(playing, seen), now, None)


def test_progress_key_uses_chapter_captured_and_chart_step():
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


def test_chapter_advance_resets_the_timer(tmp_path):
    mem = _mem()
    _sample(tmp_path, mem, now=1000.0)
    for step in range(1, 14):
        _sample(tmp_path, mem, now=1000.0 + step * 120)
    mem['chapter'] = 7
    assert _sample(tmp_path, mem, now=1000.0 + 14 * 120) is None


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


def test_not_playing_does_not_accumulate(tmp_path):
    mem = _mem()
    _sample(tmp_path, mem, now=1000.0)
    assert _sample(tmp_path, mem, now=1000.0 + 5000, playing=False, seen=False) is None
    assert _sample(tmp_path, mem, now=1000.0 + 5001) is None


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
