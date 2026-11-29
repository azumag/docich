"""30分間ゲーム進捗が無いときに Issue を起票する（owner 依頼 2026-11-29, #5884）。

画面が止まったか（screen_stalled_60s / semantic stall / checkpoint）とは別に、
**進捗が前へ進んでいない**ことを見る。進捗は次の前進と定義する:

    [chapter, 占領城数 (len(captured)), chart_step]

月の経過・所持金・戦闘の開始や敗北ではリセットしない（内政ループや同じ城への
特攻敗北ループを検知するため）。実プレイ時間だけを積算し、ラン再起動を跨いでも
累積を引き継ぐため、状態は runtime ディレクトリの JSON に置く。
"""
from __future__ import annotations

import json
from pathlib import Path

PROGRESS_STALL_ALERT_SECONDS = 1800     # 30分で起票
PROGRESS_STALL_COOLDOWN_SECONDS = 3600  # 同じ進捗のまま1時間は再起票しない
PROGRESS_STALL_MAX_SAMPLE_GAP = 300     # これ以上空いた観測は実プレイとみなさない
STATE_NAME = 'hanjuku_progress_stall.json'


def _captured_count(mem):
    captured = mem.get('captured') if isinstance(mem, dict) else None
    return len(captured) if isinstance(captured, (list, tuple, set)) else None


def _chart_step(mem):
    from . import reporting
    try:
        summary = reporting.summary(mem)
    except Exception:
        return None
    step = summary.get('chart_step') if isinstance(summary, dict) else None
    return step if isinstance(step, str) else None


def progress_key(mem):
    """The tuple whose change counts as progress, or None when unreadable."""
    if not isinstance(mem, dict):
        return None
    chapter = mem.get('chapter')
    if type(chapter) is not int:
        return None
    return [chapter, _captured_count(mem), _chart_step(mem)]


def state_path(runtime):
    return Path(runtime) / STATE_NAME


def load_state(runtime):
    try:
        data = json.loads(state_path(runtime).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(runtime, state):
    path = state_path(runtime)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True), encoding='utf-8')
    tmp.replace(path)


def sample(runtime, mem, *, now, playing, gameplay_seen):
    """Accumulate play time without progress; return the progress key when it fires.

    now is wall-clock seconds. Only time inside an observed, playing, gameplay
    session is accumulated, so titles, other corners and long pauses do not
    count. The state file survives run restarts on purpose: a bot that restarts
    every few minutes still reaches the 30 minutes.
    """
    if not (playing and gameplay_seen):
        return None
    key = progress_key(mem)
    if key is None:
        return None
    now = float(now)
    state = load_state(runtime)
    if state.get('key') != key:
        _save_state(runtime, {'key': key, 'accum': 0.0, 'last_at': now, 'reported_at': None})
        return None
    last_at = state.get('last_at')
    accum = float(state.get('accum') or 0.0)
    gap = now - float(last_at) if type(last_at) in (int, float) else 0.0
    if 0.0 <= gap <= PROGRESS_STALL_MAX_SAMPLE_GAP:
        accum += gap
    state['accum'] = accum
    state['last_at'] = now
    reported = state.get('reported_at')
    cooling = (type(reported) in (int, float)
               and now - float(reported) < PROGRESS_STALL_COOLDOWN_SECONDS)
    fire = accum >= PROGRESS_STALL_ALERT_SECONDS and not cooling
    if fire:
        state['reported_at'] = now
    _save_state(runtime, state)
    return key if fire else None


def report(runtime, mem, *, key, now=None):
    """File the 30-minute no-progress issue through the fault pipeline."""
    from . import fault_issue
    chapter = key[0] if isinstance(key, list) and key else None
    summary = {}
    try:
        from . import reporting
        summary = reporting.summary(mem) or {}
    except Exception:
        summary = {}
    battles = summary.get('battles') if isinstance(summary.get('battles'), dict) else {}
    detail = (
        f"実プレイ30分で進捗が前へ進んでいない "
        f"(chapter={chapter}, captured={key[1] if len(key) > 1 else None}, "
        f"chart_step={key[2] if len(key) > 2 else None})"
    )
    records = [{
        'chapter': chapter,
        'month': mem.get('month') if isinstance(mem, dict) else None,
        'captured': (mem.get('captured') if isinstance(mem, dict) else None),
        'chart_step': key[2] if isinstance(key, list) and len(key) > 2 else None,
        'phase': (mem.get('phase') if isinstance(mem, dict) else None),
        'battles': battles,
    }]
    return fault_issue.note_fault(
        runtime,
        signature=f'progress_stalled_30m:ch{chapter}',
        detail=detail,
        kind=fault_issue.KIND_PROGRESS_STALL,
        chapter=chapter,
        month=mem.get('month') if isinstance(mem, dict) else None,
        records=records,
        now=now,
        threshold=1,
        cooldown=PROGRESS_STALL_COOLDOWN_SECONDS,
    )
