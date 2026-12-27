"""GameSwitch-owned production pipeline for the AI civilization observer.

The preflight performs the passive MoYoGarden read, derives the bounded diff,
and writes a generic ``new_corner_runtime`` payload before the switch can
commit.  The persistent observation record is promoted only when the shared
lifecycle completes a broadcast slot for the same runtime identity; a failed
or interrupted pre-start switch therefore cannot suppress events that were
never introduced.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from ..ai_civ_observer_config import (
    AiCivObserverConfigError,
    load_ai_civ_observer_config,
)
from ..ai_civ_observer_client import (
    AiCivObserverFetchError,
    fetch_observation,
)
from ..ai_civ_observer_narration import (
    ENABLE_ENV as NARRATION_ENABLE_ENV,
    generate_narration,
)
from ..ai_civ_viewer_focus import load_focus_request, resolve_focus_request
from ..ai_civilization_observer_runtime import (
    COMBINED_MAP_UNAVAILABLE,
    CORNER_ID,
    OBSERVATION_MAX_BYTES,
    OBSERVATION_MAX_TOTAL_BYTES,
    OBSERVATION_MAX_EVENTS_PER_RUN,
    OBSERVER_MAX_HALO_REGIONS,
    OBSERVER_METRICS_HISTORY_CAP,
    OBSERVER_ACTIVITY_HISTORY_KEYS,
    OBSERVER_AGENT_ACTIVITY_CATEGORIES,
    OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY,
    OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS,
    OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY,
    OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS,
    OBSERVER_AGENT_TASK_AGE_BUCKETS,
    OBSERVER_AGENT_TASK_AGE_BUCKET_HISTORY_KEYS,
    OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET,
    OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS,
    OBSERVER_AGENT_TASK_SOURCES,
    OBSERVER_AGENT_TASK_TYPES,
    OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS,
    OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS,
    OBSERVER_INTERVENTION_HISTORY_KEYS,
    OBSERVER_MORTALITY_CAUSE_KEYS,
    OBSERVER_MORTALITY_HISTORY_KEYS,
    OBSERVER_MORTALITY_LIFE_STAGE_KEYS,
    OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS,
    OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS,
    OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS,
    OBSERVER_LINEAGE_HISTORY_KEYS,
    OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS,
    OBSERVER_MIGRATION_HISTORY_KEYS,
    OBSERVER_ROLE_COUNT_HISTORY_KEYS,
    OBSERVER_ROLE_HISTORY_KEY_BY_ROLE,
    OBSERVER_ROLE_HISTORY_KEYS,
    OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS,
    OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS,
    OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS,
    OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS,
    OBSERVER_AGENT_CAPACITY_MAX,
    OBSERVER_SOCIAL_HISTORY_KEYS,
    OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS,
    OBSERVER_STRUCTURE_TYPES,
    OBSERVER_TOPIC_COUNT,
    OBSERVER_TRAIT_HISTORY_KEYS,
    OBSERVER_TRAIT_MAX_MILLI,
    OBSERVER_TRADE_RESOURCE_VOLUME_KEYS,
    OBSERVER_TRAIT_MIN_MILLI,
    build_diary_draft,
    build_record,
    chronicle_summary,
    diff_observation,
    load_record,
    next_focus,
    save_record,
    select_topics,
    should_persist,
    weekly_summary,
)
from ..game_switch import atomic_write_json
from ..new_corner_production import validate_record
from ..new_corner_runtime import CornerRuntimeError
from .base import AdapterError
from .new_corner_program import NewCornerProgramViewAdapter

VIEW_NAME = "ai-civilization-observer-view"
PENDING_FILENAME = "ai_civ_observer_pending.json"
RUNTIME_IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")
SOURCE_PRIORITY = ["moyogarden-passive-snapshot", "moyogarden-health", "moyogarden-meta"]
SOURCE_ACCESS_NOTE = (
    "Read-only passive GET observation. /api/events is intentionally not "
    "called because upstream currently marks activity there; events are "
    "filtered from passive snapshots instead. Adjacent-region census also uses "
    "individual passive snapshots, never /api/world/window."
)
MATERIAL_CONTRACT = {
    "observerContract": "ai-civ-observer-v1",
    "maxResponseBytes": OBSERVATION_MAX_BYTES,
    "maxTotalObservationBytes": OBSERVATION_MAX_TOTAL_BYTES,
    "maxHaloRegions": OBSERVER_MAX_HALO_REGIONS,
    "passiveSnapshotHeader": "x-moyo-prefetch: 1",
    "eventsEndpointUsed": False,
}
LABELS_POLICY = "Every generated segment must be labeled fact, analysis, forecast, or caveat."
MAX_TEXT_CHARS = 260
MAX_LIST_ITEMS = 8


def _clip(value, limit=MAX_TEXT_CHARS) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or "不明"


def _list(values, *, fallback: str, limit: int = MAX_LIST_ITEMS) -> list[str]:
    result = []
    for value in values:
        text = _clip(value, 180)
        if text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result or [fallback]


def _signed(value) -> str:
    if type(value) is not int or isinstance(value, bool):
        return "不明"
    return f"{value:+d}"


def _count(value) -> str:
    if type(value) is not int or isinstance(value, bool):
        return "不明"
    return str(value)


def _material_item(response) -> dict:
    raw = response.text.encode("utf-8")
    excerpt = _clip(response.text, 512)
    return {
        "url": response.url,
        "body_sha256": hashlib.sha256(raw).hexdigest(),
        "text_sha256": hashlib.sha256(raw).hexdigest(),
        "excerpt_sha256": hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
        "excerpt": excerpt,
        "query_indexes": [0],
    }


# 「文明新報」— 出来事を種別バッジつきの見出しにする（生の kind は表示しない）。
_HEADLINE_BADGES = {
    "births": "◆誕生", "deaths": "◆訃報", "population_delta": "◆人口",
    "cross_region_migration": "◆移住", "halo_population_shift": "◆周辺",
    "construction_started": "◆建設", "construction_progress": "◆建設",
    "construction_completed": "◆完成",
    "trade_completed": "◆交易", "trade_failed": "◆交易",
    "resource_gathered": "◆資源", "resources_deposited": "◆資源",
    "resource_depleted": "◆資源", "resource_pressure": "◆資源",
    "health_pressure": "◆健康", "pregnancy_lost": "◆健康",
    "faction_growth": "◆勢力", "faction_decline": "◆勢力",
    "role_shift": "◆役割", "structure_shift": "◆構造物",
    "agent_conversation": "◆会話", "agent_died": "◆訃報",
    "event_followup": "◆続報",
}

# エピソードタイトル — その回の主要出来事から決定論的に選ぶ（LLM不要）。
_EPISODE_TITLE_BY_KIND = (
    (("births",), "新しい命の芽吹き"),
    (("deaths",), "別れと継続"),
    (("cross_region_migration",), "新天地を目指す者"),
    (("construction_started", "construction_completed", "structure_shift"), "築く者たち"),
    (("trade_completed", "trade_failed"), "交易の季節"),
    (("resource_depleted", "resource_pressure"), "資源の試練"),
    (("health_pressure", "pregnancy_lost"), "忍び寄る影"),
    (("faction_growth", "faction_decline"), "勢力の盛衰"),
    (("population_delta",), "人口のうねり"),
    (("role_shift",), "役割の転換"),
    (("halo_population_shift",), "周辺のざわめき"),
    (("event_followup",), "続く出来事"),
)


def _episode_title(topics) -> str:
    for topic in topics or []:
        kind = topic.get("kind") if isinstance(topic, dict) else None
        for kinds, title in _EPISODE_TITLE_BY_KIND:
            if kind in kinds:
                return title
    return "静かな観測窓"


def _previous_episode_lines(previous) -> list[str]:
    """「前回のあらすじ」— 前回レコードのジャーナル末尾から再構成する。"""
    if not isinstance(previous, dict):
        return ["初回の観測 — これが第一回です。今回の記録が次回のあらすじになります。"]
    journal = previous.get("journal")
    if not isinstance(journal, list) or not journal or not isinstance(journal[-1], dict):
        return ["前回の観測記録にあらすじ用のジャーナルがありません。"]
    last = journal[-1]
    tick = last.get("tick")
    if type(tick) is not int or isinstance(tick, bool) or tick < 0:
        tick = None
    population = last.get("populationLiving")
    if type(population) is not int or isinstance(population, bool) or population < 0:
        population = None
    if tick is not None and population is not None:
        headline = f"前回の観測（tick {tick}）: 人口 {population} 体"
    elif tick is not None:
        headline = f"前回の観測（tick {tick}）"
    elif population is not None:
        headline = f"前回の観測: 人口 {population} 体"
    else:
        headline = "前回の観測"
    delta = last.get("populationDelta")
    if type(delta) is int:
        headline += f"（前回比 {_signed(delta)}）"
    births = last.get("births")
    deaths = last.get("deaths")
    if type(births) is int and type(deaths) is int:
        headline += f"、新規 {births} 体 / 消失 {deaths} 体"
    lines = [headline]
    topics = last.get("topics")
    if not isinstance(topics, list):
        topics = []
    for topic in topics[:3]:
        if isinstance(topic, dict):
            title = topic.get("title")
            if isinstance(title, str) and title.strip():
                kind = topic.get("kind")
                badge = (
                    _HEADLINE_BADGES.get(kind, "◆出来事")
                    if isinstance(kind, str)
                    else "◆出来事"
                )
                lines.append(f"{badge} {title.strip()}")
    if len(lines) == 1:
        lines.append("前回は紹介すべき変化なし。")
    return lines


def _next_episode_number(previous, record) -> int:
    """Monotonic episode number persisted on the observer record.

    Legacy records (before ``episodeNumber`` was persisted) seed the counter
    from their bounded history/journal length so the title no longer freezes
    at the 24-point history cap. A same-tick re-observation keeps the number.
    """
    if not isinstance(previous, dict):
        return 1
    stored = previous.get("episodeNumber")
    if type(stored) is int and not isinstance(stored, bool) and stored > 0:
        base = stored
    else:
        metrics_history = previous.get("metricsHistory")
        journal = previous.get("journal")
        base = max(
            len(metrics_history) if isinstance(metrics_history, list) else 0,
            len(journal) if isinstance(journal, list) else 0,
        )
        if base < 1:
            base = 1
    previous_tick = previous.get("tick")
    current_tick = record.get("tick") if isinstance(record, dict) else None
    if (type(previous_tick) is int and not isinstance(previous_tick, bool)
            and type(current_tick) is int and not isinstance(current_tick, bool)
            and current_tick == previous_tick):
        return base
    return base + 1


def _draft_episode_number(draft) -> int:
    value = draft.get("episodeNumber") if isinstance(draft, dict) else None
    if type(value) is int and not isinstance(value, bool) and value > 0:
        return value
    history = draft.get("metricsHistory") if isinstance(draft, dict) else None
    return max(1, len(history) if isinstance(history, list) else 0)


def _topic_texts(topics) -> list[str]:
    return _list(
        (f"{_HEADLINE_BADGES.get(topic['kind'], '◆出来事')} {topic['title']}"
         for topic in topics),
        fallback="本日は大きな出来事なし — 穏やかな観測窓でした。",
    )


def _why_it_matters(topics) -> str:
    kinds = {topic.get("kind") for topic in topics}
    if kinds & {"births", "deaths", "population_delta"}:
        return (
            "個体数や居住者集合の増減は、文明の成長・衰退・移住を追ううえで最も基本的な変化です。"
            "今後の定着や衰退を判断する基線になります。"
        )
    if kinds & {"construction_completed", "construction_started", "structure_shift", "trade_completed", "trade_failed", "resource_depleted"}:
        return (
            "建設・交易・資源のイベントは、世界の中で何が作られ、何が不足し、"
            "どこへ活動が移りつつあるかを示します。"
        )
    if topics:
        return "公開イベントの積み重ねから、世界の状態が静かに変化しているかを追跡できます。"
    return "変化が少ない観測窓も、文明が安定しているか停滞しているかを判断する材料になります。"


_SPARKLINE_BLOCKS = "▁▂▃▄▅▆▇█"


def _sparkline(values) -> str:
    low, high = min(values), max(values)
    if high == low:
        return _SPARKLINE_BLOCKS[0] * len(values)
    return "".join(
        _SPARKLINE_BLOCKS[round((value - low) * 7 / (high - low))]
        for value in values
    )


def _count_sparkline(values, maximum: int) -> str:
    """Zero-based count sparkline on one shared scale for all flow series."""

    if maximum <= 0:
        return _SPARKLINE_BLOCKS[0] * len(values)
    return "".join(
        _SPARKLINE_BLOCKS[round(value * 7 / maximum)]
        for value in values
    )


def _flow_sparkline_text(history) -> str | None:
    """Compact per-window demographic-flow trends on a shared count scale."""

    cross_keys = {"crossRegionArrivals", "crossRegionDepartures"}
    series = []
    cross_series_present = False
    for key, label in (
        ("newborns", "出生"),
        ("arrivals", "流入"),
        ("confirmedDeaths", "死亡確認"),
        ("unattributedDepartures", "未確認消失"),
        ("crossRegionArrivals", "跨地域流入"),
        ("crossRegionDepartures", "跨地域流出"),
    ):
        values = []
        for entry in history:
            if key not in entry:
                continue
            count = entry.get(key)
            if (type(count) is not int or isinstance(count, bool) or count < 0):
                return None
            values.append(count)
        if len(values) >= 2:
            cross_series_present = cross_series_present or key in cross_keys
            series.append((label, values[-12:]))
    if not series:
        return None
    maximum = max(value for _, values in series for value in values)
    rendered = " ".join(
        f"{label}{_count_sparkline(values, maximum)}"
        for label, values in series
    )
    prefix = "窓内訳・移住示唆" if cross_series_present else "窓内訳"
    return f"{prefix}(最大{maximum}) {rendered}"


_HALO_DIRECTION_LABELS = {
    "east": "東",
    "northEast": "北東",
    "northWest": "北西",
    "west": "西",
    "southWest": "南西",
    "southEast": "南東",
}


def _halo_metrics_text(metrics) -> str | None:
    halo = metrics.get("halo")
    if not isinstance(halo, dict) or halo.get("haloPresent") is not True:
        return None
    regions = list(halo.get("regions", []))
    if not regions:
        return None
    population_by_direction = "・".join(
        f"{_HALO_DIRECTION_LABELS.get(entry.get('direction'), entry.get('direction'))}{entry['populationLiving']}"
        for entry in regions
    )
    return (
        f"周辺リージョン{len(regions)}地域: "
        f"人口{sum(entry['populationLiving'] for entry in regions)}体（{population_by_direction}）"
        f"/構造物{sum(entry['activeStructures'] for entry in regions)}"
        f"・建設{sum(entry['buildingStructures'] for entry in regions)}"
    )


def _halo_population_delta_text(draft) -> str | None:
    rows = draft.get("haloPopulationDeltas")
    if not isinstance(rows, list) or not rows:
        return None
    parts = []
    for row in rows[:2]:
        if not isinstance(row, dict):
            return None
        direction = row.get("direction")
        before = row.get("populationBefore")
        after = row.get("populationAfter")
        delta = row.get("populationDelta")
        if (not isinstance(direction, str)
                or type(before) is not int or isinstance(before, bool)
                or type(after) is not int or isinstance(after, bool)
                or type(delta) is not int or isinstance(delta, bool)):
            return None
        parts.append(
            f"{_HALO_DIRECTION_LABELS.get(direction, direction)}{delta:+d}（{before}→{after}）"
        )
    if len(rows) > 2:
        parts.append(f"他{len(rows) - 2}地域")
    return "周辺人口変化: " + "・".join(parts)


def _role_metrics_suffix(metrics) -> str:
    roles = metrics.get("roles")
    if not isinstance(roles, dict):
        return ""
    counts = roles.get("counts")
    observed = roles.get("observedAgents")
    population = metrics.get("populationLiving")
    if (not isinstance(counts, dict) or not counts
            or type(observed) is not int or isinstance(observed, bool) or observed <= 0):
        return ""
    rows = sorted(counts.items(), key=lambda row: (-row[1], row[0]))
    parts = [f"{role}{count}" for role, count in rows[:3]]
    if len(rows) > 3:
        parts.append(f"他{len(rows) - 3}役割")
    suffix = " / 役割 " + "・".join(parts)
    if type(population) is int and not isinstance(population, bool) and observed != population:
        suffix += f"（観測{observed}/{population}体）"
    return suffix


_AGENT_ACTIVITY_LABELS = {
    "gathering": "採取",
    "gathering_wood": "木採",
    "gathering_stone": "石採",
    "gathering_food": "食採",
    "hauling": "搬送",
    "construction": "建設",
    "trading": "交易",
    "moving": "移動",
    "recovery": "休息",
    "waiting": "待機",
    "resource_shortage": "資源難",
    "other": "その他",
}

_AGENT_TASK_TYPE_LABELS = {
    "move": "移動",
    "gather": "採取",
    "build": "建設",
    "deposit": "搬送",
    "trade": "交易",
}


def _agent_task_assignment_totals(counts) -> tuple[dict, int, int]:
    """Aggregate fixed type totals and external assignments from valid counts."""

    type_totals = {}
    external = 0
    unassigned = counts.get("unassigned", 0)
    for task_type in OBSERVER_AGENT_TASK_TYPES:
        total = 0
        for source in OBSERVER_AGENT_TASK_SOURCES:
            count = counts.get(f"{task_type}_{source}", 0)
            total += count
            if source == "external":
                external += count
        type_totals[task_type] = total
    return type_totals, external, unassigned


def _reproductive_metrics_suffix(metrics) -> str:
    """Compact aggregate reproductive census; empty when upstream fields are absent."""

    lineage = metrics.get("lineage") if isinstance(metrics.get("lineage"), dict) else {}
    keys = (
        "reproductiveRoleObservedAgents", "gestationalAgents", "partnerAgents",
        "birthExperiencedAgents", "postpartumCooldownAgents",
    )
    values = []
    for key in keys:
        value = lineage.get(key)
        if type(value) is not int or isinstance(value, bool) or value < 0:
            return ""
        values.append(value)
    observed, gestational, partner, birth_experienced, postpartum = values
    if observed == 0 and birth_experienced == 0:
        return ""
    population = metrics.get("populationLiving")
    denominator = str(population) if type(population) is int else "不明"
    return (
        f" / 生殖{observed}/{denominator}(妊娠側{gestational}・相手側{partner})"
        f"・出産経験{birth_experienced}・産後待機{postpartum}"
    )


def _lineage_history_suffix(history) -> str:
    """Compact aggregate lineage/life-stage trend; empty when unobserved or invalid."""

    if not isinstance(history, (list, tuple)):
        return ""
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "lineageRecords" not in entry:
            continue
        if any(key not in entry for key in OBSERVER_LINEAGE_HISTORY_KEYS):
            return ""
        population = entry.get("populationLiving")
        if type(population) is not int or isinstance(population, bool) or population < 0:
            return ""
        values = {}
        for key in OBSERVER_LINEAGE_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or not 0 <= value <= 10000:
                return ""
            values[key] = value
        stage_sum = sum(values[key] for key in OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS)
        parented = values["lineageParentedAgents"]
        if stage_sum != population:
            return ""
        if any(values[key] > population for key in (
            "lineageRecords", "lineageParentedAgents", "lineageFamilyGroups",
            "lineageLargestSiblingGroup", "lineagePregnancies",
        )):
            return ""
        if values["lineageRecords"] == 0 and values["lineageMaxGeneration"] != 0:
            return ""
        if parented == 0 and (values["lineageFamilyGroups"] or values["lineageLargestSiblingGroup"]):
            return ""
        if (values["lineageFamilyGroups"] > parented
                or values["lineageLargestSiblingGroup"] > parented):
            return ""
        rows.append(values)
    if len(rows) < 2:
        return ""
    rows = rows[-8:]
    series = {
        "幼": [row["lineageInfantAgents"] for row in rows],
        "若": [row["lineageJuvenileAgents"] for row in rows],
        "成": [row["lineageAdultAgents"] for row in rows],
        "老": [row["lineageElderAgents"] for row in rows],
        "妊娠": [row["lineagePregnancies"] for row in rows],
    }
    maximum = max(value for values in series.values() for value in values)
    if maximum == 0 or all(len(set(values)) == 1 for values in series.values()):
        return ""
    rendered = " ".join(
        f"{label}{_count_sparkline(values, maximum)}"
        for label, values in series.items()
    )
    return f" / 系譜推移(最大{maximum}) {rendered}"


def _reproductive_history_suffix(history) -> str:
    """Compact aggregate reproductive-count trend; empty when unobserved or invalid."""

    if not isinstance(history, (list, tuple)):
        return ""
    keys = (
        "reproductiveRoleObservedAgents", "gestationalAgents", "partnerAgents",
        "birthExperiencedAgents", "postpartumCooldownAgents",
    )
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "birthExperiencedAgents" not in entry:
            continue
        if any(key not in entry for key in keys):
            return ""
        values = {}
        population = entry.get("populationLiving")
        for key in keys:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or not 0 <= value <= 10000:
                return ""
            values[key] = value
        if (type(population) is not int or isinstance(population, bool)
                or values["reproductiveRoleObservedAgents"] > population
                or values["birthExperiencedAgents"] > population):
            return ""
        if (values["gestationalAgents"] + values["partnerAgents"]
                != values["reproductiveRoleObservedAgents"]):
            return ""
        if values["postpartumCooldownAgents"] > values["birthExperiencedAgents"]:
            return ""
        rows.append(values)
    if len(rows) < 2:
        return ""
    rows = rows[-8:]
    series = {
        "観測": [row["reproductiveRoleObservedAgents"] for row in rows],
        "産経": [row["birthExperiencedAgents"] for row in rows],
        "産後": [row["postpartumCooldownAgents"] for row in rows],
    }
    maximum = max(value for values in series.values() for value in values)
    if maximum == 0:
        return ""
    rendered = " ".join(
        f"{label}{_count_sparkline(values, maximum)}({values[0]}→{values[-1]})"
        for label, values in series.items()
    )
    return f" / 生殖推移(最大{maximum}) {rendered}"


def _agent_activity_suffix(metrics) -> str:
    """Compact fixed-category activity census; raw upstream status is never shown."""

    activity = metrics.get("agentActivity")
    if not isinstance(activity, dict) or activity.get("activityPresent") is not True:
        return ""
    observed = activity.get("observedAgents")
    enabled = activity.get("autonomyEnabled")
    disabled = activity.get("autonomyDisabled")
    counts = activity.get("counts")
    if (not isinstance(counts, dict) or not counts
            or type(observed) is not int or isinstance(observed, bool) or observed <= 0
            or type(enabled) is not int or isinstance(enabled, bool) or enabled < 0
            or type(disabled) is not int or isinstance(disabled, bool) or disabled < 0
            or enabled + disabled != observed):
        return ""
    rows = []
    for category, count in counts.items():
        label = _AGENT_ACTIVITY_LABELS.get(category)
        if label is None or type(count) is not int or isinstance(count, bool) or count <= 0:
            return ""
        rows.append((category, label, count))
    if sum(row[2] for row in rows) != observed:
        return ""
    order = {category: index for index, category in enumerate(_AGENT_ACTIVITY_LABELS)}
    rows.sort(key=lambda row: (-row[2], order[row[0]]))
    shown = rows[:2]
    parts = [f"{label}{count}" for _category, label, count in shown]
    hidden_count = sum(row[2] for row in rows[2:])
    if hidden_count:
        parts.append(f"他{hidden_count}")
    population = metrics.get("populationLiving")
    coverage = ""
    if type(population) is int and not isinstance(population, bool) and observed != population:
        coverage = f"（観測{observed}/{population}体）"
    return (
        f" / 行動{coverage} " + "・".join(parts)
        + f" / 自律{enabled}・外部{disabled}"
    )


def _agent_task_assignment_suffix(metrics) -> str:
    """Compact fixed type/source task census; raw task fields are never shown."""

    assignments = metrics.get("agentTaskAssignments")
    if not isinstance(assignments, dict):
        return ""
    observed = assignments.get("observedAgents")
    counts = assignments.get("counts")
    if (not isinstance(counts, dict) or not counts
            or type(observed) is not int or isinstance(observed, bool) or observed <= 0):
        return ""
    for category, count in counts.items():
        if (category not in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY
                or type(count) is not int or isinstance(count, bool) or count <= 0):
            return ""
    if sum(counts.values()) != observed:
        return ""
    totals = _agent_task_assignment_totals(counts)
    type_totals, external, unassigned = totals
    rows = [
        (task_type, count)
        for task_type in OBSERVER_AGENT_TASK_TYPES
        if (count := type_totals[task_type]) > 0
    ]
    order = {task_type: index for index, task_type in enumerate(OBSERVER_AGENT_TASK_TYPES)}
    rows.sort(key=lambda row: (-row[1], order[row[0]]))
    parts = []
    if unassigned:
        parts.append(f"未{unassigned}")
    parts.extend(f"{_AGENT_TASK_TYPE_LABELS[task_type]}{count}" for task_type, count in rows[:2])
    hidden = sum(count for _task_type, count in rows[2:])
    if hidden:
        parts.append(f"他{hidden}")
    if not parts:
        return ""
    external_text = f"・外部{external}" if external else ""
    return f" / 任務 " + "・".join(parts) + external_text


def _agent_task_age_suffix(metrics) -> str:
    """Compact stale-task count; raw issued ticks are never shown."""

    age = metrics.get("agentTaskAge")
    if not isinstance(age, dict):
        return ""
    observed = age.get("observedAgents")
    counts = age.get("counts")
    if (not isinstance(counts, dict)
            or type(observed) is not int or isinstance(observed, bool) or observed < 0):
        return ""
    for bucket, count in counts.items():
        if (bucket not in OBSERVER_AGENT_TASK_AGE_BUCKETS
                or type(count) is not int or isinstance(count, bool) or count <= 0):
            return ""
    if sum(counts.values()) != observed:
        return ""
    stale = counts.get("stale", 0)
    if not stale:
        return ""
    return f" / 停滞任務{stale}"


def _resource_amount(value) -> int | None:
    return value if type(value) is int and not isinstance(value, bool) and value >= 0 else None


def _intervention_current_text(activity) -> str | None:
    """Compact window autonomy/goal command aggregate; never renders raw goals."""

    if not isinstance(activity, dict) or activity.get("classificationPresent") is not True:
        return None
    if "autonomyChangedEvents" not in activity:
        return None
    values = {}
    for key in OBSERVER_INTERVENTION_HISTORY_KEYS:
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values[key] = count
    total = values["autonomyChangedEvents"]
    classified = values["autonomyChangedClassifiedEvents"]
    if classified > total or values["autonomyEnabledEvents"] + values["autonomyDisabledEvents"] != classified:
        return None
    goal_total = values["goalChangedEvents"]
    if total == 0 and goal_total == 0:
        return None
    parts = []
    if total:
        detail = f"有効{values['autonomyEnabledEvents']}・無効{values['autonomyDisabledEvents']}"
        unknown = total - classified
        if unknown:
            detail += f"・不明{unknown}"
        parts.append(f"自律変更{total}（{detail}）")
    if goal_total:
        parts.append(f"目標変更{goal_total}")
    return "外部指示: " + " / ".join(parts)


def _intervention_trend_text(history) -> str | None:
    """Compact intervention-event count trends from metrics history."""

    series = []
    for key, label in (("autonomyChangedEvents", "自律"), ("goalChangedEvents", "目標")):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            series.append((label, values))
    if len(series) != 2:
        return None
    maximum = max(value for _label, values in series for value in values)
    if maximum == 0:
        return None
    return (
        f"外部指示推移(最大{maximum}): "
        + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in series)
    )


def _mortality_current_text(activity) -> str | None:
    """Compact window mortality aggregate; never renders actors or positions."""

    if not isinstance(activity, dict) or activity.get("classificationPresent") is not True:
        return None
    if "agentDiedEvents" not in activity:
        return None
    values = {}
    for key in OBSERVER_MORTALITY_HISTORY_KEYS:
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values[key] = count
    total = values["agentDiedEvents"]
    cause_classified = values["agentDiedCauseClassifiedEvents"]
    stage_classified = values["agentDiedLifeStageClassifiedEvents"]
    if cause_classified > total or stage_classified > total:
        return None
    if sum(values[key] for key in OBSERVER_MORTALITY_CAUSE_KEYS) != cause_classified:
        return None
    if sum(values[key] for key in OBSERVER_MORTALITY_LIFE_STAGE_KEYS) != stage_classified:
        return None
    if total == 0:
        return None

    cause_parts = [
        f"{label}{values[key]}"
        for key, label in zip(OBSERVER_MORTALITY_CAUSE_KEYS, ("寿命", "食料不足", "飢餓"))
        if values[key]
    ]
    unknown_causes = total - cause_classified
    if unknown_causes:
        cause_parts.append(f"死因不明{unknown_causes}")
    stage_parts = [
        f"{label}{values[key]}"
        for key, label in zip(OBSERVER_MORTALITY_LIFE_STAGE_KEYS, ("幼", "若", "成", "老"))
        if values[key]
    ]
    unknown_stages = total - stage_classified
    if unknown_stages:
        stage_parts.append(f"段不明{unknown_stages}")
    detail_parts = []
    if cause_parts:
        detail_parts.append("・".join(cause_parts))
    if stage_parts:
        detail_parts.append("・".join(stage_parts))
    detail = " / ".join(detail_parts)
    return f"死亡イベント{total}" + (f"（{detail}）" if detail else "")


def _mortality_trend_text(history) -> str | None:
    """Compact mortality-event cause trends from metrics history."""

    series = []
    for key, label in (
        ("agentDiedEvents", "計"),
        ("agentDiedNaturalLifespanEvents", "寿命"),
        ("agentDiedBasalFoodDeficitEvents", "食不足"),
        ("agentDiedStarvationEvents", "飢餓"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            series.append((label, values))
    if len(series) != 4:
        return None
    maximum = max(value for _, values in series for value in values)
    if maximum == 0:
        return None
    return (
        f"死亡推移(最大{maximum}): "
        + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in series)
    )


def _pregnancy_loss_current_text(activity) -> str | None:
    """Compact window pregnancy-loss aggregate; never renders parents or partners."""

    if not isinstance(activity, dict) or activity.get("classificationPresent") is not True:
        return None
    if "pregnancyLostEvents" not in activity:
        return None
    values = {}
    for key in OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS:
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values[key] = count
    total = values["pregnancyLostEvents"]
    outcome_classified = values["pregnancyLostOutcomeClassifiedEvents"]
    cause_classified = values["pregnancyLostDeathCauseClassifiedEvents"]
    if outcome_classified > total or cause_classified > total:
        return None
    if sum(values[key] for key in OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS) != outcome_classified:
        return None
    if sum(values[key] for key in OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS) != cause_classified:
        return None
    if total == 0:
        return None

    outcome_parts = [
        f"母体死{values[key]}"
        for key in OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS
        if values[key]
    ]
    unknown_outcomes = total - outcome_classified
    if unknown_outcomes:
        outcome_parts.append(f"結果不明{unknown_outcomes}")
    detail = "・".join(outcome_parts)
    return f"妊娠喪失{total}" + (f"（{detail}）" if detail else "")


def _pregnancy_loss_trend_text(history) -> str | None:
    """Compact pregnancy-loss event count trend from metrics history."""

    values = _trailing_resource_series(history, "pregnancyLostEvents")
    if len(values) < 2:
        return None
    maximum = max(values)
    if maximum == 0:
        return None
    return f"妊娠喪失推移{_count_sparkline(values, maximum)}（{values[0]}→{values[-1]}）"


def _structure_metrics_text(structures, history=()) -> str | None:
    """Compact aggregate structure census; never renders positions or factions."""

    if not isinstance(structures, dict):
        return None
    counts = structures.get("counts")
    observed = _resource_amount(structures.get("observedStructures"))
    active = _resource_amount(structures.get("active"))
    building = _resource_amount(structures.get("building"))
    if not isinstance(counts, dict) or observed is None or active is None or building is None:
        return None
    if observed == 0:
        return "構造物: まだ観測されない。"

    def row_count(structure_type, status):
        row = counts.get(structure_type)
        if not isinstance(row, dict):
            return 0
        value = _resource_amount(row.get(status))
        return value or 0

    active_parts = [
        f"{structure_type}稼働{row_count(structure_type, 'active')}"
        for structure_type in OBSERVER_STRUCTURE_TYPES
        if row_count(structure_type, "active")
    ]
    building_parts = [
        f"{structure_type}建設中{row_count(structure_type, 'building')}"
        for structure_type in OBSERVER_STRUCTURE_TYPES
        if row_count(structure_type, "building")
    ]
    active_text = "・".join(active_parts) if active_parts else "稼働なし"
    building_text = "・".join(building_parts) if building_parts else "建設中なし"
    text = f"構造物: {active_text} / {building_text}（計{observed}）"
    totals = _trailing_resource_series(history, "observedStructures")
    building_series = _trailing_resource_series(history, "buildingStructures")
    if len(totals) >= 2 and len(building_series) >= 2:
        maximum = max(max(totals), max(building_series))
        if maximum > 0:
            text += (
                f" / 推移(最大{maximum}): "
                f"計{_count_sparkline(totals, maximum)} "
                f"建設{_count_sparkline(building_series, maximum)}"
            )
    construction_series = []
    for key, label in (
        ("constructionStartedEvents", "開始"),
        ("constructionProgressEvents", "進行"),
        ("constructionCompletedEvents", "完成"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            construction_series.append((label, values))
    if len(construction_series) == 3:
        construction_max = max(value for _, values in construction_series for value in values)
        if construction_max > 0:
            text += (
                f" / 建設イベント(最大{construction_max}): "
                + " ".join(f"{label}{_count_sparkline(values, construction_max)}" for label, values in construction_series)
            )
    return text


def _resource_part(triple: dict | None, kind: str, *, present: bool) -> str:
    if not present or not isinstance(triple, dict):
        return "未観測"
    value = _resource_amount(triple.get(kind))
    return str(value) if value is not None else "未観測"


def _vitals_current_text(vitals) -> str | None:
    """Compact aggregate HP census; never renders per-agent hit points."""

    if not isinstance(vitals, dict):
        return None
    keys = (
        "hpObservedAgents", "hpTotal", "hpMin", "hpMax",
        "hpUnder20Agents", "hp20To69Agents", "hp70To99Agents", "hp100Agents",
    )
    values = []
    for key in keys:
        value = _resource_amount(vitals.get(key))
        if value is None:
            return None
        values.append(value)
    observed, total, minimum, maximum, under20, mid, high, full = values
    if observed == 0:
        return "健康: 生存個体は観測されない。"
    if minimum < 1 or minimum > maximum or sum((under20, mid, high, full)) != observed:
        return None
    average = total / observed
    return (
        f"健康: HP平均{average:.1f}・範囲{minimum}〜{maximum}・"
        f"20未満{under20}体・70以上{high + full}体"
    )


def _vitals_trend_text(history) -> str | None:
    """Compact aggregate HP-total and low-HP-count trends."""

    totals = _trailing_resource_series(history, "hpTotal")
    under20 = _trailing_resource_series(history, "hpUnder20Agents")
    if len(totals) < 2 and len(under20) < 2:
        return None
    parts = []
    if len(totals) >= 2:
        parts.append(f"総量{_sparkline(totals)}（{totals[0]}→{totals[-1]}）")
    if len(under20) >= 2:
        maximum = max(under20)
        parts.append(f"20未満(最大{maximum}){_count_sparkline(under20, maximum)}")
    return "HP推移: " + " / ".join(parts)


def _energy_vitals_text(metrics) -> str | None:
    """Compact aggregate energy census; never renders per-agent values."""

    if not isinstance(metrics, dict) or metrics.get("energyVitalsPresent") is not True:
        return None
    keys = (
        "observedAgents", "energyTotal", "energyMin", "energyMax",
        "energyExhaustedAgents", "energyLowAgents", "energyMidAgents", "energyHighAgents",
    )
    values = []
    for key in keys:
        value = _resource_amount(metrics.get(key))
        if value is None:
            return None
        values.append(value)
    observed, total, minimum, maximum, exhausted, low, mid, high = values
    if observed == 0:
        return None
    if minimum > maximum or sum((exhausted, low, mid, high)) != observed:
        return None
    average = total / observed
    return (
        f"エネルギー: 平均{average:.1f}・範囲{minimum}〜{maximum}・"
        f"0が{exhausted}体・1〜24が{low}体・75以上が{high}体"
    )


def _inventory_capacity_text(metrics) -> str | None:
    """Compact aggregate carrying-capacity pressure; hidden while unobserved."""

    if not isinstance(metrics, dict) or metrics.get("inventoryCapacityPresent") is not True:
        return None
    observed = _resource_amount(metrics.get("observedAgents"))
    total_capacity = _resource_amount(metrics.get("totalCapacity"))
    total_load = _resource_amount(metrics.get("totalLoad"))
    full = _resource_amount(metrics.get("fullAgents"))
    minimum = _resource_amount(metrics.get("minCapacity"))
    maximum = _resource_amount(metrics.get("maxCapacity"))
    values = (observed, total_capacity, total_load, full, minimum, maximum)
    if any(value is None or value < 0 for value in values) or observed == 0:
        return None
    if full > observed or total_load > total_capacity or minimum > maximum:
        return None
    return (
        f"携行容量: {total_load}/{total_capacity}・満載{full}/{observed}体"
        f"（{minimum}〜{maximum}）"
    )


def _structure_storage_text(metrics) -> str | None:
    """Compact aggregate active-structure storage; no positions or owners."""

    if not isinstance(metrics, dict) or metrics.get("structureStoragePresent") is not True:
        return None
    keys = (
        "observedStructures", "capacityTotal", "storedWood", "storedStone", "storedFood",
        "fullStructures", "foodPositiveStructures",
    )
    values = []
    for key in keys:
        value = _resource_amount(metrics.get(key))
        if value is None:
            return None
        values.append(value)
    observed, capacity, wood, stone, food, full, food_positive = values
    stored_total = wood + stone + food
    if (observed == 0 or not observed * 120 <= capacity <= observed * 500
            or full > observed or food_positive > observed):
        return None
    return (
        f"構造物保管: 食{food}・木{wood}・石{stone} / "
        f"{stored_total}/{capacity}・満杯{full}/{observed}・食あり{food_positive}"
    )


def _structure_storage_trend_text(history) -> str | None:
    """Compact trailing active-structure storage utilization/food trend."""

    rows = []
    for entry in reversed(history if isinstance(history, (list, tuple)) else ()):
        if not isinstance(entry, dict):
            break
        observed = _resource_amount(entry.get("structureStorageObservedStructures"))
        capacity = _resource_amount(entry.get("structureStorageCapacityTotal"))
        wood = _resource_amount(entry.get("structureStorageStoredWood"))
        stone = _resource_amount(entry.get("structureStorageStoredStone"))
        food = _resource_amount(entry.get("structureStorageStoredFood"))
        full = _resource_amount(entry.get("structureStorageFullStructures"))
        food_positive = _resource_amount(entry.get("structureStorageFoodPositiveStructures"))
        if any(value is None for value in (observed, capacity, wood, stone, food, full, food_positive)):
            break
        stored_total = wood + stone + food
        if (observed == 0 or not observed * 120 <= capacity <= observed * 500
                or full > observed or food_positive > observed):
            break
        rows.append((capacity, stored_total, food))
        if len(rows) == 8:
            break
    if len(rows) < 2:
        return None
    rows.reverse()
    food_values = [row[2] for row in rows]
    utilization = [round(row[1] * 100 / row[0]) for row in rows]
    return (
        f"構造物保管推移: 利用率{utilization[0]}%→{utilization[-1]}%・"
        f"食{_count_sparkline(food_values, max(food_values))}（{food_values[0]}→{food_values[-1]}）"
    )


def _inventory_composition_text(metrics) -> str | None:
    """Compact aggregate inventory-shape census; no per-agent inventory."""

    if not isinstance(metrics, dict) or metrics.get("inventoryCompositionPresent") is not True:
        return None
    keys = ("observedAgents", "emptyAgents", "foodOnlyAgents", "materialOnlyAgents", "mixedAgents")
    values = []
    for key in keys:
        value = _resource_amount(metrics.get(key))
        if value is None:
            return None
        values.append(value)
    observed, empty, food_only, material_only, mixed = values
    if observed == 0 or sum((empty, food_only, material_only, mixed)) != observed:
        return None
    return f"携行構成: 空{empty}・食のみ{food_only}・資材のみ{material_only}・混在{mixed}"


def _inventory_composition_trend_text(history) -> str | None:
    """Compact trailing inventory-shape trend with fixed categories."""

    rows = []
    for entry in reversed(history if isinstance(history, (list, tuple)) else ()):
        if not isinstance(entry, dict):
            break
        observed = _resource_amount(entry.get("inventoryCompositionObservedAgents"))
        empty = _resource_amount(entry.get("inventoryEmptyAgents"))
        food_only = _resource_amount(entry.get("inventoryFoodOnlyAgents"))
        material_only = _resource_amount(entry.get("inventoryMaterialOnlyAgents"))
        mixed = _resource_amount(entry.get("inventoryMixedAgents"))
        if any(value is None for value in (observed, empty, food_only, material_only, mixed)):
            break
        if observed == 0 or sum((empty, food_only, material_only, mixed)) != observed:
            break
        rows.append((empty, mixed))
        if len(rows) == 8:
            break
    if len(rows) < 2:
        return None
    rows.reverse()
    empty_values = [row[0] for row in rows]
    mixed_values = [row[1] for row in rows]
    return (
        f"携行構成推移: 空{_count_sparkline(empty_values, max(empty_values))}"
        f"（{empty_values[0]}→{empty_values[-1]}）・"
        f"混在{_count_sparkline(mixed_values, max(mixed_values))}"
        f"（{mixed_values[0]}→{mixed_values[-1]}）"
    )


def _inventory_capacity_trend_text(history) -> str | None:
    """Compact trailing capacity utilization/full-inventory trend."""

    rows = []
    for entry in reversed(history if isinstance(history, (list, tuple)) else ()):
        if not isinstance(entry, dict):
            break
        observed = _resource_amount(entry.get("inventoryCapacityObservedAgents"))
        capacity = _resource_amount(entry.get("inventoryCapacityTotal"))
        load = _resource_amount(entry.get("inventoryLoadTotal"))
        full = _resource_amount(entry.get("inventoryFullAgents"))
        if any(value is None for value in (observed, capacity, load, full)):
            break
        if observed == 0 or full > observed or capacity < observed or load > capacity:
            break
        rows.append((observed, capacity, load, full))
        if len(rows) == 8:
            break
    if len(rows) < 2:
        return None
    rows.reverse()
    full_values = [row[3] for row in rows]
    utilization = [round(row[2] * 100 / row[1]) for row in rows]
    return (
        f"携行容量推移: 満載{_count_sparkline(full_values, max(full_values))}"
        f"（{full_values[0]}→{full_values[-1]}）・利用率{utilization[0]}%→{utilization[-1]}%"
    )


def _resource_flow_current_text(activity) -> str | None:
    """Compact window resource-flow totals; never renders positions or actors."""

    if not isinstance(activity, dict) or activity.get("classificationPresent") is not True:
        return None
    if "resourceGatheredEvents" not in activity:
        return None

    def count(key):
        value = activity.get(key)
        if type(value) is not int or isinstance(value, bool) or value < 0:
            return None
        return value

    groups = (
        ("resourceGathered", "採取", OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS),
        ("resourcesDeposited", "保管", OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS),
        ("resourceDepleted", "枯渇", OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS),
    )
    parts = []
    for prefix, label, value_keys in groups:
        total_events = count(f"{prefix}Events")
        classified = count(f"{prefix}ClassifiedEvents")
        if (total_events is None or classified is None or classified > total_events
                or total_events > OBSERVATION_MAX_EVENTS_PER_RUN):
            return None
        values = []
        for key in value_keys:
            value = count(key)
            if value is None:
                return None
            values.append(value)
        if prefix != "resourceDepleted":
            volume_cap = classified * OBSERVER_AGENT_CAPACITY_MAX
            if any(value > volume_cap for value in values) or (classified and sum(values) < classified):
                return None
        elif sum(values) != classified:
            return None
        kind_parts = [
            f"{kind_label}{value}"
            for value, kind_label in zip(values, ("木", "石", "食"))
            if value
        ]
        if kind_parts:
            parts.append(f"{label}(" + "・".join(kind_parts) + ")")
        unclassified = total_events - classified
        if unclassified:
            parts.append(f"{label}不明{unclassified}")
    if not parts:
        return None
    return "窓内資源: " + "・".join(parts)


def _resource_census_lines(resources, history=(), vitals=None, structures=None, inventory_capacity=None, energy_vitals=None, inventory_composition=None, structure_storage=None, activity=None) -> list[str]:
    """Compact aggregate resource facts; unknown data is never rendered as zero."""

    if not isinstance(resources, dict):
        return ["資源・食料 census はまだ観測できない。"]
    agent_present = resources.get("agentFieldsPresent") is True
    faction_present = resources.get("factionResourcesPresent") is True
    carried = resources.get("carried")
    stored = resources.get("stored")
    tile = resources.get("tile")
    capacity = resources.get("tileCapacity")
    if not isinstance(tile, dict) or not isinstance(capacity, dict):
        return ["資源・食料 census はまだ観測できない。"]

    def tile_text(kind: str) -> str:
        amount = _resource_amount(tile.get(kind))
        maximum = _resource_amount(capacity.get(kind))
        if amount is None or maximum is None:
            return "未観測"
        return f"{amount}/{maximum}"

    lines = [
        "食料: "
        f"携帯{_resource_part(carried, 'food', present=agent_present)}・"
        f"備蓄{_resource_part(stored, 'food', present=faction_present)}・"
        f"地表{tile_text('food')}",
        "木材: "
        f"携帯{_resource_part(carried, 'wood', present=agent_present)}・"
        f"備蓄{_resource_part(stored, 'wood', present=faction_present)}・"
        f"地表{tile_text('wood')} / 石材: "
        f"携帯{_resource_part(carried, 'stone', present=agent_present)}・"
        f"備蓄{_resource_part(stored, 'stone', present=faction_present)}・"
        f"地表{tile_text('stone')}",
    ]
    tile_positive = resources.get("tilePositive")
    tile_depleted = resources.get("tileDepleted")
    if isinstance(tile_positive, dict) and isinstance(tile_depleted, dict):
        availability_parts = []
        availability_valid = True
        for kind, label in (("wood", "木"), ("stone", "石"), ("food", "食")):
            positive = _resource_amount(tile_positive.get(kind))
            depleted = _resource_amount(tile_depleted.get(kind))
            if positive is None or depleted is None:
                availability_valid = False
                break
            availability_parts.append(f"{label}{positive}/{positive + depleted}")
        if availability_valid:
            lines[1] += " / 地表タイル: " + "・".join(availability_parts)
    flow_current = _resource_flow_current_text(activity)
    if flow_current is not None:
        lines[1] += " / " + flow_current
    energy_current = _energy_vitals_text(energy_vitals)
    if agent_present:
        no_food = _resource_amount(resources.get("noCarriedFoodAgents"))
        zero_energy = _resource_amount(resources.get("energyZeroAgents"))
        if no_food is not None and zero_energy is not None:
            if energy_current is not None:
                lines.append(f"個体状態: 携帯食0が{no_food}体 / {energy_current}")
            else:
                lines.append(f"個体状態: 携帯食0が{no_food}体・エネルギー0が{zero_energy}体")
        else:
            lines.append("個体状態: 携帯食・エネルギーの集計は未観測。")
    elif energy_current is not None:
        lines.append(f"個体状態: 携帯食は未観測 / {energy_current}")
    else:
        lines.append("個体状態: 携帯食・エネルギーは未観測。")
    inventory_capacity_text = _inventory_capacity_text(inventory_capacity)
    if inventory_capacity_text is not None:
        lines.append(inventory_capacity_text)
    inventory_capacity_trend = _inventory_capacity_trend_text(history)
    if inventory_capacity_trend is not None:
        lines.append(inventory_capacity_trend)
    inventory_composition_text = _inventory_composition_text(inventory_composition)
    if inventory_composition_text is not None:
        lines.append(inventory_composition_text)
    inventory_composition_trend = _inventory_composition_trend_text(history)
    if inventory_composition_trend is not None:
        lines.append(inventory_composition_trend)
    structure_storage_text = _structure_storage_text(structure_storage)
    if structure_storage_text is not None:
        lines.append(structure_storage_text)
    structure_storage_trend = _structure_storage_trend_text(history)
    if structure_storage_trend is not None:
        lines.append(structure_storage_trend)
    vitals_current = _vitals_current_text(vitals)
    if vitals_current is not None:
        lines.append(vitals_current)
    vitals_trend = _vitals_trend_text(history)
    if vitals_trend is not None:
        lines.append(vitals_trend)
    structure_text = _structure_metrics_text(structures, history)
    if structure_text is not None:
        lines.append(structure_text)
    lines.extend(_resource_trend_lines(history))
    return lines


def _trailing_resource_series(history, key: str) -> list[int]:
    """Trailing contiguous values for one resource-history series."""

    if not isinstance(history, (list, tuple)):
        return []
    values = []
    for entry in reversed(history):
        if not isinstance(entry, dict) or key not in entry:
            break
        value = _resource_amount(entry.get(key))
        if value is None:
            return []
        values.append(value)
    values.reverse()
    return values[-12:]


def _resource_trend_lines(history) -> list[str]:
    """Zero-based compact food-security trends inside the resource frame."""

    food_series = []
    for key, label in (
        ("carriedFood", "携帯"),
        ("storedFood", "備蓄"),
        ("tileFood", "地表"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            food_series.append((label, values))
    lines = []
    resource_trend_parts = []
    if food_series:
        maximum = max(value for _, values in food_series for value in values)
        resource_trend_parts.append(
            f"食料推移(最大{maximum}): "
            + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in food_series)
        )

    def combined_material_series(keys):
        series = [_trailing_resource_series(history, key) for key in keys]
        if not series or any(len(values) != len(series[0]) for values in series):
            return []
        return [sum(values) for values in zip(*series)]

    material_series = []
    for keys, label in (
        (("carriedWood", "carriedStone"), "携帯"),
        (("storedWood", "storedStone"), "備蓄"),
        (("tileWood", "tileStone"), "地表"),
    ):
        values = combined_material_series(keys)
        if len(values) >= 2:
            material_series.append((label, values))
    if material_series:
        maximum = max(value for _, values in material_series for value in values)
        resource_trend_parts.append(
            f"資材推移(最大{maximum}): "
            + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in material_series)
        )
    volume_series = [_trailing_resource_series(history, key) for key in OBSERVER_TRADE_RESOURCE_VOLUME_KEYS]
    if volume_series and all(len(values) == len(volume_series[0]) for values in volume_series):
        volume_totals = [sum(values) for values in zip(*volume_series)]
        if len(volume_totals) >= 2:
            resource_trend_parts.append(
                f"交易量{_sparkline(volume_totals)}（{volume_totals[0]}→{volume_totals[-1]}）"
            )
    depleted_keys = [key for key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS if "Depleted" in key]
    depleted_series = [_trailing_resource_series(history, key) for key in depleted_keys]
    if depleted_series and all(len(values) == len(depleted_series[0]) for values in depleted_series):
        depleted_totals = [sum(values) for values in zip(*depleted_series)]
        if len(depleted_totals) >= 2:
            resource_trend_parts.append(
                f"枯渇タイル{_count_sparkline(depleted_totals, max(depleted_totals))}"
                f"（{depleted_totals[0]}→{depleted_totals[-1]}）"
            )
    def combined_series(keys):
        series = [_trailing_resource_series(history, key) for key in keys]
        if not series or any(len(values) != len(series[0]) for values in series):
            return []
        return [sum(values) for values in zip(*series)]

    for keys, label in (
        (OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS, "採取量"),
        (OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS, "保管量"),
    ):
        totals = combined_series(keys)
        if len(totals) >= 2:
            resource_trend_parts.append(f"{label}{_sparkline(totals)}（{totals[0]}→{totals[-1]}）")
    depletion_event_totals = combined_series(OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS)
    if len(depletion_event_totals) >= 2:
        resource_trend_parts.append(
            f"枯渇発生{_count_sparkline(depletion_event_totals, max(depletion_event_totals))}"
            f"（{depletion_event_totals[0]}→{depletion_event_totals[-1]}）"
        )
    if resource_trend_parts:
        lines.append(" / ".join(resource_trend_parts))
    agent_series = []
    for key, label in (
        ("noCarriedFoodAgents", "食0"),
        ("energyZeroAgents", "エネ0"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            agent_series.append((label, values))
    if agent_series:
        maximum = max(value for _, values in agent_series for value in values)
        line = (
            f"個体状態推移(最大{maximum}): "
            + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in agent_series)
        )
        energy_totals = _trailing_resource_series(history, "energyTotal")
        if len(energy_totals) >= 2:
            line += f" / エネ総量{_sparkline(energy_totals)}（{energy_totals[0]}→{energy_totals[-1]}）"
        lines.append(line)
    return lines


def _activity_trend_text(history) -> str | None:
    """Zero-based compact trade/conversation event trends from metrics history."""

    series = []
    for key, label in (
        ("agentConversationEvents", "会話"),
        ("tradeCompletedEvents", "成立"),
        ("tradeFailedEvents", "失敗"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            series.append((label, values))
    if not series:
        return None
    maximum = max(value for _, values in series for value in values)
    text = (
        f"交流・交易推移(最大{maximum}): "
        + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in series)
    )

    def combined_topic_series(keys):
        series_for_group = [_trailing_resource_series(history, key) for key in keys]
        if not series_for_group or any(len(values) != len(series_for_group[0]) for values in series_for_group):
            return []
        return [sum(values) for values in zip(*series_for_group)]

    topic_series = []
    for keys, label in (
        (("conversationWarningEvents", "conversationResourceReportEvents", "conversationSupplyShortageEvents"), "資需"),
        (("conversationConstructionEvents", "conversationLogisticsEvents"), "建搬"),
        (("conversationTradeEvents",), "交易"),
        (("conversationGoalEvents",), "目標"),
    ):
        values = combined_topic_series(keys)
        if len(values) >= 2:
            topic_series.append((label, values))
    if topic_series:
        maximum = max(value for _, values in topic_series for value in values)
        text += (
            f" / 会話話題推移(最大{maximum}): "
            + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in topic_series)
        )
    return text


def _activity_current_text(activity) -> str | None:
    if not isinstance(activity, dict) or activity.get("classificationPresent") is not True:
        return None
    values = []
    for key in OBSERVER_ACTIVITY_HISTORY_KEYS:
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values.append(count)
    conversation, completed, failed = values
    text = f"交流・交易: 会話{conversation}・交易成立{completed}・失敗{failed}（公開イベント窓）"
    if "conversationTopicClassifiedEvents" not in activity:
        return text
    classified = activity.get("conversationTopicClassifiedEvents")
    if type(classified) is not int or isinstance(classified, bool) or not 0 <= classified <= conversation:
        return None
    topic_parts = []
    topic_total = 0
    for key, label in (
        ("conversationWarningEvents", "警告"),
        ("conversationResourceReportEvents", "資源"),
        ("conversationConstructionEvents", "建設"),
        ("conversationLogisticsEvents", "搬送"),
        ("conversationTradeEvents", "交易"),
        ("conversationSupplyShortageEvents", "不足"),
        ("conversationGoalEvents", "目標"),
    ):
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        topic_total += count
        if count:
            topic_parts.append(f"{label}{count}")
    if topic_total != classified:
        return None
    unclassified = conversation - classified
    if unclassified:
        topic_parts.append(f"未分類{unclassified}")
    if topic_parts:
        text += f" / 話題: {'・'.join(topic_parts)}"
    if "tradeResourceClassifiedEvents" not in activity:
        return text
    classified_trade = activity.get("tradeResourceClassifiedEvents")
    if type(classified_trade) is not int or isinstance(classified_trade, bool) or not 0 <= classified_trade <= completed:
        return None
    volumes = {}
    for key in OBSERVER_TRADE_RESOURCE_VOLUME_KEYS:
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        volumes[key] = count
    volume_cap = classified_trade * OBSERVER_AGENT_CAPACITY_MAX
    if any(count > volume_cap for count in volumes.values()):
        return None

    def resource_parts(prefix):
        return [
            f"{label}{volumes[f'{prefix}{kind.capitalize()}']}"
            for kind, label in (("wood", "木"), ("stone", "石"), ("food", "食"))
            if volumes[f"{prefix}{kind.capitalize()}"]
        ]

    volume_parts = []
    offer_parts = resource_parts("tradeOffer")
    request_parts = resource_parts("tradeRequest")
    if offer_parts:
        volume_parts.append("供(" + "・".join(offer_parts) + ")")
    if request_parts:
        volume_parts.append("求(" + "・".join(request_parts) + ")")
    unclassified_trade = completed - classified_trade
    if unclassified_trade:
        volume_parts.append(f"量不明{unclassified_trade}")
    if volume_parts:
        text += f" / 交易資源: {'・'.join(volume_parts)}"
    if "constructionStartedEvents" not in activity:
        return text
    construction_counts = []
    for key in ("constructionStartedEvents", "constructionProgressEvents", "constructionCompletedEvents"):
        count = activity.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        construction_counts.append(count)
    started, progress, completed_construction = construction_counts
    construction_parts = [f"開始{started}", f"進行{progress}", f"完成{completed_construction}"]

    def type_parts(type_keys, classified_key, total):
        classified = activity.get(classified_key)
        if type(classified) is not int or isinstance(classified, bool) or not 0 <= classified <= total:
            return None
        values = []
        for key in type_keys:
            count = activity.get(key)
            if type(count) is not int or isinstance(count, bool) or count < 0:
                return None
            values.append(count)
        if sum(values) != classified:
            return None
        parts = [
            f"{label}{count}"
            for count, label in zip(values, OBSERVER_STRUCTURE_TYPES)
            if count
        ]
        unclassified = total - classified
        if unclassified:
            parts.append(f"種不明{unclassified}")
        return parts

    started_types = type_parts(
        OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS,
        "constructionStartedClassifiedEvents", started,
    )
    completed_types = type_parts(
        OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS,
        "constructionCompletedClassifiedEvents", completed_construction,
    )
    if started_types is None or completed_types is None:
        return None
    if started_types:
        construction_parts[0] += "(" + "・".join(started_types) + ")"
    if completed_types:
        construction_parts[2] += "(" + "・".join(completed_types) + ")"
    if started or progress or completed_construction:
        text += f" / 建設: {'・'.join(construction_parts)}"
    return text


def _social_current_text(social) -> str | None:
    """Compact aggregate social-memory census; never renders individual edges."""

    if not isinstance(social, dict) or social.get("socialMemoryPresent") is not True:
        return None
    values = []
    for key in OBSERVER_SOCIAL_HISTORY_KEYS:
        count = social.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values.append(count)
    observed, with_memory, entries, reciprocal, full = values
    if observed < 1 or with_memory > observed or full > with_memory:
        return None
    return (
        f"社会関係: 記憶{entries}件・往復{reciprocal}組・"
        f"保持{with_memory}/{observed}体（上限8到達{full}）"
    )


def _social_recency_current_text(recency) -> str | None:
    """Compact aggregate interaction-recency census; no edges or raw ticks."""

    if not isinstance(recency, dict) or recency.get("socialRecencyPresent") is not True:
        return None
    values = []
    for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
        count = recency.get(key)
        if type(count) is not int or isinstance(count, bool) or count < 0:
            return None
        values.append(count)
    memory, active, recent, dormant = values
    if active + recent + dormant != memory:
        return None
    return f"鮮度: 96内{active}・97-960:{recent}・休眠{dormant}"


def _social_trend_text(history) -> str | None:
    """Zero-based compact social-memory trends from metrics history."""

    series = []
    for key, label in (
        ("socialObservedAgents", "対象"),
        ("socialAgentsWithMemory", "保持"),
        ("socialMemoryEntries", "記憶"),
        ("socialReciprocalPairs", "往復"),
        ("socialMemoryFullAgents", "上限"),
        ("socialRecencyActiveEdges", "96内"),
        ("socialRecencyRecentEdges", "97-960"),
        ("socialRecencyDormantEdges", "休眠"),
    ):
        values = _trailing_resource_series(history, key)
        if len(values) >= 2:
            series.append((label, values))
    if not series:
        return None
    maximum = max(value for _, values in series for value in values)
    return (
        f"関係推移(最大{maximum}): "
        + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in series)
    )


def _agent_activity_trend_text(history) -> str | None:
    """Changed fixed-category activity/autonomy census trends, without raw status."""

    if not isinstance(history, (list, tuple)):
        return None
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "agentActivityObservedAgents" not in entry:
            continue
        if set(OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS) - set(entry):
            return None
        values = {}
        for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return None
            values[key] = value
        observed = values["agentActivityObservedAgents"]
        autonomy_sum = (
            values["agentActivityAutonomyEnabledAgents"]
            + values["agentActivityAutonomyDisabledAgents"]
        )
        category_sum = sum(
            values[OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY[category]]
            for category in OBSERVER_AGENT_ACTIVITY_CATEGORIES
        )
        if autonomy_sum != observed or category_sum != observed:
            return None
        rows.append(values)
    if len(rows) < 2:
        return None
    rows = rows[-8:]

    def series_for(key):
        return [row[key] for row in rows]

    series = []
    for key, label in (
        ("agentActivityAutonomyEnabledAgents", "自律"),
        ("agentActivityAutonomyDisabledAgents", "外部"),
    ):
        values = series_for(key)
        if len(set(values)) > 1:
            series.append((label, values, 0))
    category_rows = []
    for index, category in enumerate(OBSERVER_AGENT_ACTIVITY_CATEGORIES):
        key = OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY[category]
        values = series_for(key)
        if len(set(values)) > 1 and max(values) > 0:
            category_rows.append((max(values) - min(values), index, _AGENT_ACTIVITY_LABELS[category], values))
    category_rows.sort(key=lambda row: (-row[0], row[1]))
    for _spread, index, label, values in category_rows[:3]:
        series.append((label, values, index + 2))
    if not series:
        return None
    series.sort(key=lambda row: row[2])
    maximum = max(value for _label, values, _index in series for value in values)
    if maximum == 0:
        return None
    rendered = " ".join(
        f"{label}{_count_sparkline(values, maximum)}({values[0]}→{values[-1]})"
        for label, values, _index in series
    )
    return f"行動推移(最大{maximum}) {rendered}"


def _agent_task_assignment_trend_text(history) -> str | None:
    """Changed fixed task type/source census trends, without raw task fields."""

    if not isinstance(history, (list, tuple)):
        return None
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "agentTaskAssignmentObservedAgents" not in entry:
            continue
        if set(OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS) - set(entry):
            return None
        values = {}
        for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return None
            values[key] = value
        observed = values["agentTaskAssignmentObservedAgents"]
        category_sum = sum(
            values[OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY[category]]
            for category in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY
        )
        population = entry.get("populationLiving")
        if category_sum != observed or observed != population:
            return None
        rows.append(values)
    if len(rows) < 2:
        return None
    rows = rows[-8:]

    def source_key(task_type, source):
        return OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY[f"{task_type}_{source}"]

    def type_series(task_type):
        return [
            sum(row[source_key(task_type, source)] for source in OBSERVER_AGENT_TASK_SOURCES)
            for row in rows
        ]

    candidates = []
    for index, task_type in enumerate(OBSERVER_AGENT_TASK_TYPES):
        values = type_series(task_type)
        if len(set(values)) > 1 and max(values) > 0:
            candidates.append((max(values) - min(values), index, _AGENT_TASK_TYPE_LABELS[task_type], values))
    unassigned_key = OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY["unassigned"]
    unassigned_values = [row[unassigned_key] for row in rows]
    if len(set(unassigned_values)) > 1:
        candidates.append((max(unassigned_values) - min(unassigned_values), 90, "未", unassigned_values))
    external_values = [
        sum(row[source_key(task_type, "external")] for task_type in OBSERVER_AGENT_TASK_TYPES)
        for row in rows
    ]
    if len(set(external_values)) > 1 and max(external_values) > 0:
        candidates.append((max(external_values) - min(external_values), 91, "外部", external_values))
    if not candidates:
        return None
    candidates.sort(key=lambda row: (-row[0], row[1]))
    series = candidates[:3]
    series.sort(key=lambda row: row[1])
    maximum = max(value for _spread, _index, _label, values in series for value in values)
    if maximum == 0:
        return None
    rendered = " ".join(
        f"{label}{_count_sparkline(values, maximum)}({values[0]}→{values[-1]})"
        for _spread, _index, label, values in series
    )
    return f"任務推移(最大{maximum}) {rendered}"


def _agent_task_age_trend_text(history) -> str | None:
    """Stale-task trend across the bounded census history; never raw ticks."""

    if not isinstance(history, (list, tuple)):
        return None
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "agentTaskAgeObservedAgents" not in entry:
            continue
        if set(OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS) - set(entry):
            return None
        values = {}
        for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return None
            values[key] = value
        observed = values["agentTaskAgeObservedAgents"]
        bucket_sum = sum(values[key] for key in OBSERVER_AGENT_TASK_AGE_BUCKET_HISTORY_KEYS)
        population = entry.get("populationLiving")
        if bucket_sum != observed:
            return None
        if (type(population) is not int or isinstance(population, bool)
                or observed > population):
            return None
        rows.append(values)
    if len(rows) < 2:
        return None
    rows = rows[-8:]
    stale_key = OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET["stale"]
    stale_values = [row[stale_key] for row in rows]
    if len(set(stale_values)) <= 1:
        return None
    maximum = max(stale_values)
    if maximum == 0:
        return None
    return (f"停滞任務推移(最大{maximum}) "
            f"{_count_sparkline(stale_values, maximum)}({stale_values[0]}→{stale_values[-1]})")


def _activity_social_trend_text(history, social, social_recency=None) -> str | None:
    """Compact exchange/relationship trends on one bounded display line.

    ``currentMetrics`` is capped at eight visible entries.  Combining these
    aggregate series keeps the newer census from silently evicting the halo
    delta line while still showing exact current social-memory counts.
    """

    parts = []
    task_assignments = _agent_task_assignment_trend_text(history)
    if task_assignments is not None:
        parts.append(task_assignments)
    task_age = _agent_task_age_trend_text(history)
    if task_age is not None:
        parts.append(task_age)
    agent_activity = _agent_activity_trend_text(history)
    if agent_activity is not None:
        parts.append(agent_activity)
    activity = _activity_trend_text(history)
    if activity is not None:
        parts.append(activity)
    social_trend = _social_trend_text(history)
    if social_trend is not None:
        parts.append(social_trend)
    current = _social_current_text(social)
    if current is not None:
        compact = current.removeprefix("社会関係: ").replace("（上限8到達", "・上限8到達").removesuffix("）")
        parts.append(f"現在: {compact}")
    recency_current = _social_recency_current_text(social_recency)
    if recency_current is not None:
        parts.append(recency_current)
    if not parts:
        return None
    return " / ".join(parts)


def _halo_population_history_text(history) -> str | None:
    """Compact per-neighbor census sparklines from the bounded rolling history."""

    if not isinstance(history, (list, tuple)) or not history:
        return None
    eligible = []
    for entry in history:
        if not isinstance(entry, dict):
            return None
        direction = entry.get("direction")
        points = entry.get("points")
        if not isinstance(direction, str) or not isinstance(points, (list, tuple)):
            return None
        normalized = []
        for point in points:
            if not isinstance(point, dict):
                return None
            tick = point.get("tick")
            population = point.get("populationLiving")
            if (type(tick) is not int or isinstance(tick, bool) or tick < 0
                    or type(population) is not int or isinstance(population, bool) or population < 0):
                return None
            normalized.append((tick, population))
        ticks = [tick for tick, _ in normalized]
        if ticks != sorted(set(ticks)):
            return None
        if len(normalized) >= 2:
            shown = normalized[-12:]
            values = [population for _, population in shown]
            eligible.append(
                f"{_HALO_DIRECTION_LABELS.get(direction, direction)}"
                f"{_sparkline(values)}（{values[0]}→{values[-1]}）"
            )
    if not eligible:
        return None
    text = "周辺人口推移: " + "・".join(eligible[:3])
    if len(eligible) > 3:
        text += f"・他{len(eligible) - 3}地域"
    return text


def _migration_marker_trend_text(history) -> str | None:
    """Changed migration-route-marker census trends; never renders region ids."""

    if not isinstance(history, (list, tuple)):
        return None
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "migrationAgentsInvolved" not in entry:
            continue
        if set(OBSERVER_MIGRATION_HISTORY_KEYS) - set(entry):
            return None
        values = {}
        for key in OBSERVER_MIGRATION_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return None
            values[key] = value
        pioneer = values["migrationPioneerAgents"]
        followers = values["migrationFamilyFollowerAgents"]
        involved = values["migrationAgentsInvolved"]
        if not max(pioneer, followers) <= involved <= pioneer + followers:
            return None
        rows.append(values)
    if len(rows) < 2:
        return None
    rows = rows[-8:]
    series = []
    for key, label in (
        ("migrationPioneerAgents", "開拓"),
        ("migrationFamilyFollowerAgents", "家族"),
        ("migrationAgentsInvolved", "対象"),
    ):
        values = [row[key] for row in rows]
        if len(set(values)) > 1:
            series.append((label, values))
    if not series:
        return None
    maximum = max(value for _label, values in series for value in values)
    if maximum == 0:
        return None
    return (
        f"移住標識推移(最大{maximum}): "
        + " ".join(f"{label}{_count_sparkline(values, maximum)}" for label, values in series)
    )


def _role_trend_text(history) -> str | None:
    """Changed fixed labor-role census trends; never renders individual agents."""

    if not isinstance(history, (list, tuple)):
        return None
    rows = []
    for entry in history:
        if not isinstance(entry, dict) or "roleObservedAgents" not in entry:
            continue
        if set(OBSERVER_ROLE_HISTORY_KEYS) - set(entry):
            return None
        values = {}
        for key in OBSERVER_ROLE_HISTORY_KEYS:
            value = entry.get(key)
            if type(value) is not int or isinstance(value, bool) or value < 0:
                return None
            values[key] = value
        population = entry.get("populationLiving")
        if (type(population) is not int or isinstance(population, bool)
                or values["roleObservedAgents"] > population):
            return None
        if sum(values[key] for key in OBSERVER_ROLE_COUNT_HISTORY_KEYS) != values["roleObservedAgents"]:
            return None
        rows.append(values)
    if len(rows) < 2:
        return None
    rows = rows[-8:]
    changing = []
    for role, key in OBSERVER_ROLE_HISTORY_KEY_BY_ROLE.items():
        values = [row[key] for row in rows]
        if len(set(values)) > 1:
            changing.append((role, values, max(values) - min(values)))
    if not changing:
        return None
    changing.sort(key=lambda row: (-row[2], OBSERVER_ROLE_HISTORY_KEY_BY_ROLE[row[0]]))
    series = [(role, values) for role, values, _spread in changing[:2]]
    maximum = max(value for _label, values in series for value in values)
    if maximum == 0:
        return None
    return (
        f"役割推移(最大{maximum}): "
        + " ".join(f"{role}{_count_sparkline(values, maximum)}" for role, values in series)
    )


def _population_trend_text(history) -> str | None:
    """Render bounded stored population and demographic-flow text graphs."""

    if not isinstance(history, list) or len(history) < 2 or len(history) > OBSERVER_METRICS_HISTORY_CAP:
        return None
    points = []
    for entry in history:
        if not isinstance(entry, dict):
            return None
        tick = entry.get("tick")
        population = entry.get("populationLiving")
        if (type(tick) is not int or isinstance(tick, bool) or tick < 0
                or type(population) is not int or isinstance(population, bool) or population < 0):
            return None
        points.append((tick, population))
    ticks = [tick for tick, _ in points]
    if ticks != sorted(set(ticks)):
        return None

    shown = points[-12:]
    values = [population for _, population in shown]
    sequence = "→".join(str(population) for population in values)
    text = f"人口推移: {_sparkline(values)}（{sequence}、直近{len(values)}観測）"
    flow_text = _flow_sparkline_text(history)
    if flow_text is not None:
        text += f" / {flow_text}"
    migration_text = _migration_marker_trend_text(history)
    if migration_text is not None:
        text += f" / {migration_text}"
    role_text = _role_trend_text(history)
    if role_text is not None:
        text += f" / {role_text}"
    intervention_text = _intervention_trend_text(history)
    if intervention_text is not None:
        text += f" / {intervention_text}"
    mortality_text = _mortality_trend_text(history)
    if mortality_text is not None:
        text += f" / {mortality_text}"
    pregnancy_loss_text = _pregnancy_loss_trend_text(history)
    if pregnancy_loss_text is not None:
        text += f" / {pregnancy_loss_text}"
    return text


def _milli_ratio_text(value) -> str:
    if type(value) is not int or isinstance(value, bool) or not 0 <= value <= 10000:
        return "不明"
    return f"{value / 1000:.2f}"


def _trait_history_suffix(history) -> str:
    """Bounded aggregate trait-average trend; empty when unobserved or invalid."""

    if not isinstance(history, (list, tuple)):
        return ""
    series = {"vitality": [], "carryingCapacity": []}
    for entry in history:
        if not isinstance(entry, dict) or "traitObservedAgents" not in entry:
            continue
        if set(OBSERVER_TRAIT_HISTORY_KEYS) - set(entry):
            return ""
        observed = entry.get("traitObservedAgents")
        if type(observed) is not int or isinstance(observed, bool) or observed < 0:
            return ""
        if observed == 0:
            continue
        for trait in series:
            key = f"trait{trait[0].upper()}{trait[1:]}AverageMilli"
            value = entry.get(key)
            if (type(value) is not int or isinstance(value, bool)
                    or not OBSERVER_TRAIT_MIN_MILLI <= value <= OBSERVER_TRAIT_MAX_MILLI):
                return ""
            series[trait].append(value)
    if not all(len(values) >= 2 for values in series.values()):
        return ""

    def part(label, trait):
        values = series[trait][-8:]
        return (
            f"・{label}{_sparkline(values)}"
            f"({_milli_ratio_text(values[0])}→{_milli_ratio_text(values[-1])})"
        )

    return " / 形質推移" + part("体力", "vitality") + part("携行", "carryingCapacity")


def _trait_metrics_suffix(metrics, history=None) -> str:
    """Compact aggregate heritable-trait census; never renders per-agent ratios."""

    traits = metrics.get("traits")
    if not isinstance(traits, dict) or traits.get("traitsPresent") is not True:
        return ""
    observed = traits.get("observedAgents")
    if type(observed) is not int or isinstance(observed, bool) or observed <= 0:
        return ""
    population = metrics.get("populationLiving")
    denominator = str(population) if type(population) is int and not isinstance(population, bool) else "不明"

    def part(label, trait):
        average = _milli_ratio_text(traits.get(f"{trait}AverageMilli"))
        minimum = _milli_ratio_text(traits.get(f"{trait}MinMilli"))
        maximum = _milli_ratio_text(traits.get(f"{trait}MaxMilli"))
        return f"・{label}{average}({minimum}〜{maximum})"

    return (
        f" / 形質 観測{observed}/{denominator}体"
        + part("体力", "vitality")
        + part("携行", "carryingCapacity")
        + _trait_history_suffix(history)
    )


def _faction_metrics_text(metrics) -> str | None:
    """One compact line summarizing the bounded faction power census."""

    factions = metrics.get("factions") if isinstance(metrics, dict) else None
    if not isinstance(factions, dict) or factions.get("factionsPresent") is not True:
        return None
    entries = factions.get("factions")
    if not isinstance(entries, list) or not entries:
        return None
    valid = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        name = entry.get("name")
        population = entry.get("population")
        active = entry.get("activeStructures")
        building = entry.get("buildingStructures")
        if (not isinstance(name, str) or not name
                or type(population) is not int or isinstance(population, bool)
                or type(active) is not int or isinstance(active, bool)
                or type(building) is not int or isinstance(building, bool)):
            return None
        valid.append(entry)
    ranked = sorted(valid, key=lambda entry: (-entry["population"], entry["id"], entry["name"]))
    parts = []
    for entry in ranked[:3]:
        part = (
            f"{_clip(entry['name'], 24)}={entry['population']}人"
            f"/構{entry['activeStructures']}・建{entry['buildingStructures']}"
        )
        resources = entry.get("resources")
        if isinstance(resources, dict) and type(resources.get("food")) is int:
            part += f"・食{resources['food']}"
        if type(entry.get("credits")) is int:
            part += f"・資{entry['credits']}"
        parts.append(part)
    return "勢力: " + " / ".join(parts)


_FOCUS_LIFE_STAGE_LABELS = {
    "infant": "幼",
    "juvenile": "若",
    "adult": "成",
    "elder": "老",
}


def _focus_agent_rows(tracks) -> list[str]:
    rows = []
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        agent_id = track.get("id")
        if not isinstance(agent_id, str) or not agent_id:
            continue
        name = track.get("displayName") if isinstance(track.get("displayName"), str) else agent_id
        name = _clip(name, 32)
        observations = track.get("observations")
        observation_text = f"{observations}観測" if type(observations) is int else "観測数不明"
        if track.get("status") == "departed":
            rows.append(f"{name}（{observation_text}、現在は観測外）")
            continue
        details = [observation_text]
        life_stage = _FOCUS_LIFE_STAGE_LABELS.get(track.get("lifeStage"))
        if life_stage:
            details.append(life_stage)
        generation = track.get("generation")
        if type(generation) is int and not isinstance(generation, bool):
            details.append(f"世代{generation}")
        faction_id = track.get("factionId")
        if isinstance(faction_id, str) and faction_id:
            details.append(_clip(faction_id, 24))
        rows.append(f"{name}（{'、'.join(details)}）")
    if rows:
        # 先頭の継続追跡個体を「今日の主役」として目立たせる。
        rows[0] = f"★ 今日の主役: {rows[0]}"
    return rows


def _focus_family_rows(tracks) -> list[str]:
    rows = []
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        label = track.get("label") if isinstance(track.get("label"), str) else "家系"
        label = _clip(label, 32)
        observations = track.get("observations")
        observation_text = f"{observations}観測" if type(observations) is int else "観測数不明"
        child_count = track.get("childCount")
        child_text = f"子{child_count}体" if type(child_count) is int else "子数不明"
        max_generation = track.get("maxGeneration")
        generation_text = f"最大世代{max_generation}" if type(max_generation) is int else "世代不明"
        if track.get("status") == "unobserved":
            rows.append(f"{label}系（最後は{child_text}、現在は観測内で子孫不明）")
        else:
            rows.append(f"{label}系（{child_text}、{generation_text}、{observation_text}）")
    return rows


VIEWER_FOCUS_GUIDE = "視聴者指定: !civ focus <個体/地域>（解除 !civ clear）"


def _focus_spotlight_lines(agent_tracks, family_tracks, viewer_focus=None) -> list[str]:
    rows = [VIEWER_FOCUS_GUIDE]
    if isinstance(viewer_focus, dict):
        line = viewer_focus.get("line")
        if (isinstance(line, str) and line
                and viewer_focus.get("status") not in {"none", "cleared"}):
            rows.append(line)
    rows.extend(_focus_agent_rows(agent_tracks) + _focus_family_rows(family_tracks))
    return _list(rows, fallback="注目個体・家系はまだ選ばれていない。")


_SPEECH_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_SPARKLINE_RE = re.compile(r"[▁▂▃▄▅▆▇█]+")
_TICK_RE = re.compile(r"\btick\s*(\d+)", re.IGNORECASE)
_PLUS_PAREN_RE = re.compile(r"[（(]\+(\d+)[）)]")
_MINUS_PAREN_RE = re.compile(r"[（(]-(\d+)[）)]")
_ASCII_PAREN_RE = re.compile(r"[（(][A-Za-z0-9_./ +\-]+[）)]")
_SNAKE_EVENT_RE = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?![A-Za-z0-9_])")
_EVENT_KIND_SPEECH = {
    "agent_conversation": "会話",
    "trade_completed": "交易成立",
    "trade_failed": "交易失敗",
    "resource_gathered": "資源採取",
    "resource_depleted": "資源枯渇",
    "resources_deposited": "資源保管",
    "construction_started": "建設開始",
    "construction_progress": "建設進行",
    "construction_completed": "建設完了",
    "agent_died": "個体の死亡",
    "pregnancy_lost": "妊娠喪失",
    "autonomy_changed": "自律設定の変更",
    "goal_changed": "目標の変更",
    "faction_growth": "勢力の拡大",
    "faction_decline": "勢力の縮小",
    "cross_region_migration": "地域間の移動",
    "halo_population_shift": "周辺人口の変化",
    "resource_pressure": "資源の不足",
    "health_pressure": "健康状態の変化",
    "role_shift": "役割構成の変化",
    "structure_shift": "構造物の変化",
    "population_delta": "人口の変化",
}


def _speech_int(value):
    return value if type(value) is int and not isinstance(value, bool) else None


def _speech_clean(value, *, region_id=None) -> str:
    """Turn one display-oriented fragment into speakable Japanese."""
    if not isinstance(value, str):
        return ""
    text = value
    if isinstance(region_id, str) and region_id:
        text = text.replace(region_id, "この地域")
    text = _SPEECH_URL_RE.sub("", text)
    text = _TICK_RE.sub(lambda match: f"観測{match.group(1)}", text)
    text = _PLUS_PAREN_RE.sub(lambda match: f"、プラス{match.group(1)}", text)
    text = _MINUS_PAREN_RE.sub(lambda match: f"、マイナス{match.group(1)}", text)
    text = _ASCII_PAREN_RE.sub("", text)
    text = _SPARKLINE_RE.sub("", text)
    text = text.replace("→", "から")
    text = text.replace(":", "、").replace("：", "、")
    text = text.replace(" / ", "、")
    # 見出しバッジ（◆ラベル + 空白）はラベルと本文の間に読点を入れてから
    # グリフを落とす。★主役印は直後の空白を残さずそのまま除去する。
    text = re.sub(r"◆(\S+)\s+", r"\1、", text)
    # 見出し用の装飾グリフ（◆バッジ・★主役印）は読み上げない。
    text = text.replace("◆", "").replace("★", "")
    text = _SNAKE_EVENT_RE.sub(
        lambda match: _EVENT_KIND_SPEECH.get(match.group(1), "イベント"), text
    )
    for particle in ("の", "を", "が", "は", "に", "で", "と", "へ", "も"):
        text = text.replace(f" {particle}", particle)
    return " ".join(text.split()).strip()


def _speech_clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return ""
    cut = text[:limit]
    sentence = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
    if sentence >= limit // 2:
        return cut[:sentence + 1]
    return cut.rstrip("、。 ")


def _speech_join(parts, *, limit: int = 170, region_id=None) -> str:
    out = ""
    for part in parts:
        text = _speech_clean(part, region_id=region_id).strip()
        if not text:
            continue
        if not text.endswith(("。", "！", "？")):
            text += "。"
        remaining = limit - len(out)
        if remaining <= 0:
            break
        if len(text) > remaining:
            text = _speech_clip(text, remaining)
        out += text
        if len(out) >= limit:
            break
    return out


def _observer_population_speech(draft: dict) -> str:
    metrics = draft.get("metrics") if isinstance(draft.get("metrics"), dict) else {}
    population = _speech_int(metrics.get("populationLiving"))
    population_text = f"人口は{population}体" if population is not None else "人口は不明"
    if draft.get("previousTick") is None:
        return f"初回の観測です。{population_text}です。"
    delta = _speech_int(draft.get("populationDelta"))
    births = _speech_int(draft.get("births"))
    deaths = _speech_int(draft.get("deaths"))
    if delta is None:
        text = f"{population_text}です。"
    elif delta > 0:
        text = f"{population_text}で、前回から{delta}体増えました。"
    elif delta < 0:
        text = f"{population_text}で、前回から{-delta}体減りました。"
    else:
        text = f"{population_text}で、前回と同じです。"
    if births is not None and deaths is not None:
        text += f"新たに観測された個体が{births}体、観測から消えた個体が{deaths}体です。"
    return text


def _observer_resource_speech(draft: dict) -> str:
    metrics = draft.get("metrics") if isinstance(draft.get("metrics"), dict) else {}
    resources = metrics.get("resources") if isinstance(metrics.get("resources"), dict) else None
    parts = ["資源と食料の観測です"]
    said = False
    if isinstance(resources, dict):
        tile = resources.get("tile") if isinstance(resources.get("tile"), dict) else None
        if tile is not None:
            values = [_speech_int(tile.get(kind)) for kind in ("food", "wood", "stone")]
            if all(value is not None for value in values):
                parts.append(
                    f"地表には食料{values[0]}、木材{values[1]}、石材{values[2]}があります"
                )
                said = True
        if resources.get("factionResourcesPresent") is True:
            stored = resources.get("stored") if isinstance(resources.get("stored"), dict) else None
            if stored is not None:
                values = [_speech_int(stored.get(kind)) for kind in ("food", "wood", "stone")]
                if all(value is not None for value in values):
                    parts.append(
                        f"備蓄は食料{values[0]}、木材{values[1]}、石材{values[2]}です"
                    )
                    said = True
        if resources.get("agentFieldsPresent") is True:
            carried = resources.get("carried") if isinstance(resources.get("carried"), dict) else None
            if carried is not None:
                values = [_speech_int(carried.get(kind)) for kind in ("food", "wood", "stone")]
                if all(value is not None for value in values):
                    parts.append(
                        f"個体が携帯しているのは食料{values[0]}、木材{values[1]}、石材{values[2]}です"
                    )
                    said = True
            energy_zero = _speech_int(resources.get("energyZeroAgents"))
            if energy_zero is not None and energy_zero > 0:
                parts.append(f"エネルギーが0の個体が{energy_zero}体います")
                said = True
    structures = metrics.get("structures") if isinstance(metrics.get("structures"), dict) else None
    if isinstance(structures, dict):
        total = _speech_int(structures.get("observedStructures"))
        building = _speech_int(structures.get("building"))
        if total is not None:
            if building is not None and building > 0:
                parts.append(f"構造物は{total}件で、そのうち{building}件が建設中です")
            else:
                parts.append(f"構造物は{total}件です")
            said = True
    if not said:
        parts.append("詳しい数値はこの観測ではまだ得られていません")
    return _speech_join(parts, region_id=draft.get("regionId"))


def _observer_spotlight_speech(draft: dict) -> str:
    parts = ["注目している個体と家系です"]
    viewer = draft.get("viewerFocus") if isinstance(draft.get("viewerFocus"), dict) else None
    if isinstance(viewer, dict):
        status = viewer.get("status")
        if status == "matched":
            parts.append("視聴者が指定した注目対象を反映しています")
        elif status in {"ambiguous", "not_found"}:
            parts.append("視聴者指定の注目対象は今回の観測では未適用です")
    agents = draft.get("focusAgentTracks") if isinstance(draft.get("focusAgentTracks"), list) else []
    families = draft.get("focusFamilyTracks") if isinstance(draft.get("focusFamilyTracks"), list) else []
    agent_count = sum(1 for track in agents if isinstance(track, dict))
    family_count = sum(1 for track in families if isinstance(track, dict))
    if agent_count or family_count:
        bits = []
        if agent_count:
            bits.append(f"注目個体が{agent_count}体")
        if family_count:
            bits.append(f"注目家系が{family_count}件")
        parts.append("、".join(bits) + "です")
    else:
        parts.append("今回追跡している個体や家系はありません")
    return _speech_join(parts, region_id=draft.get("regionId"))


def _observer_prediction_speech(draft: dict) -> str:
    reviews = draft.get("predictionReviews") if isinstance(draft.get("predictionReviews"), list) else []
    texts = [
        review.get("text")
        for review in reviews
        if isinstance(review, dict) and isinstance(review.get("text"), str)
    ]
    parts = ["前回の観測条件の答え合わせです"]
    if texts:
        parts.extend(texts[:3])
    else:
        parts.append("対応する結果はまだありません")
    return _speech_join(parts, region_id=draft.get("regionId"))


def _observer_weekly_speech(draft: dict) -> str:
    lines = draft.get("weeklySummary") if isinstance(draft.get("weeklySummary"), list) else []
    if not lines:
        return "直近7日の観測まとめです。まだ観測履歴がありません。"
    return _speech_join(
        ["直近7日の観測まとめです"] + list(lines[:3]), region_id=draft.get("regionId")
    )


def _observer_chronicle_speech(draft: dict) -> str:
    chronicle = draft.get("chronicle") if isinstance(draft.get("chronicle"), list) else []
    entries = [entry for entry in chronicle if isinstance(entry, dict)]
    if not entries:
        return "長期の文明史です。まだ週ごとの記録はありません。"
    entry = entries[-1]
    parts = ["長期の文明史です"]
    start = _speech_int(entry.get("populationStart"))
    end = _speech_int(entry.get("populationEnd"))
    if start is not None and end is not None:
        if end > start:
            parts.append(f"直近の週は、人口が{start}体から{end}体に増えました")
        elif end < start:
            parts.append(f"直近の週は、人口が{start}体から{end}体に減りました")
        else:
            parts.append(f"直近の週は、人口が{start}体のままでした")
    observations = _speech_int(entry.get("observations"))
    if observations is not None:
        parts.append(f"観測は{observations}件でした")
    topics = entry.get("topics") if isinstance(entry.get("topics"), list) else []
    titles = [
        topic.get("title")
        for topic in topics
        if isinstance(topic, dict) and isinstance(topic.get("title"), str)
    ]
    if titles:
        parts.append("主な出来事は、" + "、".join(titles[:2]) + "です")
    return _speech_join(parts, region_id=draft.get("regionId"))


def _observer_topic_speech(draft: dict) -> str:
    topics = draft.get("topics") if isinstance(draft.get("topics"), list) else []
    titles = [
        topic.get("title")
        for topic in topics
        if isinstance(topic, dict) and isinstance(topic.get("title"), str)
    ]
    if not titles:
        return "今回のトピックです。今回は紹介すべき変化はありません。"
    return _speech_join(
        ["今回のトピックです"] + titles[:3], region_id=draft.get("regionId")
    )


def _observer_frame_narrations(
    draft: dict,
    *,
    why_source,
    focus_source,
    world_map_narration: str,
    halo_map_narration: str,
) -> dict:
    region_id = draft.get("regionId")
    narration = draft.get("narration") if isinstance(draft.get("narration"), dict) else {}
    llm_summary = narration.get("summary")
    if isinstance(llm_summary, str) and llm_summary.strip():
        summary_narration = _speech_join([llm_summary], region_id=region_id)
    else:
        summary_narration = _speech_join([_observer_population_speech(draft)], region_id=region_id)

    llm_changed = narration.get("whatChanged")
    if isinstance(llm_changed, list) and llm_changed:
        what_changed_narration = _speech_join(
            ["前回からの変化です"] + list(llm_changed[:4]), region_id=region_id
        )
    elif draft.get("previousTick") is None:
        what_changed_narration = _speech_join(
            [
                "初回の観測です",
                "前回の記録がないため、増減の内訳はまだ計算できません",
                "今回の観測を次回の比較の基準として保存します",
            ],
            region_id=region_id,
        )
    else:
        parts = ["前回からの変化です", _observer_population_speech(draft)]
        topics = draft.get("topics") if isinstance(draft.get("topics"), list) else []
        if topics:
            parts.append(f"今回紹介する変化は{len(topics)}件です")
        else:
            parts.append("今回は紹介すべき変化はありません")
        what_changed_narration = _speech_join(parts, region_id=region_id)

    why_narration = _speech_join(["なぜ重要なのか", why_source], region_id=region_id)
    focus_items = [
        str(item) for item in focus_source
    ] if isinstance(focus_source, list) and focus_source else []
    if focus_items:
        next_focus_narration = _speech_join(
            ["次回の注目点です"] + focus_items[:3], region_id=region_id
        )
    else:
        next_focus_narration = "次回の注目点です。次回も同じ指標を定点観測します。"
    health = draft.get("health") if isinstance(draft.get("health"), dict) else {}
    paused = health.get("paused")
    current_parts = ["世界の主要指標です", _observer_population_speech(draft)]
    if paused is True:
        current_parts.append("シミュレーションは停止中です")
    elif paused is False:
        current_parts.append("シミュレーションは進行中です")

    return {
        "summaryNarration": summary_narration,
        "previousEpisodeNarration": _speech_join(
            # 画面は最大3件のトピックを表示し、読み上げは170字上限に収めるため
            # 先頭2行へ絞る（表示と読み上げのフォールバック文は共通）。
            ["前回のあらすじです"]
            + (
                [
                    line for line in (draft.get("previousEpisode") or [])
                    if isinstance(line, str)
                ][:2]
                or ["前回の観測記録はありません。"]
            ),
            region_id=region_id,
        ),
        "currentMetricsNarration": _speech_join(current_parts, region_id=region_id),
        "resourceCensusNarration": _observer_resource_speech(draft),
        "individualSpotlightsNarration": _observer_spotlight_speech(draft),
        "worldMapNarration": _speech_join([world_map_narration], region_id=region_id),
        "haloWorldMapNarration": _speech_join([halo_map_narration], region_id=region_id),
        "predictionReviewNarration": _observer_prediction_speech(draft),
        "weeklySummaryNarration": _observer_weekly_speech(draft),
        "longTermChronicleNarration": _observer_chronicle_speech(draft),
        "whatChangedNarration": what_changed_narration,
        "topicsNarration": _observer_topic_speech(draft),
        "whyItMattersNarration": why_narration,
        "nextFocusNarration": next_focus_narration,
        "limitationsNarration": (
            "この観測は、公開されたスナップショットとイベントの範囲だけに基づいています。"
            "出生と移入、死亡と移出は区別できません。"
        ),
        "uncertaintyNarration": (
            "公開イベントは世界の全部ではないため、観測窓の外やイベントにならない変化は残ります。"
            "原因は断定せず、追跡対象として扱います。"
        ),
        "endNarration": (
            "AI文明観察日記を終わります。次回もこの世界の変化を定点観測します。"
        ),
    }


def observer_record_payload(draft: dict, responses, *, narration_status="deterministic") -> dict:
    """Convert the observer draft into the generic bounded corner record."""

    metrics = draft["metrics"]
    population = metrics.get("populationLiving")
    population_text = str(population) if type(population) is int else "不明"
    migration = metrics.get("migration") if isinstance(metrics.get("migration"), dict) else {}
    migration_text = ""
    migration_counts = [
        migration.get("agentsInvolved"),
        migration.get("pioneerAgents"),
        migration.get("familyFollowers"),
    ]
    if all(type(count) is int and count >= 0 for count in migration_counts):
        migration_text = (
            f" / 移住関連{migration_counts[0]}体"
            f"（開拓{migration_counts[1]}・家族移動{migration_counts[2]}）"
        )
    delta = draft.get("populationDelta")
    births = draft.get("births")
    deaths = draft.get("deaths")
    if draft.get("previousTick") is None:
        changed = [
            f"tick {draft['tick']} の初回観測。前回の完全な living agent id 集合が無いため、出生・死亡の窓増分は計算不能。",
            "今回の観測を次回差分の基線として保存する。",
        ]
    else:
        changed = [
            f"観測窓: tick {draft['previousTick']} → {draft['tick']}",
            f"人口は {population_text} 体（前回比 {_signed(delta)}）、新規 {_count(births)} 体 / 消失 {_count(deaths)} 体。",
        ]
    if draft.get("topics"):
        changed.append(f"未紹介イベントから重要度順に {len(draft['topics'])} 件を選出。")
    else:
        changed.append("今回は紹介すべき変化なし。")

    health = draft.get("health") if isinstance(draft.get("health"), dict) else {}
    paused = health.get("paused")
    paused_text = "停止中" if paused is True else "進行中" if paused is False else "不明"
    activity_current = _activity_current_text(draft.get("eventActivity"))
    mortality_current = _mortality_current_text(draft.get("eventActivity"))
    pregnancy_loss_current = _pregnancy_loss_current_text(draft.get("eventActivity"))
    intervention_current = _intervention_current_text(draft.get("eventActivity"))
    window_counts = f"前回比: {_signed(delta)} / 新規 {_count(births)} / 消失 {_count(deaths)}"
    if activity_current is not None:
        window_counts += f" / {activity_current}"
    if intervention_current is not None:
        window_counts += f" / {intervention_current}"
    if mortality_current is not None:
        window_counts += f" / {mortality_current}"
    if pregnancy_loss_current is not None:
        window_counts += f" / {pregnancy_loss_current}"
    current_metrics = [
        f"観測リージョン: {draft['regionId']} / tick {draft['tick']}",
        f"人口: {population_text} 体{migration_text}{_role_metrics_suffix(metrics)}{_agent_activity_suffix(metrics)}{_agent_task_assignment_suffix(metrics)}{_agent_task_age_suffix(metrics)}{_reproductive_metrics_suffix(metrics)}{_reproductive_history_suffix(draft.get('metricsHistory'))}{_lineage_history_suffix(draft.get('metricsHistory'))}",
        window_counts,
        f"simulation: {health.get('tickMode', '不明')} / {paused_text}",
    ]
    lineage = metrics.get("lineage") if isinstance(metrics.get("lineage"), dict) else {}
    if lineage.get("demographicsPresent") is True:
        stages = lineage.get("lifeStages") if isinstance(lineage.get("lifeStages"), dict) else {}
        current_metrics.append(
            "系譜: "
            f"記録{lineage.get('lineageRecords', 0)}体 / "
            f"両親{lineage.get('parented', 0)}体 / "
            f"最大世代深度{lineage.get('maxGeneration', 0)} / "
            f"父母ペア{lineage.get('familyGroups', 0)}組 / "
            f"妊娠{lineage.get('pregnancies', 0)}件 / "
            f"年齢 幼{stages.get('infant', 0)}・若{stages.get('juvenile', 0)}・"
            f"成{stages.get('adult', 0)}・老{stages.get('elder', 0)} / "
            f"最大兄弟グループ{lineage.get('largestSiblingGroup', 0)}体"
            + _trait_metrics_suffix(metrics, draft.get("metricsHistory"))
        )
    trend_text = _population_trend_text(draft.get("metricsHistory"))
    if trend_text is not None:
        current_metrics.insert(3, trend_text)
    activity_social_trend = _activity_social_trend_text(
        draft.get("metricsHistory"), metrics.get("social"), metrics.get("socialRecency")
    )
    if activity_social_trend is not None:
        # Keep this bounded series as its own line; appending it to the already
        # dense population/flow graph would make the 180-character display clip
        # hide the newest activity information.
        current_metrics.insert(4, activity_social_trend)
    faction_text = _faction_metrics_text(metrics)
    if faction_text is not None:
        current_metrics.append(faction_text)
    halo_text = _halo_metrics_text(metrics)
    if halo_text is not None:
        current_metrics.append(halo_text)
    halo_delta_text = _halo_population_delta_text(draft)
    if halo_delta_text is not None:
        current_metrics.append(halo_delta_text)
    halo_history_text = _halo_population_history_text(draft.get("haloPopulationHistory"))
    if halo_history_text is not None:
        # Keep the compact rolling history inside the bounded visible list.
        current_metrics.insert(4, halo_history_text)
    narration = draft.get("narration") if isinstance(draft.get("narration"), dict) else {}
    summary_source = narration.get("summary")
    if not isinstance(summary_source, str) or not summary_source.strip():
        summary_source = " ".join(draft.get("lines") or changed)
    what_changed_source = narration.get("whatChanged")
    if not isinstance(what_changed_source, list) or not what_changed_source:
        what_changed_source = changed
    why_source = narration.get("whyItMatters")
    if not isinstance(why_source, str) or not why_source.strip():
        why_source = _why_it_matters(draft.get("topics") or [])
    focus_source = narration.get("nextFocus")
    if not isinstance(focus_source, list) or not focus_source:
        focus_source = draft.get("nextFocus") or []

    prediction_reviews = _list(
        (review["text"] for review in draft.get("predictionReviews") or []),
        fallback="前回の自動観測条件に対応する結果はまだない。",
    )
    weekly_lines = _list(
        draft.get("weeklySummary") or [],
        fallback="直近7日の観測履歴はまだない。",
    )
    chronicle_lines = _list(
        draft.get("longTermChronicle") or [],
        fallback="長期文明史年表はまだない。",
    )
    focus_lines = _focus_spotlight_lines(
        draft.get("focusAgentTracks"), draft.get("focusFamilyTracks"), draft.get("viewerFocus")
    )
    resource_lines = _list(
        _resource_census_lines(
            (draft.get("metrics") or {}).get("resources"),
            draft.get("metricsHistory") or (),
            (draft.get("metrics") or {}).get("vitals"),
            (draft.get("metrics") or {}).get("structures"),
            (draft.get("metrics") or {}).get("inventoryCapacity"),
            (draft.get("metrics") or {}).get("energyVitals"),
            (draft.get("metrics") or {}).get("inventoryComposition"),
            (draft.get("metrics") or {}).get("structureStorage"),
            draft.get("eventActivity"),
        ),
        fallback="資源・食料 census はまだ観測できない。",
        limit=10,
    )
    world_map_narration = draft.get("worldMapNarration") or "世界の簡易地図です。"
    halo_map_narration = draft.get("haloWorldMapNarration") or COMBINED_MAP_UNAVAILABLE
    frame_narrations = _observer_frame_narrations(
        draft,
        why_source=why_source,
        focus_source=focus_source,
        world_map_narration=world_map_narration,
        halo_map_narration=halo_map_narration,
    )

    urls = []
    for response in responses:
        if response.url not in urls:
            urls.append(response.url)
    snapshot_url = next((url for url in urls if "/api/world/snapshot" in url), urls[0])
    items = [_material_item(response) for response in responses]
    observation = {
        # エピソード番号＝持続レコードへ保存する単調カウンタ。
        "title": (
            f"AI文明観察日記 第{_draft_episode_number(draft)}回"
            f"『{_episode_title(draft.get('topics'))}』"
        ),
        "topicId": f"ai-civ-{draft['regionId']}-{draft['tick']}",
        "question": f"{draft['regionId']} のAI社会で前回から何が変わったか",
        "summary": _clip(summary_source, 300),
        "previousEpisode": draft.get("previousEpisode") or ["前回の観測記録はありません。"],
        "currentMetrics": _list(current_metrics, fallback="主要指標を取得できない。"),
        "resourceCensus": resource_lines,
        "individualSpotlights": focus_lines,
        "worldMap": draft["worldMap"],
        "haloWorldMap": draft.get("haloWorldMap", COMBINED_MAP_UNAVAILABLE),
        "worldMapVisual": draft.get("worldMapVisual"),
        "haloWorldMapVisual": draft.get("haloWorldMapVisual"),
        "worldMapNarration": world_map_narration,
        "haloWorldMapNarration": halo_map_narration,
        "predictionReview": prediction_reviews,
        "weeklySummary": weekly_lines,
        "longTermChronicle": chronicle_lines,
        "whatChanged": _list(what_changed_source, fallback="前回からの変化を計算できない。"),
        "topics": _topic_texts(draft.get("topics") or []),
        "whyItMatters": _clip(why_source, 800),
        "nextFocus": _list(focus_source, fallback="大きな変化がないか、次回も同じ指標を定点観測する。"),
        "limitations": (
            "中心リージョンの詳細に加え、公開metaが示す隣接リージョンのpassive snapshotを census として使う。"
            "人口件数は中心リージョンの agent id 集合差分が正本で、birthTick と agent_died event がある範囲だけ出生・死亡確認へ分類する。"
            "証拠のない移動は移住と断定せず、原因不明のまま残す。"
            "周辺リージョンは独立した非原子的な tick のため、完全な集合一致がそろった場合だけ移住示唆とし、厳密な証明にはしない。合成地図は active hex tile を共有 axial cell lattice へ投影した概略で、厳密な同時刻地図ではない。周辺人口変化は出生・死亡・移住を分離しない観測間差分で、跨地域流入/流出の推移は下限的証拠である。"
            "資源・食料 census は中心snapshot時点の集計で、energy0は飢餓確定ではない。"
            "地表タイル件数は resource object の positive/depleted 状態を数えたaggregateで、座標・採取可能総量の分布・再生速度や枯渇原因を断定しない。"
            "役割 census は生存個体のaggregateで、構成比変化は出生・死亡・移住・役割変更のどれ由来かを区別しない。"
            "構造物 census は固定type/statusのaggregateで、位置・所属勢力・個別進捗やどの構造物が変化したかは示さない。"
            "交流・交易の件数は bounded な公開イベント末尾に見えた観測窓内イベント数で、世界の全活動量ではない。"
            "交易資源量は成立イベントに offer/request があるものだけを fixed resource kind へ集計した窓内総量で、未分類・失敗・世界全体の流通量を含めない。"
            "窓内資源流動は公開イベント尾部分の採取・枯渇・保管を fixed resource kind へ集計したもので、座標・実行者・全イベント網羅性・再生量や在庫収支の因果を断定しない。"
            "社会関係 census は optional な socialMemory を公開した個体だけを分母にしたaggregateで、未提供の個体・地域外への記憶・敵対関係を全関係とみなさない。"
            "HP census は生存個体のaggregateで、HP低下の原因を戦闘・飢餓・病気へ断定しない。"
            "エネルギー census も生存個体のaggregateで、固定した数値帯の分布であり、飢餓・疲労・行動不能やその原因を断定しない。"
            "遺伝形質 census は optional field を公開した生存個体だけを分母にしたaggregateで、個体の適性や進化方向を断定しない。"
        ),
        "uncertainty": (
            "公開イベントは世界の全部ではなく、観測窓の外やイベント化されない変化は残る。"
            "原因候補は断定ではなく追跡対象として扱う。"
        ),
        "labelsPolicy": LABELS_POLICY,
        "segmentLabels": ["fact", "analysis", "forecast", "caveat"],
        "primarySources": urls,
        "sourcePriority": list(SOURCE_PRIORITY),
        "citationKeepUrl": True,
        "url": snapshot_url,
        "materialContract": dict(MATERIAL_CONTRACT),
        "sourceAccessNote": SOURCE_ACCESS_NOTE,
    }
    observation.update(frame_narrations)
    return {
        "schemaVersion": 1,
        "corner": CORNER_ID,
        "isSyntheticFixture": False,
        "production": {
            "adapter": "ai_civ_observer",
            "regionId": draft["regionId"],
            "tick": draft["tick"],
            "passiveEventsFilter": True,
            "narrationStatus": narration_status,
        },
        "verifiedWebMaterial": {
            "status": "ok",
            "items": items,
            "queries_used": ["meta", "health", "passive-snapshot"],
        },
        "observation": observation,
    }


def pending_path(state_dir) -> Path:
    return Path(state_dir) / PENDING_FILENAME


def _valid_runtime_identity(value) -> dict | None:
    if not isinstance(value, dict) or set(value) != set(RUNTIME_IDENTITY_KEYS):
        return None
    if (not all(isinstance(value.get(key), str) and value[key]
                for key in ("game", "runtime_id", "lease_id"))
            or type(value.get("generation")) is not int
            or isinstance(value.get("generation"), bool)
            or value["generation"] < 1):
        return None
    return dict(value)


def runtime_identity_from_spec(spec) -> dict:
    identity = _valid_runtime_identity({
        "game": getattr(spec, "game", None),
        "runtime_id": getattr(spec, "runtime_id", None),
        "generation": getattr(spec, "generation", None),
        "lease_id": getattr(spec, "lease_id", None),
    })
    if identity is None:
        raise AdapterError("ai-civilization observer runtime identity is invalid")
    return identity


def _read_pending(state_dir):
    path = pending_path(state_dir)
    try:
        pending = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    return pending if isinstance(pending, dict) else None


def write_pending(state_dir, record: dict, *, persist: bool, runtime_identity: dict) -> Path:
    identity = _valid_runtime_identity(runtime_identity)
    if identity is None:
        raise AdapterError("ai-civilization observer pending runtime identity is invalid")
    path = pending_path(state_dir)
    payload = {
        "schemaVersion": 2,
        "pendingId": str(uuid.uuid4()),
        "persist": persist is True,
        "runtimeIdentity": identity,
        "record": record,
    }
    atomic_write_json(path, payload)
    return path


def finalize_pending(state_dir, *, runtime_identity: dict) -> bool:
    """Promote only the pending record tied to this exact broadcast runtime."""

    expected = _valid_runtime_identity(runtime_identity)
    if expected is None:
        return False
    path = pending_path(state_dir)
    pending = _read_pending(state_dir)
    if (not isinstance(pending, dict) or pending.get("schemaVersion") != 2
            or not isinstance(pending.get("record"), dict)):
        return False
    if _valid_runtime_identity(pending.get("runtimeIdentity")) != expected:
        return False
    try:
        if pending.get("persist") is True:
            save_record(state_dir, pending["record"])
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def discard_pending_for_attempt(state_dir, *, game: str, runtime_id: str, generation: int) -> bool:
    """Discard a pending record after its own start attempt failed terminally."""

    pending = _read_pending(state_dir)
    if not isinstance(pending, dict):
        return False
    identity = _valid_runtime_identity(pending.get("runtimeIdentity"))
    if (identity is None or identity["game"] != game
            or identity["runtime_id"] != runtime_id
            or identity["generation"] != generation):
        return False
    try:
        pending_path(state_dir).unlink(missing_ok=True)
    except OSError:
        return False
    return True


def _pipeline_env() -> dict[str, str]:
    env = dict(os.environ)
    env[NARRATION_ENABLE_ENV] = "1"
    # The 2026-12-19 owner direction to move completed manual-only corners
    # into automatic rotation is the scoped billing consent for this preflight.
    # Keep the consent inside this copied env.
    if not env.get("DOCICH_ALLOW_REAL_AI"):
        env["DOCICH_ALLOW_REAL_AI"] = "1"
    return env


class AiCivObserverProgramViewAdapter(NewCornerProgramViewAdapter):
    """A generation-bound local server showing one passive civilization observation."""

    def __init__(self, g, spec):
        # AI文明観察は配信ネイティブの情報画面として、全画面寸法が既知の
        # 環境ではステータス枠・通知枠ごと配信フレームを占有する
        # （2026-12-27 オーナー指示）。寸法が無い環境は従来の viewport
        # へ fallback する。
        super().__init__(g, spec, fullscreen_display=True)
        self._pending_observer_record = None
        self._pending_persist = False

    def _prepare_failed(self, status: str, stage: str, message: str):
        self._write_prepare_evidence(status, stage)
        raise AdapterError(message) from None

    def build_session_payload(self) -> dict:
        try:
            config = load_ai_civ_observer_config(self.g)
        except AiCivObserverConfigError:
            self._prepare_failed(
                "invalid_config", "config", "ai-civilization observer is not configured"
            )
        if config["enabled"] is not True:
            self._prepare_failed(
                "disabled", "config", "ai-civilization observer is disabled"
            )

        try:
            previous = load_record(self.g.state_dir)
        except (OSError, ValueError, UnicodeError):
            self._prepare_failed(
                "invalid_input", "material", "ai-civilization observer previous record is invalid"
            )
        try:
            fetched = fetch_observation(
                str(config["base_url"]),
                region_id=str(config.get("region_id") or ""),
                previous=previous,
            )
        except (AiCivObserverFetchError, ValueError, TypeError, KeyError):
            self._prepare_failed(
                "material_unavailable", "material", "ai-civilization passive observation unavailable"
            )

        observation = fetched.observation
        viewer_focus = resolve_focus_request(load_focus_request(self.g.state_dir), observation)
        preferred_focus_agent_id = (
            viewer_focus.get("agentId")
            if viewer_focus.get("kind") == "agent" and viewer_focus.get("status") == "matched"
            else None
        )
        seen_event_ids = []
        if isinstance(previous, dict):
            raw_seen = previous.get("seenEventIds")
            if not isinstance(raw_seen, list) or any(not isinstance(x, str) or not x for x in raw_seen):
                self._prepare_failed(
                    "invalid_input", "material", "ai-civilization observer seen-event state is invalid"
                )
            seen_event_ids = raw_seen
        try:
            diff = diff_observation(observation, previous, seen_event_ids)
            topics = select_topics(diff)
            focus = list(next_focus(diff, topics))
            if viewer_focus.get("status") == "matched":
                if viewer_focus.get("kind") == "agent":
                    viewer_next = "視聴者指定の注目個体の存続・行動"
                else:
                    viewer_next = "視聴者指定の注目地域の人口・事件"
                if viewer_next not in focus:
                    focus.insert(0, viewer_next)
            draft = build_diary_draft(observation, diff, topics, tuple(focus[:OBSERVER_TOPIC_COUNT]))
            draft["viewerFocus"] = dict(viewer_focus)
            # Attach the health fields needed by the broadcast transform without
            # changing the persisted observer record contract.
            draft["health"] = dict(observation["health"])
            # Upstream timestamps are milliseconds since epoch, not ISO text. The
            # persisted schema requires a readable bounded observation time, so use
            # the adapter clock only here; the simulation tick remains authoritative.
            from datetime import datetime, timezone, timedelta

            observed_at = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
            observer_record = build_record(
                observation,
                observed_at=observed_at,
                source_base_url=str(config["base_url"]),
                diff=diff,
                topics=topics,
                seen_event_ids=seen_event_ids,
                preferred_focus_agent_id=preferred_focus_agent_id,
            )
            observer_record["episodeNumber"] = _next_episode_number(previous, observer_record)
            # The narration and overlay must see the same bounded trend that is
            # about to be persisted, including the current observation point.
            draft["episodeNumber"] = observer_record["episodeNumber"]
            draft["metricsHistory"] = [dict(entry) for entry in observer_record["metricsHistory"]]
            draft["haloPopulationHistory"] = [
                {"regionId": entry["regionId"], "direction": entry["direction"], "points": [dict(point) for point in entry["points"]]}
                for entry in observer_record["haloPopulationHistory"]
            ]
            draft["journal"] = [dict(entry) for entry in observer_record["journal"]]
            draft["weeklySummary"] = list(weekly_summary(observer_record["journal"], observed_at))
            draft["chronicle"] = [dict(entry) for entry in observer_record["chronicle"]]
            draft["longTermChronicle"] = list(chronicle_summary(observer_record["chronicle"]))
            draft["focusAgentTracks"] = [dict(entry) for entry in observer_record["focusAgentTracks"]]
            draft["focusFamilyTracks"] = [dict(entry) for entry in observer_record["focusFamilyTracks"]]
            # 「前回のあらすじ」— 前回レコードのジャーナル末尾から再構成する。
            draft["previousEpisode"] = _previous_episode_lines(previous)
            narration_status = "deterministic-disabled"
            agents = str(config.get("narration_agents") or "").strip()
            if agents:
                narration = generate_narration(
                    draft,
                    agents=agents,
                    env=_pipeline_env(),
                    timeout_sec=20.0,
                )
                if narration.ok and narration.fields is not None:
                    draft["narration"] = dict(narration.fields)
                    narration_status = "llm"
                else:
                    narration_status = f"deterministic-{narration.status}"
            record = observer_record_payload(
                draft,
                fetched.responses,
                narration_status=narration_status,
            )
        except (CornerRuntimeError, TypeError, ValueError, KeyError, OSError):
            self._prepare_failed(
                "invalid_output", "draft", "ai-civilization observer record failed the runtime contract"
            )
        try:
            validate_record(record, CORNER_ID)
        except (CornerRuntimeError, TypeError, ValueError, KeyError):
            self._prepare_failed(
                "invalid_record", "validation", "ai-civilization observer record failed the runtime contract"
            )
        self._write_prepare_evidence("ok", "production")

        self._pending_observer_record = observer_record
        self._pending_persist = should_persist(observation, previous)
        return {"corner": CORNER_ID, "record": record}

    def write_session_payload(self):
        payload = super().write_session_payload()
        if self._pending_observer_record is None:
            raise AdapterError("ai-civilization observer pending record missing")
        try:
            write_pending(
                self.g.state_dir,
                self._pending_observer_record,
                persist=self._pending_persist,
                runtime_identity=runtime_identity_from_spec(self.spec),
            )
        except (OSError, ValueError, TypeError, KeyError):
            self._write_prepare_evidence("record_store_failed", "storage")
            raise AdapterError("ai-civilization observer pending record cannot be stored") from None
        return payload


def make_ai_civ_observer_view_adapter(g, spec):
    if spec.game != VIEW_NAME:
        raise AdapterError(f"ai-civilization observer view is not registered for {spec.game}")
    return AiCivObserverProgramViewAdapter(g, spec)
