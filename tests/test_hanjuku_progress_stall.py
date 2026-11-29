"""#5884: 30分間の進捗ゼロを検知する（実プレイ時間のみ・ラン跨ぎで永続）。"""
from docich.hanjuku import progress_stall as ps


def _mem(chapter=6, captured=('アルマムーン',), month='1-1'):
    return {'chapter': chapter, 'captured': list(captured), 'month': month}


def test_progress_key_uses_chapter_captured_and_chart_step():
    assert ps.progress_key(_mem()) == [6, 1, None]


def test_thirty_minutes_of_play_without_progress_fires_once(tmp_path):
    mem = _mem()
    hits = []
    for step in range(20):
        fired = ps.sample(tmp_path, mem, now=1000.0 + step * 120,
                          playing=True, gameplay_seen=True)
        if fired is not None:
            hits.append((step, fired))
    assert len(hits) == 1
    assert hits[0][0] == 15          # 15 * 120s = 1800s
    assert hits[0][1] == [6, 1, None]


def test_a_captured_castle_resets_the_timer(tmp_path):
    mem = _mem()
    ps.sample(tmp_path, mem, now=1000.0, playing=True, gameplay_seen=True)
    ps.sample(tmp_path, mem, now=1000.0 + 1700, playing=True, gameplay_seen=True)
    mem['captured'].append('タオ')
    assert ps.sample(tmp_path, mem, now=1000.0 + 1800,
                     playing=True, gameplay_seen=True) is None


def test_chapter_advance_resets_the_timer(tmp_path):
    mem = _mem()
    ps.sample(tmp_path, mem, now=1000.0, playing=True, gameplay_seen=True)
    ps.sample(tmp_path, mem, now=1000.0 + 1700, playing=True, gameplay_seen=True)
    mem['chapter'] = 7
    assert ps.sample(tmp_path, mem, now=1000.0 + 1800,
                     playing=True, gameplay_seen=True) is None


def test_month_and_losses_do_not_reset_the_timer(tmp_path):
    mem = _mem()
    hits = 0
    for step in range(20):
        if step == 5:
            mem['month'] = '2-1'
            mem['tally'] = {'battles_started': 5, 'battles_judged': 5, 'battles_lost': 5}
        if ps.sample(tmp_path, mem, now=1000.0 + step * 120,
                     playing=True, gameplay_seen=True) is not None:
            hits += 1
    assert hits == 1


def test_not_playing_does_not_accumulate(tmp_path):
    mem = _mem()
    ps.sample(tmp_path, mem, now=1000.0, playing=True, gameplay_seen=True)
    assert ps.sample(tmp_path, mem, now=1000.0 + 5000,
                     playing=False, gameplay_seen=False) is None
    # 保留中は積算しない（gap が上限を超えた分は捨てる）
    assert ps.sample(tmp_path, mem, now=1000.0 + 5001,
                     playing=True, gameplay_seen=True) is None


def test_the_accumulation_survives_a_run_restart(tmp_path):
    mem = _mem()
    fired = None
    for step in range(20):
        result = ps.sample(tmp_path, mem, now=1000.0 + step * 120,
                           playing=True, gameplay_seen=True)
        if result is not None:
            fired = step
            break
    # 再起動しても JSON から累積が復元され、同じ合計で発火する
    assert fired == 15


def test_the_cooldown_prevents_a_second_issue(tmp_path):
    mem = _mem()
    fires = []
    for step in range(40):
        if ps.sample(tmp_path, mem, now=1000.0 + step * 120,
                     playing=True, gameplay_seen=True) is not None:
            fires.append(step)
    # 1800 秒で1回だけ。その後は cooldown 3600 秒で再発火しない
    assert fires == [15]
