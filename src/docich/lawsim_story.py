"""Deterministic story-line text for LawSim frames.

One short Japanese line per frame that narrates *what happened to the city*
rather than reciting numbers.  Both the audio narration
(``lawsim_narration``) and the on-screen telop (``lawsim_view``) read the
same functions, so what viewers hear and what they see always match.

Everything is derived deterministically from engine output (category,
deltas, planGain, events, metricsAfter) — no LLM, no randomness.
"""
from __future__ import annotations

from .communist_law_simulator import METRICS, METRIC_LABELS

#: Hard cap for one frame's story line (spec: 100–130 chars, 140 absolute).
MAX_LINE = 140

# Per-metric concrete city-image clauses, picked by sign and magnitude.
_CHANGE = {
    "production": {
        "up_big": "工業区に高炉と煙突が増え、生産が大きく伸びました",
        "up": "工場の操業が増え、生産が底上げされました",
        "down_big": "工場の操業が止まり、生産が大きく落ち込みました",
        "down": "生産の伸びが鈍りました",
    },
    "support": {
        "up_big": "住民の支持が厚くなり、街に活気が戻りました",
        "up": "住民の不満が和らぎ、街に安堵の空気が広がりました",
        "down_big": "住民の不満が広がり、支持が大きく削られました",
        "down": "支持がじわじわ削られています",
    },
    "discipline": {
        "up_big": "党の統制が強まり、行政区画が引き締まりました",
        "up": "党内の規律が保たれています",
        "down_big": "党内の統制が緩み、規律が危険水域に近づきました",
        "down": "党の統制に小さな綻びが見え始めました",
    },
    "reserves": {
        "up_big": "外貨が潤い、港に貨物船が並び始めました",
        "up": "輸入資金に余裕が戻りました",
        "down_big": "輸入資金が細り、港の活気が衰えました",
        "down": "外貨準備がやや逼迫しています",
    },
    "blackMarket": {
        "up_big": "闇市場が肥大化し、路地裏の闇取引が公然化しつつあります",
        "up": "闇市場がじわじわ広がっています",
        "down_big": "取り締まりが効き、闇市場が大きく縮小しました",
        "down": "闇市場が小康状態になりました",
    },
    "planProgress": {
        "up_big": "五カ年計画が大きく前進し、モニュメントが天を突きました",
        "up": "五カ年計画が着実に前進しました",
        "down": "計画の遅れが目立ち始めました",
    },
}

# Danger-zone one-liners keyed by the warning event's metric.  Used when the
# post-turn metric value sits inside the engine's warning threshold.
_DANGER = {
    "blackMarket": (lambda v: v >= 50, "路地裏に闇市が広がり始めています"),
    "support": (lambda v: v <= 25, "広場に不満の声が集まり、支持が危険水域に入りました"),
    "reserves": (lambda v: v <= 10, "外貨準備が底をつき、街の明かりが落ち始めました"),
    "discipline": (lambda v: v <= 30, "党の統制が揺らぎ始めています"),
    "production": (lambda v: v >= 80, "工場が計画を超えてフル操業しています"),
}

_GENERIC_CHANGE = "街の表情は大きくは変わりませんでした"


def realized_deltas(before: dict, after: dict) -> dict:
    """Per-metric realized change between two metric snapshots."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return {}
    return {
        key: (after.get(key) or 0) - (before.get(key) or 0)
        for key in METRICS
        if isinstance(after.get(key), (int, float))
        and isinstance(before.get(key), (int, float))
    }


def _change_clause(metric: str, delta: float) -> str:
    table = _CHANGE.get(metric)
    if table is None:
        return _GENERIC_CHANGE
    big = abs(delta) >= 8
    if metric == "planProgress":
        big = delta >= 8
    if delta > 0:
        return table["up_big" if big else "up"]
    if delta < 0:
        return table["down_big" if big else "down"]
    return _GENERIC_CHANGE


def _warning_clause(events, metrics_after: dict) -> str:
    """First warning event as a danger-zone line (engine order preserved)."""
    if not isinstance(events, list) or not events:
        return ""
    ev = events[0]
    metric = ev.get("metric") if isinstance(ev, dict) else None
    value = (metrics_after or {}).get(metric)
    danger = _DANGER.get(metric)
    if danger is not None and isinstance(value, (int, float)) and danger[0](value):
        return danger[1]
    text = ev.get("text") if isinstance(ev, dict) else str(ev)
    if not text:
        return ""
    text = str(text)
    return ("警告：" + text)[:46]


def _join(parts) -> str:
    text = "。".join(p.rstrip("。") for p in parts if p) + "。"
    while len(text) > MAX_LINE and len(parts) > 2:
        parts = parts[:-1]
        text = "。".join(p.rstrip("。") for p in parts if p) + "。"
    if len(text) > MAX_LINE:
        text = text[: MAX_LINE - 1] + "…"
    return text


def opening_text(title: str, republic: str, goal: str, collapse: str,
                 total_turns: int) -> str:
    """Start frame: what the session is trying to do, in one breath."""
    goal_text = ""
    if isinstance(goal, str) and goal.strip():
        goal_text = goal.split("→")[-1].strip() or goal.strip()
    collapse_text = ""
    if isinstance(collapse, str) and collapse.strip():
        collapse_text = collapse.split("→")[0].strip()
    parts = []
    head = f"{title}、{republic}で開会です" if republic else f"{title}で開会です"
    parts.append(head)
    parts.append("法案が国家指標と都市へどう効くかを追う合成シミュレーションです")
    if goal_text:
        parts.append("計画100パーセントで達成を目指します" if "五カ年計画達成" in goal_text
                     else f"{goal_text}を目指します")
    if collapse_text:
        parts.append("支持・党規律・外貨0または闇市場100で崩壊します" if "闇市場" in collapse_text
                     else f"{collapse_text}に達すると政権が崩壊します")
    parts.append(f"全{total_turns}法案を順に審議します")
    return _join(parts)


def turn_text(turn: dict, before: dict, after: dict, *,
              total_turns: int) -> str:
    """One turn frame: law name + concrete city change + biggest cost."""
    n = turn.get("turn")
    name = turn.get("lawName") or "法案"
    realized = realized_deltas(before, after)
    top_metric, top_delta = None, 0
    for key in METRICS:
        delta = realized.get(key, 0)
        if abs(delta) > abs(top_delta):
            top_metric, top_delta = key, delta
    parts = [f"第{n}回会議（全{total_turns}回）。「{name}」を可決"]
    summary = turn.get("summary")
    if isinstance(summary, str) and summary.strip():
        parts.append("内容は" + summary.strip().rstrip("。"))
    if top_metric is not None and top_delta:
        parts.append(_change_clause(top_metric, top_delta))
    else:
        parts.append(_GENERIC_CHANGE)
    plan_gain = turn.get("planGain")
    plan_after = (after or {}).get("planProgress")
    if (isinstance(plan_after, int) and not isinstance(plan_after, bool)
            and isinstance(plan_gain, int) and not isinstance(plan_gain, bool)
            and plan_gain >= 3):
        parts.append(f"生産の伸びで計画が{plan_gain}ポイント前倒しとなり、計画は{plan_after}パーセントです")
    elif isinstance(plan_after, int) and not isinstance(plan_after, bool):
        parts.append(f"計画は{plan_after}パーセントです")
    warn = _warning_clause(turn.get("events"), after)
    if warn:
        parts.append(warn)
    return _join(parts)


def closing_text(final_status: str, status_text: str, initial: dict,
                 final: dict, total_turns: int) -> str:
    """End frame: achieved / collapse / incomplete, with the biggest mover."""
    mover = ""
    realized = realized_deltas(initial, final)
    top_metric, top_delta = None, 0
    for key in METRICS:
        delta = realized.get(key, 0)
        if abs(delta) > abs(top_delta):
            top_metric, top_delta = key, delta
    if top_metric is not None and top_delta:
        label = METRIC_LABELS.get(top_metric, top_metric)
        mover = (f"最大の変化は{label}の"
                 f"{(initial or {}).get(top_metric)}→{(final or {}).get(top_metric)}です")
    if final_status == "plan_achieved":
        parts = [f"全{total_turns}法案の審議を終え、五カ年計画は達成されました"]
        if mover:
            parts.append(mover)
        parts.append("計画都市は祝祭の花火に包まれました")
        return _join(parts)
    if isinstance(final_status, str) and final_status.startswith("collapse_"):
        detail = status_text or "政権が崩壊しました"
        parts = [f"しかし{detail}"]
        if mover:
            parts.append(mover)
        return _join(parts)
    parts = [f"会期は閉会しましたが、五カ年計画は未達です（全{total_turns}法案）"]
    if mover:
        parts.append(mover)
    parts.append("次の会期へ持ち越されます")
    return _join(parts)


def frame_story(payload: dict, frame_index: int) -> str:
    """The one-line story for ``payload["frames"][frame_index]``.

    Mirrors the frame lookup rules used by ``lawsim_narration``: start /
    turn (via ``frame["index"] - 1`` into ``turns``) / end.
    """
    if not isinstance(payload, dict):
        return ""
    frames = payload.get("frames")
    turns = payload.get("turns") if isinstance(payload.get("turns"), list) else []
    if (type(frame_index) is not int or isinstance(frame_index, bool)
            or not isinstance(frames, list)
            or frame_index < 0 or frame_index >= len(frames)):
        return ""
    frame = frames[frame_index]
    if not isinstance(frame, dict):
        return ""
    kind = frame.get("kind")
    total = len(turns)
    if kind == "start":
        rules = payload.get("rules") if isinstance(payload.get("rules"), dict) else {}
        return opening_text(
            payload.get("title") or "共産主義法律シミュレーター",
            payload.get("republic") or "",
            rules.get("goal") or "",
            rules.get("collapse") or "",
            total,
        )
    if kind == "end":
        return closing_text(
            payload.get("finalStatus") or "",
            payload.get("finalStatusText") or "",
            payload.get("initialMetrics") or {},
            payload.get("finalMetrics") or {},
            total,
        )
    if kind != "turn":
        return ""
    frame_no = frame.get("index")
    turn = None
    if type(frame_no) is int and not isinstance(frame_no, bool):
        idx = frame_no - 1
        if 0 <= idx < len(turns) and isinstance(turns[idx], dict):
            turn = turns[idx]
    if turn is None:
        pos = frame_index - 1
        if 0 <= pos < len(turns) and isinstance(turns[pos], dict):
            turn = turns[pos]
    if not isinstance(turn, dict):
        return ""
    turn_no = turn.get("turn")
    initial = payload.get("initialMetrics")
    before = initial if turn_no == 1 else None
    if before is None and type(turn_no) is int and 2 <= turn_no <= len(turns):
        prev = turns[turn_no - 2]
        before = prev.get("metricsAfter") if isinstance(prev, dict) else None
    if before is None and isinstance(initial, dict):
        before = initial
    return turn_text(turn, before or {}, turn.get("metricsAfter") or {},
                     total_turns=total)
