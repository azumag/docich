"""Non-production runtime for the AI civilization observer corner (issue #1705).

This module implements the follow-up cards that
``docs/features/ai-civ-observer-corner.md`` explicitly split out of the input
contract: the bounded snapshot I/O, the previous/current diff, duplicate-event
suppression, importance-based topic selection, the structured diary draft, the
corner lifecycle frames, and the overlay payload.

Safety boundary (unchanged from the contract):

* read-only / passive: there is no HTTP client here at all, so no simulation
  activity can be triggered.  Fetching stays behind the contract's allowlisted
  GET endpoints and is a separate work unit.
* bounded: every upstream value is checked against the contract limits
  (512 KiB responses, 4.5 MiB total observation, 200 events/page,
  1000 events/run, center + at most 6 halo regions, 10000 tracked
  center agent ids, 5000 halo agent ids, 500 seen event ids, 3 topics).
* deterministic and offline: no clock, no randomness.  ``observed_at`` is an
  explicit caller input so a test (or a replay) gets byte-identical output.
* fail closed: an observation that fails validation produces no overlay and no
  stored record instead of partially publishing stale data.

The LLM narration call is intentionally *not* here; this module produces the
structured draft and the bounded topic list that a later narration step would
consume.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime
from pathlib import Path


OBSERVATION_MAX_BYTES = 524288
OBSERVATION_MAX_TOTAL_BYTES = OBSERVATION_MAX_BYTES * 9
OBSERVATION_MAX_EVENTS_PER_PAGE = 200
OBSERVATION_MAX_EVENTS_PER_RUN = 1000
OBSERVATION_MAX_REGIONS = 7  # center + at most six passive halo neighbors
OBSERVATION_HTTP_TIMEOUT_S = 4
OBSERVATION_TOTAL_FETCH_BUDGET_S = 45
OBSERVATION_SNAPSHOT_STALE_AFTER_S = 900
OBSERVER_MAX_TRACKED_AGENT_IDS = 10000
OBSERVER_SEEN_EVENT_CAP = 500
OBSERVER_TOPIC_COUNT = 3
OBSERVER_METRICS_HISTORY_CAP = 24
OBSERVER_HALO_POPULATION_HISTORY_CAP = 24
OBSERVER_MAP_MAX_WIDTH = 64
OBSERVER_MAP_MAX_HEIGHT = 32
OBSERVER_PREDICTION_SEED_CAP = OBSERVER_TOPIC_COUNT
OBSERVER_PREDICTION_AGENT_CAP = 100
OBSERVER_JOURNAL_CAP = 24
OBSERVER_JOURNAL_TOPIC_CAP = OBSERVER_TOPIC_COUNT * 2
OBSERVER_WEEKLY_WINDOW_S = 7 * 24 * 60 * 60
OBSERVER_CHRONICLE_CAP = 12
OBSERVER_CHRONICLE_TOPIC_CAP = 6
OBSERVER_CHRONICLE_OBSERVATION_CAP = 5000
OBSERVER_CHRONICLE_DISPLAY_WEEKS = 5
OBSERVER_LINEAGE_MAX_GENERATION = 1024
OBSERVER_LINEAGE_ID_MAX_CHARS = 160
OBSERVER_LIFE_STAGES = ("infant", "juvenile", "adult", "elder")
OBSERVER_REPRODUCTIVE_ROLES = ("gestational", "partner")
# Current MoYoGarden postpartum cooldown: five compressed population days.
OBSERVER_POSTPARTUM_COOLDOWN_TICKS = 5 * 8_640
OBSERVER_REPRODUCTIVE_CENSUS_KEYS = (
    "reproductiveRoleObservedAgents", "gestationalAgents", "partnerAgents",
    "birthExperiencedAgents", "postpartumCooldownAgents",
)
OBSERVER_REPRODUCTIVE_HISTORY_KEYS = OBSERVER_REPRODUCTIVE_CENSUS_KEYS
OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS = tuple(
    f"lineage{stage.capitalize()}Agents"
    for stage in OBSERVER_LIFE_STAGES
)
OBSERVER_LINEAGE_HISTORY_KEYS = (
    "lineageRecords",
    "lineageParentedAgents",
    "lineageMaxGeneration",
    "lineageFamilyGroups",
    "lineageLargestSiblingGroup",
    "lineagePregnancies",
    *OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS,
)
OBSERVER_TRAIT_KEYS = ("vitality", "carryingCapacity")
OBSERVER_TRAIT_MIN_MILLI = 900
OBSERVER_TRAIT_MAX_MILLI = 1100
OBSERVER_TRAIT_HISTORY_KEYS = (
    "traitObservedAgents",
    "traitVitalityAverageMilli",
    "traitCarryingCapacityAverageMilli",
)
OBSERVER_FACTION_CAP = 8
OBSERVER_FACTION_NAME_MAX_CHARS = 80
OBSERVER_FACTION_COUNT_MAX = 1_000_000
OBSERVER_RESOURCE_KINDS = ("wood", "stone", "food")
OBSERVER_RESOURCE_TOTAL_MAX = 1_000_000_000
OBSERVER_MAX_TILE_RESOURCE_OBJECTS = 4096
OBSERVER_AGENT_CAPACITY_MAX = 1024
OBSERVER_INVENTORY_CAPACITY_TOTAL_MAX = OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_AGENT_CAPACITY_MAX
OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS = (
    "inventoryCapacityObservedAgents",
    "inventoryCapacityTotal",
    "inventoryLoadTotal",
    "inventoryFullAgents",
)
OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS = (
    "inventoryCompositionObservedAgents",
    "inventoryEmptyAgents",
    "inventoryFoodOnlyAgents",
    "inventoryMaterialOnlyAgents",
    "inventoryMixedAgents",
)
OBSERVER_AGENT_ENERGY_MAX = 100
OBSERVER_ENERGY_TOTAL_MAX = OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_AGENT_ENERGY_MAX
OBSERVER_ENERGY_BUCKET_KEYS = (
    "energyExhaustedAgents",
    "energyLowAgents",
    "energyMidAgents",
    "energyHighAgents",
)
OBSERVER_ENERGY_HISTORY_KEYS = (
    "energyObservedAgents",
    "energyTotal",
    *OBSERVER_ENERGY_BUCKET_KEYS,
)
OBSERVER_FLOW_HISTORY_KEYS = (
    "newborns",
    "arrivals",
    "confirmedDeaths",
    "unattributedDepartures",
)
OBSERVER_CROSS_REGION_HISTORY_KEYS = ("crossRegionArrivals", "crossRegionDepartures")
OBSERVER_RESOURCE_HISTORY_TILE_KEYS = ("tileFood", "tileFoodCapacity")
OBSERVER_RESOURCE_HISTORY_AGENT_KEYS = ("carriedFood", "noCarriedFoodAgents", "energyZeroAgents")
OBSERVER_RESOURCE_HISTORY_STORED_KEYS = ("storedFood",)
OBSERVER_RESOURCE_HISTORY_TILE_MATERIAL_KEYS = ("tileWood", "tileStone")
OBSERVER_RESOURCE_HISTORY_AGENT_MATERIAL_KEYS = ("carriedWood", "carriedStone")
OBSERVER_RESOURCE_HISTORY_STORED_MATERIAL_KEYS = ("storedWood", "storedStone")
OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS = tuple(
    f"tile{kind.capitalize()}{state}Tiles"
    for kind in OBSERVER_RESOURCE_KINDS
    for state in ("Positive", "Depleted")
)
OBSERVER_RESOURCE_HISTORY_MATERIAL_KEYS = (
    OBSERVER_RESOURCE_HISTORY_TILE_MATERIAL_KEYS
    + OBSERVER_RESOURCE_HISTORY_AGENT_MATERIAL_KEYS
    + OBSERVER_RESOURCE_HISTORY_STORED_MATERIAL_KEYS
)
OBSERVER_RESOURCE_HISTORY_KEYS = (
    OBSERVER_RESOURCE_HISTORY_TILE_KEYS
    + OBSERVER_RESOURCE_HISTORY_AGENT_KEYS
    + OBSERVER_RESOURCE_HISTORY_STORED_KEYS
    + OBSERVER_RESOURCE_HISTORY_MATERIAL_KEYS
    + OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS
)
OBSERVER_ACTIVITY_EVENT_KINDS = {
    "agentConversationEvents": "agent_conversation",
    "tradeCompletedEvents": "trade_completed",
    "tradeFailedEvents": "trade_failed",
}
OBSERVER_ACTIVITY_HISTORY_KEYS = tuple(OBSERVER_ACTIVITY_EVENT_KINDS)
OBSERVER_CONVERSATION_TOPIC_EVENT_TYPES = {
    "conversationWarningEvents": "warning",
    "conversationResourceReportEvents": "resource_report",
    "conversationConstructionEvents": "construction",
    "conversationLogisticsEvents": "logistics",
    "conversationTradeEvents": "trade",
    "conversationSupplyShortageEvents": "supply_shortage",
    "conversationGoalEvents": "goal",
}
OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS = tuple(OBSERVER_CONVERSATION_TOPIC_EVENT_TYPES)
OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS = (
    "conversationTopicClassifiedEvents",
    *OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS,
)
OBSERVER_TRADE_RESOURCE_VOLUME_KEYS = (
    "tradeOfferWood",
    "tradeOfferStone",
    "tradeOfferFood",
    "tradeRequestWood",
    "tradeRequestStone",
    "tradeRequestFood",
)
OBSERVER_TRADE_RESOURCE_HISTORY_KEYS = (
    "tradeResourceClassifiedEvents",
    *OBSERVER_TRADE_RESOURCE_VOLUME_KEYS,
)
OBSERVER_RESOURCE_FLOW_EVENT_KINDS = {
    "resourceGatheredEvents": "resource_gathered",
    "resourceDepletedEvents": "resource_depleted",
    "resourcesDepositedEvents": "resources_deposited",
}
OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS = tuple(
    f"resourceGathered{kind.capitalize()}" for kind in OBSERVER_RESOURCE_KINDS
)
OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS = tuple(
    f"resourceDepleted{kind.capitalize()}" for kind in OBSERVER_RESOURCE_KINDS
)
OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS = tuple(
    f"resourcesDeposited{kind.capitalize()}" for kind in OBSERVER_RESOURCE_KINDS
)
OBSERVER_RESOURCE_FLOW_HISTORY_KEYS = (
    "resourceGatheredEvents",
    "resourceGatheredClassifiedEvents",
    *OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS,
    "resourceDepletedEvents",
    "resourceDepletedClassifiedEvents",
    *OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS,
    "resourcesDepositedEvents",
    "resourcesDepositedClassifiedEvents",
    *OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS,
)
OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS = tuple(OBSERVER_RESOURCE_FLOW_EVENT_KINDS)
OBSERVER_RESOURCE_FLOW_VALUE_MAX = OBSERVATION_MAX_EVENTS_PER_RUN * OBSERVER_AGENT_CAPACITY_MAX
OBSERVER_SOCIAL_MEMORY_LIMIT = 8
OBSERVER_SOCIAL_FAMILIARITY_MAX = 32
OBSERVER_SOCIAL_HISTORY_KEYS = (
    "socialObservedAgents",
    "socialAgentsWithMemory",
    "socialMemoryEntries",
    "socialReciprocalPairs",
    "socialMemoryFullAgents",
)
# Upstream social knowledge uses a 96 tick TTL.  The wider 960 tick horizon is
# an observer-side fixed bucket boundary; raw interaction ticks never persist.
OBSERVER_SOCIAL_RECENCY_ACTIVE_TICKS = 96
OBSERVER_SOCIAL_RECENCY_RECENT_TICKS = 960
OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS = (
    "socialRecencyMemoryEdges",
    "socialRecencyActiveEdges",
    "socialRecencyRecentEdges",
    "socialRecencyDormantEdges",
)
OBSERVER_AGENT_HP_MAX = 100
OBSERVER_VITALS_BUCKET_KEYS = (
    "hpUnder20Agents",
    "hp20To69Agents",
    "hp70To99Agents",
    "hp100Agents",
)
OBSERVER_VITALS_HISTORY_KEYS = (
    "hpTotal",
    "hpMin",
    "hpMax",
    *OBSERVER_VITALS_BUCKET_KEYS,
)
OBSERVER_MIGRATION_METRIC_KEYS = ("pioneerAgents", "familyFollowers", "agentsInvolved")
OBSERVER_MIGRATION_HISTORY_KEYS = (
    "migrationPioneerAgents",
    "migrationFamilyFollowerAgents",
    "migrationAgentsInvolved",
)
OBSERVER_AGENT_ROLES = ("builder", "woodcutter", "miner", "forager", "scout", "trader")
OBSERVER_ROLE_HISTORY_KEY_BY_ROLE = {
    "builder": "roleBuilderAgents",
    "woodcutter": "roleWoodcutterAgents",
    "miner": "roleMinerAgents",
    "forager": "roleForagerAgents",
    "scout": "roleScoutAgents",
    "trader": "roleTraderAgents",
}
OBSERVER_ROLE_COUNT_HISTORY_KEYS = tuple(
    OBSERVER_ROLE_HISTORY_KEY_BY_ROLE[role]
    for role in OBSERVER_AGENT_ROLES
)
OBSERVER_ROLE_HISTORY_KEYS = (
    "roleObservedAgents",
    *OBSERVER_ROLE_COUNT_HISTORY_KEYS,
)
OBSERVER_AGENT_ACTIVITY_BASE_CATEGORIES = (
    "gathering",
    "hauling",
    "construction",
    "trading",
    "moving",
    "recovery",
    "waiting",
    "resource_shortage",
    "other",
)
OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_CATEGORIES = (
    "gathering_wood",
    "gathering_stone",
    "gathering_food",
)
OBSERVER_AGENT_ACTIVITY_CATEGORIES = (
    "gathering",
    *OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_CATEGORIES,
    "hauling",
    "construction",
    "trading",
    "moving",
    "recovery",
    "waiting",
    "resource_shortage",
    "other",
)
OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY = {
    "gathering": "agentActivityGatheringAgents",
    "gathering_wood": "agentActivityGatheringWoodAgents",
    "gathering_stone": "agentActivityGatheringStoneAgents",
    "gathering_food": "agentActivityGatheringFoodAgents",
    "hauling": "agentActivityHaulingAgents",
    "construction": "agentActivityConstructionAgents",
    "trading": "agentActivityTradingAgents",
    "moving": "agentActivityMovingAgents",
    "recovery": "agentActivityRecoveryAgents",
    "waiting": "agentActivityWaitingAgents",
    "resource_shortage": "agentActivityResourceShortageAgents",
    "other": "agentActivityOtherAgents",
}
OBSERVER_AGENT_TASK_TYPES = ("move", "gather", "build", "deposit", "trade")
OBSERVER_AGENT_TASK_SOURCES = ("autonomy", "external")
OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORIES = tuple(
    f"{task_type}_{source}"
    for task_type in OBSERVER_AGENT_TASK_TYPES
    for source in OBSERVER_AGENT_TASK_SOURCES
) + ("unassigned",)
OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY = {
    "move_autonomy": "agentTaskAssignmentMoveAutonomyAgents",
    "move_external": "agentTaskAssignmentMoveExternalAgents",
    "gather_autonomy": "agentTaskAssignmentGatherAutonomyAgents",
    "gather_external": "agentTaskAssignmentGatherExternalAgents",
    "build_autonomy": "agentTaskAssignmentBuildAutonomyAgents",
    "build_external": "agentTaskAssignmentBuildExternalAgents",
    "deposit_autonomy": "agentTaskAssignmentDepositAutonomyAgents",
    "deposit_external": "agentTaskAssignmentDepositExternalAgents",
    "trade_autonomy": "agentTaskAssignmentTradeAutonomyAgents",
    "trade_external": "agentTaskAssignmentTradeExternalAgents",
    "unassigned": "agentTaskAssignmentUnassignedAgents",
}
OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORY_HISTORY_KEYS = tuple(
    OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY[category]
    for category in OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORIES
)
OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS = (
    "agentTaskAssignmentObservedAgents",
    *OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORY_HISTORY_KEYS,
)
OBSERVER_AGENT_TASK_AGE_FRESH_TICKS = 96
OBSERVER_AGENT_TASK_AGE_ONGOING_TICKS = 960
OBSERVER_AGENT_TASK_AGE_BUCKETS = ("fresh", "ongoing", "stale")
OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET = {
    "fresh": "agentTaskAgeFreshTasks",
    "ongoing": "agentTaskAgeOngoingTasks",
    "stale": "agentTaskAgeStaleTasks",
}
OBSERVER_AGENT_TASK_AGE_BUCKET_HISTORY_KEYS = tuple(
    OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET[bucket]
    for bucket in OBSERVER_AGENT_TASK_AGE_BUCKETS
)
OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS = (
    "agentTaskAgeObservedAgents",
    *OBSERVER_AGENT_TASK_AGE_BUCKET_HISTORY_KEYS,
)
_OBSERVER_TASK_ABSENT = object()
OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEYS = tuple(
    OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY[category]
    for category in OBSERVER_AGENT_ACTIVITY_CATEGORIES
)
OBSERVER_AGENT_ACTIVITY_BASE_CATEGORY_HISTORY_KEYS = tuple(
    OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY[category]
    for category in OBSERVER_AGENT_ACTIVITY_BASE_CATEGORIES
)
OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS = tuple(
    OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY[category]
    for category in OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_CATEGORIES
)
OBSERVER_AGENT_ACTIVITY_BASE_HISTORY_KEYS = (
    "agentActivityObservedAgents",
    "agentActivityAutonomyEnabledAgents",
    "agentActivityAutonomyDisabledAgents",
    *OBSERVER_AGENT_ACTIVITY_BASE_CATEGORY_HISTORY_KEYS,
)
OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS = (
    *OBSERVER_AGENT_ACTIVITY_BASE_HISTORY_KEYS,
    *OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS,
)
OBSERVER_AGENT_STATUS_MAX_CHARS = 256
OBSERVER_STRUCTURE_TYPES = ("camp", "storehouse", "market", "workshop")
OBSERVER_CONSTRUCTION_EVENT_KINDS = {
    "constructionStartedEvents": "construction_started",
    "constructionProgressEvents": "construction_progress",
    "constructionCompletedEvents": "construction_completed",
}
OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS = tuple(
    f"constructionStarted{structure_type.capitalize()}Events"
    for structure_type in OBSERVER_STRUCTURE_TYPES
)
OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS = tuple(
    f"constructionCompleted{structure_type.capitalize()}Events"
    for structure_type in OBSERVER_STRUCTURE_TYPES
)
OBSERVER_CONSTRUCTION_HISTORY_KEYS = (
    "constructionStartedEvents",
    "constructionStartedClassifiedEvents",
    *OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS,
    "constructionProgressEvents",
    "constructionCompletedEvents",
    "constructionCompletedClassifiedEvents",
    *OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS,
)
OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS = tuple(OBSERVER_CONSTRUCTION_EVENT_KINDS)
OBSERVER_CONSTRUCTION_PROGRESS_MAX = 1000
OBSERVER_MORTALITY_DEATH_CAUSES = ("natural_lifespan", "basal_food_deficit", "starvation")
OBSERVER_MORTALITY_CAUSE_KEY_BY_CAUSE = {
    "natural_lifespan": "agentDiedNaturalLifespanEvents",
    "basal_food_deficit": "agentDiedBasalFoodDeficitEvents",
    "starvation": "agentDiedStarvationEvents",
}
OBSERVER_MORTALITY_CAUSE_KEYS = tuple(OBSERVER_MORTALITY_CAUSE_KEY_BY_CAUSE.values())
OBSERVER_MORTALITY_LIFE_STAGE_KEYS = tuple(
    f"agentDied{stage.capitalize()}Events"
    for stage in OBSERVER_LIFE_STAGES
)
OBSERVER_MORTALITY_HISTORY_KEYS = (
    "agentDiedEvents",
    "agentDiedCauseClassifiedEvents",
    *OBSERVER_MORTALITY_CAUSE_KEYS,
    "agentDiedLifeStageClassifiedEvents",
    *OBSERVER_MORTALITY_LIFE_STAGE_KEYS,
)
OBSERVER_PREGNANCY_LOSS_OUTCOMES = ("gestational_parent_died",)
OBSERVER_PREGNANCY_LOSS_OUTCOME_KEY_BY_OUTCOME = {
    "gestational_parent_died": "pregnancyLostGestationalParentDiedEvents",
}
OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS = tuple(OBSERVER_PREGNANCY_LOSS_OUTCOME_KEY_BY_OUTCOME.values())
OBSERVER_PREGNANCY_LOSS_CAUSE_KEY_BY_CAUSE = {
    "natural_lifespan": "pregnancyLostNaturalLifespanEvents",
    "basal_food_deficit": "pregnancyLostBasalFoodDeficitEvents",
    "starvation": "pregnancyLostStarvationEvents",
}
OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS = tuple(OBSERVER_PREGNANCY_LOSS_CAUSE_KEY_BY_CAUSE.values())
OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS = (
    "pregnancyLostEvents",
    "pregnancyLostOutcomeClassifiedEvents",
    *OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS,
    "pregnancyLostDeathCauseClassifiedEvents",
    *OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS,
)
OBSERVER_INTERVENTION_HISTORY_KEYS = (
    "autonomyChangedEvents",
    "autonomyChangedClassifiedEvents",
    "autonomyEnabledEvents",
    "autonomyDisabledEvents",
    "goalChangedEvents",
)
OBSERVER_STRUCTURE_STATUSES = ("active", "building")
OBSERVER_MAX_STRUCTURES = 1000
OBSERVER_STRUCTURE_HISTORY_TOTAL_KEYS = ("observedStructures", "activeStructures", "buildingStructures")
OBSERVER_STRUCTURE_HISTORY_TYPE_KEYS = tuple(
    f"{structure_type}{status.capitalize()}Structures"
    for structure_type in OBSERVER_STRUCTURE_TYPES
    for status in OBSERVER_STRUCTURE_STATUSES
)
OBSERVER_STRUCTURE_HISTORY_KEYS = OBSERVER_STRUCTURE_HISTORY_TOTAL_KEYS + OBSERVER_STRUCTURE_HISTORY_TYPE_KEYS
OBSERVER_STRUCTURE_STORAGE_CAPACITY = {
    "camp": 120,
    "storehouse": 500,
    "market": 250,
    "workshop": 200,
}
OBSERVER_STRUCTURE_STORAGE_CAPACITY_TOTAL_MAX = OBSERVER_MAX_STRUCTURES * max(OBSERVER_STRUCTURE_STORAGE_CAPACITY.values())
OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS = (
    "structureStorageObservedStructures",
    "structureStorageCapacityTotal",
    "structureStorageStoredWood",
    "structureStorageStoredStone",
    "structureStorageStoredFood",
    "structureStorageFullStructures",
    "structureStorageFoodPositiveStructures",
)
OBSERVER_ROLE_CAP = len(OBSERVER_AGENT_ROLES)
OBSERVER_ROLE_NAME_MAX_CHARS = 32
OBSERVER_ROLE_SHIFT_MIN_SHARE_PERMILLE = 30
OBSERVER_FOCUS_LIVING_CAP = 3
OBSERVER_FOCUS_TRACK_CAP = 4
OBSERVER_FOCUS_TEXT_MAX_CHARS = 80
OBSERVER_FOCUS_OBSERVATION_CAP = 1_000_000
OBSERVER_FOCUS_FAMILY_ACTIVE_CAP = 2
OBSERVER_FOCUS_FAMILY_TRACK_CAP = 3
OBSERVER_FOCUS_FAMILY_KEY_CHARS = 16
OBSERVER_MAX_HALO_REGIONS = 6
OBSERVER_HALO_RADIUS = 1
OBSERVER_HALO_DIRECTIONS = ("east", "northEast", "northWest", "west", "southWest", "southEast")
OBSERVER_HALO_DIRECTION_TOPIC_LABELS = {
    "east": "東",
    "northEast": "北東",
    "northWest": "北西",
    "west": "西",
    "southWest": "南西",
    "southEast": "南東",
}
OBSERVER_MAX_HALO_TRACKED_AGENT_IDS = 5000

CORNER_ID = "ai-civilization-observer"
RECORD_FILENAME = "ai_civ_observer_last.json"
RECORD_SCHEMA_VERSION = 1

# Maximum start + topics + end frames (3 topics is the contract cap).
MAX_PROGRESS_FRAMES = OBSERVER_TOPIC_COUNT + 2

WORLD_STATE_REQUIRED = (
    "schemaVersion",
    "worldId",
    "regionId",
    "revision",
    "tick",
    "seed",
    "rngState",
    "width",
    "height",
    "tiles",
    "factions",
    "agents",
    "structures",
    "events",
    "processedCommandIds",
)

OBSERVATION_REQUIRED = (
    "schemaVersion",
    "source",
    "scenario",
    "health",
    "snapshot",
    "previous",
    "events",
)

# Where a topic came from.  Births are derived from the agent-id set
# difference, deaths also need migration/truncation-aware set differences,
# and faction shifts come from census diffs rather than upstream EventKinds.
DERIVED_TOPIC_KINDS = (
    "births",
    "deaths",
    "faction_growth",
    "faction_decline",
    "population_delta",
    "cross_region_migration",
    "halo_population_shift",
    "health_pressure",
    "role_shift",
    "structure_shift",
)

# This slice's importance policy for upstream event kinds (protocol.ts
# EventKind).  Higher is more newsworthy for the corner.  Unknown or future
# kinds fall back to DEFAULT_EVENT_WEIGHT so the selection stays total.
EVENT_KIND_WEIGHTS = {
    "world_started": 60,
    "pregnancy_lost": 45,
    "construction_completed": 40,
    "trade_completed": 35,
    "agent_died": 35,
    "trade_failed": 30,
    "resource_depleted": 30,
    "command_rejected": 25,
    "agent_conversation": 20,
    "construction_started": 20,
    "autonomy_changed": 15,
    "goal_changed": 15,
    "resources_deposited": 10,
    "resource_gathered": 10,
    "construction_progress": 5,
    "agent_moved": 5,
    "command_accepted": 5,
}
DEFAULT_EVENT_WEIGHT = 20
DERIVED_TOPIC_WEIGHTS = {
    "births": 50,
    "deaths": 50,
    "faction_growth": 45,
    "faction_decline": 45,
    "population_delta": 30,
    "cross_region_migration": 32,
    "halo_population_shift": 28,
    "resource_pressure": 38,
    "health_pressure": 37,
    "role_shift": 26,
    "structure_shift": 18,
}
DEATH_CAUSE_LABELS = {
    "natural_lifespan": "寿命",
    "basal_food_deficit": "食料不足",
    "starvation": "飢餓",
    "unknown": "原因不明",
}

TERRAIN_SYMBOLS = {
    "water": "~",
    "plain": ".",
    "forest": "T",
    "hill": "^",
}
STRUCTURE_SYMBOLS = {
    "camp": "C",
    "storehouse": "S",
    "market": "M",
    "workshop": "W",
}
AGENT_SYMBOL = "A"
MAP_LEGEND = "地図: ~=水 .=平地 T=森 ^=丘 A=生存agent C=キャンプ S=倉庫 M=市場 W=作業場 1-3=topic"
COMBINED_MAP_LEGEND = (
    "周辺合成地図(概略): ~=水 .=平地 T=森 ^=丘 A=中心agent a=周辺agent "
    "C=キャンプ S=倉庫 M=市場 W=作業場 1-3=topic"
)
COMBINED_MAP_UNAVAILABLE = "周辺合成地図: 隣接リージョンの公開座標がないため表示できない。"
OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT = 10000


class ObserverRuntimeError(ValueError):
    """Invalid observation, unavailable diff basis, or an inconsistent frame set."""


def _as_int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bounded_bytes(payload) -> int:
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _bounded_history_text(value) -> bool:
    return (isinstance(value, str) and 1 <= len(value) <= 64
            and all(ord(ch) >= 32 and ord(ch) != 127 for ch in value))


def _metrics_history_entry(value) -> dict:
    if not isinstance(value, dict):
        raise ObserverRuntimeError("metrics history entries must be objects")
    if not {"tick", "observedAt", "populationLiving"} <= set(value):
        raise ObserverRuntimeError("metrics history entries are missing required fields")
    allowed = (
        {"tick", "observedAt", "populationLiving", "births", "deaths"}
        | set(OBSERVER_FLOW_HISTORY_KEYS)
        | set(OBSERVER_CROSS_REGION_HISTORY_KEYS)
        | set(OBSERVER_RESOURCE_HISTORY_KEYS)
        | set(OBSERVER_ACTIVITY_HISTORY_KEYS)
        | set(OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS)
        | set(OBSERVER_TRADE_RESOURCE_HISTORY_KEYS)
        | set(OBSERVER_RESOURCE_FLOW_HISTORY_KEYS)
        | set(OBSERVER_CONSTRUCTION_HISTORY_KEYS)
        | set(OBSERVER_MORTALITY_HISTORY_KEYS)
        | set(OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS)
        | set(OBSERVER_INTERVENTION_HISTORY_KEYS)
        | set(OBSERVER_SOCIAL_HISTORY_KEYS)
        | set(OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS)
        | set(OBSERVER_VITALS_HISTORY_KEYS)
        | set(OBSERVER_TRAIT_HISTORY_KEYS)
        | set(OBSERVER_REPRODUCTIVE_HISTORY_KEYS)
        | set(OBSERVER_LINEAGE_HISTORY_KEYS)
        | set(OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS)
        | set(OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS)
        | set(OBSERVER_ENERGY_HISTORY_KEYS)
        | set(OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS)
        | set(OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS)
        | set(OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS)
        | set(OBSERVER_MIGRATION_HISTORY_KEYS)
        | set(OBSERVER_ROLE_HISTORY_KEYS)
        | set(OBSERVER_STRUCTURE_HISTORY_KEYS)
        | set(OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS)
    )
    if not set(value) <= allowed:
        raise ObserverRuntimeError("metrics history entries carry unknown fields")
    tick = _as_int(value.get("tick"))
    population = _as_int(value.get("populationLiving"))
    if tick is None or tick < 0 or population is None or not 0 <= population <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("metrics history tick/population is invalid")
    if not _bounded_history_text(value.get("observedAt")):
        raise ObserverRuntimeError("metrics history observedAt is invalid")
    entry = {
        "tick": tick,
        "observedAt": value["observedAt"],
        "populationLiving": population,
    }
    for key in ("births", "deaths") + OBSERVER_FLOW_HISTORY_KEYS + OBSERVER_CROSS_REGION_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history birth/death count is invalid")
            entry[key] = count
    for key in OBSERVER_RESOURCE_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_MAX_TRACKED_AGENT_IDS
                if key in ("noCarriedFoodAgents", "energyZeroAgents")
                else OBSERVER_MAX_TILE_RESOURCE_OBJECTS
                if key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS
                else OBSERVER_RESOURCE_TOTAL_MAX
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history resource count is invalid")
            entry[key] = count
    for key in OBSERVER_ACTIVITY_HISTORY_KEYS + OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history activity count is invalid")
            entry[key] = count
    for key in OBSERVER_TRADE_RESOURCE_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVATION_MAX_EVENTS_PER_RUN
                if key == "tradeResourceClassifiedEvents"
                else OBSERVER_RESOURCE_TOTAL_MAX
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history trade resource count is invalid")
            entry[key] = count
    for key in OBSERVER_RESOURCE_FLOW_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVATION_MAX_EVENTS_PER_RUN
                if key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS or "ClassifiedEvents" in key
                else OBSERVER_RESOURCE_FLOW_VALUE_MAX
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history resource flow count is invalid")
            entry[key] = count
    for key in OBSERVER_CONSTRUCTION_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history construction count is invalid")
            entry[key] = count
    for key in OBSERVER_MORTALITY_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history mortality count is invalid")
            entry[key] = count
    for key in OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history pregnancy loss count is invalid")
            entry[key] = count
    for key in OBSERVER_INTERVENTION_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history intervention count is invalid")
            entry[key] = count
    for key in OBSERVER_SOCIAL_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_MAX_TRACKED_AGENT_IDS
                if key in ("socialObservedAgents", "socialAgentsWithMemory", "socialMemoryFullAgents")
                else OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_SOCIAL_MEMORY_LIMIT
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history social count is invalid")
            entry[key] = count
    for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_SOCIAL_MEMORY_LIMIT:
                raise ObserverRuntimeError("metrics history social recency count is invalid")
            entry[key] = count
    for key in OBSERVER_VITALS_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_AGENT_HP_MAX
                if key == "hpTotal"
                else OBSERVER_AGENT_HP_MAX
                if key in ("hpMin", "hpMax")
                else OBSERVER_MAX_TRACKED_AGENT_IDS
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history vitals count is invalid")
            entry[key] = count
    for key in OBSERVER_TRAIT_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            maximum = (
                OBSERVER_MAX_TRACKED_AGENT_IDS
                if key == "traitObservedAgents"
                else OBSERVER_TRAIT_MAX_MILLI
            )
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history trait census is invalid")
            entry[key] = count
    for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history reproductive census is invalid")
            entry[key] = count
    for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_MAX_TRACKED_AGENT_IDS
                if key in ("inventoryCapacityObservedAgents", "inventoryFullAgents")
                else OBSERVER_INVENTORY_CAPACITY_TOTAL_MAX
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history inventory capacity census is invalid")
            entry[key] = count
    for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history inventory composition census is invalid")
            entry[key] = count
    for key in OBSERVER_ENERGY_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_ENERGY_TOTAL_MAX
                if key == "energyTotal"
                else OBSERVER_MAX_TRACKED_AGENT_IDS
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history energy census is invalid")
            entry[key] = count
    for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history agent activity census is invalid")
            entry[key] = count
    for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history agent task assignment census is invalid")
            entry[key] = count
    for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history agent task age census is invalid")
            entry[key] = count
    for key in OBSERVER_MIGRATION_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history migration census is invalid")
            entry[key] = count
    for key in OBSERVER_ROLE_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history role census is invalid")
            entry[key] = count
    for key in OBSERVER_STRUCTURE_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_STRUCTURES:
                raise ObserverRuntimeError("metrics history structure count is invalid")
            entry[key] = count
    for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS:
        if key in value:
            maximum = (
                OBSERVER_MAX_STRUCTURES
                if key in (
                    "structureStorageObservedStructures",
                    "structureStorageFullStructures",
                    "structureStorageFoodPositiveStructures",
                )
                else OBSERVER_STRUCTURE_STORAGE_CAPACITY_TOTAL_MAX
                if key == "structureStorageCapacityTotal"
                else OBSERVER_RESOURCE_TOTAL_MAX
            )
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= maximum:
                raise ObserverRuntimeError("metrics history structure storage census is invalid")
            entry[key] = count
    flow_present = [key in value for key in OBSERVER_FLOW_HISTORY_KEYS]
    if any(flow_present):
        if not all(flow_present) or "births" not in entry or "deaths" not in entry:
            raise ObserverRuntimeError("metrics history demographic flow is incomplete")
        if entry["births"] != entry["newborns"] + entry["arrivals"]:
            raise ObserverRuntimeError("metrics history arrivals do not match its window births")
        if entry["deaths"] != entry["confirmedDeaths"] + entry["unattributedDepartures"]:
            raise ObserverRuntimeError("metrics history departures do not match its window deaths")
    cross_present = [key in value for key in OBSERVER_CROSS_REGION_HISTORY_KEYS]
    if any(cross_present):
        if not all(cross_present) or "births" not in entry or "deaths" not in entry:
            raise ObserverRuntimeError("metrics history cross-region migration is incomplete")
        if entry["crossRegionArrivals"] > entry["births"]:
            raise ObserverRuntimeError("metrics history cross-region arrivals exceed its window births")
        if entry["crossRegionDepartures"] > entry["deaths"]:
            raise ObserverRuntimeError("metrics history cross-region departures exceed its window deaths")
    tile_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_TILE_KEYS]
    if any(tile_present) and not all(tile_present):
        raise ObserverRuntimeError("metrics history tile resource fields are incomplete")
    tile_material_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_TILE_MATERIAL_KEYS]
    if any(tile_material_present) and (not all(tile_material_present) or not all(tile_present)):
        raise ObserverRuntimeError("metrics history tile material resource fields are incomplete")
    stored_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_STORED_KEYS]
    stored_material_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_STORED_MATERIAL_KEYS]
    agent_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_AGENT_KEYS]
    agent_material_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_AGENT_MATERIAL_KEYS]
    if any(stored_present) and not all(stored_present + tile_present):
        raise ObserverRuntimeError("metrics history stored resource fields are incomplete")
    if any(stored_material_present) and (not all(stored_material_present) or not all(stored_present + tile_present)):
        raise ObserverRuntimeError("metrics history stored material resource fields are incomplete")
    if any(agent_present):
        if not all(agent_present + tile_present):
            raise ObserverRuntimeError("metrics history agent resource fields are incomplete")
        if entry["noCarriedFoodAgents"] > entry["populationLiving"] or entry["energyZeroAgents"] > entry["populationLiving"]:
            raise ObserverRuntimeError("metrics history resource agent counts exceed its population")
    if any(agent_material_present) and (not all(agent_material_present) or not all(agent_present + tile_present)):
        raise ObserverRuntimeError("metrics history agent material resource fields are incomplete")
    availability_present = [key in value for key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS]
    if any(availability_present):
        if not all(availability_present) or not all(tile_present + tile_material_present):
            raise ObserverRuntimeError("metrics history tile resource availability fields are incomplete")
        for kind in OBSERVER_RESOURCE_KINDS:
            suffix = kind.capitalize()
            positive = entry[f"tile{suffix}PositiveTiles"]
            amount = entry[f"tile{suffix}"]
            if (positive == 0) != (amount == 0):
                raise ObserverRuntimeError("metrics history tile resource availability is inconsistent")
    if all(tile_present) and entry["tileFood"] > entry["tileFoodCapacity"]:
        raise ObserverRuntimeError("metrics history tile food exceeds its capacity")
    intervention_present = [key in value for key in OBSERVER_INTERVENTION_HISTORY_KEYS]
    activity_present = [key in value for key in OBSERVER_ACTIVITY_HISTORY_KEYS]
    if any(activity_present):
        if not all(activity_present) or "births" not in entry or "deaths" not in entry:
            raise ObserverRuntimeError("metrics history exchange activity is incomplete")
        if sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS) > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history exchange activity exceeds the event bound")
    topic_present = [key in value for key in OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS]
    if any(topic_present):
        if not all(topic_present) or not any(activity_present) or not all(activity_present):
            raise ObserverRuntimeError("metrics history conversation topic activity is incomplete")
        classified = entry["conversationTopicClassifiedEvents"]
        if sum(entry[key] for key in OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS) != classified:
            raise ObserverRuntimeError("metrics history conversation topic counts are inconsistent")
        if classified > entry["agentConversationEvents"]:
            raise ObserverRuntimeError("metrics history conversation topic counts exceed conversation events")
    trade_resource_present = [key in value for key in OBSERVER_TRADE_RESOURCE_HISTORY_KEYS]
    if any(trade_resource_present):
        if not all(trade_resource_present) or not any(activity_present) or not all(activity_present):
            raise ObserverRuntimeError("metrics history trade resource activity is incomplete")
        classified_trade = entry["tradeResourceClassifiedEvents"]
        if classified_trade > entry["tradeCompletedEvents"]:
            raise ObserverRuntimeError("metrics history trade resource counts exceed completed trades")
        volume_cap = classified_trade * OBSERVER_AGENT_CAPACITY_MAX
        if any(entry[key] > volume_cap for key in OBSERVER_TRADE_RESOURCE_VOLUME_KEYS):
            raise ObserverRuntimeError("metrics history trade resource volumes are inconsistent")
    resource_flow_present = [key in value for key in OBSERVER_RESOURCE_FLOW_HISTORY_KEYS]
    if any(resource_flow_present):
        if not all(resource_flow_present):
            raise ObserverRuntimeError("metrics history resource flow activity is incomplete")
        event_total = sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS)
        if event_total > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history resource flow exceeds the event bound")
        for prefix, volume_keys in (
            ("resourceGathered", OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS),
            ("resourcesDeposited", OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS),
        ):
            classified = entry[f"{prefix}ClassifiedEvents"]
            if classified > entry[f"{prefix}Events"]:
                raise ObserverRuntimeError("metrics history resource flow counts exceed their events")
            volume_cap = classified * OBSERVER_AGENT_CAPACITY_MAX
            volumes = [entry[key] for key in volume_keys]
            if any(volume > volume_cap for volume in volumes):
                raise ObserverRuntimeError("metrics history resource flow volumes are inconsistent")
            if classified and sum(volumes) < classified:
                raise ObserverRuntimeError("metrics history resource flow volumes are inconsistent")
        depleted_classified = entry["resourceDepletedClassifiedEvents"]
        if depleted_classified > entry["resourceDepletedEvents"]:
            raise ObserverRuntimeError("metrics history resource flow counts exceed their events")
        if sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS) != depleted_classified:
            raise ObserverRuntimeError("metrics history resource depletion counts are inconsistent")
        if any(activity_present) or any(intervention_present):
            combined_events = event_total
            if any(activity_present):
                combined_events += sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS)
            if any(intervention_present):
                combined_events += entry["autonomyChangedEvents"] + entry["goalChangedEvents"]
            if combined_events > OBSERVATION_MAX_EVENTS_PER_RUN:
                raise ObserverRuntimeError("metrics history public event activity exceeds the event bound")
    construction_present = [key in value for key in OBSERVER_CONSTRUCTION_HISTORY_KEYS]
    if any(construction_present):
        if not all(construction_present):
            raise ObserverRuntimeError("metrics history construction activity is incomplete")
        construction_total = sum(entry[key] for key in OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS)
        if construction_total > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history construction exceeds the event bound")
        for prefix, type_keys in (
            ("constructionStarted", OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS),
            ("constructionCompleted", OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS),
        ):
            classified = entry[f"{prefix}ClassifiedEvents"]
            if classified > entry[f"{prefix}Events"]:
                raise ObserverRuntimeError("metrics history construction counts exceed their events")
            if sum(entry[key] for key in type_keys) != classified:
                raise ObserverRuntimeError("metrics history construction type counts are inconsistent")
        combined_events = construction_total
        if any(activity_present):
            combined_events += sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS)
        if any(resource_flow_present):
            combined_events += sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS)
        if any(intervention_present):
            combined_events += entry["autonomyChangedEvents"] + entry["goalChangedEvents"]
        if combined_events > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history public event activity exceeds the event bound")
    mortality_present = [key in value for key in OBSERVER_MORTALITY_HISTORY_KEYS]
    if any(mortality_present):
        if not all(mortality_present):
            raise ObserverRuntimeError("metrics history mortality activity is incomplete")
        mortality_total = entry["agentDiedEvents"]
        for classified_key, type_keys, label in (
            ("agentDiedCauseClassifiedEvents", OBSERVER_MORTALITY_CAUSE_KEYS, "cause"),
            ("agentDiedLifeStageClassifiedEvents", OBSERVER_MORTALITY_LIFE_STAGE_KEYS, "life stage"),
        ):
            classified = entry[classified_key]
            if classified > mortality_total:
                raise ObserverRuntimeError("metrics history mortality counts exceed their events")
            if sum(entry[key] for key in type_keys) != classified:
                raise ObserverRuntimeError(f"metrics history mortality {label} counts are inconsistent")
        combined_events = mortality_total
        if any(activity_present):
            combined_events += sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS)
        if any(resource_flow_present):
            combined_events += sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS)
        if any(construction_present):
            combined_events += sum(entry[key] for key in OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS)
        if any(intervention_present):
            combined_events += entry["autonomyChangedEvents"] + entry["goalChangedEvents"]
        if combined_events > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history public event activity exceeds the event bound")
    pregnancy_loss_present = [key in value for key in OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS]
    if any(pregnancy_loss_present):
        if not all(pregnancy_loss_present):
            raise ObserverRuntimeError("metrics history pregnancy loss activity is incomplete")
        pregnancy_loss_total = entry["pregnancyLostEvents"]
        for classified_key, type_keys, label in (
            ("pregnancyLostOutcomeClassifiedEvents", OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS, "outcome"),
            ("pregnancyLostDeathCauseClassifiedEvents", OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS, "death cause"),
        ):
            classified = entry[classified_key]
            if classified > pregnancy_loss_total:
                raise ObserverRuntimeError("metrics history pregnancy loss counts exceed their events")
            if sum(entry[key] for key in type_keys) != classified:
                raise ObserverRuntimeError(f"metrics history pregnancy loss {label} counts are inconsistent")
        combined_events = pregnancy_loss_total
        if any(activity_present):
            combined_events += sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS)
        if any(resource_flow_present):
            combined_events += sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS)
        if any(construction_present):
            combined_events += sum(entry[key] for key in OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS)
        if any(mortality_present):
            combined_events += entry["agentDiedEvents"]
        if any(intervention_present):
            combined_events += entry["autonomyChangedEvents"] + entry["goalChangedEvents"]
        if combined_events > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history public event activity exceeds the event bound")
    if any(intervention_present):
        if not all(intervention_present):
            raise ObserverRuntimeError("metrics history intervention activity is incomplete")
        autonomy_total = entry["autonomyChangedEvents"]
        autonomy_classified = entry["autonomyChangedClassifiedEvents"]
        if autonomy_classified > autonomy_total:
            raise ObserverRuntimeError("metrics history intervention counts exceed their events")
        if entry["autonomyEnabledEvents"] + entry["autonomyDisabledEvents"] != autonomy_classified:
            raise ObserverRuntimeError("metrics history intervention autonomy counts are inconsistent")
        combined_events = autonomy_total + entry["goalChangedEvents"]
        if any(activity_present):
            combined_events += sum(entry[key] for key in OBSERVER_ACTIVITY_HISTORY_KEYS)
        if any(resource_flow_present):
            combined_events += sum(entry[key] for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS)
        if any(construction_present):
            combined_events += sum(entry[key] for key in OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS)
        if any(mortality_present):
            combined_events += entry["agentDiedEvents"]
        if any(pregnancy_loss_present):
            combined_events += entry["pregnancyLostEvents"]
        if combined_events > OBSERVATION_MAX_EVENTS_PER_RUN:
            raise ObserverRuntimeError("metrics history public event activity exceeds the event bound")
    capacity_present = [key in value for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS]
    if any(capacity_present):
        if not all(capacity_present):
            raise ObserverRuntimeError("metrics history inventory capacity census is incomplete")
        observed_capacity = entry["inventoryCapacityObservedAgents"]
        capacity_total = entry["inventoryCapacityTotal"]
        load_total = entry["inventoryLoadTotal"]
        full_agents = entry["inventoryFullAgents"]
        if observed_capacity not in (0, population) or full_agents > observed_capacity:
            raise ObserverRuntimeError("metrics history inventory capacity census exceeds its population")
        if observed_capacity == 0:
            if capacity_total or load_total or full_agents:
                raise ObserverRuntimeError("metrics history empty inventory capacity census is inconsistent")
        elif (not observed_capacity <= capacity_total <= observed_capacity * OBSERVER_AGENT_CAPACITY_MAX
                or load_total > capacity_total):
            raise ObserverRuntimeError("metrics history inventory capacity totals are inconsistent")
    composition_present = [key in value for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS]
    if any(composition_present):
        if not all(composition_present):
            raise ObserverRuntimeError("metrics history inventory composition census is incomplete")
        observed_composition = entry["inventoryCompositionObservedAgents"]
        composition_sum = sum(entry[key] for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS[1:])
        if observed_composition not in (0, population) or composition_sum != observed_composition:
            raise ObserverRuntimeError("metrics history inventory composition census exceeds its population")
    energy_present = [key in value for key in OBSERVER_ENERGY_HISTORY_KEYS]
    if any(energy_present):
        if not all(energy_present):
            raise ObserverRuntimeError("metrics history energy census is incomplete")
        observed_energy = entry["energyObservedAgents"]
        energy_total = entry["energyTotal"]
        bucket_sum = sum(entry[key] for key in OBSERVER_ENERGY_BUCKET_KEYS)
        if observed_energy not in (0, population) or bucket_sum != observed_energy:
            raise ObserverRuntimeError("metrics history energy census exceeds its population")
        if observed_energy == 0:
            if energy_total or bucket_sum:
                raise ObserverRuntimeError("metrics history empty energy census is inconsistent")
        elif energy_total > observed_energy * OBSERVER_AGENT_ENERGY_MAX:
            raise ObserverRuntimeError("metrics history energy total is inconsistent")
    agent_activity_present = [key in value for key in OBSERVER_AGENT_ACTIVITY_BASE_HISTORY_KEYS]
    gather_target_present = [key in value for key in OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS]
    if any(agent_activity_present) or any(gather_target_present):
        if not all(agent_activity_present):
            raise ObserverRuntimeError("metrics history agent activity census is incomplete")
        if any(gather_target_present) and not all(gather_target_present):
            raise ObserverRuntimeError("metrics history agent activity census is incomplete")
        observed_activity = entry["agentActivityObservedAgents"]
        autonomy_sum = (
            entry["agentActivityAutonomyEnabledAgents"]
            + entry["agentActivityAutonomyDisabledAgents"]
        )
        category_keys = OBSERVER_AGENT_ACTIVITY_BASE_CATEGORY_HISTORY_KEYS
        if all(gather_target_present):
            category_keys += OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS
        category_sum = sum(entry[key] for key in category_keys)
        if observed_activity > population:
            raise ObserverRuntimeError("metrics history agent activity census exceeds its population")
        if autonomy_sum != observed_activity or category_sum != observed_activity:
            raise ObserverRuntimeError("metrics history agent activity census counts are inconsistent")
    task_assignment_present = [key in value for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS]
    if any(task_assignment_present):
        if not all(task_assignment_present):
            raise ObserverRuntimeError("metrics history agent task assignment census is incomplete")
        observed_tasks = entry["agentTaskAssignmentObservedAgents"]
        category_sum = sum(entry[key] for key in OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORY_HISTORY_KEYS)
        if observed_tasks != population or category_sum != observed_tasks:
            raise ObserverRuntimeError("metrics history agent task assignment census counts are inconsistent")
    task_age_present = [key in value for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS]
    if any(task_age_present):
        if not all(task_age_present):
            raise ObserverRuntimeError("metrics history agent task age census is incomplete")
        observed_age = entry["agentTaskAgeObservedAgents"]
        age_sum = sum(entry[key] for key in OBSERVER_AGENT_TASK_AGE_BUCKET_HISTORY_KEYS)
        if observed_age > population or age_sum != observed_age:
            raise ObserverRuntimeError("metrics history agent task age census counts are inconsistent")
        if all(task_assignment_present):
            tasked = (entry["agentTaskAssignmentObservedAgents"]
                      - entry["agentTaskAssignmentUnassignedAgents"])
            if observed_age != tasked:
                raise ObserverRuntimeError("metrics history agent task age census must match its assigned task census")
    migration_present = [key in value for key in OBSERVER_MIGRATION_HISTORY_KEYS]
    if any(migration_present):
        if not all(migration_present):
            raise ObserverRuntimeError("metrics history migration census is incomplete")
        pioneer = entry["migrationPioneerAgents"]
        followers = entry["migrationFamilyFollowerAgents"]
        involved = entry["migrationAgentsInvolved"]
        if involved > population or not max(pioneer, followers) <= involved <= pioneer + followers:
            raise ObserverRuntimeError("metrics history migration census counts are inconsistent")
    role_present = [key in value for key in OBSERVER_ROLE_HISTORY_KEYS]
    if any(role_present):
        if not all(role_present):
            raise ObserverRuntimeError("metrics history role census is incomplete")
        observed_roles = entry["roleObservedAgents"]
        role_sum = sum(entry[key] for key in OBSERVER_ROLE_COUNT_HISTORY_KEYS)
        if observed_roles > population:
            raise ObserverRuntimeError("metrics history role census exceeds its population")
        if role_sum != observed_roles:
            raise ObserverRuntimeError("metrics history role census counts are inconsistent")
    social_present = [key in value for key in OBSERVER_SOCIAL_HISTORY_KEYS]
    if any(social_present):
        if not all(social_present):
            raise ObserverRuntimeError("metrics history social census is incomplete")
        observed = entry["socialObservedAgents"]
        with_memory = entry["socialAgentsWithMemory"]
        entries_count = entry["socialMemoryEntries"]
        reciprocal = entry["socialReciprocalPairs"]
        full = entry["socialMemoryFullAgents"]
        if observed > population or with_memory > observed or full > with_memory:
            raise ObserverRuntimeError("metrics history social census exceeds its population")
        if entries_count > observed * OBSERVER_SOCIAL_MEMORY_LIMIT or reciprocal * 2 > entries_count:
            raise ObserverRuntimeError("metrics history social memory counts are inconsistent")
        if bool(entries_count) != bool(with_memory):
            raise ObserverRuntimeError("metrics history social memory presence is inconsistent")
    recency_present = [key in value for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS]
    if any(recency_present):
        if not all(recency_present) or not all(social_present):
            raise ObserverRuntimeError("metrics history social recency census is incomplete")
        memory_edges = entry["socialRecencyMemoryEdges"]
        bucket_sum = sum(entry[key] for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS[1:])
        if bucket_sum != memory_edges or memory_edges != entry["socialMemoryEntries"]:
            raise ObserverRuntimeError("metrics history social recency counts are inconsistent")
    vitals_present = [key in value for key in OBSERVER_VITALS_HISTORY_KEYS]
    if any(vitals_present):
        if not all(vitals_present):
            raise ObserverRuntimeError("metrics history vitals census is incomplete")
        hp_total = entry["hpTotal"]
        hp_min = entry["hpMin"]
        hp_max = entry["hpMax"]
        bucket_sum = sum(entry[key] for key in OBSERVER_VITALS_BUCKET_KEYS)
        if bucket_sum != population:
            raise ObserverRuntimeError("metrics history vitals buckets do not match its population")
        if population == 0:
            if hp_total or hp_min or hp_max:
                raise ObserverRuntimeError("metrics history empty vitals census is inconsistent")
        elif not 1 <= hp_min <= hp_max <= OBSERVER_AGENT_HP_MAX:
            raise ObserverRuntimeError("metrics history vitals range is inconsistent")
        elif not population * hp_min <= hp_total <= population * hp_max:
            raise ObserverRuntimeError("metrics history vitals total is inconsistent")
    trait_present = [key in value for key in OBSERVER_TRAIT_HISTORY_KEYS]
    if any(trait_present):
        if not all(trait_present):
            raise ObserverRuntimeError("metrics history trait census is incomplete")
        observed_traits = entry["traitObservedAgents"]
        vitality_average = entry["traitVitalityAverageMilli"]
        carrying_average = entry["traitCarryingCapacityAverageMilli"]
        if observed_traits > population:
            raise ObserverRuntimeError("metrics history trait census exceeds its population")
        if observed_traits == 0:
            if vitality_average or carrying_average:
                raise ObserverRuntimeError("metrics history empty trait census is inconsistent")
        elif not (OBSERVER_TRAIT_MIN_MILLI <= vitality_average <= OBSERVER_TRAIT_MAX_MILLI
                  and OBSERVER_TRAIT_MIN_MILLI <= carrying_average <= OBSERVER_TRAIT_MAX_MILLI):
            raise ObserverRuntimeError("metrics history trait averages are inconsistent")
    reproductive_present = [key in value for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS]
    if any(reproductive_present):
        if not all(reproductive_present):
            raise ObserverRuntimeError("metrics history reproductive census is incomplete")
        role_observed = entry["reproductiveRoleObservedAgents"]
        gestational = entry["gestationalAgents"]
        partner = entry["partnerAgents"]
        birth_experienced = entry["birthExperiencedAgents"]
        postpartum = entry["postpartumCooldownAgents"]
        if role_observed > population or birth_experienced > population:
            raise ObserverRuntimeError("metrics history reproductive census exceeds its population")
        if gestational + partner != role_observed:
            raise ObserverRuntimeError("metrics history reproductive roles are inconsistent")
        if postpartum > birth_experienced:
            raise ObserverRuntimeError("metrics history postpartum census is inconsistent")
    for key in OBSERVER_LINEAGE_HISTORY_KEYS:
        if key in value:
            count = _as_int(value.get(key))
            if count is None or count < 0 or count > OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("metrics history lineage count is invalid")
            entry[key] = count
    lineage_present = [key in value for key in OBSERVER_LINEAGE_HISTORY_KEYS]
    if any(lineage_present):
        if not all(lineage_present):
            raise ObserverRuntimeError("metrics history lineage census is incomplete")
        for key in (
            "lineageRecords", "lineageParentedAgents", "lineageFamilyGroups",
            "lineageLargestSiblingGroup", "lineagePregnancies",
        ):
            if entry[key] > population:
                raise ObserverRuntimeError("metrics history lineage census exceeds its population")
        if entry["lineageMaxGeneration"] > OBSERVER_LINEAGE_MAX_GENERATION:
            raise ObserverRuntimeError("metrics history lineage generation is invalid")
        if entry["lineageRecords"] == 0 and entry["lineageMaxGeneration"] != 0:
            raise ObserverRuntimeError("metrics history lineage generation is inconsistent")
        if sum(entry[key] for key in OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS) != population:
            raise ObserverRuntimeError("metrics history lineage life stages do not match its population")
        parented = entry["lineageParentedAgents"]
        if parented == 0 and (entry["lineageFamilyGroups"] or entry["lineageLargestSiblingGroup"]):
            raise ObserverRuntimeError("metrics history lineage family counts are inconsistent")
        if (entry["lineageFamilyGroups"] > parented
                or entry["lineageLargestSiblingGroup"] > parented):
            raise ObserverRuntimeError("metrics history lineage family counts exceed parented agents")
    structure_present = [key in value for key in OBSERVER_STRUCTURE_HISTORY_KEYS]
    if any(structure_present):
        if not all(structure_present):
            raise ObserverRuntimeError("metrics history structure census is incomplete")
        observed = entry["observedStructures"]
        active = entry["activeStructures"]
        building = entry["buildingStructures"]
        active_by_type = sum(
            entry[f"{structure_type}ActiveStructures"]
            for structure_type in OBSERVER_STRUCTURE_TYPES
        )
        building_by_type = sum(
            entry[f"{structure_type}BuildingStructures"]
            for structure_type in OBSERVER_STRUCTURE_TYPES
        )
        if observed != active + building or active_by_type != active or building_by_type != building:
            raise ObserverRuntimeError("metrics history structure census is inconsistent")
    storage_present = [key in value for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS]
    if any(storage_present):
        if not all(storage_present) or not all(structure_present):
            raise ObserverRuntimeError("metrics history structure storage census is incomplete")
        observed_storage = entry["structureStorageObservedStructures"]
        capacity_total = entry["structureStorageCapacityTotal"]
        stored_sum = sum(entry[key] for key in (
            "structureStorageStoredWood",
            "structureStorageStoredStone",
            "structureStorageStoredFood",
        ))
        if observed_storage > OBSERVER_MAX_STRUCTURES or observed_storage > active or observed_storage * 120 > capacity_total:
            raise ObserverRuntimeError("metrics history structure storage census exceeds its structure census")
        if observed_storage == active:
            expected_capacity = sum(
                entry[f"{structure_type}ActiveStructures"] * OBSERVER_STRUCTURE_STORAGE_CAPACITY[structure_type]
                for structure_type in OBSERVER_STRUCTURE_TYPES
            )
            if capacity_total != expected_capacity:
                raise ObserverRuntimeError("metrics history structure storage capacity is inconsistent")
        if (capacity_total > observed_storage * 500
                or entry["structureStorageFullStructures"] > observed_storage):
            raise ObserverRuntimeError("metrics history structure storage totals are inconsistent")
        if entry["structureStorageFoodPositiveStructures"] > observed_storage:
            raise ObserverRuntimeError("metrics history structure storage food census is inconsistent")
        if observed_storage == 0 and (capacity_total or stored_sum or entry["structureStorageFullStructures"]
                                      or entry["structureStorageFoodPositiveStructures"]):
            raise ObserverRuntimeError("metrics history empty structure storage census is inconsistent")
    return entry


def validate_metrics_history(value) -> tuple:
    """Bounded oldest-to-newest population history, or an empty tuple."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_METRICS_HISTORY_CAP:
        raise ObserverRuntimeError("metrics history exceeds the bounded cap")
    entries = tuple(_metrics_history_entry(entry) for entry in value)
    ticks = [entry["tick"] for entry in entries]
    if ticks != sorted(set(ticks)):
        raise ObserverRuntimeError("metrics history ticks must be unique and ordered")
    for previous_entry, entry in zip(entries, entries[1:]):
        if "births" in entry and "deaths" in entry:
            expected = previous_entry["populationLiving"] + entry["births"] - entry["deaths"]
            if entry["populationLiving"] != expected:
                raise ObserverRuntimeError("metrics history population does not match its window counts")
    return entries


def _parse_journal_time(value) -> datetime:
    if not _bounded_history_text(value):
        raise ObserverRuntimeError("journal observedAt is invalid")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ObserverRuntimeError("journal observedAt must be ISO time") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ObserverRuntimeError("journal observedAt must include a timezone")
    return parsed


def _journal_topic(value) -> dict:
    if not isinstance(value, dict) or set(value) != {"kind", "title"}:
        raise ObserverRuntimeError("journal topics must be bounded kind/title objects")
    kind = value.get("kind")
    title = value.get("title")
    if (not isinstance(kind, str) or not 1 <= len(kind) <= 64
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in kind)):
        raise ObserverRuntimeError("journal topic kind is invalid")
    if (not isinstance(title, str) or not 1 <= len(title) <= 160
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in title)):
        raise ObserverRuntimeError("journal topic title is invalid")
    return {"kind": kind, "title": title}


def _journal_entry(value) -> dict:
    if not isinstance(value, dict):
        raise ObserverRuntimeError("journal entries must be objects")
    if not {"tick", "observedAt", "populationLiving", "topics"} <= set(value):
        raise ObserverRuntimeError("journal entries are missing required fields")
    if not set(value) <= {"tick", "observedAt", "populationLiving", "populationDelta", "births", "deaths", "topics"}:
        raise ObserverRuntimeError("journal entries carry unknown fields")
    tick = _as_int(value.get("tick"))
    population = _as_int(value.get("populationLiving"))
    if tick is None or tick < 0 or population is None or not 0 <= population <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("journal tick/population is invalid")
    _parse_journal_time(value.get("observedAt"))
    topics = value.get("topics")
    if not isinstance(topics, list) or len(topics) > OBSERVER_JOURNAL_TOPIC_CAP:
        raise ObserverRuntimeError("journal topics exceed the bounded cap")
    entry = {
        "tick": tick,
        "observedAt": value["observedAt"],
        "populationLiving": population,
        "topics": [_journal_topic(topic) for topic in topics],
    }
    for key in ("births", "deaths"):
        if key in value:
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("journal birth/death count is invalid")
            entry[key] = count
    if "populationDelta" in value:
        delta = _as_int(value.get("populationDelta"))
        if delta is None or abs(delta) > OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("journal population delta is invalid")
        entry["populationDelta"] = delta
    return entry


def validate_journal(value) -> tuple:
    """Bounded oldest-to-newest observation journal, or an empty tuple."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_JOURNAL_CAP:
        raise ObserverRuntimeError("journal exceeds the bounded cap")
    entries = tuple(_journal_entry(entry) for entry in value)
    ticks = [entry["tick"] for entry in entries]
    if ticks != sorted(set(ticks)):
        raise ObserverRuntimeError("journal ticks must be unique and ordered")
    times = [_parse_journal_time(entry["observedAt"]) for entry in entries]
    if times != sorted(times):
        raise ObserverRuntimeError("journal observation times must be ordered")
    for previous_entry, entry in zip(entries, entries[1:]):
        if "births" in entry and "deaths" in entry:
            expected = previous_entry["populationLiving"] + entry["births"] - entry["deaths"]
            if entry["populationLiving"] != expected:
                raise ObserverRuntimeError("journal population does not match its window counts")
    return entries


def _summary_clip(text: str, limit: int = 80) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def weekly_summary(journal, observed_at: str) -> tuple:
    """Summarize the observations whose timestamps fall in the last 7 days."""

    entries = validate_journal(journal)
    current_time = _parse_journal_time(observed_at)
    window = []
    for entry in entries:
        entry_time = _parse_journal_time(entry["observedAt"])
        age = (current_time - entry_time).total_seconds()
        if age < 0:
            raise ObserverRuntimeError("journal contains a future observation")
        if age <= OBSERVER_WEEKLY_WINDOW_S:
            window.append(entry)
    if not window:
        return ()

    first, last = window[0], window[-1]
    if len(window) == 1:
        lines = [
            f"直近7日の観測は1件（tick {last['tick']}）。人口は{last['populationLiving']}体。"
        ]
    else:
        delta = last["populationLiving"] - first["populationLiving"]
        lines = [
            f"直近7日の観測{len(window)}件（tick {first['tick']}→{last['tick']}）。"
            f"人口は{first['populationLiving']}体から{last['populationLiving']}体（{delta:+d}）。"
        ]

    # The first visible entry is the baseline state at the start of the window;
    # its own births/deaths belong to the preceding interval and must not be
    # counted as changes inside the displayed week.
    countable = [entry for entry in window[1:] if "births" in entry and "deaths" in entry]
    if countable:
        lines.append(
            f"集計可能な{len(countable)}区間では新規{sum(entry['births'] for entry in countable)}体 / "
            f"消失{sum(entry['deaths'] for entry in countable)}体。"
        )

    topic_counts = {}
    topic_order = {}
    for entry in window:
        for topic in entry["topics"]:
            key = (topic["kind"], topic["title"])
            topic_counts[key] = topic_counts.get(key, 0) + 1
            topic_order.setdefault(key, len(topic_order))
    if topic_counts:
        ranked = sorted(topic_counts, key=lambda key: (-topic_counts[key], topic_order[key], key[0], key[1]))
        lines.append("主な出来事: " + " / ".join(_summary_clip(key[1]) for key in ranked[:OBSERVER_TOPIC_COUNT]) + "。")
    else:
        lines.append("主な出来事は記録されていない。")
    return tuple(lines)


def _chronicle_text(value, *, maximum: int, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} text is invalid")
    return value


def _chronicle_int(value, *, minimum: int, maximum: int, owner: str) -> int:
    number = _as_int(value)
    if number is None or not minimum <= number <= maximum:
        raise ObserverRuntimeError(f"{owner} count is invalid")
    return number


def _chronicle_topic(value) -> dict:
    if not isinstance(value, dict) or set(value) != {"kind", "title", "count"}:
        raise ObserverRuntimeError("chronicle topic fields are invalid")
    return {
        "kind": _chronicle_text(value.get("kind"), maximum=64, owner="chronicle topic kind"),
        "title": _chronicle_text(value.get("title"), maximum=160, owner="chronicle topic title"),
        "count": _chronicle_int(
            value.get("count"), minimum=1, maximum=OBSERVER_CHRONICLE_OBSERVATION_CAP,
            owner="chronicle topic count",
        ),
    }


def _valid_chronicle_week(value) -> str:
    if (not isinstance(value, str) or len(value) != 8
            or not value[:4].isdigit() or value[4] != "-" or value[5] != "W"
            or not value[6:].isdigit() or not 1 <= int(value[6:]) <= 53):
        raise ObserverRuntimeError("chronicle week is invalid")
    return value


def _chronicle_entry(value) -> dict:
    required = {
        "week", "firstTick", "lastTick", "observations",
        "populationStart", "populationEnd", "topics",
    }
    if not isinstance(value, dict) or not required <= set(value):
        raise ObserverRuntimeError("chronicle entry is missing required fields")
    if not set(value) <= required | {"births", "deaths"}:
        raise ObserverRuntimeError("chronicle entry carries unknown fields")
    if not isinstance(value.get("topics"), list):
        raise ObserverRuntimeError("chronicle topics must be a list")
    entry = {
        "week": _valid_chronicle_week(value.get("week")),
        "firstTick": _chronicle_int(
            value.get("firstTick"), minimum=0, maximum=1_000_000_000,
            owner="chronicle first tick",
        ),
        "lastTick": _chronicle_int(
            value.get("lastTick"), minimum=0, maximum=1_000_000_000,
            owner="chronicle last tick",
        ),
        "observations": _chronicle_int(
            value.get("observations"), minimum=1, maximum=OBSERVER_CHRONICLE_OBSERVATION_CAP,
            owner="chronicle observations",
        ),
        "populationStart": _chronicle_int(
            value.get("populationStart"), minimum=0, maximum=OBSERVER_MAX_TRACKED_AGENT_IDS,
            owner="chronicle population start",
        ),
        "populationEnd": _chronicle_int(
            value.get("populationEnd"), minimum=0, maximum=OBSERVER_MAX_TRACKED_AGENT_IDS,
            owner="chronicle population end",
        ),
        "topics": [_chronicle_topic(topic) for topic in value.get("topics", [])],
    }
    if entry["firstTick"] > entry["lastTick"]:
        raise ObserverRuntimeError("chronicle ticks are inverted")
    if len(entry["topics"]) > OBSERVER_CHRONICLE_TOPIC_CAP:
        raise ObserverRuntimeError("chronicle topics exceed the bounded cap")
    keys = [(topic["kind"], topic["title"]) for topic in entry["topics"]]
    if len(keys) != len(set(keys)):
        raise ObserverRuntimeError("chronicle topics must be unique")
    if ("births" in value) != ("deaths" in value):
        raise ObserverRuntimeError("chronicle birth/death counts must appear together")
    if "births" in value:
        entry["births"] = _chronicle_int(
            value.get("births"), minimum=0, maximum=1_000_000, owner="chronicle births",
        )
        entry["deaths"] = _chronicle_int(
            value.get("deaths"), minimum=0, maximum=1_000_000, owner="chronicle deaths",
        )
        if entry["populationEnd"] - entry["populationStart"] != entry["births"] - entry["deaths"]:
            raise ObserverRuntimeError("chronicle population does not match its window counts")
    return entry


def validate_chronicle(value) -> tuple:
    """Bounded oldest-to-newest ISO-week civilization chronicle."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_CHRONICLE_CAP:
        raise ObserverRuntimeError("chronicle exceeds the bounded cap")
    entries = tuple(_chronicle_entry(entry) for entry in value)
    weeks = [entry["week"] for entry in entries]
    if weeks != sorted(set(weeks)):
        raise ObserverRuntimeError("chronicle weeks must be unique and ordered")
    for previous_entry, entry in zip(entries, entries[1:]):
        if entry["firstTick"] <= previous_entry["lastTick"]:
            raise ObserverRuntimeError("chronicle ticks must not overlap across weeks")
    return entries


def _chronicle_week_key(observed_at: str) -> str:
    observed = _parse_journal_time(observed_at).date().isocalendar()
    return f"{observed.year:04d}-W{observed.week:02d}"


def _topic_counts(topics) -> list:
    counts = []
    indexes = {}
    for topic in topics:
        item = _chronicle_topic({"kind": topic["kind"], "title": topic["title"], "count": 1})
        key = (item["kind"], item["title"])
        if key in indexes:
            counts[indexes[key]]["count"] += 1
        elif len(counts) < OBSERVER_CHRONICLE_TOPIC_CAP:
            indexes[key] = len(counts)
            counts.append(item)
    return counts


def _merge_chronicle_topics(existing, additions) -> list:
    merged = [dict(topic) for topic in existing]
    indexes = {(topic["kind"], topic["title"]): index for index, topic in enumerate(merged)}
    for topic in additions:
        key = (topic["kind"], topic["title"])
        if key in indexes:
            merged[indexes[key]]["count"] += topic["count"]
            if merged[indexes[key]]["count"] > OBSERVER_CHRONICLE_OBSERVATION_CAP:
                raise ObserverRuntimeError("chronicle topic count exceeds the bounded cap")
        elif len(merged) < OBSERVER_CHRONICLE_TOPIC_CAP:
            indexes[key] = len(merged)
            merged.append(dict(topic))
    return merged


def update_chronicle(chronicle, journal_entry) -> tuple:
    """Fold one journal entry into the rolling ISO-week chronicle.

    The first observation visible in a week is the baseline for that week. Its
    own birth/death diff belongs to the preceding interval and is therefore not
    counted as an intra-week change, matching the rolling weekly summary.
    """

    entries = list(validate_chronicle(chronicle))
    journal_entry = _journal_entry(journal_entry)
    week = _chronicle_week_key(journal_entry["observedAt"])
    additions = _topic_counts(journal_entry["topics"])
    tick = journal_entry["tick"]
    population = journal_entry["populationLiving"]

    if entries and entries[-1]["week"] == week:
        current = dict(entries[-1])
        if tick < current["lastTick"]:
            raise ObserverRuntimeError("chronicle tick regressed inside the week")
        if tick == current["lastTick"]:
            if current["populationEnd"] != population:
                raise ObserverRuntimeError("same-tick chronicle population changed inconsistently")
            current["topics"] = _merge_chronicle_topics(current["topics"], additions)
        else:
            current["observations"] += 1
            if current["observations"] > OBSERVER_CHRONICLE_OBSERVATION_CAP:
                raise ObserverRuntimeError("chronicle observations exceed the bounded cap")
            current["lastTick"] = tick
            current["populationEnd"] = population
            if "births" in journal_entry and "deaths" in journal_entry:
                current["births"] = current.get("births", 0) + journal_entry["births"]
                current["deaths"] = current.get("deaths", 0) + journal_entry["deaths"]
            current["topics"] = _merge_chronicle_topics(current["topics"], additions)
        entries[-1] = current
    elif entries and week < entries[-1]["week"]:
        raise ObserverRuntimeError("chronicle week regressed")
    else:
        entries.append({
            "week": week,
            "firstTick": tick,
            "lastTick": tick,
            "observations": 1,
            "populationStart": population,
            "populationEnd": population,
            "topics": additions,
        })
    return validate_chronicle(entries[-OBSERVER_CHRONICLE_CAP:])


def chronicle_summary(chronicle) -> tuple:
    """Compact display lines for the newest few ISO-week entries."""

    entries = validate_chronicle(chronicle)
    lines = []
    for entry in entries[-OBSERVER_CHRONICLE_DISPLAY_WEEKS:]:
        delta = entry["populationEnd"] - entry["populationStart"]
        line = (
            f"{entry['week']}: 人口{entry['populationStart']}→{entry['populationEnd']}"
            f"（{delta:+d}）/ 観測{entry['observations']}件"
        )
        if "births" in entry and "deaths" in entry:
            line += f" / 新規{entry['births']}・消失{entry['deaths']}"
        if entry["topics"]:
            ranked = sorted(
                enumerate(entry["topics"]),
                key=lambda item: (-item[1]["count"], item[0], item[1]["kind"], item[1]["title"]),
            )
            line += " / " + "、".join(_summary_clip(item["title"], 28) for _, item in ranked[:2])
        lines.append(line + "。")
    return tuple(lines)


def _prediction_text(value, *, maximum: int) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError("prediction seed text is invalid")
    return value


def validate_prediction_seeds(value) -> tuple:
    """Bounded machine-readable watch items carried to the next observation."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_PREDICTION_SEED_CAP:
        raise ObserverRuntimeError("prediction seeds exceed the bounded cap")
    seeds = []
    for item in value:
        if not isinstance(item, dict):
            raise ObserverRuntimeError("prediction seeds must be objects")
        kind = item.get("kind")
        tick = _as_int(item.get("tick"))
        if tick is None or tick < 0:
            raise ObserverRuntimeError("prediction seed tick is invalid")
        if kind in ("births", "deaths"):
            if set(item) != {"kind", "tick", "agentIds"}:
                raise ObserverRuntimeError("agent prediction seed fields are invalid")
            ids = item.get("agentIds")
            if (not isinstance(ids, list) or not 1 <= len(ids) <= OBSERVER_PREDICTION_AGENT_CAP
                    or len(ids) != len(set(ids))
                    or any(not isinstance(agent_id, str) or not 1 <= len(agent_id) <= 256 for agent_id in ids)):
                raise ObserverRuntimeError("agent prediction seed ids are invalid")
            seeds.append({"kind": kind, "tick": tick, "agentIds": list(ids)})
        elif kind == "population":
            if set(item) != {"kind", "tick", "populationLiving"}:
                raise ObserverRuntimeError("population prediction seed fields are invalid")
            population = _as_int(item.get("populationLiving"))
            if population is None or not 0 <= population <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("population prediction seed is invalid")
            seeds.append({"kind": kind, "tick": tick, "populationLiving": population})
        elif kind == "event_followup":
            if set(item) != {"kind", "tick", "eventKind"}:
                raise ObserverRuntimeError("event prediction seed fields are invalid")
            seeds.append({
                "kind": kind,
                "tick": tick,
                "eventKind": _prediction_text(item.get("eventKind"), maximum=64),
            })
        else:
            raise ObserverRuntimeError("prediction seed kind is invalid")
    return tuple(seeds)


def _seed_metrics_history(previous: dict) -> tuple:
    """Derive the first historical point from a legacy record without one."""

    metrics = previous.get("metrics") if isinstance(previous.get("metrics"), dict) else {}
    try:
        return validate_metrics_history([{
            "tick": previous.get("tick"),
            "observedAt": previous.get("observedAt"),
            "populationLiving": metrics.get("populationLiving"),
        }])
    except (ObserverRuntimeError, TypeError):
        return ()


def _seed_journal(previous: dict) -> tuple:
    """Derive the first journal entry from a legacy record without one."""

    metrics = previous.get("metrics") if isinstance(previous.get("metrics"), dict) else {}
    topics = []
    raw_seeds = previous.get("topicSeeds")
    if isinstance(raw_seeds, list):
        for seed in raw_seeds:
            if not isinstance(seed, dict):
                continue
            kind = seed.get("kind")
            title = seed.get("title")
            if isinstance(kind, str) and isinstance(title, str):
                topics.append({"kind": kind, "title": title})
            if len(topics) >= OBSERVER_JOURNAL_TOPIC_CAP:
                break
    entry = {
        "tick": previous.get("tick"),
        "observedAt": previous.get("observedAt"),
        "populationLiving": metrics.get("populationLiving"),
        "topics": topics,
    }
    births = _as_int(metrics.get("births"))
    deaths = _as_int(metrics.get("deaths"))
    if births is not None and deaths is not None:
        entry["births"] = births
        entry["deaths"] = deaths
    try:
        return validate_journal([entry])
    except (ObserverRuntimeError, TypeError):
        return ()


def validate_previous(previous: dict, region_id: str) -> None:
    """A previous record must carry a complete, bounded living-id set.

    An incomplete set (duplicates or over the tracking cap) cannot support an
    exact diff: FIFO deletion would fabricate a birth on the next observation.
    """

    if not isinstance(previous, dict):
        raise ObserverRuntimeError("previous record must be an object")
    previous_tick = _as_int(previous.get("tick"))
    if previous_tick is None or previous_tick < 0:
        raise ObserverRuntimeError("previous record tick is invalid")
    ids = previous.get("livingAgentIds")
    if not isinstance(ids, list) or any(not isinstance(x, str) or not x for x in ids):
        raise ObserverRuntimeError("previous record must retain living agent ids")
    if len(ids) != len(set(ids)):
        raise ObserverRuntimeError("previous living agent ids must be unique")
    if len(ids) > OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("previous living agent ids exceed the tracking cap")
    metrics = previous.get("metrics")
    if not isinstance(metrics, dict):
        raise ObserverRuntimeError("previous record must retain metrics")
    if _as_int(metrics.get("populationLiving")) != len(ids):
        raise ObserverRuntimeError("previous population must match its living id set")
    if metrics.get("regionPopulation") != {region_id: len(ids)}:
        raise ObserverRuntimeError(
            "previous single-region population must match the same observation"
        )
    lineage = None
    if "lineage" in metrics:
        if metrics["lineage"] is None:
            raise ObserverRuntimeError("previous lineage metrics must be a bounded object")
        lineage = validate_lineage_metrics(metrics["lineage"])
        if sum(lineage["lifeStages"].values()) != len(ids):
            raise ObserverRuntimeError("previous lineage census must match its living id set")
        if lineage.get("reproductiveRoleObservedAgents", 0) > len(ids) or lineage.get("birthExperiencedAgents", 0) > len(ids):
            raise ObserverRuntimeError("previous reproductive census exceeds its living id set")
    if "factions" in metrics:
        if metrics["factions"] is None:
            raise ObserverRuntimeError("previous faction metrics must be a bounded object")
        factions = validate_faction_metrics(metrics["factions"])
        if (factions["factionsPresent"]
                and sum(entry["population"] for entry in factions["factions"]) != len(ids)):
            raise ObserverRuntimeError("previous faction population must match its living id set")
    migration = None
    if "migration" in metrics:
        if metrics["migration"] is None:
            raise ObserverRuntimeError("previous migration metrics must be a bounded object")
        migration = validate_migration_metrics(metrics["migration"])
        if migration["agentsInvolved"] > len(ids):
            raise ObserverRuntimeError("previous migration census exceeds its living id set")
    roles = None
    if "roles" in metrics:
        if metrics["roles"] is None:
            raise ObserverRuntimeError("previous role metrics must be a bounded object")
        roles = validate_role_metrics(metrics["roles"])
        if roles["observedAgents"] > len(ids):
            raise ObserverRuntimeError("previous role census exceeds its living id set")
    traits = None
    if "traits" in metrics:
        if metrics["traits"] is None:
            raise ObserverRuntimeError("previous heritable trait metrics must be a bounded object")
        traits = validate_trait_metrics(metrics["traits"])
        if traits["observedAgents"] > len(ids):
            raise ObserverRuntimeError("previous heritable trait census exceeds its living id set")
    activity = None
    if "agentActivity" in metrics:
        if metrics["agentActivity"] is None:
            raise ObserverRuntimeError("previous agent activity metrics must be a bounded object")
        activity = validate_agent_activity_metrics(metrics["agentActivity"])
        if activity["observedAgents"] > len(ids):
            raise ObserverRuntimeError("previous agent activity census exceeds its living id set")
    task_assignments = None
    if "agentTaskAssignments" in metrics:
        if metrics["agentTaskAssignments"] is None:
            raise ObserverRuntimeError("previous agent task assignment metrics must be a bounded object")
        task_assignments = validate_agent_task_assignment_metrics(metrics["agentTaskAssignments"])
        if task_assignments["observedAgents"] != len(ids):
            raise ObserverRuntimeError("previous agent task assignment census must match its living id set")
    task_age = None
    if "agentTaskAge" in metrics:
        if metrics["agentTaskAge"] is None:
            raise ObserverRuntimeError("previous agent task age metrics must be a bounded object")
        task_age = validate_agent_task_age_metrics(metrics["agentTaskAge"])
        if task_age["observedAgents"] > len(ids):
            raise ObserverRuntimeError("previous agent task age census exceeds its living id set")
        if task_assignments is not None:
            tasked = task_assignments["observedAgents"] - task_assignments["counts"].get("unassigned", 0)
            if task_age["observedAgents"] != tasked:
                raise ObserverRuntimeError("previous agent task age census must match its assigned task census")
    structures = None
    if "structures" in metrics:
        if metrics["structures"] is None:
            raise ObserverRuntimeError("previous structure metrics must be a bounded object")
        structures = validate_structure_metrics(metrics["structures"])
    structure_storage = None
    if "structureStorage" in metrics:
        if metrics["structureStorage"] is None:
            raise ObserverRuntimeError("previous structure storage metrics must be a bounded object")
        structure_storage = validate_structure_storage_metrics(metrics["structureStorage"])
        if (structures is not None and structure_storage["structureStoragePresent"]
                and structure_storage["observedStructures"] != structures["active"]):
            raise ObserverRuntimeError("previous structure storage census must match its active structure census")
        if (structures is not None and structure_storage["structureStoragePresent"]
                and structure_storage["observedStructures"] == structures["active"]):
            expected_capacity = sum(
                structures["counts"].get(structure_type, {"active": 0, "building": 0})["active"]
                * OBSERVER_STRUCTURE_STORAGE_CAPACITY[structure_type]
                for structure_type in OBSERVER_STRUCTURE_TYPES
            )
            if structure_storage["capacityTotal"] != expected_capacity:
                raise ObserverRuntimeError("previous structure storage capacity must match its active structure census")
    resources = None
    if "resources" in metrics:
        if metrics["resources"] is None:
            raise ObserverRuntimeError("previous resource metrics must be a bounded object")
        resources = validate_resource_metrics(metrics["resources"])
        if resources["noCarriedFoodAgents"] > len(ids) or resources["energyZeroAgents"] > len(ids):
            raise ObserverRuntimeError("previous resource census exceeds its living id set")
    inventory_capacity = None
    if "inventoryCapacity" in metrics:
        if metrics["inventoryCapacity"] is None:
            raise ObserverRuntimeError("previous inventory capacity metrics must be a bounded object")
        inventory_capacity = validate_inventory_capacity_metrics(metrics["inventoryCapacity"])
        if inventory_capacity["inventoryCapacityPresent"] and inventory_capacity["observedAgents"] != len(ids):
            raise ObserverRuntimeError("previous inventory capacity census must match its living id set")
    inventory_composition = None
    if "inventoryComposition" in metrics:
        if metrics["inventoryComposition"] is None:
            raise ObserverRuntimeError("previous inventory composition metrics must be a bounded object")
        inventory_composition = validate_inventory_composition_metrics(metrics["inventoryComposition"])
        if inventory_composition["inventoryCompositionPresent"] and inventory_composition["observedAgents"] != len(ids):
            raise ObserverRuntimeError("previous inventory composition census must match its living id set")
    energy_vitals = None
    if "energyVitals" in metrics:
        if metrics["energyVitals"] is None:
            raise ObserverRuntimeError("previous energy vitals metrics must be a bounded object")
        energy_vitals = validate_energy_vitals_metrics(metrics["energyVitals"])
        if energy_vitals["energyVitalsPresent"] and energy_vitals["observedAgents"] != len(ids):
            raise ObserverRuntimeError("previous energy vitals census must match its living id set")
    vitals = None
    if "vitals" in metrics:
        if metrics["vitals"] is None:
            raise ObserverRuntimeError("previous vitals metrics must be a bounded object")
        vitals = validate_vitals_metrics(metrics["vitals"])
        if vitals["hpObservedAgents"] != len(ids):
            raise ObserverRuntimeError("previous vitals census must match its living id set")
    social = None
    if "social" in metrics:
        if metrics["social"] is None:
            raise ObserverRuntimeError("previous social metrics must be a bounded object")
        social = validate_social_metrics(metrics["social"])
        if social["socialObservedAgents"] > len(ids):
            raise ObserverRuntimeError("previous social census exceeds its living id set")
    social_recency = None
    if "socialRecency" in metrics:
        if metrics["socialRecency"] is None:
            raise ObserverRuntimeError("previous social recency metrics must be a bounded object")
        social_recency = validate_social_recency_metrics(metrics["socialRecency"])
        if social is None:
            raise ObserverRuntimeError("previous social recency census requires social memory metrics")
        if (social_recency["socialRecencyPresent"] != social["socialMemoryPresent"]
                or social_recency["socialRecencyMemoryEdges"] != social["socialMemoryEntries"]):
            raise ObserverRuntimeError("previous social recency census must match its social memory census")
    halo = None
    if "halo" in metrics:
        if metrics["halo"] is None:
            raise ObserverRuntimeError("previous halo metrics must be a bounded object")
        halo = validate_halo_metrics(metrics["halo"])
        if any(entry["sharedWithCenter"] > len(ids) for entry in halo["regions"]):
            raise ObserverRuntimeError("previous halo shared population exceeds its living id set")
    if "haloAgentIds" in previous:
        if previous["haloAgentIds"] is None:
            raise ObserverRuntimeError("previous halo agent ids must be a bounded list")
        halo_ids = validate_halo_agent_ids(previous["haloAgentIds"])
        if halo is None:
            raise ObserverRuntimeError("previous halo ids require their census metrics")
        metric_regions = {entry["regionId"]: entry for entry in halo["regions"]}
        id_regions = {entry["regionId"]: entry for entry in halo_ids}
        if set(metric_regions) != set(id_regions):
            raise ObserverRuntimeError("previous halo ids must match its census regions")
        for region_id, entry in id_regions.items():
            if len(entry["agentIds"]) != metric_regions[region_id]["populationLiving"]:
                raise ObserverRuntimeError("previous halo ids must match its census population")
    if "focusAgentTracks" in previous:
        if previous["focusAgentTracks"] is None:
            raise ObserverRuntimeError("previous focus-agent tracks must be a bounded list")
        focus_tracks = validate_focus_agent_tracks(previous["focusAgentTracks"])
        living_ids_for_focus = set(ids)
        for track in focus_tracks:
            if track["status"] == "living" and track["id"] not in living_ids_for_focus:
                raise ObserverRuntimeError("living focus-agent track must be in the previous living set")
            if track["status"] == "departed" and track["id"] in living_ids_for_focus:
                raise ObserverRuntimeError("departed focus-agent track must be absent from the previous living set")
            if track["lastSeenTick"] > previous_tick or track.get("departedTick", track["lastSeenTick"]) > previous_tick:
                raise ObserverRuntimeError("focus-agent track must not extend beyond the previous tick")
    if "focusFamilyTracks" in previous:
        if previous["focusFamilyTracks"] is None:
            raise ObserverRuntimeError("previous focus family tracks must be a bounded list")
        for track in validate_focus_family_tracks(previous["focusFamilyTracks"]):
            if track["status"] == "active" and track["childCount"] > len(ids):
                raise ObserverRuntimeError("focus family child count exceeds the previous living set")
            if track["lastSeenTick"] > previous_tick or track.get("unobservedTick", track["lastSeenTick"]) > previous_tick:
                raise ObserverRuntimeError("focus family track must not extend beyond the previous tick")
    if "metricsHistory" in previous:
        if previous["metricsHistory"] is None:
            raise ObserverRuntimeError("previous metrics history must be a bounded list")
        metrics_history = validate_metrics_history(previous["metricsHistory"])
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if resources is None and any(key in latest for key in OBSERVER_RESOURCE_HISTORY_KEYS):
                raise ObserverRuntimeError("previous resource history requires census metrics")
        if resources is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            comparisons = (
                ("tileFood", resources["tile"]["food"]),
                ("tileFoodCapacity", resources["tileCapacity"]["food"]),
                ("tileWood", resources["tile"]["wood"]),
                ("tileStone", resources["tile"]["stone"]),
            )
            if resources["factionResourcesPresent"]:
                comparisons += (
                    ("storedFood", resources["stored"]["food"]),
                    ("storedWood", resources["stored"]["wood"]),
                    ("storedStone", resources["stored"]["stone"]),
                )
            if resources["agentFieldsPresent"]:
                comparisons += (
                    ("carriedFood", resources["carried"]["food"]),
                    ("carriedWood", resources["carried"]["wood"]),
                    ("carriedStone", resources["carried"]["stone"]),
                    ("noCarriedFoodAgents", resources["noCarriedFoodAgents"]),
                    ("energyZeroAgents", resources["energyZeroAgents"]),
                )
            for key, expected in comparisons:
                if key in latest and latest[key] != expected:
                    raise ObserverRuntimeError("previous resource history must end at its census")
            agent_history_keys = OBSERVER_RESOURCE_HISTORY_AGENT_KEYS + OBSERVER_RESOURCE_HISTORY_AGENT_MATERIAL_KEYS
            if any(key in latest for key in agent_history_keys) and not resources["agentFieldsPresent"]:
                raise ObserverRuntimeError("previous resource history requires observable agent fields")
            stored_history_keys = OBSERVER_RESOURCE_HISTORY_STORED_KEYS + OBSERVER_RESOURCE_HISTORY_STORED_MATERIAL_KEYS
            if any(key in latest for key in stored_history_keys) and not resources["factionResourcesPresent"]:
                raise ObserverRuntimeError("previous resource history requires observable faction resources")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if inventory_capacity is None and any(key in latest for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS):
                raise ObserverRuntimeError("previous inventory capacity history requires census metrics")
        if inventory_capacity is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            capacity_comparisons = {
                "inventoryCapacityObservedAgents": inventory_capacity["observedAgents"],
                "inventoryCapacityTotal": inventory_capacity["totalCapacity"],
                "inventoryLoadTotal": inventory_capacity["totalLoad"],
                "inventoryFullAgents": inventory_capacity["fullAgents"],
            }
            if any(key in latest for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous inventory capacity history must end at its census")
                for key, expected in capacity_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous inventory capacity history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if inventory_composition is None and any(key in latest for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS):
                raise ObserverRuntimeError("previous inventory composition history requires census metrics")
        if inventory_composition is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            composition_comparisons = {
                "inventoryCompositionObservedAgents": inventory_composition["observedAgents"],
                "inventoryEmptyAgents": inventory_composition["emptyAgents"],
                "inventoryFoodOnlyAgents": inventory_composition["foodOnlyAgents"],
                "inventoryMaterialOnlyAgents": inventory_composition["materialOnlyAgents"],
                "inventoryMixedAgents": inventory_composition["mixedAgents"],
            }
            if any(key in latest for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous inventory composition history must end at its census")
                for key, expected in composition_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous inventory composition history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if energy_vitals is None and any(key in latest for key in OBSERVER_ENERGY_HISTORY_KEYS):
                raise ObserverRuntimeError("previous energy vitals history requires census metrics")
        if energy_vitals is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            energy_comparisons = {
                "energyObservedAgents": energy_vitals["observedAgents"],
                "energyTotal": energy_vitals["energyTotal"],
                "energyExhaustedAgents": energy_vitals["energyExhaustedAgents"],
                "energyLowAgents": energy_vitals["energyLowAgents"],
                "energyMidAgents": energy_vitals["energyMidAgents"],
                "energyHighAgents": energy_vitals["energyHighAgents"],
            }
            if any(key in latest for key in OBSERVER_ENERGY_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_ENERGY_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous energy vitals history must end at its census")
                for key, expected in energy_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous energy vitals history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if migration is None and any(key in latest for key in OBSERVER_MIGRATION_HISTORY_KEYS):
                raise ObserverRuntimeError("previous migration history requires census metrics")
        if migration is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            migration_comparisons = {
                "migrationPioneerAgents": migration["pioneerAgents"],
                "migrationFamilyFollowerAgents": migration["familyFollowers"],
                "migrationAgentsInvolved": migration["agentsInvolved"],
            }
            if any(key in latest for key in OBSERVER_MIGRATION_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_MIGRATION_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous migration history must end at its census")
                for key, expected in migration_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous migration history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if roles is None and any(key in latest for key in OBSERVER_ROLE_HISTORY_KEYS):
                raise ObserverRuntimeError("previous role history requires census metrics")
        if roles is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            role_comparisons = {"roleObservedAgents": roles["observedAgents"]}
            for role, key in OBSERVER_ROLE_HISTORY_KEY_BY_ROLE.items():
                role_comparisons[key] = roles["counts"].get(role, 0)
            if any(key in latest for key in OBSERVER_ROLE_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_ROLE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous role history must end at its census")
                for key, expected in role_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous role history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if activity is None and any(key in latest for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS):
                raise ObserverRuntimeError("previous agent activity history requires census metrics")
        if activity is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            activity_comparisons = {
                "agentActivityObservedAgents": activity["observedAgents"],
                "agentActivityAutonomyEnabledAgents": activity["autonomyEnabled"],
                "agentActivityAutonomyDisabledAgents": activity["autonomyDisabled"],
            }
            for category, key in OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY.items():
                activity_comparisons[key] = activity["counts"].get(category, 0)
            if any(key in latest for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_AGENT_ACTIVITY_BASE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous agent activity history must end at its census")
                target_keys_present = [key in latest for key in OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS]
                if any(target_keys_present) and not all(target_keys_present):
                    raise ObserverRuntimeError("previous agent activity history must end at its census")
                comparison_keys = list(OBSERVER_AGENT_ACTIVITY_BASE_HISTORY_KEYS)
                if all(target_keys_present):
                    comparison_keys.extend(OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS)
                else:
                    # Pre-refinement history used agentActivityGatheringAgents
                    # for every gatherer.  The refined same-tick census is
                    # backfilled atomically instead of comparing that changed
                    # meaning as if it were drift.
                    comparison_keys.remove("agentActivityGatheringAgents")
                for key in comparison_keys:
                    if latest[key] != activity_comparisons[key]:
                        raise ObserverRuntimeError("previous agent activity history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if task_assignments is None and any(key in latest for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS):
                raise ObserverRuntimeError("previous agent task assignment history requires census metrics")
        if task_assignments is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            task_comparisons = {
                "agentTaskAssignmentObservedAgents": task_assignments["observedAgents"],
            }
            for category, key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY.items():
                task_comparisons[key] = task_assignments["counts"].get(category, 0)
            if any(key in latest for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous agent task assignment history must end at its census")
                for key, expected in task_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous agent task assignment history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if task_age is None and any(key in latest for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS):
                raise ObserverRuntimeError("previous agent task age history requires census metrics")
        if task_age is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            age_comparisons = {
                "agentTaskAgeObservedAgents": task_age["observedAgents"],
            }
            for bucket, key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET.items():
                age_comparisons[key] = task_age["counts"].get(bucket, 0)
            if any(key in latest for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous agent task age history must end at its census")
                for key, expected in age_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous agent task age history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if structures is None and any(key in latest for key in OBSERVER_STRUCTURE_HISTORY_KEYS):
                raise ObserverRuntimeError("previous structure history requires census metrics")
        if structures is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            comparisons = {
                "observedStructures": structures["observedStructures"],
                "activeStructures": structures["active"],
                "buildingStructures": structures["building"],
            }
            for structure_type in OBSERVER_STRUCTURE_TYPES:
                row = structures["counts"].get(structure_type, {"active": 0, "building": 0})
                comparisons[f"{structure_type}ActiveStructures"] = row["active"]
                comparisons[f"{structure_type}BuildingStructures"] = row["building"]
            for key, expected in comparisons.items():
                if key in latest and latest[key] != expected:
                    raise ObserverRuntimeError("previous structure history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if structure_storage is None and any(key in latest for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS):
                raise ObserverRuntimeError("previous structure storage history requires census metrics")
        if structure_storage is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            storage_comparisons = {
                "structureStorageObservedStructures": structure_storage["observedStructures"],
                "structureStorageCapacityTotal": structure_storage["capacityTotal"],
                "structureStorageStoredWood": structure_storage["storedWood"],
                "structureStorageStoredStone": structure_storage["storedStone"],
                "structureStorageStoredFood": structure_storage["storedFood"],
                "structureStorageFullStructures": structure_storage["fullStructures"],
                "structureStorageFoodPositiveStructures": structure_storage["foodPositiveStructures"],
            }
            if any(key in latest for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous structure storage history must end at its census")
                for key, expected in storage_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous structure storage history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if vitals is None and any(key in latest for key in OBSERVER_VITALS_HISTORY_KEYS):
                raise ObserverRuntimeError("previous vitals history requires census metrics")
        if vitals is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if not all(key in latest for key in OBSERVER_VITALS_HISTORY_KEYS):
                raise ObserverRuntimeError("previous vitals history must end at its census")
            vitals_comparisons = tuple(
                (key, vitals[key]) for key in OBSERVER_VITALS_HISTORY_KEYS
            )
            for key, expected in vitals_comparisons:
                if latest[key] != expected:
                    raise ObserverRuntimeError("previous vitals history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if traits is None and any(key in latest for key in OBSERVER_TRAIT_HISTORY_KEYS):
                raise ObserverRuntimeError("previous trait history requires census metrics")
        if traits is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            trait_comparisons = {
                "traitObservedAgents": traits["observedAgents"],
                "traitVitalityAverageMilli": traits["vitalityAverageMilli"],
                "traitCarryingCapacityAverageMilli": traits["carryingCapacityAverageMilli"],
            }
            if any(key in latest for key in OBSERVER_TRAIT_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_TRAIT_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous trait history must end at its census")
                for key, expected in trait_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous trait history must end at its census")
        census_reproductive = (
            lineage is not None
            and all(key in lineage for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS)
        )
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            history_reproductive = any(key in latest for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS)
            if history_reproductive and not census_reproductive:
                raise ObserverRuntimeError("previous reproductive history requires census metrics")
        if (lineage is not None and census_reproductive
                and metrics_history and metrics_history[-1]["tick"] == previous_tick):
            latest = metrics_history[-1]
            if any(key in latest for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous reproductive history must end at its census")
                for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
                    if latest[key] != lineage[key]:
                        raise ObserverRuntimeError("previous reproductive history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            history_lineage = any(key in latest for key in OBSERVER_LINEAGE_HISTORY_KEYS)
            if history_lineage and lineage is None:
                raise ObserverRuntimeError("previous lineage history requires census metrics")
        if lineage is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if any(key in latest for key in OBSERVER_LINEAGE_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_LINEAGE_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous lineage history must end at its census")
                lineage_comparisons = {
                    "lineageRecords": lineage["lineageRecords"],
                    "lineageParentedAgents": lineage["parented"],
                    "lineageMaxGeneration": lineage["maxGeneration"],
                    "lineageFamilyGroups": lineage["familyGroups"],
                    "lineageLargestSiblingGroup": lineage["largestSiblingGroup"],
                    "lineagePregnancies": lineage["pregnancies"],
                }
                for stage, key in zip(OBSERVER_LIFE_STAGES, OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS):
                    lineage_comparisons[key] = lineage["lifeStages"][stage]
                for key, expected in lineage_comparisons.items():
                    if latest[key] != expected:
                        raise ObserverRuntimeError("previous lineage history must end at its census")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if social is None and any(key in latest for key in OBSERVER_SOCIAL_HISTORY_KEYS):
                raise ObserverRuntimeError("previous social history requires census metrics")
        if social is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            social_comparisons = tuple(
                (key, social[key]) for key in OBSERVER_SOCIAL_HISTORY_KEYS
            )
            for key, expected in social_comparisons:
                if key in latest and latest[key] != expected:
                    raise ObserverRuntimeError("previous social history must end at its census")
            if any(key in latest for key in OBSERVER_SOCIAL_HISTORY_KEYS) and not social["socialMemoryPresent"]:
                raise ObserverRuntimeError("previous social history requires observable social memory")
        if metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if social_recency is None and any(key in latest for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS):
                raise ObserverRuntimeError("previous social recency history requires census metrics")
        if social_recency is not None and metrics_history and metrics_history[-1]["tick"] == previous_tick:
            latest = metrics_history[-1]
            if any(key in latest for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS):
                if not all(key in latest for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS):
                    raise ObserverRuntimeError("previous social recency history must end at its census")
                for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
                    if latest[key] != social_recency[key]:
                        raise ObserverRuntimeError("previous social recency history must end at its census")
            if (any(key in latest for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS)
                    and not social_recency["socialRecencyPresent"]):
                raise ObserverRuntimeError("previous social recency history requires observable social memory")
    if "haloPopulationHistory" in previous:
        if previous["haloPopulationHistory"] is None:
            raise ObserverRuntimeError("previous halo population history must be a bounded list")
        halo_history = validate_halo_population_history(previous["haloPopulationHistory"])
        if halo is None:
            if halo_history:
                raise ObserverRuntimeError("previous halo population history requires census metrics")
        else:
            census = {
                (entry["regionId"], entry["direction"]): entry
                for entry in halo["regions"]
            }
            history_keys = {(entry["regionId"], entry["direction"]) for entry in halo_history}
            if history_keys != set(census):
                raise ObserverRuntimeError("previous halo population history must match its census regions")
            for entry in halo_history:
                current_census = census[(entry["regionId"], entry["direction"])]
                latest = entry["points"][-1]
                if (latest["tick"] != current_census["tick"]
                        or latest["populationLiving"] != current_census["populationLiving"]):
                    raise ObserverRuntimeError("previous halo population history must end at its census")
    if "journal" in previous:
        if previous["journal"] is None:
            raise ObserverRuntimeError("previous journal must be a bounded list")
        journal = validate_journal(previous["journal"])
        if not journal or journal[-1]["tick"] != _as_int(previous.get("tick")):
            raise ObserverRuntimeError("previous journal must end at the previous observation tick")
    if "chronicle" in previous:
        if previous["chronicle"] is None:
            raise ObserverRuntimeError("previous chronicle must be a bounded list")
        chronicle = validate_chronicle(previous["chronicle"])
        if chronicle and chronicle[-1]["lastTick"] > _as_int(previous.get("tick")):
            raise ObserverRuntimeError("previous chronicle must not extend beyond the previous tick")
    if "predictionSeeds" in previous:
        if previous["predictionSeeds"] is None:
            raise ObserverRuntimeError("previous prediction seeds must be a bounded list")
        prediction_seeds = validate_prediction_seeds(previous["predictionSeeds"])
        previous_tick = _as_int(previous.get("tick"))
        living_ids = set(ids)
        for seed in prediction_seeds:
            if seed["tick"] != previous_tick:
                raise ObserverRuntimeError("prediction seeds must belong to the previous observation tick")
            if seed["kind"] == "births" and not set(seed["agentIds"]) <= living_ids:
                raise ObserverRuntimeError("birth prediction ids must be living in the previous record")
            if seed["kind"] == "deaths" and set(seed["agentIds"]) & living_ids:
                raise ObserverRuntimeError("death prediction ids must be absent from the previous living set")
            if seed["kind"] == "population" and seed["populationLiving"] != len(ids):
                raise ObserverRuntimeError("population prediction must match the previous living set")


def validate_world_snapshot(snapshot: dict) -> str:
    """Validate the bounded WorldState shape shared by center and halo regions."""

    if not isinstance(snapshot, dict):
        raise ObserverRuntimeError("observation must contain a snapshot object")
    if _bounded_bytes(snapshot) > OBSERVATION_MAX_BYTES:
        raise ObserverRuntimeError("snapshot exceeds the response byte bound")
    missing = [key for key in WORLD_STATE_REQUIRED if key not in snapshot]
    if missing:
        raise ObserverRuntimeError(f"snapshot is missing WorldState keys: {missing}")
    if not isinstance(snapshot.get("agents"), list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    tick = snapshot.get("tick")
    if _as_int(tick) is None or tick < 0:
        raise ObserverRuntimeError("snapshot tick must be a non-negative integer")
    region_id = snapshot.get("regionId")
    if not isinstance(region_id, str) or not region_id:
        raise ObserverRuntimeError("snapshot must name its region")
    return region_id


def validate_halo(value, center_region: str) -> dict:
    """Validate optional passive snapshots for adjacent regions."""

    if not isinstance(value, dict):
        raise ObserverRuntimeError("observation halo must be an object")
    if value.get("schemaVersion") != 1:
        raise ObserverRuntimeError("unsupported observation halo schema version")
    if value.get("centerRegion") != center_region:
        raise ObserverRuntimeError("observation halo center does not match its snapshot")
    radius = _as_int(value.get("radius"))
    if radius != OBSERVER_HALO_RADIUS:
        raise ObserverRuntimeError("observation halo radius is outside the reviewed bound")
    neighbors = value.get("neighbors")
    if not isinstance(neighbors, list) or len(neighbors) > OBSERVER_MAX_HALO_REGIONS:
        raise ObserverRuntimeError("observation halo exceeds the bounded region count")
    validated = []
    seen = set()
    seen_directions = set()
    for neighbor in neighbors:
        if not isinstance(neighbor, dict) or set(neighbor) != {"regionId", "direction", "snapshot"}:
            raise ObserverRuntimeError("observation halo neighbor fields are invalid")
        region_id = neighbor.get("regionId")
        if (not isinstance(region_id, str) or not 1 <= len(region_id) <= 64
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in region_id)):
            raise ObserverRuntimeError("observation halo region id is invalid")
        direction = neighbor.get("direction")
        if direction not in OBSERVER_HALO_DIRECTIONS:
            raise ObserverRuntimeError("observation halo direction is invalid")
        if region_id in seen or region_id == center_region or direction in seen_directions:
            raise ObserverRuntimeError("observation halo regions must be unique neighbors")
        seen.add(region_id)
        seen_directions.add(direction)
        snapshot_region = validate_world_snapshot(neighbor.get("snapshot"))
        if snapshot_region != region_id:
            raise ObserverRuntimeError("observation halo snapshot region changed during the fetch")
        validated.append({
            "regionId": region_id,
            "direction": direction,
            "snapshot": neighbor["snapshot"],
        })
    return {
        "schemaVersion": 1,
        "centerRegion": center_region,
        "radius": radius,
        "neighbors": validated,
    }


def validate_world_layout(value, center_region: str, halo) -> dict:
    """Validate optional public global-cell origins used only for map composition."""

    if not isinstance(value, dict) or set(value) != {"schemaVersion", "coordinateSpace", "regions"}:
        raise ObserverRuntimeError("observation world layout fields are invalid")
    if value.get("schemaVersion") != 1:
        raise ObserverRuntimeError("unsupported observation world layout schema version")
    if value.get("coordinateSpace") != "global-grid":
        raise ObserverRuntimeError("observation world layout coordinate space is unsupported")
    regions = value.get("regions")
    if not isinstance(regions, list) or not 1 <= len(regions) <= OBSERVATION_MAX_REGIONS:
        raise ObserverRuntimeError("observation world layout regions exceed the bounded count")
    expected = {center_region}
    if halo is not None:
        expected.update(neighbor["regionId"] for neighbor in halo["neighbors"])
    rows = []
    seen = set()
    for entry in regions:
        if not isinstance(entry, dict) or set(entry) != {"regionId", "globalCellOrigin"}:
            raise ObserverRuntimeError("observation world layout region fields are invalid")
        region_id = entry.get("regionId")
        if (not isinstance(region_id, str) or not 1 <= len(region_id) <= 64
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in region_id)):
            raise ObserverRuntimeError("observation world layout region id is invalid")
        if region_id in seen:
            raise ObserverRuntimeError("observation world layout regions must be unique")
        seen.add(region_id)
        origin = entry.get("globalCellOrigin")
        if not isinstance(origin, dict) or set(origin) != {"x", "y"}:
            raise ObserverRuntimeError("observation world layout origin is invalid")
        x = _as_int(origin.get("x"))
        y = _as_int(origin.get("y"))
        if (x is None or y is None
                or abs(x) > OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT
                or abs(y) > OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT):
            raise ObserverRuntimeError("observation world layout origin exceeds the bounded coordinates")
        rows.append({"regionId": region_id, "globalCellOrigin": {"x": x, "y": y}})
    if seen != expected:
        raise ObserverRuntimeError("observation world layout does not match the observed regions")
    return {"schemaVersion": 1, "coordinateSpace": "global-grid", "regions": rows}


def validate_observation(data: dict) -> dict:
    """Validate one bounded observation, fail closed."""

    if not isinstance(data, dict):
        raise ObserverRuntimeError("observation must be a JSON object")
    if _bounded_bytes(data) > OBSERVATION_MAX_TOTAL_BYTES:
        raise ObserverRuntimeError("observation exceeds the total byte bound")
    missing = [key for key in OBSERVATION_REQUIRED if key not in data]
    if missing:
        raise ObserverRuntimeError(f"observation is missing required keys: {missing}")
    if data.get("schemaVersion") != 1:
        raise ObserverRuntimeError("unsupported observation schema version")
    if not isinstance(data.get("source"), str) or not data["source"]:
        raise ObserverRuntimeError("observation must name its source")
    if not isinstance(data.get("scenario"), str) or not data["scenario"]:
        raise ObserverRuntimeError("observation must name its scenario")

    region_id = validate_world_snapshot(data["snapshot"])
    if "halo" in data:
        data["halo"] = validate_halo(data["halo"], region_id)
    if "worldLayout" in data:
        data["worldLayout"] = validate_world_layout(
            data["worldLayout"], region_id, data.get("halo")
        )

    health = data["health"]
    if not isinstance(health, dict) or _as_int(health.get("tick")) is None:
        raise ObserverRuntimeError("observation health must carry a tick")
    if not isinstance(health.get("paused"), bool):
        raise ObserverRuntimeError("observation health must carry a paused flag")
    if not isinstance(health.get("tickMode"), str) or not health["tickMode"]:
        raise ObserverRuntimeError("observation health must carry a tick mode")

    events = data["events"]
    if not isinstance(events, list):
        raise ObserverRuntimeError("observation events must be a list")
    if len(events) > OBSERVATION_MAX_EVENTS_PER_RUN:
        raise ObserverRuntimeError("observation exceeds the events-per-run bound")
    if _bounded_bytes(events) > OBSERVATION_MAX_BYTES:
        raise ObserverRuntimeError("events exceed the response byte bound")
    ids = []
    for event in events:
        if not isinstance(event, dict):
            raise ObserverRuntimeError("observation events must be objects")
        for key in ("id", "tick", "kind", "message"):
            if key not in event:
                raise ObserverRuntimeError(f"observation event is missing {key}")
        if not isinstance(event["id"], str) or not event["id"]:
            raise ObserverRuntimeError("observation event ids must be non-empty strings")
        ids.append(event["id"])
    if len(ids) != len(set(ids)):
        raise ObserverRuntimeError("observation event ids must be unique")

    previous = data["previous"]
    if previous is not None:
        validate_previous(previous, region_id)
    return data


def load_observation(path: Path) -> dict:
    # A valid observation can carry the center snapshot, up to six bounded
    # halo snapshots, and the event tail.  validate_observation also enforces
    # the same serialized total, but reject oversized files before decoding.
    raw = Path(path).read_bytes()
    if len(raw) > OBSERVATION_MAX_TOTAL_BYTES:
        raise ObserverRuntimeError("observation file exceeds the bounded read size")
    return validate_observation(json.loads(raw.decode("utf-8")))


def is_synthetic(observation: dict) -> bool:
    """A fixture-sourced observation must never be presented as real."""

    return str(observation.get("source", "")).startswith("fixture:")


def _lineage_reference(value, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= OBSERVER_LINEAGE_ID_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} lineage reference is invalid")
    return value


def _lineage_tick(value, owner: str) -> int:
    tick = _as_int(value)
    if tick is None or not 0 <= tick <= 1_000_000_000:
        raise ObserverRuntimeError(f"{owner} demographic tick is invalid")
    return tick


def validate_lineage_metrics(value) -> dict:
    """Bounded aggregate demographic/lineage census, including reproductive counts.

    Records written before the reproductive census rollout may omit those five
    keys as a complete legacy group.  A partial group is never valid.
    """

    base_keys = {
        "demographicsPresent", "lineageRecords", "parented", "maxGeneration",
        "familyGroups", "largestSiblingGroup", "pregnancies", "lifeStages",
    }
    reproductive_keys = set(OBSERVER_REPRODUCTIVE_CENSUS_KEYS)
    if not isinstance(value, dict):
        raise ObserverRuntimeError("lineage metrics must be a bounded object")
    keys = set(value)
    if not base_keys <= keys or keys - base_keys - reproductive_keys:
        raise ObserverRuntimeError("lineage metrics fields are invalid")
    reproductive_present = keys & reproductive_keys
    if reproductive_present and reproductive_present != reproductive_keys:
        raise ObserverRuntimeError("lineage reproductive census is incomplete")
    result = {}
    present = value.get("demographicsPresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("lineage metrics presence is invalid")
    result["demographicsPresent"] = present

    def count(key, maximum=OBSERVER_MAX_TRACKED_AGENT_IDS):
        count_value = _as_int(value.get(key))
        if count_value is None or not 0 <= count_value <= maximum:
            raise ObserverRuntimeError("lineage metrics count is invalid")
        return count_value

    for key in ("lineageRecords", "parented", "familyGroups", "largestSiblingGroup", "pregnancies"):
        result[key] = count(key)
    result["maxGeneration"] = count("maxGeneration", OBSERVER_LINEAGE_MAX_GENERATION)
    stages = value.get("lifeStages")
    if not isinstance(stages, dict) or set(stages) != set(OBSERVER_LIFE_STAGES):
        raise ObserverRuntimeError("lineage life-stage counts are invalid")
    stage_counts = {}
    for stage in OBSERVER_LIFE_STAGES:
        stage_value = _as_int(stages.get(stage))
        if stage_value is None or not 0 <= stage_value <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("lineage life-stage counts are invalid")
        stage_counts[stage] = stage_value
    result["lifeStages"] = stage_counts

    if reproductive_present:
        for key in OBSERVER_REPRODUCTIVE_CENSUS_KEYS:
            result[key] = count(key)
        if result["gestationalAgents"] + result["partnerAgents"] != result["reproductiveRoleObservedAgents"]:
            raise ObserverRuntimeError("lineage reproductive role counts are inconsistent")
        if result["postpartumCooldownAgents"] > result["birthExperiencedAgents"]:
            raise ObserverRuntimeError("lineage postpartum counts are inconsistent")

    if result["parented"] == 0 and (result["familyGroups"] or result["largestSiblingGroup"]):
        raise ObserverRuntimeError("lineage family counts are inconsistent")
    if result["familyGroups"] > result["parented"] or result["largestSiblingGroup"] > result["parented"]:
        raise ObserverRuntimeError("lineage family counts exceed parented agents")
    if not present:
        nonzero = any(result[key] for key in (
            "lineageRecords", "parented", "maxGeneration", "familyGroups",
            "largestSiblingGroup", "pregnancies",
        )) or any(result.get(key, 0) for key in OBSERVER_REPRODUCTIVE_CENSUS_KEYS)
        if nonzero:
            raise ObserverRuntimeError("empty lineage census is inconsistent")
    return result


def lineage_metrics(snapshot: dict) -> dict:
    """Bounded demographic/lineage counts derived from optional upstream fields.

    MoYoGarden keeps these fields optional for schemaVersion=1 compatibility.
    Absent fields therefore mean "not observable", while malformed present
    fields fail closed instead of being silently dropped into a wrong family
    or generation count.
    """

    stages = {stage: 0 for stage in OBSERVER_LIFE_STAGES}
    families = {}
    lineage_records = 0
    parented = 0
    pregnancies = 0
    max_generation = 0
    role_observed = 0
    reproductive_roles = {role: 0 for role in OBSERVER_REPRODUCTIVE_ROLES}
    birth_experienced = 0
    postpartum_cooldown = 0
    demographics_present = False
    snapshot_tick = _as_int(snapshot.get("tick"))
    if snapshot_tick is None or snapshot_tick < 0:
        raise ObserverRuntimeError("snapshot tick is invalid")
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        present_keys = {
            "birthTick", "lifeStage", "reproductiveRole", "parents",
            "heritableTraits", "lineage", "pregnancy", "lastBirthTick",
        }
        demographics_present = demographics_present or any(key in agent for key in present_keys)

        life_stage = agent.get("lifeStage", "adult")
        if life_stage not in stages:
            raise ObserverRuntimeError("snapshot agent life stage is invalid")
        stages[life_stage] += 1
        if "reproductiveRole" in agent:
            reproductive_role = agent.get("reproductiveRole")
            if reproductive_role not in OBSERVER_REPRODUCTIVE_ROLES:
                raise ObserverRuntimeError("snapshot agent reproductive role is invalid")
            role_observed += 1
            reproductive_roles[reproductive_role] += 1
        for key in ("birthTick", "lastBirthTick"):
            if key in agent:
                _lineage_tick(agent.get(key), f"snapshot agent {key}")
        if "lastBirthTick" in agent:
            last_birth_tick = agent.get("lastBirthTick")
            if last_birth_tick > snapshot_tick:
                raise ObserverRuntimeError("snapshot agent last birth tick is in the future")
            birth_experienced += 1
            if snapshot_tick - last_birth_tick < OBSERVER_POSTPARTUM_COOLDOWN_TICKS:
                postpartum_cooldown += 1

        if "parents" in agent:
            parents = agent.get("parents")
            if not isinstance(parents, (list, tuple)) or len(parents) != 2:
                raise ObserverRuntimeError("snapshot agent parents must be a pair")
            pair = tuple(
                _lineage_reference(parent, "snapshot agent parents")
                for parent in parents
            )
            if pair[0] == pair[1]:
                raise ObserverRuntimeError("snapshot agent parents must be distinct")
            parented += 1
            families[pair] = families.get(pair, 0) + 1

        if "lineage" in agent:
            lineage = agent.get("lineage")
            if not isinstance(lineage, dict) or not set(lineage) <= {"generation", "grandparents"}:
                raise ObserverRuntimeError("snapshot agent lineage must be a bounded object")
            generation = _as_int(lineage.get("generation"))
            if generation is None or not 0 <= generation <= OBSERVER_LINEAGE_MAX_GENERATION:
                raise ObserverRuntimeError("snapshot agent lineage generation is invalid")
            grandparents = lineage.get("grandparents")
            if not isinstance(grandparents, list) or len(grandparents) > 4:
                raise ObserverRuntimeError("snapshot agent grandparents exceed the bounded cap")
            canonical = [
                _lineage_reference(grandparent, "snapshot agent grandparents")
                for grandparent in grandparents
            ]
            if len(canonical) != len(set(canonical)):
                raise ObserverRuntimeError("snapshot agent grandparents must be unique")
            lineage_records += 1
            max_generation = max(max_generation, generation)

        if "pregnancy" in agent:
            pregnancy = agent.get("pregnancy")
            if not isinstance(pregnancy, dict):
                raise ObserverRuntimeError("snapshot agent pregnancy must be an object")
            if not {"partnerId", "conceivedAtTick", "dueAtTick"} <= set(pregnancy):
                raise ObserverRuntimeError("snapshot agent pregnancy is missing required fields")
            if not set(pregnancy) <= {
                "partnerId", "conceivedAtTick", "dueAtTick", "partnerTraits",
                "partnerGeneration", "partnerParents",
            }:
                raise ObserverRuntimeError("snapshot agent pregnancy carries unknown fields")
            _lineage_reference(pregnancy.get("partnerId"), "snapshot agent pregnancy partner")
            conceived = _lineage_tick(pregnancy.get("conceivedAtTick"), "snapshot agent pregnancy")
            due = _lineage_tick(pregnancy.get("dueAtTick"), "snapshot agent pregnancy")
            if due < conceived:
                raise ObserverRuntimeError("snapshot agent pregnancy due tick precedes conception")
            if "partnerGeneration" in pregnancy:
                generation = _as_int(pregnancy.get("partnerGeneration"))
                if generation is None or not 0 <= generation <= OBSERVER_LINEAGE_MAX_GENERATION:
                    raise ObserverRuntimeError("snapshot pregnancy partner generation is invalid")
            if "partnerTraits" in pregnancy:
                partner_traits = pregnancy.get("partnerTraits")
                if not isinstance(partner_traits, dict) or set(partner_traits) != set(OBSERVER_TRAIT_KEYS):
                    raise ObserverRuntimeError("snapshot pregnancy partner traits are invalid")
                for trait in OBSERVER_TRAIT_KEYS:
                    _trait_milli(partner_traits.get(trait), "snapshot pregnancy partner")
            if "partnerParents" in pregnancy:
                partner_parents = pregnancy.get("partnerParents")
                if not isinstance(partner_parents, (list, tuple)) or len(partner_parents) != 2:
                    raise ObserverRuntimeError("snapshot pregnancy partner parents must be a pair")
                for parent in partner_parents:
                    _lineage_reference(parent, "snapshot pregnancy partner parents")
            pregnancies += 1

    return {
        "demographicsPresent": demographics_present,
        "lineageRecords": lineage_records,
        "parented": parented,
        "maxGeneration": max_generation,
        "familyGroups": len(families),
        "largestSiblingGroup": max(families.values(), default=0),
        "pregnancies": pregnancies,
        "reproductiveRoleObservedAgents": role_observed,
        "gestationalAgents": reproductive_roles["gestational"],
        "partnerAgents": reproductive_roles["partner"],
        "birthExperiencedAgents": birth_experienced,
        "postpartumCooldownAgents": postpartum_cooldown,
        "lifeStages": stages,
    }


def _trait_milli(value, owner: str) -> int:
    if (not isinstance(value, (int, float)) or isinstance(value, bool)
            or not math.isfinite(value)):
        raise ObserverRuntimeError(f"{owner} heritable trait value is invalid")
    if not OBSERVER_TRAIT_MIN_MILLI <= value * 1000 <= OBSERVER_TRAIT_MAX_MILLI:
        raise ObserverRuntimeError(f"{owner} heritable trait value is outside the bounded ratio")
    milli = int(value * 1000 + 0.5)
    if not OBSERVER_TRAIT_MIN_MILLI <= milli <= OBSERVER_TRAIT_MAX_MILLI:
        raise ObserverRuntimeError(f"{owner} heritable trait value is outside the bounded ratio")
    return milli


def validate_trait_metrics(value) -> dict:
    """Bounded aggregate census of optional heritable trait multipliers.

    The census intentionally keeps only milli-ratio aggregate statistics.  It
    carries no agent ids, names, family references, or per-agent trait values.
    Missing optional upstream fields mean "not observable" for legacy founder
    agents; a present malformed object fails closed.
    """

    required = {
        "traitsPresent", "observedAgents",
        "vitalityAverageMilli", "vitalityMinMilli", "vitalityMaxMilli",
        "carryingCapacityAverageMilli", "carryingCapacityMinMilli", "carryingCapacityMaxMilli",
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("heritable trait metrics fields are invalid")
    present = value.get("traitsPresent")
    observed = _as_int(value.get("observedAgents"))
    if (type(present) is not bool or observed is None
            or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS):
        raise ObserverRuntimeError("heritable trait census is invalid")
    result = {"traitsPresent": present, "observedAgents": observed}
    for trait in OBSERVER_TRAIT_KEYS:
        prefix = f"{trait}"
        for suffix in ("AverageMilli", "MinMilli", "MaxMilli"):
            key = f"{prefix}{suffix}"
            count = _as_int(value.get(key))
            if count is None or not 0 <= count <= OBSERVER_TRAIT_MAX_MILLI:
                raise ObserverRuntimeError("heritable trait census ratio is invalid")
            result[key] = count
    if observed == 0:
        if present or any(result[key] for key in result if key.endswith("Milli")):
            raise ObserverRuntimeError("empty heritable trait census is inconsistent")
        return result
    if not present:
        raise ObserverRuntimeError("heritable trait census presence is inconsistent")
    for trait in OBSERVER_TRAIT_KEYS:
        average = result[f"{trait}AverageMilli"]
        minimum = result[f"{trait}MinMilli"]
        maximum = result[f"{trait}MaxMilli"]
        if (not OBSERVER_TRAIT_MIN_MILLI <= minimum <= average <= maximum <= OBSERVER_TRAIT_MAX_MILLI):
            raise ObserverRuntimeError("heritable trait census range is inconsistent")
    return result


def trait_metrics(snapshot: dict) -> dict:
    """Count living agents carrying complete optional heritable trait fields."""

    values = {trait: [] for trait in OBSERVER_TRAIT_KEYS}
    observed = 0
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0 or "heritableTraits" not in agent:
            continue
        traits = agent.get("heritableTraits")
        if not isinstance(traits, dict) or set(traits) != set(OBSERVER_TRAIT_KEYS):
            raise ObserverRuntimeError("snapshot agent heritable traits are invalid")
        observed += 1
        for trait in OBSERVER_TRAIT_KEYS:
            values[trait].append(_trait_milli(traits.get(trait), "snapshot agent"))
    result = {
        "traitsPresent": bool(observed),
        "observedAgents": observed,
        "vitalityAverageMilli": 0,
        "vitalityMinMilli": 0,
        "vitalityMaxMilli": 0,
        "carryingCapacityAverageMilli": 0,
        "carryingCapacityMinMilli": 0,
        "carryingCapacityMaxMilli": 0,
    }
    for trait, series in values.items():
        if not series:
            continue
        result[f"{trait}AverageMilli"] = (sum(series) + len(series) // 2) // len(series)
        result[f"{trait}MinMilli"] = min(series)
        result[f"{trait}MaxMilli"] = max(series)
    return validate_trait_metrics(result)


def _migration_region_reference(value, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= OBSERVER_LINEAGE_ID_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} migration region reference is invalid")
    return value


def validate_migration_metrics(value) -> dict:
    """Bounded current census of agents carrying migration route markers."""

    if not isinstance(value, dict) or set(value) != set(OBSERVER_MIGRATION_METRIC_KEYS):
        raise ObserverRuntimeError("migration metrics fields are invalid")
    counts = {}
    for key in OBSERVER_MIGRATION_METRIC_KEYS:
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("migration metrics count is invalid")
        counts[key] = count
    if not max(counts["pioneerAgents"], counts["familyFollowers"]) <= counts["agentsInvolved"] <= (
        counts["pioneerAgents"] + counts["familyFollowers"]
    ):
        raise ObserverRuntimeError("migration metrics do not form a consistent agent census")
    return counts


def migration_metrics(snapshot: dict) -> dict:
    """Count living agents carrying upstream transient migration markers.

    ``settlementMigrationOriginRegionId`` and ``settlementFamilyTargetRegionId``
    are route markers, not proof of a completed migration.  The observer
    therefore reports only the current bounded census and never infers direction,
    destination quality, or a completed move from them.
    """

    pioneer_agents = 0
    family_followers = 0
    agents_involved = 0
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        involved = False
        if "settlementMigrationOriginRegionId" in agent:
            _migration_region_reference(
                agent.get("settlementMigrationOriginRegionId"), "snapshot agent",
            )
            pioneer_agents += 1
            involved = True
        if "settlementFamilyTargetRegionId" in agent:
            _migration_region_reference(
                agent.get("settlementFamilyTargetRegionId"), "snapshot agent",
            )
            family_followers += 1
            involved = True
        if involved:
            agents_involved += 1
    return validate_migration_metrics({
        "pioneerAgents": pioneer_agents,
        "familyFollowers": family_followers,
        "agentsInvolved": agents_involved,
    })


def _role_name(value) -> str:
    if (not isinstance(value, str) or len(value) > OBSERVER_ROLE_NAME_MAX_CHARS
            or value not in OBSERVER_AGENT_ROLES):
        raise ObserverRuntimeError("snapshot agent role is invalid")
    return value


def _agent_status_text(value) -> str:
    if (not isinstance(value, str) or not value.strip()
            or len(value) > OBSERVER_AGENT_STATUS_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError("snapshot agent status is invalid")
    return value.strip()


def _task_tick(value, owner: str) -> int:
    tick = _as_int(value)
    if tick is None or not 0 <= tick <= 1_000_000_000:
        raise ObserverRuntimeError(f"snapshot agent task {owner} is invalid")
    return tick


def _task_reference(value, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= OBSERVER_LINEAGE_ID_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"snapshot agent task {owner} is invalid")
    return value


def _task_position(value, owner: str) -> None:
    if not isinstance(value, dict):
        raise ObserverRuntimeError(f"snapshot agent task {owner} is invalid")
    x = _as_int(value.get("x"))
    y = _as_int(value.get("y"))
    if (x is None or y is None
            or not 0 <= x < OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT
            or not 0 <= y < OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT):
        raise ObserverRuntimeError(f"snapshot agent task {owner} is invalid")


def _validated_agent_task(value) -> tuple[str, str]:
    """Validate an upstream task and return only its fixed type/source enums.

    Task objects can carry coordinates, structure ids, counterparty ids, and
    inventory details.  Validation may inspect that shape, but callers receive
    only the fixed enums so none of those raw values can persist.
    """

    if not isinstance(value, dict):
        raise ObserverRuntimeError("snapshot agent task is invalid")
    task_type = value.get("type")
    if task_type not in OBSERVER_AGENT_TASK_TYPES:
        raise ObserverRuntimeError("snapshot agent task type is invalid")
    source = value.get("source")
    if source not in OBSERVER_AGENT_TASK_SOURCES:
        raise ObserverRuntimeError("snapshot agent task source is invalid")
    issued = _task_tick(value.get("issuedAtTick"), "issued tick")
    if "expiresAtTick" in value:
        expires = _task_tick(value.get("expiresAtTick"), "expiry tick")
        if expires < issued:
            raise ObserverRuntimeError("snapshot agent task expiry tick is invalid")

    if task_type == "move":
        _task_position(value.get("target"), "target")
    elif task_type == "gather":
        resource = value.get("resource")
        if resource not in OBSERVER_RESOURCE_KINDS:
            raise ObserverRuntimeError("snapshot agent gather task resource is invalid")
        if "target" in value:
            _task_position(value.get("target"), "target")
    elif task_type == "build":
        if value.get("structureType") not in OBSERVER_STRUCTURE_TYPES:
            raise ObserverRuntimeError("snapshot agent build task structure type is invalid")
        if "target" in value:
            _task_position(value.get("target"), "target")
        if "structureId" in value:
            _task_reference(value.get("structureId"), "structure id")
        if "settlementPreviousRegionId" in value:
            _task_reference(value.get("settlementPreviousRegionId"), "previous region id")
    elif task_type == "deposit":
        if "structureId" in value:
            _task_reference(value.get("structureId"), "structure id")
    elif task_type == "trade":
        _task_reference(value.get("targetAgentId"), "target agent id")
        _resource_triple(value.get("offer"), "snapshot agent trade task offer")
        _resource_triple(value.get("request"), "snapshot agent trade task request")
        if "routeRegionId" in value:
            _task_reference(value.get("routeRegionId"), "route region id")
        if "routeTarget" in value:
            _task_position(value.get("routeTarget"), "route target")
        if "handoffRetryBudget" in value:
            budget = _as_int(value.get("handoffRetryBudget"))
            if budget is None or not 0 <= budget <= 64:
                raise ObserverRuntimeError("snapshot agent trade task retry budget is invalid")
    return task_type, source


def _gather_task_resource(value) -> str | None:
    """Fixed resource kind of an active gather task, or None for another task.

    Task targets can carry coordinates, structure ids, or counterparty ids.  The
    observer inspects only the fixed type/resource enum and never persists the
    remainder.  Unknown or malformed task data is fail-closed rather than being
    silently reclassified.
    """

    task_type, _source = _validated_agent_task(value)
    if task_type != "gather":
        return None
    return value.get("resource")


def _activity_category(status: str, task=_OBSERVER_TASK_ABSENT) -> str:
    """Map upstream free-form status text to a bounded observer category.

    Upstream status strings can embed coordinates, target names, or agent ids.
    The stored census therefore uses only these fixed categories and never the
    raw text. Unknown future wording becomes ``other`` instead of inventing a
    more specific activity.  A valid active gather task can refine the generic
    gathering category into its fixed resource kind without exposing its target.
    """
    if task is not _OBSERVER_TASK_ABSENT:
        task_resource = _gather_task_resource(task)
        if task_resource is not None:
            return f"gathering_{task_resource}"
    text = status.lower()
    parts = text.split()
    if text.startswith("resting "):
        return "recovery"
    if ((len(parts) == 3 and parts[0] == "no" and parts[2] == "known"
         and parts[1] in OBSERVER_RESOURCE_KINDS)
            or (len(parts) == 2 and parts[1] == "depleted"
                and parts[0] in OBSERVER_RESOURCE_KINDS)):
        return "resource_shortage"
    if ("trade" in text or text.startswith("traded with ")):
        return "trading"
    if (text in {"inventory full", "returning resources", "no storage available",
                 "resources deposited"} or text.endswith(" resources await storage")):
        return "hauling"
    if text.startswith("gathering "):
        if len(parts) >= 2 and parts[1] in OBSERVER_RESOURCE_KINDS:
            return f"gathering_{parts[1]}"
        return "gathering"
    for kind in OBSERVER_RESOURCE_KINDS:
        if text == f"seeking {kind}" or text == f"{kind} secured for founding camp":
            return f"gathering_{kind}"
    if (text.startswith("preparing ") or text.startswith("building ")
            or text.endswith(" complete") or text.endswith(" completed")
            or text.endswith(" already available") or text.startswith("no local site for ")
            or text.startswith("build site ") or text.startswith("missing materials for ")):
        return "construction"
    if text.startswith("moving ") or text == "destination reached":
        return "moving"
    if text in {
        "waiting in crowd", "path blocked", "replanning", "idle",
        "awaiting external command", "awaiting external commands",
        "autonomy enabled", "autonomy disabled", "external task expired",
    }:
        return "waiting"
    return "other"


def validate_agent_activity_metrics(value) -> dict:
    """Bounded aggregate autonomy/activity census of living agents.

    Upstream ``status`` is free-form generated text and may embed names, ids,
    or coordinates.  Only the fixed category distribution and autonomy counts
    may persist; raw status, goals, names, positions, and agent ids stay out of
    records and narration input.
    """
    required = {"activityPresent", "observedAgents", "autonomyEnabled", "autonomyDisabled", "counts"}
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("agent activity metrics fields are invalid")
    present = value.get("activityPresent")
    observed = _as_int(value.get("observedAgents"))
    enabled = _as_int(value.get("autonomyEnabled"))
    disabled = _as_int(value.get("autonomyDisabled"))
    if (type(present) is not bool or observed is None or enabled is None or disabled is None
            or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS
            or not 0 <= enabled <= OBSERVER_MAX_TRACKED_AGENT_IDS
            or not 0 <= disabled <= OBSERVER_MAX_TRACKED_AGENT_IDS):
        raise ObserverRuntimeError("agent activity census is invalid")
    counts = value.get("counts")
    if not isinstance(counts, dict) or len(counts) > len(OBSERVER_AGENT_ACTIVITY_CATEGORIES):
        raise ObserverRuntimeError("agent activity counts exceed the bounded categories")
    validated = {}
    for category, count in counts.items():
        if category not in OBSERVER_AGENT_ACTIVITY_CATEGORIES:
            raise ObserverRuntimeError("agent activity category is invalid")
        if type(count) is not int or isinstance(count, bool) or not 1 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("agent activity count is invalid")
        validated[category] = count
    if sum(validated.values()) != observed or enabled + disabled != observed or present != bool(observed):
        raise ObserverRuntimeError("agent activity census counts are inconsistent")
    ordered = {
        category: validated[category]
        for category in OBSERVER_AGENT_ACTIVITY_CATEGORIES
        if category in validated
    }
    return {
        "activityPresent": present,
        "observedAgents": observed,
        "autonomyEnabled": enabled,
        "autonomyDisabled": disabled,
        "counts": ordered,
    }


def agent_activity_metrics(snapshot: dict) -> dict:
    """Count living agents by autonomy and a fixed activity category."""

    counts = {}
    enabled = 0
    disabled = 0
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        has_autonomy = "autonomy" in agent
        has_status = "status" in agent
        if has_autonomy != has_status:
            raise ObserverRuntimeError("snapshot agent autonomy/status fields are incomplete")
        if not has_autonomy:
            continue
        autonomy = agent.get("autonomy")
        if type(autonomy) is not bool:
            raise ObserverRuntimeError("snapshot agent autonomy is invalid")
        if "task" in agent:
            category = _activity_category(_agent_status_text(agent.get("status")), agent.get("task"))
        else:
            category = _activity_category(_agent_status_text(agent.get("status")))
        counts[category] = counts.get(category, 0) + 1
        if autonomy:
            enabled += 1
        else:
            disabled += 1
    return validate_agent_activity_metrics({
        "activityPresent": bool(counts),
        "observedAgents": enabled + disabled,
        "autonomyEnabled": enabled,
        "autonomyDisabled": disabled,
        "counts": counts,
    })


def validate_agent_task_assignment_metrics(value) -> dict:
    """Bounded aggregate current-task census of living agents.

    The census keeps only fixed type/source enum counts plus the unassigned
    count.  Coordinates, structure ids, counterparty ids, inventory details,
    issue/expiry ticks, goals, names, positions, and agent ids never persist.
    Unlike upstream free-form status, a missing task is meaningful: it is an
    unassigned living agent rather than an unobserved field.
    """

    required = {"observedAgents", "counts"}
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("agent task assignment metrics fields are invalid")
    observed = _as_int(value.get("observedAgents"))
    if observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("agent task assignment census is invalid")
    counts = value.get("counts")
    if not isinstance(counts, dict) or len(counts) > len(OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORIES):
        raise ObserverRuntimeError("agent task assignment counts exceed the bounded categories")
    validated = {}
    for category, count in counts.items():
        if category not in OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORIES:
            raise ObserverRuntimeError("agent task assignment category is invalid")
        if type(count) is not int or isinstance(count, bool) or not 1 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("agent task assignment count is invalid")
        validated[category] = count
    if sum(validated.values()) != observed:
        raise ObserverRuntimeError("agent task assignment census counts are inconsistent")
    ordered = {
        category: validated[category]
        for category in OBSERVER_AGENT_TASK_ASSIGNMENT_CATEGORIES
        if category in validated
    }
    return {"observedAgents": observed, "counts": ordered}


def agent_task_assignment_metrics(snapshot: dict) -> dict:
    """Count every living agent exactly once by fixed task type and source."""

    counts = {}
    observed = 0
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        observed += 1
        if "task" not in agent:
            category = "unassigned"
        else:
            task_type, source = _validated_agent_task(agent.get("task"))
            category = f"{task_type}_{source}"
        counts[category] = counts.get(category, 0) + 1
    return validate_agent_task_assignment_metrics({
        "observedAgents": observed,
        "counts": counts,
    })


def validate_agent_task_age_metrics(value) -> dict:
    """Bounded aggregate age census of active tasks on living agents.

    Only fixed age-bucket counts persist.  Raw issued/expiry ticks, agent ids,
    targets, and positions never persist.  The denominator is living agents
    carrying a task, so it may be smaller than the population; unassigned
    agents have no task age and stay outside the denominator.
    """

    required = {"observedAgents", "counts"}
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("agent task age metrics fields are invalid")
    observed = _as_int(value.get("observedAgents"))
    if observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("agent task age census is invalid")
    counts = value.get("counts")
    if not isinstance(counts, dict) or len(counts) > len(OBSERVER_AGENT_TASK_AGE_BUCKETS):
        raise ObserverRuntimeError("agent task age counts exceed the bounded buckets")
    validated = {}
    for bucket, count in counts.items():
        if bucket not in OBSERVER_AGENT_TASK_AGE_BUCKETS:
            raise ObserverRuntimeError("agent task age bucket is invalid")
        if type(count) is not int or isinstance(count, bool) or not 1 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("agent task age count is invalid")
        validated[bucket] = count
    if sum(validated.values()) != observed:
        raise ObserverRuntimeError("agent task age census counts are inconsistent")
    if observed == 0 and validated:
        raise ObserverRuntimeError("agent task age census counts are inconsistent")
    ordered = {
        bucket: validated[bucket]
        for bucket in OBSERVER_AGENT_TASK_AGE_BUCKETS
        if bucket in validated
    }
    return {"observedAgents": observed, "counts": ordered}


def agent_task_age_metrics(snapshot: dict) -> dict:
    """Bucket active-task ages of living agents without persisting raw ticks."""

    tick = _as_int(snapshot.get("tick"))
    if tick is None or tick < 0:
        raise ObserverRuntimeError("snapshot tick must be a non-negative integer")
    counts = {}
    observed = 0
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0 or "task" not in agent:
            continue
        _validated_agent_task(agent.get("task"))
        issued = agent["task"]["issuedAtTick"]
        age = tick - issued
        if age < 0:
            raise ObserverRuntimeError("snapshot agent task issued tick is in the future")
        observed += 1
        if age <= OBSERVER_AGENT_TASK_AGE_FRESH_TICKS:
            bucket = "fresh"
        elif age <= OBSERVER_AGENT_TASK_AGE_ONGOING_TICKS:
            bucket = "ongoing"
        else:
            bucket = "stale"
        counts[bucket] = counts.get(bucket, 0) + 1
    return validate_agent_task_age_metrics({
        "observedAgents": observed,
        "counts": counts,
    })


def validate_role_metrics(value) -> dict:
    """Bounded aggregate census of living-agent labor roles.

    The census carries no agent ids, names, goals, positions, or per-agent
    values.  ``observedAgents`` is the exact denominator: living agents whose
    optional upstream ``role`` field was present and valid.
    """

    if not isinstance(value, dict) or set(value) != {"rolesPresent", "observedAgents", "counts"}:
        raise ObserverRuntimeError("role metrics fields are invalid")
    present = value.get("rolesPresent")
    observed = _as_int(value.get("observedAgents"))
    counts = value.get("counts")
    if type(present) is not bool or observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("role metrics census is invalid")
    if not isinstance(counts, dict) or len(counts) > OBSERVER_ROLE_CAP:
        raise ObserverRuntimeError("role metrics exceed the bounded role count")
    validated = {}
    for role, count in counts.items():
        role = _role_name(role)
        if type(count) is not int or isinstance(count, bool) or not 1 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("role metrics count is invalid")
        validated[role] = count
    if sum(validated.values()) != observed:
        raise ObserverRuntimeError("role metrics counts must match the observed denominator")
    if present != bool(observed):
        raise ObserverRuntimeError("role metrics presence is inconsistent")
    return {"rolesPresent": present, "observedAgents": observed, "counts": dict(sorted(validated.items()))}


def role_metrics(snapshot: dict) -> dict:
    """Count living agents by their upstream optional labor role."""

    counts = {}
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0 or "role" not in agent:
            continue
        role = _role_name(agent.get("role"))
        counts[role] = counts.get(role, 0) + 1
        if len(counts) > OBSERVER_ROLE_CAP:
            raise ObserverRuntimeError("snapshot agent roles exceed the bounded role count")
    return validate_role_metrics({
        "rolesPresent": bool(counts),
        "observedAgents": sum(counts.values()),
        "counts": counts,
    })


def _role_share_permille(count: int, observed: int) -> int:
    return ((count * 1000) + (observed // 2)) // observed if observed else 0


def role_deltas(previous_metrics: dict | None, current_metrics: dict | None) -> dict:
    """Exact aggregate role-composition shift, without per-agent attribution.

    A shift can reflect births, deaths, migration, or reassignment.  The topic
    therefore reports composition only and never claims which individuals
    changed jobs.  Both observations need complete role coverage before the
    comparison is meaningful.
    """

    absent = {"classificationPresent": False, "rows": ()}
    if not isinstance(previous_metrics, dict) or not isinstance(current_metrics, dict):
        return absent
    if "roles" not in previous_metrics or "roles" not in current_metrics:
        return absent
    previous = validate_role_metrics(previous_metrics["roles"])
    current = validate_role_metrics(current_metrics["roles"])
    previous_population = _as_int(previous_metrics.get("populationLiving"))
    current_population = _as_int(current_metrics.get("populationLiving"))
    if (previous_population is None or current_population is None
            or previous["observedAgents"] != previous_population
            or current["observedAgents"] != current_population
            or previous_population == 0 or current_population == 0):
        return absent

    rows = []
    for role in sorted(set(previous["counts"]) | set(current["counts"])):
        before = previous["counts"].get(role, 0)
        after = current["counts"].get(role, 0)
        # Compare exact rational shares without floats.  Three percentage
        # points is the noise floor: proportional population growth alone must
        # not become a labor-composition story.
        share_delta_exact = abs(after * previous_population - before * current_population)
        if share_delta_exact * 1000 < (
            OBSERVER_ROLE_SHIFT_MIN_SHARE_PERMILLE * previous_population * current_population
        ):
            continue
        before_share = _role_share_permille(before, previous_population)
        after_share = _role_share_permille(after, current_population)
        rows.append({
            "role": role,
            "before": before,
            "after": after,
            "countDelta": after - before,
            "beforeSharePermille": before_share,
            "afterSharePermille": after_share,
            "shareDeltaPermille": after_share - before_share,
        })
    rows.sort(key=lambda row: (-abs(row["shareDeltaPermille"]), row["role"]))
    return {"classificationPresent": True, "rows": tuple(rows)}


def validate_structure_metrics(value) -> dict:
    """Bounded aggregate census of structures by fixed upstream type/status.

    The census carries no structure ids, faction ids, positions, storage, or
    per-structure progress.  Empty type rows are rejected so stored metrics
    have one canonical shape.
    """

    required = {"observedStructures", "active", "building", "counts"}
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("structure metrics fields are invalid")
    observed = _as_int(value.get("observedStructures"))
    active = _as_int(value.get("active"))
    building = _as_int(value.get("building"))
    if (observed is None or active is None or building is None
            or not 0 <= observed <= OBSERVER_MAX_STRUCTURES
            or not 0 <= active <= OBSERVER_MAX_STRUCTURES
            or not 0 <= building <= OBSERVER_MAX_STRUCTURES):
        raise ObserverRuntimeError("structure metrics census is invalid")
    counts = value.get("counts")
    if not isinstance(counts, dict) or len(counts) > len(OBSERVER_STRUCTURE_TYPES):
        raise ObserverRuntimeError("structure metrics type counts are invalid")
    validated = {}
    active_sum = 0
    building_sum = 0
    for structure_type, row in counts.items():
        if structure_type not in OBSERVER_STRUCTURE_TYPES or not isinstance(row, dict) or set(row) != {"active", "building"}:
            raise ObserverRuntimeError("structure metrics type row is invalid")
        row_active = _as_int(row.get("active"))
        row_building = _as_int(row.get("building"))
        if (row_active is None or row_building is None
                or not 0 <= row_active <= OBSERVER_MAX_STRUCTURES
                or not 0 <= row_building <= OBSERVER_MAX_STRUCTURES
                or row_active + row_building == 0):
            raise ObserverRuntimeError("structure metrics type count is invalid")
        validated[structure_type] = {"active": row_active, "building": row_building}
        active_sum += row_active
        building_sum += row_building
    if active_sum != active or building_sum != building or active_sum + building_sum != observed:
        raise ObserverRuntimeError("structure metrics counts are inconsistent")
    ordered = {
        structure_type: validated[structure_type]
        for structure_type in OBSERVER_STRUCTURE_TYPES
        if structure_type in validated
    }
    return {
        "observedStructures": observed,
        "active": active,
        "building": building,
        "counts": ordered,
    }


def structure_metrics(snapshot: dict) -> dict:
    """Count snapshot structures by their upstream fixed type and status."""

    structures = snapshot.get("structures", [])
    if not isinstance(structures, list):
        raise ObserverRuntimeError("snapshot structures must be a list")
    if len(structures) > OBSERVER_MAX_STRUCTURES:
        raise ObserverRuntimeError("snapshot structures exceed the bounded census")
    counts = {}
    active = 0
    building = 0
    for structure in structures:
        if not isinstance(structure, dict):
            raise ObserverRuntimeError("snapshot structure must be an object")
        structure_type = structure.get("type")
        status = structure.get("status")
        if structure_type not in OBSERVER_STRUCTURE_TYPES or status not in OBSERVER_STRUCTURE_STATUSES:
            raise ObserverRuntimeError("snapshot structure type or status is invalid")
        row = counts.setdefault(structure_type, {"active": 0, "building": 0})
        row[status] += 1
        if status == "active":
            active += 1
        else:
            building += 1
    return validate_structure_metrics({
        "observedStructures": len(structures),
        "active": active,
        "building": building,
        "counts": counts,
    })


def validate_structure_storage_metrics(value) -> dict:
    """Bounded aggregate active-structure storage census; no positions or owners."""

    required = {
        "structureStoragePresent", "observedStructures", "capacityTotal",
        "storedWood", "storedStone", "storedFood", "fullStructures", "foodPositiveStructures",
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("structure storage metrics fields are invalid")
    present = value.get("structureStoragePresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("structure storage census presence is invalid")
    result = {"structureStoragePresent": present}
    for key in required - {"structureStoragePresent"}:
        count = _as_int(value.get(key))
        maximum = (
            OBSERVER_MAX_STRUCTURES
            if key in ("observedStructures", "fullStructures", "foodPositiveStructures")
            else OBSERVER_STRUCTURE_STORAGE_CAPACITY_TOTAL_MAX
            if key == "capacityTotal"
            else OBSERVER_RESOURCE_TOTAL_MAX
        )
        if count is None or not 0 <= count <= maximum:
            raise ObserverRuntimeError("structure storage census count is invalid")
        result[key] = count
    observed = result["observedStructures"]
    capacity = result["capacityTotal"]
    stored_total = sum(result[key] for key in ("storedWood", "storedStone", "storedFood"))
    if observed == 0:
        if present or capacity or stored_total or result["fullStructures"] or result["foodPositiveStructures"]:
            raise ObserverRuntimeError("empty structure storage census is inconsistent")
        return result
    if not present or not observed * 120 <= capacity <= observed * 500:
        raise ObserverRuntimeError("structure storage census capacity is inconsistent")
    if result["fullStructures"] > observed:
        raise ObserverRuntimeError("structure storage census totals are inconsistent")
    if result["foodPositiveStructures"] > observed:
        raise ObserverRuntimeError("structure storage census food count is inconsistent")
    return result


def structure_storage_metrics(snapshot: dict) -> dict:
    """Aggregate active-structure storage without retaining locations or factions."""

    structures = snapshot.get("structures", [])
    if not isinstance(structures, list):
        raise ObserverRuntimeError("snapshot structures must be a list")
    if len(structures) > OBSERVER_MAX_STRUCTURES:
        raise ObserverRuntimeError("snapshot structures exceed the bounded census")
    complete = 0
    missing = 0
    capacity_total = 0
    stored = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    full = 0
    food_positive = 0
    for structure in structures:
        if not isinstance(structure, dict):
            raise ObserverRuntimeError("snapshot structure must be an object")
        structure_type = structure.get("type")
        status = structure.get("status")
        if structure_type not in OBSERVER_STRUCTURE_TYPES or status not in OBSERVER_STRUCTURE_STATUSES:
            raise ObserverRuntimeError("snapshot structure type or status is invalid")
        if status != "active":
            continue
        if "storage" not in structure:
            missing += 1
            continue
        inventory = _resource_triple(structure.get("storage"), "snapshot structure storage")
        capacity = OBSERVER_STRUCTURE_STORAGE_CAPACITY[structure_type]
        inventory_total = sum(inventory.values())
        complete += 1
        capacity_total += capacity
        for kind in OBSERVER_RESOURCE_KINDS:
            stored[kind] += inventory[kind]
        if inventory_total >= capacity:
            full += 1
        if inventory["food"] > 0:
            food_positive += 1
    if missing and complete:
        raise ObserverRuntimeError("snapshot structure storage fields are incomplete")
    if missing:
        complete = 0
    return validate_structure_storage_metrics({
        "structureStoragePresent": complete > 0,
        "observedStructures": complete,
        "capacityTotal": capacity_total,
        "storedWood": stored["wood"],
        "storedStone": stored["stone"],
        "storedFood": stored["food"],
        "fullStructures": full,
        "foodPositiveStructures": food_positive,
    })


def structure_deltas(previous_metrics: dict | None, current_metrics: dict | None) -> dict:
    """Exact aggregate structure-count shift, without per-structure attribution."""

    absent = {
        "classificationPresent": False,
        "activeDelta": 0,
        "buildingDelta": 0,
        "rows": (),
    }
    if not isinstance(previous_metrics, dict) or not isinstance(current_metrics, dict):
        return absent
    if "structures" not in previous_metrics or "structures" not in current_metrics:
        return absent
    previous = validate_structure_metrics(previous_metrics["structures"])
    current = validate_structure_metrics(current_metrics["structures"])
    rows = []
    for structure_type in OBSERVER_STRUCTURE_TYPES:
        for status in OBSERVER_STRUCTURE_STATUSES:
            before = previous["counts"].get(structure_type, {}).get(status, 0)
            after = current["counts"].get(structure_type, {}).get(status, 0)
            if before == after:
                continue
            rows.append({
                "type": structure_type,
                "status": status,
                "before": before,
                "after": after,
                "delta": after - before,
            })
    rows.sort(key=lambda row: (-abs(row["delta"]), row["type"], row["status"]))
    return {
        "classificationPresent": True,
        "activeDelta": current["active"] - previous["active"],
        "buildingDelta": current["building"] - previous["building"],
        "rows": tuple(rows),
    }


def validate_halo_metrics(value) -> dict:
    """Bounded current census of passive adjacent-region snapshots."""

    if not isinstance(value, dict) or set(value) != {"haloPresent", "radius", "regions"}:
        raise ObserverRuntimeError("halo metrics fields are invalid")
    present = value.get("haloPresent")
    radius = _as_int(value.get("radius"))
    regions = value.get("regions")
    if type(present) is not bool or radius is None or not isinstance(regions, list):
        raise ObserverRuntimeError("halo metrics shape is invalid")
    if not present:
        if radius != 0 or regions:
            raise ObserverRuntimeError("absent halo metrics must be empty")
        return {"haloPresent": False, "radius": 0, "regions": []}
    if radius != OBSERVER_HALO_RADIUS or len(regions) > OBSERVER_MAX_HALO_REGIONS:
        raise ObserverRuntimeError("halo metrics exceed the bounded region count")
    validated = []
    seen = set()
    seen_directions = set()
    required = {
        "regionId", "direction", "tick", "populationLiving",
        "activeStructures", "buildingStructures", "sharedWithCenter", "migration",
    }
    for entry in regions:
        if not isinstance(entry, dict) or set(entry) != required:
            raise ObserverRuntimeError("halo region metrics fields are invalid")
        region_id = entry.get("regionId")
        if (not isinstance(region_id, str) or not 1 <= len(region_id) <= 64
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in region_id)):
            raise ObserverRuntimeError("halo region id is invalid")
        if region_id in seen:
            raise ObserverRuntimeError("halo region ids must be unique")
        seen.add(region_id)
        if entry.get("direction") not in OBSERVER_HALO_DIRECTIONS:
            raise ObserverRuntimeError("halo region direction is invalid")
        if entry["direction"] in seen_directions:
            raise ObserverRuntimeError("halo region directions must be unique")
        seen_directions.add(entry["direction"])
        tick = _as_int(entry.get("tick"))
        if tick is None or tick < 0:
            raise ObserverRuntimeError("halo region tick is invalid")
        row = {
            "regionId": region_id,
            "direction": entry["direction"],
            "tick": tick,
            "migration": validate_migration_metrics(entry.get("migration")),
        }
        for key in ("populationLiving", "activeStructures", "buildingStructures", "sharedWithCenter"):
            count = _as_int(entry.get(key))
            if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
                raise ObserverRuntimeError("halo region count is invalid")
            row[key] = count
        if row["sharedWithCenter"] > row["populationLiving"]:
            raise ObserverRuntimeError("halo shared population is inconsistent")
        validated.append(row)
    return {"haloPresent": True, "radius": radius, "regions": validated}


def halo_metrics(snapshot: dict, halo) -> dict:
    """Summarize adjacent regions without persisting their full agent id sets."""

    if halo is None:
        return {"haloPresent": False, "radius": 0, "regions": []}
    center_living = set(living_agent_ids(snapshot))
    rows = []
    for neighbor in halo.get("neighbors", []):
        neighbor_snapshot = neighbor["snapshot"]
        living = living_agent_ids(neighbor_snapshot)
        if len(living) > OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("halo living agent id set exceeds the tracking cap")
        active_structures = 0
        building_structures = 0
        structures = neighbor_snapshot.get("structures")
        if not isinstance(structures, list):
            raise ObserverRuntimeError("halo snapshot structures must be a list")
        for structure in structures:
            if not isinstance(structure, dict):
                raise ObserverRuntimeError("halo snapshot structure must be an object")
            status = structure.get("status")
            if status == "active":
                active_structures += 1
            elif status == "building":
                building_structures += 1
            else:
                raise ObserverRuntimeError("halo snapshot structure status is invalid")
        rows.append({
            "regionId": neighbor["regionId"],
            "direction": neighbor["direction"],
            "tick": _as_int(neighbor_snapshot.get("tick")),
            "populationLiving": len(living),
            "activeStructures": active_structures,
            "buildingStructures": building_structures,
            "sharedWithCenter": len(center_living & set(living)),
            "migration": migration_metrics(neighbor_snapshot),
        })
    return validate_halo_metrics({
        "haloPresent": True,
        "radius": halo["radius"],
        "regions": rows,
    })


def _halo_history_region_id(value) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 64
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError("halo population history region id is invalid")
    return value


def _halo_population_history_point(value) -> dict:
    if not isinstance(value, dict) or set(value) != {"tick", "observedAt", "populationLiving"}:
        raise ObserverRuntimeError("halo population history point fields are invalid")
    tick = _as_int(value.get("tick"))
    population = _as_int(value.get("populationLiving"))
    if tick is None or tick < 0:
        raise ObserverRuntimeError("halo population history tick is invalid")
    if population is None or not 0 <= population <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("halo population history population is invalid")
    _parse_journal_time(value.get("observedAt"))
    return {"tick": tick, "observedAt": value["observedAt"], "populationLiving": population}


def validate_halo_population_history(value) -> tuple:
    """Bounded oldest-to-newest population history for each current halo region.

    Neighbor ticks are independent and non-atomic.  The points are observational
    census history only; no cross-region ordering or migration proof is implied.
    """

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_MAX_HALO_REGIONS:
        raise ObserverRuntimeError("halo population history exceeds the bounded region count")
    entries = []
    seen_regions = set()
    seen_directions = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"regionId", "direction", "points"}:
            raise ObserverRuntimeError("halo population history entry fields are invalid")
        region_id = _halo_history_region_id(item.get("regionId"))
        direction = item.get("direction")
        if direction not in OBSERVER_HALO_DIRECTIONS:
            raise ObserverRuntimeError("halo population history direction is invalid")
        if region_id in seen_regions or direction in seen_directions:
            raise ObserverRuntimeError("halo population history regions must be unique")
        seen_regions.add(region_id)
        seen_directions.add(direction)
        raw_points = item.get("points")
        if (not isinstance(raw_points, (list, tuple))
                or not 1 <= len(raw_points) <= OBSERVER_HALO_POPULATION_HISTORY_CAP):
            raise ObserverRuntimeError("halo population history points exceed the bounded cap")
        points = [_halo_population_history_point(point) for point in raw_points]
        ticks = [point["tick"] for point in points]
        if ticks != sorted(set(ticks)):
            raise ObserverRuntimeError("halo population history ticks must be unique and ordered")
        entries.append({"regionId": region_id, "direction": direction, "points": points})
    return tuple(entries)


def _seed_halo_population_history(previous: dict) -> tuple:
    """Derive initial per-neighbor points from a legacy current census only."""

    metrics = previous.get("metrics") if isinstance(previous.get("metrics"), dict) else {}
    halo = metrics.get("halo")
    if not isinstance(halo, dict):
        return ()
    try:
        halo = validate_halo_metrics(halo)
        if not halo["haloPresent"]:
            return ()
        return validate_halo_population_history([
            {
                "regionId": region["regionId"],
                "direction": region["direction"],
                "points": [{
                    "tick": region["tick"],
                    "observedAt": previous.get("observedAt"),
                    "populationLiving": region["populationLiving"],
                }],
            }
            for region in halo["regions"]
        ])
    except (ObserverRuntimeError, TypeError):
        return ()


def update_halo_population_history(history, current_halo, observed_at: str) -> tuple:
    """Append the current bounded halo census to per-region rolling histories.

    Regions absent from the current census are dropped rather than extrapolated.
    A repeated neighbor tick is idempotent; a population change at that same tick
    or a tick regression is inconsistent evidence and fails closed.
    """

    previous_entries = validate_halo_population_history(history)
    halo = validate_halo_metrics(current_halo)
    if not halo["haloPresent"]:
        return ()
    previous_by_key = {
        (entry["regionId"], entry["direction"]): entry
        for entry in previous_entries
    }
    rows = []
    for region in halo["regions"]:
        key = (region["regionId"], region["direction"])
        prior = previous_by_key.get(key)
        points = [dict(point) for point in prior["points"]] if prior is not None else []
        point = _halo_population_history_point({
            "tick": region["tick"],
            "observedAt": observed_at,
            "populationLiving": region["populationLiving"],
        })
        if points:
            last = points[-1]
            if point["tick"] < last["tick"]:
                raise ObserverRuntimeError("halo population history tick regressed")
            if point["tick"] == last["tick"]:
                if point["populationLiving"] != last["populationLiving"]:
                    raise ObserverRuntimeError("same-tick halo population changed inconsistently")
            else:
                points.append(point)
        else:
            points.append(point)
        rows.append({
            "regionId": region["regionId"],
            "direction": region["direction"],
            "points": points[-OBSERVER_HALO_POPULATION_HISTORY_CAP:],
        })
    return validate_halo_population_history(rows)


def validate_halo_agent_ids(value) -> tuple:
    """Bounded per-neighbor living id sets used only for conservative movement evidence."""

    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_MAX_HALO_REGIONS:
        raise ObserverRuntimeError("halo agent id entries exceed the bounded region count")
    rows = []
    seen_regions = set()
    seen_directions = set()
    total = 0
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {"regionId", "direction", "agentIds"}:
            raise ObserverRuntimeError("halo agent id entry fields are invalid")
        region_id = entry.get("regionId")
        if (not isinstance(region_id, str) or not 1 <= len(region_id) <= 64
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in region_id)):
            raise ObserverRuntimeError("halo agent id region is invalid")
        direction = entry.get("direction")
        if direction not in OBSERVER_HALO_DIRECTIONS:
            raise ObserverRuntimeError("halo agent id direction is invalid")
        if region_id in seen_regions or direction in seen_directions:
            raise ObserverRuntimeError("halo agent id regions must be unique")
        seen_regions.add(region_id)
        seen_directions.add(direction)
        ids = entry.get("agentIds")
        if (not isinstance(ids, (list, tuple)) or any(not isinstance(agent_id, str) or not agent_id for agent_id in ids)
                or len(ids) != len(set(ids))):
            raise ObserverRuntimeError("halo agent ids must be a unique bounded list")
        total += len(ids)
        if total > OBSERVER_MAX_HALO_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("halo agent ids exceed the tracking cap")
        rows.append({"regionId": region_id, "direction": direction, "agentIds": tuple(ids)})
    return tuple(rows)


def halo_agent_id_entries(halo) -> tuple:
    """Extract complete neighbor living-id sets without putting them in display metrics."""

    if halo is None:
        return ()
    rows = []
    total = 0
    for neighbor in halo.get("neighbors", []):
        ids = living_agent_ids(neighbor["snapshot"])
        if len(ids) != len(set(ids)):
            raise ObserverRuntimeError("halo living agent ids must be unique")
        total += len(ids)
        if total > OBSERVER_MAX_HALO_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("halo living agent id set exceeds the tracking cap")
        rows.append({
            "regionId": neighbor["regionId"],
            "direction": neighbor["direction"],
            "agentIds": ids,
        })
    return validate_halo_agent_ids(rows)


def _halo_membership(entries) -> dict:
    membership = {}
    for entry in entries:
        for agent_id in set(entry["agentIds"]):
            membership.setdefault(agent_id, set()).add(entry["regionId"])
    return membership


def cross_region_flow(previous_center_living, current_center_living, previous_entries, current_entries) -> dict:
    """Conservative lower-bound evidence for migration across the observed halo.

    Snapshots for different regions are not atomic.  Count an arrival only when
    the id is new in the center, was present in exactly one previous neighbor,
    and is absent from every current neighbor.  Use the symmetric rule for a
    departure.  Duplicated or ambiguous membership is therefore undercounted
    rather than presented as proof.
    """

    previous_entries = validate_halo_agent_ids(previous_entries)
    current_entries = validate_halo_agent_ids(current_entries)
    previous_by_region = {entry["regionId"]: set(entry["agentIds"]) for entry in previous_entries}
    current_by_region = {entry["regionId"]: set(entry["agentIds"]) for entry in current_entries}
    previous_membership = _halo_membership(previous_entries)
    current_membership = _halo_membership(current_entries)
    previous_anywhere = set(previous_membership)
    current_anywhere = set(current_membership)
    arrived_ids = set(current_center_living) - set(previous_center_living)
    departed_ids = set(previous_center_living) - set(current_center_living)
    rows = []
    total_arrivals = 0
    total_departures = 0
    for entry in current_entries:
        region_id = entry["regionId"]
        if region_id not in previous_by_region:
            continue
        arrivals = sum(
            1 for agent_id in arrived_ids
            if previous_membership.get(agent_id) == {region_id}
            and agent_id not in current_anywhere
        )
        departures = sum(
            1 for agent_id in departed_ids
            if current_membership.get(agent_id) == {region_id}
            and agent_id not in previous_anywhere
        )
        total_arrivals += arrivals
        total_departures += departures
        rows.append({
            "regionId": region_id,
            "direction": entry["direction"],
            "arrivals": arrivals,
            "departures": departures,
        })
    return {
        "classificationPresent": bool(previous_entries and current_entries),
        "arrivals": total_arrivals,
        "departures": total_departures,
        "regions": tuple(rows),
    }


def halo_population_deltas(previous_metrics, current_metrics) -> dict:
    """Conservative inter-observation population movement for repeated halo regions.

    Neighbor ticks are not atomic, so tiny differences can reflect snapshot
    ordering rather than a trend.  Report a region only when the absolute
    change is at least 5 or at least 10% of the larger census.  Regions whose
    topology entry appears or disappears are skipped rather than synthesized.
    """

    empty = {"classificationPresent": False, "totalDelta": 0, "regions": ()}
    if not isinstance(previous_metrics, dict) or not isinstance(current_metrics, dict):
        return empty
    if "halo" not in previous_metrics or "halo" not in current_metrics:
        return empty
    previous = validate_halo_metrics(previous_metrics.get("halo"))
    current = validate_halo_metrics(current_metrics.get("halo"))
    if not previous["haloPresent"] or not current["haloPresent"]:
        return empty
    before = {
        (entry["regionId"], entry["direction"]): entry["populationLiving"]
        for entry in previous["regions"]
    }
    rows = []
    total = 0
    for entry in current["regions"]:
        key = (entry["regionId"], entry["direction"])
        if key not in before:
            continue
        population_before = before[key]
        population_after = entry["populationLiving"]
        delta = population_after - population_before
        larger = max(population_before, population_after)
        if not delta or (abs(delta) < 5 and abs(delta) * 100 < larger * 10):
            continue
        total += delta
        rows.append({
            "regionId": entry["regionId"],
            "direction": entry["direction"],
            "populationBefore": population_before,
            "populationAfter": population_after,
            "populationDelta": delta,
        })
    return {
        "classificationPresent": True,
        "totalDelta": total,
        "regions": tuple(rows),
    }


def _focus_text(value, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= OBSERVER_FOCUS_TEXT_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} focus-agent text is invalid")
    return value


def _focus_track_entry(value) -> dict:
    if not isinstance(value, dict):
        raise ObserverRuntimeError("focus-agent tracks must be objects")
    required = {"id", "status", "firstSeenTick", "lastSeenTick", "observations"}
    allowed = required | {"displayName", "factionId", "lifeStage", "generation", "birthTick", "departedTick"}
    if not required <= set(value) or not set(value) <= allowed:
        raise ObserverRuntimeError("focus-agent track fields are invalid")
    status = value.get("status")
    if status not in ("living", "departed"):
        raise ObserverRuntimeError("focus-agent track status is invalid")
    first_seen = _lineage_tick(value.get("firstSeenTick"), "focus-agent track")
    last_seen = _lineage_tick(value.get("lastSeenTick"), "focus-agent track")
    if first_seen > last_seen:
        raise ObserverRuntimeError("focus-agent track tick order is invalid")
    observations = _as_int(value.get("observations"))
    if observations is None or not 1 <= observations <= OBSERVER_FOCUS_OBSERVATION_CAP:
        raise ObserverRuntimeError("focus-agent observation count is invalid")
    entry = {
        "id": _lineage_reference(value.get("id"), "focus-agent track"),
        "status": status,
        "firstSeenTick": first_seen,
        "lastSeenTick": last_seen,
        "observations": observations,
    }
    if "displayName" in value:
        entry["displayName"] = _focus_text(value.get("displayName"), "focus-agent track")
    if "factionId" in value:
        entry["factionId"] = _faction_text(value.get("factionId"), "focus-agent track")
    if "lifeStage" in value:
        if value.get("lifeStage") not in OBSERVER_LIFE_STAGES:
            raise ObserverRuntimeError("focus-agent life stage is invalid")
        entry["lifeStage"] = value["lifeStage"]
    if "generation" in value:
        generation = _as_int(value.get("generation"))
        if generation is None or not 0 <= generation <= OBSERVER_LINEAGE_MAX_GENERATION:
            raise ObserverRuntimeError("focus-agent generation is invalid")
        entry["generation"] = generation
    if "birthTick" in value:
        entry["birthTick"] = _lineage_tick(value.get("birthTick"), "focus-agent track")
    if status == "departed":
        departed_tick = _lineage_tick(value.get("departedTick"), "focus-agent track")
        if departed_tick < last_seen:
            raise ObserverRuntimeError("focus-agent departure precedes its last living observation")
        entry["departedTick"] = departed_tick
    elif "departedTick" in value:
        raise ObserverRuntimeError("living focus-agent track cannot carry a departure tick")
    return entry


def validate_focus_agent_tracks(value) -> tuple:
    """Bounded ordered focus-agent tracks persisted between observations."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_FOCUS_TRACK_CAP:
        raise ObserverRuntimeError("focus-agent tracks exceed the bounded cap")
    entries = tuple(_focus_track_entry(entry) for entry in value)
    ids = [entry["id"] for entry in entries]
    if len(ids) != len(set(ids)):
        raise ObserverRuntimeError("focus-agent track ids must be unique")
    return entries


def _focus_current_entries(snapshot: dict) -> dict:
    """Small display-safe facts for living agents, keyed by canonical agent id."""

    entries = {}
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        agent_id = _lineage_reference(agent.get("id"), "focus snapshot agent")
        if agent_id in entries:
            raise ObserverRuntimeError("focus snapshot agent ids must be unique")
        entry = {}
        if "name" in agent:
            entry["displayName"] = _focus_text(agent.get("name"), "focus snapshot agent")
        if "factionId" in agent:
            entry["factionId"] = _faction_text(agent.get("factionId"), "focus snapshot agent")
        if "lifeStage" in agent:
            if agent.get("lifeStage") not in OBSERVER_LIFE_STAGES:
                raise ObserverRuntimeError("focus snapshot life stage is invalid")
            entry["lifeStage"] = agent["lifeStage"]
        if "birthTick" in agent:
            entry["birthTick"] = _lineage_tick(agent.get("birthTick"), "focus snapshot agent")
        if "lineage" in agent:
            lineage = agent.get("lineage")
            if not isinstance(lineage, dict):
                raise ObserverRuntimeError("focus snapshot lineage is invalid")
            generation = _as_int(lineage.get("generation"))
            if generation is None or not 0 <= generation <= OBSERVER_LINEAGE_MAX_GENERATION:
                raise ObserverRuntimeError("focus snapshot generation is invalid")
            entry["generation"] = generation
        entries[agent_id] = entry
    return entries


def select_focus_agent_ids(snapshot: dict, diff: dict, topics, previous_tracks, preferred_agent_id=None) -> tuple:
    """Choose at most three living agents for the viewer-facing focus slots.

    A validated viewer-selected agent takes the first slot.  Two slots prefer
    continuity with the previous display.  The remaining slot can be taken by a
    currently topical event actor or a newborn, then by the oldest observable
    resident as a deterministic baseline character.
    """

    entries = _focus_current_entries(snapshot)
    selected = []

    def add(agent_id: str) -> None:
        if agent_id in entries and agent_id not in selected and len(selected) < OBSERVER_FOCUS_LIVING_CAP:
            selected.append(agent_id)

    if preferred_agent_id is not None:
        add(_lineage_reference(preferred_agent_id, "viewer-selected focus agent"))

    continuity_cap = OBSERVER_FOCUS_LIVING_CAP - 1
    for track in validate_focus_agent_tracks(previous_tracks):
        if len(selected) >= continuity_cap:
            break
        add(track["id"])

    events_by_id = {}
    for event in diff.get("unseenEvents", ()):
        if isinstance(event, dict) and isinstance(event.get("id"), str):
            events_by_id[event["id"]] = event
    for topic in tuple(topics or ())[:OBSERVER_TOPIC_COUNT]:
        if not isinstance(topic, dict):
            continue
        event = events_by_id.get(topic.get("eventId"))
        if event is None or "agentId" not in event:
            continue
        agent_id = _lineage_reference(event.get("agentId"), "focus topic event")
        add(agent_id)

    for agent_id in tuple(diff.get("birthAgentIds") or ()):
        if isinstance(agent_id, str):
            add(agent_id)

    def fallback_key(item):
        agent_id, entry = item
        return (entry.get("birthTick", 1_000_000_000), agent_id)

    for agent_id, _entry in sorted(entries.items(), key=fallback_key):
        add(agent_id)
    return tuple(selected)


def update_focus_agent_tracks(previous_tracks, snapshot: dict, diff: dict, topics, preferred_agent_id=None) -> tuple:
    """Advance bounded individual tracking without inventing unseen facts.

    Living tracks count distinct observation ticks.  A previously tracked agent
    absent from the living set is shown once as ``departed``; the observer does
    not claim death, because disappearance can also mean migration or an
    observation-window boundary.  The departed notice is retained for exactly
    one later observation tick and then dropped.
    """

    previous = validate_focus_agent_tracks(previous_tracks)
    current_entries = _focus_current_entries(snapshot)
    current_tick = _lineage_tick(snapshot.get("tick"), "focus snapshot")
    selected = select_focus_agent_ids(snapshot, diff, topics, previous, preferred_agent_id=preferred_agent_id)
    selected_set = set(selected)
    previous_by_id = {entry["id"]: entry for entry in previous}
    result = []
    for agent_id in selected:
        current = dict(current_entries[agent_id])
        prior = previous_by_id.get(agent_id)
        if prior is None:
            first_seen = current_tick
            observations = 1
        else:
            if current_tick < prior["lastSeenTick"]:
                raise ObserverRuntimeError("focus-agent observation tick regressed")
            first_seen = prior["firstSeenTick"]
            observations = prior["observations"] if current_tick == prior["lastSeenTick"] else prior["observations"] + 1
        current.update({
            "id": agent_id,
            "status": "living",
            "firstSeenTick": first_seen,
            "lastSeenTick": current_tick,
            "observations": observations,
        })
        result.append(current)

    for prior in previous:
        agent_id = prior["id"]
        if agent_id in selected_set:
            continue
        if prior["status"] == "living" and agent_id not in current_entries:
            departed = dict(prior)
            departed["status"] = "departed"
            departed["departedTick"] = current_tick
            result.append(departed)
        elif prior["status"] == "departed" and prior["departedTick"] == current_tick:
            result.append(dict(prior))
    return validate_focus_agent_tracks(result[:OBSERVER_FOCUS_TRACK_CAP])


def _focus_family_key_for_parents(parents) -> str:
    pair = tuple(_lineage_reference(parent, "focus family parents") for parent in parents)
    if len(pair) != 2 or pair[0] == pair[1]:
        raise ObserverRuntimeError("focus family parents must be a distinct pair")
    material = "\x1f".join(pair).encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:OBSERVER_FOCUS_FAMILY_KEY_CHARS]


def _focus_family_key(value) -> str:
    if (not isinstance(value, str) or len(value) != OBSERVER_FOCUS_FAMILY_KEY_CHARS
            or any(ch not in "0123456789abcdef" for ch in value)):
        raise ObserverRuntimeError("focus family key is invalid")
    return value


def _focus_family_track_entry(value) -> dict:
    if not isinstance(value, dict):
        raise ObserverRuntimeError("focus family tracks must be objects")
    required = {
        "key", "status", "firstSeenTick", "lastSeenTick",
        "observations", "childCount",
    }
    allowed = required | {"label", "unobservedTick", "maxGeneration"}
    if not required <= set(value) or not set(value) <= allowed:
        raise ObserverRuntimeError("focus family track fields are invalid")
    status = value.get("status")
    if status not in ("active", "unobserved"):
        raise ObserverRuntimeError("focus family track status is invalid")
    first_seen = _lineage_tick(value.get("firstSeenTick"), "focus family track")
    last_seen = _lineage_tick(value.get("lastSeenTick"), "focus family track")
    if first_seen > last_seen:
        raise ObserverRuntimeError("focus family track tick order is invalid")
    observations = _as_int(value.get("observations"))
    if observations is None or not 1 <= observations <= OBSERVER_FOCUS_OBSERVATION_CAP:
        raise ObserverRuntimeError("focus family observation count is invalid")
    child_count = _as_int(value.get("childCount"))
    if child_count is None or not 0 <= child_count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("focus family child count is invalid")
    max_generation = None
    if "maxGeneration" in value:
        max_generation = _as_int(value.get("maxGeneration"))
        if max_generation is None or not 0 <= max_generation <= OBSERVER_LINEAGE_MAX_GENERATION:
            raise ObserverRuntimeError("focus family generation is invalid")
    if status == "active" and child_count == 0:
        raise ObserverRuntimeError("active focus family must have observable children")
    entry = {
        "key": _focus_family_key(value.get("key")),
        "status": status,
        "firstSeenTick": first_seen,
        "lastSeenTick": last_seen,
        "observations": observations,
        "childCount": child_count,
    }
    if max_generation is not None:
        entry["maxGeneration"] = max_generation
    if "label" in value:
        entry["label"] = _focus_text(value.get("label"), "focus family track")
    if status == "unobserved":
        unobserved_tick = _lineage_tick(value.get("unobservedTick"), "focus family track")
        if unobserved_tick < last_seen:
            raise ObserverRuntimeError("focus family unobserved tick precedes its last active observation")
        entry["unobservedTick"] = unobserved_tick
    elif "unobservedTick" in value:
        raise ObserverRuntimeError("active focus family cannot carry an unobserved tick")
    return entry


def validate_focus_family_tracks(value) -> tuple:
    """Bounded ordered family tracks persisted between observations."""

    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > OBSERVER_FOCUS_FAMILY_TRACK_CAP:
        raise ObserverRuntimeError("focus family tracks exceed the bounded cap")
    entries = tuple(_focus_family_track_entry(entry) for entry in value)
    keys = [entry["key"] for entry in entries]
    if len(keys) != len(set(keys)):
        raise ObserverRuntimeError("focus family track keys must be unique")
    return entries


def _focus_family_groups(snapshot: dict) -> dict:
    """Current living child counts keyed by a deterministic family digest."""

    groups = {}
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0 or "parents" not in agent:
            continue
        parents = agent.get("parents")
        if not isinstance(parents, (list, tuple)):
            raise ObserverRuntimeError("focus family parents must be a pair")
        key = _focus_family_key_for_parents(parents)
        agent_id = _lineage_reference(agent.get("id"), "focus family child")
        if "name" in agent:
            label = _focus_text(agent.get("name"), "focus family child")
        else:
            short_id = agent_id.rsplit(":", 1)[-1][-OBSERVER_FOCUS_TEXT_MAX_CHARS:]
            label = _focus_text(short_id, "focus family child")
        birth_tick = (
            _lineage_tick(agent.get("birthTick"), "focus family child")
            if "birthTick" in agent else 1_000_000_000
        )
        generation = None
        if "lineage" in agent:
            lineage = agent.get("lineage")
            if not isinstance(lineage, dict):
                raise ObserverRuntimeError("focus family lineage is invalid")
            generation = _as_int(lineage.get("generation"))
            if generation is None or not 0 <= generation <= OBSERVER_LINEAGE_MAX_GENERATION:
                raise ObserverRuntimeError("focus family generation is invalid")
        group = groups.setdefault(key, {
            "key": key,
            "childCount": 0,
            "maxGeneration": None,
            "label": label,
            "labelSort": (birth_tick, agent_id),
        })
        group["childCount"] += 1
        if generation is not None:
            group["maxGeneration"] = generation if group["maxGeneration"] is None else max(
                group["maxGeneration"], generation,
            )
        if (birth_tick, agent_id) < group["labelSort"]:
            group["label"] = label
            group["labelSort"] = (birth_tick, agent_id)
    for group in groups.values():
        del group["labelSort"]
    return groups


def select_focus_family_keys(snapshot: dict) -> tuple:
    """Choose the largest currently observable parent-pair sibling groups."""

    groups = _focus_family_groups(snapshot)
    ranked = sorted(
        groups.values(),
        key=lambda group: (-group["childCount"], -(group["maxGeneration"] if group["maxGeneration"] is not None else -1), group["key"]),
    )
    return tuple(group["key"] for group in ranked[:OBSERVER_FOCUS_FAMILY_ACTIVE_CAP])


def update_focus_family_tracks(previous_tracks, snapshot: dict) -> tuple:
    """Advance bounded family tracking without persisting parent identifiers."""

    previous = validate_focus_family_tracks(previous_tracks)
    groups = _focus_family_groups(snapshot)
    current_tick = _lineage_tick(snapshot.get("tick"), "focus family snapshot")
    selected = select_focus_family_keys(snapshot)
    selected_set = set(selected)
    previous_by_key = {entry["key"]: entry for entry in previous}
    result = []
    for key in selected:
        group = groups[key]
        prior = previous_by_key.get(key)
        if prior is None:
            first_seen = current_tick
            observations = 1
            label = group["label"]
        else:
            if current_tick < prior["lastSeenTick"]:
                raise ObserverRuntimeError("focus family observation tick regressed")
            first_seen = prior["firstSeenTick"]
            observations = prior["observations"] if current_tick == prior["lastSeenTick"] else prior["observations"] + 1
            label = prior.get("label", group["label"])
        result.append({
            "key": key,
            "status": "active",
            "firstSeenTick": first_seen,
            "lastSeenTick": current_tick,
            "observations": observations,
            "childCount": group["childCount"],
            "label": label,
        })
        if group["maxGeneration"] is not None:
            result[-1]["maxGeneration"] = group["maxGeneration"]

    for prior in previous:
        key = prior["key"]
        if key in selected_set:
            continue
        if prior["status"] == "active" and key not in groups:
            unobserved = dict(prior)
            unobserved["status"] = "unobserved"
            unobserved["unobservedTick"] = current_tick
            result.append(unobserved)
        elif prior["status"] == "unobserved" and prior["unobservedTick"] == current_tick:
            result.append(dict(prior))
    return validate_focus_family_tracks(result[:OBSERVER_FOCUS_FAMILY_TRACK_CAP])


def _faction_text(value, owner: str, *, maximum=OBSERVER_FACTION_NAME_MAX_CHARS) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} faction text is invalid")
    return value


def _faction_count(value, owner: str, *, maximum=OBSERVER_FACTION_COUNT_MAX) -> int:
    count = _as_int(value)
    if count is None or not 0 <= count <= maximum:
        raise ObserverRuntimeError(f"{owner} faction count is invalid")
    return count


def _faction_resources(value, owner: str) -> dict:
    if not isinstance(value, dict) or not set(value) <= set(OBSERVER_RESOURCE_KINDS):
        raise ObserverRuntimeError(f"{owner} faction resources are invalid")
    return {
        kind: _faction_count(value[kind], f"{owner} faction resources")
        for kind in OBSERVER_RESOURCE_KINDS
        if kind in value
    }


def _faction_metric_entry(value, owner: str) -> dict:
    if not isinstance(value, dict):
        raise ObserverRuntimeError(f"{owner} faction entry must be an object")
    required = {"id", "name", "population", "activeStructures", "buildingStructures"}
    if not required <= set(value) or not set(value) <= required | {"resources", "credits"}:
        raise ObserverRuntimeError(f"{owner} faction entry fields are invalid")
    entry = {
        "id": _faction_text(value.get("id"), owner),
        "name": _faction_text(value.get("name"), owner),
        "population": _faction_count(
            value.get("population"), owner, maximum=OBSERVER_MAX_TRACKED_AGENT_IDS,
        ),
        "activeStructures": _faction_count(value.get("activeStructures"), owner),
        "buildingStructures": _faction_count(value.get("buildingStructures"), owner),
    }
    if "resources" in value:
        entry["resources"] = _faction_resources(value.get("resources"), owner)
    if "credits" in value:
        entry["credits"] = _faction_count(value.get("credits"), owner)
    return entry


def _resource_total(value, owner: str) -> int:
    count = _as_int(value)
    if count is None or not 0 <= count <= OBSERVER_RESOURCE_TOTAL_MAX:
        raise ObserverRuntimeError(f"{owner} resource total is invalid")
    return count


def _resource_triple(value, owner: str) -> dict:
    if not isinstance(value, dict) or set(value) != set(OBSERVER_RESOURCE_KINDS):
        raise ObserverRuntimeError(f"{owner} resource fields are invalid")
    return {
        kind: _resource_total(value.get(kind), owner)
        for kind in OBSERVER_RESOURCE_KINDS
    }


def _tile_resource_object_count(value, owner: str) -> int:
    count = _as_int(value)
    if count is None or not 0 <= count <= OBSERVER_MAX_TILE_RESOURCE_OBJECTS:
        raise ObserverRuntimeError(f"{owner} tile resource object count is invalid")
    return count


def _tile_resource_count_triple(value, owner: str) -> dict:
    if not isinstance(value, dict) or set(value) != set(OBSERVER_RESOURCE_KINDS):
        raise ObserverRuntimeError(f"{owner} tile resource count fields are invalid")
    return {
        kind: _tile_resource_object_count(value.get(kind), owner)
        for kind in OBSERVER_RESOURCE_KINDS
    }


def validate_resource_metrics(value) -> dict:
    """Bounded center-region resource and food-security census.

    ``agentFieldsPresent`` / ``factionResourcesPresent`` distinguish data that
    is unavailable in a legacy/minimal snapshot from a true zero.  Tile
    resources are always part of the WorldState tiles: absence of a tile
    ``resource`` object is a real zero, while a malformed present object fails.
    Positive/depleted tile counts are an optional newer census group so legacy
    records remain valid only when the whole group is absent.
    """

    required = {
        "agentFieldsPresent", "carried", "noCarriedFoodAgents", "energyZeroAgents",
        "factionResourcesPresent", "stored", "tile", "tileCapacity",
    }
    count_keys = {"tilePositive", "tileDepleted"}
    if not isinstance(value, dict) or not required <= set(value) or not set(value) <= required | count_keys:
        raise ObserverRuntimeError("resource metrics fields are invalid")
    if type(value.get("agentFieldsPresent")) is not bool or type(value.get("factionResourcesPresent")) is not bool:
        raise ObserverRuntimeError("resource metrics presence flags are invalid")
    result = {
        "agentFieldsPresent": value["agentFieldsPresent"],
        "carried": _resource_triple(value.get("carried"), "stored"),
        "factionResourcesPresent": value["factionResourcesPresent"],
        "stored": _resource_triple(value.get("stored"), "stored"),
        "tile": _resource_triple(value.get("tile"), "stored"),
        "tileCapacity": _resource_triple(value.get("tileCapacity"), "stored"),
    }
    for key in ("noCarriedFoodAgents", "energyZeroAgents"):
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("resource metrics agent count is invalid")
        result[key] = count
    tile_counts_present = [key in value for key in count_keys]
    if any(tile_counts_present):
        if not all(tile_counts_present):
            raise ObserverRuntimeError("resource metrics tile availability fields are incomplete")
        result["tilePositive"] = _tile_resource_count_triple(value.get("tilePositive"), "resource metrics")
        result["tileDepleted"] = _tile_resource_count_triple(value.get("tileDepleted"), "resource metrics")
        for kind in OBSERVER_RESOURCE_KINDS:
            if (result["tilePositive"][kind] == 0) != (result["tile"][kind] == 0):
                raise ObserverRuntimeError("resource metrics tile availability is inconsistent")
    for kind in OBSERVER_RESOURCE_KINDS:
        if result["tile"][kind] > result["tileCapacity"][kind]:
            raise ObserverRuntimeError("resource metrics tile amount exceeds its capacity")
    if not result["agentFieldsPresent"]:
        if any(result["carried"].values()) or result["noCarriedFoodAgents"] or result["energyZeroAgents"]:
            raise ObserverRuntimeError("unobservable agent resources must not carry fabricated counts")
    if not result["factionResourcesPresent"] and any(result["stored"].values()):
        raise ObserverRuntimeError("unobservable faction resources must not carry fabricated counts")
    return result


def _tile_resource_totals(snapshot: dict) -> tuple[dict, dict, dict, dict]:
    tiles = snapshot.get("tiles")
    if not isinstance(tiles, list):
        raise ObserverRuntimeError("snapshot tiles must be a list")
    tile = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    capacity = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    positive = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    depleted = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    for row in tiles:
        if not isinstance(row, dict):
            raise ObserverRuntimeError("snapshot tile must be an object")
        if "resource" not in row:
            continue
        resource = row["resource"]
        if not isinstance(resource, dict) or set(resource) != {"kind", "amount", "maxAmount"}:
            raise ObserverRuntimeError("snapshot tile resource fields are invalid")
        kind = resource.get("kind")
        if kind not in OBSERVER_RESOURCE_KINDS:
            raise ObserverRuntimeError("snapshot tile resource kind is invalid")
        amount = _resource_total(resource.get("amount"), "snapshot tile")
        maximum = _resource_total(resource.get("maxAmount"), "snapshot tile")
        if amount > maximum:
            raise ObserverRuntimeError("snapshot tile resource exceeds its capacity")
        tile[kind] += amount
        capacity[kind] += maximum
        if amount:
            positive[kind] += 1
        else:
            depleted[kind] += 1
        if tile[kind] > OBSERVER_RESOURCE_TOTAL_MAX or capacity[kind] > OBSERVER_RESOURCE_TOTAL_MAX:
            raise ObserverRuntimeError("snapshot tile resources exceed the bounded total")
        if positive[kind] + depleted[kind] > OBSERVER_MAX_TILE_RESOURCE_OBJECTS:
            raise ObserverRuntimeError("snapshot tile resource objects exceed the bounded census")
    return tile, capacity, positive, depleted


def _agent_resource_inventory(value) -> dict:
    return _resource_triple(value, "snapshot agent inventory")


def resource_metrics(snapshot: dict) -> dict:
    """Derive aggregate resource facts without retaining per-agent inventories."""

    tile, capacity, tile_positive, tile_depleted = _tile_resource_totals(snapshot)

    carried = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    no_food = 0
    energy_zero = 0
    complete_agents = 0
    missing_agents = 0
    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        has_inventory = "inventory" in agent
        has_energy = "energy" in agent
        inventory = None
        energy = None
        if has_inventory:
            inventory = _agent_resource_inventory(agent.get("inventory"))
        if has_energy:
            energy = _resource_total(agent.get("energy"), "snapshot agent energy")
        if not has_inventory or not has_energy:
            missing_agents += 1
            continue
        complete_agents += 1
        for kind in OBSERVER_RESOURCE_KINDS:
            carried[kind] += inventory[kind]
            if carried[kind] > OBSERVER_RESOURCE_TOTAL_MAX:
                raise ObserverRuntimeError("snapshot carried resources exceed the bounded total")
        if inventory["food"] == 0:
            no_food += 1
        if energy == 0:
            energy_zero += 1
    if missing_agents and complete_agents:
        raise ObserverRuntimeError("snapshot agent resource fields are incomplete")
    agent_fields_present = missing_agents == 0

    stored = {kind: 0 for kind in OBSERVER_RESOURCE_KINDS}
    factions = snapshot.get("factions")
    if not isinstance(factions, list):
        raise ObserverRuntimeError("snapshot factions must be a list")
    faction_resource_count = 0
    for faction in factions:
        if not isinstance(faction, dict):
            raise ObserverRuntimeError("snapshot faction must be an object")
        if "resources" not in faction:
            continue
        faction_resource_count += 1
        resources = _resource_triple(faction.get("resources"), "snapshot faction")
        for kind in OBSERVER_RESOURCE_KINDS:
            stored[kind] += resources[kind]
            if stored[kind] > OBSERVER_RESOURCE_TOTAL_MAX:
                raise ObserverRuntimeError("snapshot stored resources exceed the bounded total")
    if faction_resource_count not in (0, len(factions)):
        raise ObserverRuntimeError("snapshot faction resource fields are incomplete")
    faction_resources_present = bool(factions) and faction_resource_count == len(factions)

    return validate_resource_metrics({
        "agentFieldsPresent": agent_fields_present,
        "carried": carried if agent_fields_present else {kind: 0 for kind in OBSERVER_RESOURCE_KINDS},
        "noCarriedFoodAgents": no_food if agent_fields_present else 0,
        "energyZeroAgents": energy_zero if agent_fields_present else 0,
        "factionResourcesPresent": faction_resources_present,
        "stored": stored if faction_resources_present else {kind: 0 for kind in OBSERVER_RESOURCE_KINDS},
        "tile": tile,
        "tileCapacity": capacity,
        "tilePositive": tile_positive,
        "tileDepleted": tile_depleted,
    })


def validate_inventory_capacity_metrics(value) -> dict:
    """Bounded aggregate carrying-capacity/load census for living agents."""

    required = {
        "inventoryCapacityPresent", "observedAgents", "totalCapacity", "totalLoad",
        "fullAgents", "minCapacity", "maxCapacity",
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("inventory capacity metrics fields are invalid")
    present = value.get("inventoryCapacityPresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("inventory capacity census presence is invalid")
    result = {"inventoryCapacityPresent": present}
    observed = _as_int(value.get("observedAgents"))
    if observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("inventory capacity census count is invalid")
    result["observedAgents"] = observed
    for key in ("totalCapacity", "totalLoad"):
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_INVENTORY_CAPACITY_TOTAL_MAX:
            raise ObserverRuntimeError("inventory capacity census total is invalid")
        result[key] = count
    for key in ("fullAgents", "minCapacity", "maxCapacity"):
        count = _as_int(value.get(key))
        maximum = (
            OBSERVER_MAX_TRACKED_AGENT_IDS
            if key == "fullAgents"
            else OBSERVER_AGENT_CAPACITY_MAX
        )
        if count is None or not 0 <= count <= maximum:
            raise ObserverRuntimeError("inventory capacity census count is invalid")
        result[key] = count
    if observed == 0:
        if present or any(result[key] for key in required if key not in {"inventoryCapacityPresent", "observedAgents"}):
            raise ObserverRuntimeError("empty inventory capacity census is inconsistent")
        return result
    if not present:
        raise ObserverRuntimeError("inventory capacity census presence is inconsistent")
    if result["fullAgents"] > observed:
        raise ObserverRuntimeError("inventory capacity full count exceeds its census")
    if not 1 <= result["minCapacity"] <= result["maxCapacity"] <= OBSERVER_AGENT_CAPACITY_MAX:
        raise ObserverRuntimeError("inventory capacity census range is inconsistent")
    if not observed * result["minCapacity"] <= result["totalCapacity"] <= observed * result["maxCapacity"]:
        raise ObserverRuntimeError("inventory capacity census total is inconsistent")
    if result["totalLoad"] > result["totalCapacity"]:
        raise ObserverRuntimeError("inventory capacity load exceeds its capacity")
    return result


def inventory_capacity_metrics(snapshot: dict) -> dict:
    """Aggregate living-agent carrying capacity without retaining inventories."""

    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    complete_agents = 0
    missing_agents = 0
    total_capacity = 0
    total_load = 0
    full_agents = 0
    minimum = 0
    maximum = 0
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        has_capacity = "capacity" in agent
        has_inventory = "inventory" in agent
        if not has_capacity or not has_inventory:
            missing_agents += 1
            continue
        capacity = _as_int(agent.get("capacity"))
        if capacity is None or not 1 <= capacity <= OBSERVER_AGENT_CAPACITY_MAX:
            raise ObserverRuntimeError("snapshot agent capacity is invalid")
        inventory = _agent_resource_inventory(agent.get("inventory"))
        load = sum(inventory.values())
        if load > capacity:
            raise ObserverRuntimeError("snapshot agent inventory exceeds its capacity")
        complete_agents += 1
        total_capacity += capacity
        total_load += load
        full_agents += int(load >= capacity)
        minimum = capacity if minimum == 0 else min(minimum, capacity)
        maximum = max(maximum, capacity)
    if missing_agents and complete_agents:
        raise ObserverRuntimeError("snapshot agent capacity fields are incomplete")
    present = complete_agents > 0
    return validate_inventory_capacity_metrics({
        "inventoryCapacityPresent": present,
        "observedAgents": complete_agents,
        "totalCapacity": total_capacity,
        "totalLoad": total_load,
        "fullAgents": full_agents,
        "minCapacity": minimum,
        "maxCapacity": maximum,
    })


def validate_inventory_composition_metrics(value) -> dict:
    """Bounded aggregate inventory-shape census; no per-agent inventories."""

    required = {
        "inventoryCompositionPresent", "observedAgents", "emptyAgents",
        "foodOnlyAgents", "materialOnlyAgents", "mixedAgents",
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("inventory composition metrics fields are invalid")
    present = value.get("inventoryCompositionPresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("inventory composition census presence is invalid")
    result = {"inventoryCompositionPresent": present}
    for key in ("observedAgents", "emptyAgents", "foodOnlyAgents", "materialOnlyAgents", "mixedAgents"):
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("inventory composition census count is invalid")
        result[key] = count
    observed = result["observedAgents"]
    category_sum = sum(result[key] for key in ("emptyAgents", "foodOnlyAgents", "materialOnlyAgents", "mixedAgents"))
    if category_sum != observed:
        raise ObserverRuntimeError("inventory composition census categories do not match its census")
    if observed == 0:
        if present or category_sum:
            raise ObserverRuntimeError("empty inventory composition census is inconsistent")
        return result
    if not present:
        raise ObserverRuntimeError("inventory composition census presence is inconsistent")
    return result


def inventory_composition_metrics(snapshot: dict) -> dict:
    """Aggregate living-agent inventory shapes without retaining inventories."""

    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    complete_agents = 0
    missing_agents = 0
    categories = {
        "emptyAgents": 0,
        "foodOnlyAgents": 0,
        "materialOnlyAgents": 0,
        "mixedAgents": 0,
    }
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        if "inventory" not in agent:
            missing_agents += 1
            continue
        inventory = _agent_resource_inventory(agent.get("inventory"))
        food = inventory["food"]
        materials = inventory["wood"] + inventory["stone"]
        if food == 0 and materials == 0:
            categories["emptyAgents"] += 1
        elif food > 0 and materials > 0:
            categories["mixedAgents"] += 1
        elif food > 0:
            categories["foodOnlyAgents"] += 1
        else:
            categories["materialOnlyAgents"] += 1
        complete_agents += 1
    if missing_agents and complete_agents:
        raise ObserverRuntimeError("snapshot agent inventory fields are incomplete")
    return validate_inventory_composition_metrics({
        "inventoryCompositionPresent": complete_agents > 0,
        "observedAgents": complete_agents,
        **categories,
    })


def validate_energy_vitals_metrics(value) -> dict:
    """Bounded aggregate energy census for living agents; no per-agent values."""

    required = {
        "energyVitalsPresent", "observedAgents", "energyTotal", "energyMin", "energyMax",
        *OBSERVER_ENERGY_BUCKET_KEYS,
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("energy vitals metrics fields are invalid")
    present = value.get("energyVitalsPresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("energy vitals census presence is invalid")
    result = {"energyVitalsPresent": present}
    observed = _as_int(value.get("observedAgents"))
    if observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("energy vitals census count is invalid")
    result["observedAgents"] = observed
    total = _as_int(value.get("energyTotal"))
    if total is None or not 0 <= total <= OBSERVER_ENERGY_TOTAL_MAX:
        raise ObserverRuntimeError("energy vitals census total is invalid")
    result["energyTotal"] = total
    for key in ("energyMin", "energyMax"):
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_AGENT_ENERGY_MAX:
            raise ObserverRuntimeError("energy vitals census range is invalid")
        result[key] = count
    for key in OBSERVER_ENERGY_BUCKET_KEYS:
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("energy vitals census bucket count is invalid")
        result[key] = count
    if sum(result[key] for key in OBSERVER_ENERGY_BUCKET_KEYS) != observed:
        raise ObserverRuntimeError("energy vitals census buckets do not match its census")
    if observed == 0:
        if present or any(result[key] for key in required if key not in {"energyVitalsPresent", "observedAgents"}):
            raise ObserverRuntimeError("empty energy vitals census is inconsistent")
        return result
    if not present:
        raise ObserverRuntimeError("energy vitals census presence is inconsistent")
    if not 0 <= result["energyMin"] <= result["energyMax"] <= OBSERVER_AGENT_ENERGY_MAX:
        raise ObserverRuntimeError("energy vitals census range is inconsistent")
    if not observed * result["energyMin"] <= total <= observed * result["energyMax"]:
        raise ObserverRuntimeError("energy vitals census total is inconsistent")
    return result


def energy_vitals_metrics(snapshot: dict) -> dict:
    """Aggregate living-agent energy bands without retaining per-agent values."""

    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    values = []
    missing_agents = 0
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        if "energy" not in agent:
            missing_agents += 1
            continue
        energy = _as_int(agent.get("energy"))
        if energy is None or not 0 <= energy <= OBSERVER_AGENT_ENERGY_MAX:
            raise ObserverRuntimeError("snapshot agent energy is invalid")
        values.append(energy)
    if missing_agents and values:
        raise ObserverRuntimeError("snapshot agent energy fields are incomplete")
    buckets = {key: 0 for key in OBSERVER_ENERGY_BUCKET_KEYS}
    for energy in values:
        if energy == 0:
            buckets["energyExhaustedAgents"] += 1
        elif energy < 25:
            buckets["energyLowAgents"] += 1
        elif energy < 75:
            buckets["energyMidAgents"] += 1
        else:
            buckets["energyHighAgents"] += 1
    return validate_energy_vitals_metrics({
        "energyVitalsPresent": bool(values),
        "observedAgents": len(values),
        "energyTotal": sum(values),
        "energyMin": min(values) if values else 0,
        "energyMax": max(values) if values else 0,
        **buckets,
    })


def resource_deltas(previous_metrics, current_metrics) -> dict:
    """Exact observation-to-observation movement in the aggregate resource census."""

    empty = {
        "classificationPresent": False,
        "energyZeroBefore": 0,
        "energyZeroAfter": 0,
        "energyZeroDelta": 0,
    }
    if not isinstance(previous_metrics, dict) or not isinstance(current_metrics, dict):
        return empty
    if "resources" not in previous_metrics or "resources" not in current_metrics:
        return empty
    previous = validate_resource_metrics(previous_metrics["resources"])
    current = validate_resource_metrics(current_metrics["resources"])
    if not previous["agentFieldsPresent"] or not current["agentFieldsPresent"]:
        return empty
    before = previous["energyZeroAgents"]
    after = current["energyZeroAgents"]
    return {
        "classificationPresent": True,
        "energyZeroBefore": before,
        "energyZeroAfter": after,
        "energyZeroDelta": after - before,
    }


def validate_vitals_metrics(value) -> dict:
    """Bounded aggregate HP census for living agents; no per-agent HP is kept."""

    required = {
        "hpObservedAgents",
        "hpTotal",
        "hpMin",
        "hpMax",
        *OBSERVER_VITALS_BUCKET_KEYS,
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("vitals metrics fields are invalid")
    result = {}
    observed = _as_int(value.get("hpObservedAgents"))
    if observed is None or not 0 <= observed <= OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("vitals metrics observed count is invalid")
    result["hpObservedAgents"] = observed
    hp_total = _as_int(value.get("hpTotal"))
    if hp_total is None or not 0 <= hp_total <= OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_AGENT_HP_MAX:
        raise ObserverRuntimeError("vitals metrics HP total is invalid")
    hp_min = _as_int(value.get("hpMin"))
    hp_max = _as_int(value.get("hpMax"))
    for key in ("hpMin", "hpMax"):
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_AGENT_HP_MAX:
            raise ObserverRuntimeError("vitals metrics HP range is invalid")
        result[key] = count
    result["hpTotal"] = hp_total
    for key in OBSERVER_VITALS_BUCKET_KEYS:
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= OBSERVER_MAX_TRACKED_AGENT_IDS:
            raise ObserverRuntimeError("vitals metrics bucket count is invalid")
        result[key] = count
    if sum(result[key] for key in OBSERVER_VITALS_BUCKET_KEYS) != observed:
        raise ObserverRuntimeError("vitals metrics buckets do not match its observed count")
    if observed == 0:
        if hp_total or hp_min or hp_max:
            raise ObserverRuntimeError("vitals metrics empty census is inconsistent")
    elif not 1 <= hp_min <= hp_max <= OBSERVER_AGENT_HP_MAX:
        raise ObserverRuntimeError("vitals metrics HP range is inconsistent")
    elif not observed * hp_min <= hp_total <= observed * hp_max:
        raise ObserverRuntimeError("vitals metrics HP total is inconsistent")
    return result


def vitals_metrics(snapshot: dict) -> dict:
    """Derive exact aggregate HP buckets without retaining per-agent values."""

    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    values = []
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        if hp > OBSERVER_AGENT_HP_MAX:
            raise ObserverRuntimeError("snapshot agent HP exceeds the bounded maximum")
        values.append(hp)
    buckets = {key: 0 for key in OBSERVER_VITALS_BUCKET_KEYS}
    for hp in values:
        if hp < 20:
            buckets["hpUnder20Agents"] += 1
        elif hp < 70:
            buckets["hp20To69Agents"] += 1
        elif hp < 100:
            buckets["hp70To99Agents"] += 1
        else:
            buckets["hp100Agents"] += 1
    return validate_vitals_metrics({
        "hpObservedAgents": len(values),
        "hpTotal": sum(values),
        "hpMin": min(values) if values else 0,
        "hpMax": max(values) if values else 0,
        **buckets,
    })


def vitals_deltas(previous_metrics, current_metrics, *, same_living_agents: bool) -> dict:
    """Exact aggregate HP movement when the living-id set is unchanged."""

    empty = {
        "classificationPresent": False,
        "hpTotalBefore": 0,
        "hpTotalAfter": 0,
        "hpTotalDelta": 0,
        "hpUnder20Before": 0,
        "hpUnder20After": 0,
        "hpUnder20Delta": 0,
    }
    if (not same_living_agents or not isinstance(previous_metrics, dict)
            or not isinstance(current_metrics, dict)
            or "vitals" not in previous_metrics or "vitals" not in current_metrics):
        return empty
    previous = validate_vitals_metrics(previous_metrics["vitals"])
    current = validate_vitals_metrics(current_metrics["vitals"])
    if previous["hpObservedAgents"] != current["hpObservedAgents"]:
        return empty
    return {
        "classificationPresent": True,
        "hpTotalBefore": previous["hpTotal"],
        "hpTotalAfter": current["hpTotal"],
        "hpTotalDelta": current["hpTotal"] - previous["hpTotal"],
        "hpUnder20Before": previous["hpUnder20Agents"],
        "hpUnder20After": current["hpUnder20Agents"],
        "hpUnder20Delta": current["hpUnder20Agents"] - previous["hpUnder20Agents"],
    }


def validate_social_metrics(value) -> dict:
    """Bounded aggregate census of upstream optional per-agent social memory.

    The census is aggregate-only: individual ids, directed edges, familiarity
    values and interaction times are validated while deriving it but are never
    persisted in the observer record.  ``socialMemoryPresent`` means at least
    one living agent exposed the optional field; older residents may omit it,
    so ``socialObservedAgents`` records the exact observation denominator.
    """

    required = {
        "socialMemoryPresent",
        "socialObservedAgents",
        "socialAgentsWithMemory",
        "socialMemoryEntries",
        "socialReciprocalPairs",
        "socialMemoryFullAgents",
    }
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("social metrics fields are invalid")
    if type(value.get("socialMemoryPresent")) is not bool:
        raise ObserverRuntimeError("social metrics presence flag is invalid")
    result = {"socialMemoryPresent": value["socialMemoryPresent"]}
    for key in OBSERVER_SOCIAL_HISTORY_KEYS:
        maximum = (
            OBSERVER_MAX_TRACKED_AGENT_IDS
            if key in ("socialObservedAgents", "socialAgentsWithMemory", "socialMemoryFullAgents")
            else OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_SOCIAL_MEMORY_LIMIT
        )
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= maximum:
            raise ObserverRuntimeError("social metrics count is invalid")
        result[key] = count

    observed = result["socialObservedAgents"]
    with_memory = result["socialAgentsWithMemory"]
    entries = result["socialMemoryEntries"]
    reciprocal = result["socialReciprocalPairs"]
    full = result["socialMemoryFullAgents"]
    if not result["socialMemoryPresent"]:
        if any(result[key] for key in OBSERVER_SOCIAL_HISTORY_KEYS):
            raise ObserverRuntimeError("unobservable social memory must not carry fabricated counts")
        return result
    if observed < 1 or with_memory > observed or full > with_memory:
        raise ObserverRuntimeError("social metrics census is inconsistent")
    if entries > observed * OBSERVER_SOCIAL_MEMORY_LIMIT or reciprocal * 2 > entries:
        raise ObserverRuntimeError("social memory counts are inconsistent")
    if bool(entries) != bool(with_memory):
        raise ObserverRuntimeError("social memory presence is inconsistent")
    return result


def _social_memory_id(value, owner: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= OBSERVER_LINEAGE_ID_MAX_CHARS
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ObserverRuntimeError(f"{owner} social memory agent id is invalid")
    return value


def validate_social_recency_metrics(value) -> dict:
    """Bounded aggregate recency census for directed social-memory entries."""

    required = {"socialRecencyPresent", *OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS}
    if not isinstance(value, dict) or set(value) != required:
        raise ObserverRuntimeError("social recency metrics fields are invalid")
    present = value.get("socialRecencyPresent")
    if type(present) is not bool:
        raise ObserverRuntimeError("social recency metrics presence flag is invalid")
    result = {"socialRecencyPresent": present}
    maximum = OBSERVER_MAX_TRACKED_AGENT_IDS * OBSERVER_SOCIAL_MEMORY_LIMIT
    for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
        count = _as_int(value.get(key))
        if count is None or not 0 <= count <= maximum:
            raise ObserverRuntimeError("social recency metrics count is invalid")
        result[key] = count
    memory_edges = result["socialRecencyMemoryEdges"]
    bucket_sum = sum(result[key] for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS[1:])
    if bucket_sum != memory_edges:
        raise ObserverRuntimeError("social recency metrics counts are inconsistent")
    if not present and any(result[key] for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS):
        raise ObserverRuntimeError("unobservable social recency must not carry fabricated counts")
    return result


def _social_memory_entries(value, *, owner_id: str, current_tick: int) -> dict:
    if not isinstance(value, list) or len(value) > OBSERVER_SOCIAL_MEMORY_LIMIT:
        raise ObserverRuntimeError("snapshot social memory exceeds the bounded per-agent cap")
    targets = {}
    for raw in value:
        if not isinstance(raw, dict) or set(raw) != {"agentId", "familiarity", "lastInteractionTick"}:
            raise ObserverRuntimeError("snapshot social memory entry fields are invalid")
        target_id = _social_memory_id(raw.get("agentId"), "snapshot")
        if target_id == owner_id or target_id in targets:
            raise ObserverRuntimeError("snapshot social memory targets are invalid")
        familiarity = raw.get("familiarity")
        if (not isinstance(familiarity, (int, float)) or isinstance(familiarity, bool)
                or not math.isfinite(familiarity)
                or not 0 <= familiarity <= OBSERVER_SOCIAL_FAMILIARITY_MAX):
            raise ObserverRuntimeError("snapshot social memory familiarity is invalid")
        interaction_tick = _as_int(raw.get("lastInteractionTick"))
        if interaction_tick is None or not 0 <= interaction_tick <= current_tick:
            raise ObserverRuntimeError("snapshot social memory interaction tick is invalid")
        targets[target_id] = interaction_tick
    return targets


def _snapshot_social_memory(snapshot: dict):
    current_tick = _as_int(snapshot.get("tick"))
    if current_tick is None or current_tick < 0:
        raise ObserverRuntimeError("snapshot tick is invalid")
    agents = snapshot.get("agents")
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")

    observed = []
    for agent in agents:
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        if "socialMemory" not in agent:
            continue
        owner_id = _social_memory_id(agent.get("id"), "snapshot")
        targets = _social_memory_entries(
            agent.get("socialMemory"), owner_id=owner_id, current_tick=current_tick
        )
        observed.append((owner_id, targets))
    return current_tick, observed


def social_metrics(snapshot: dict, *, observed=None) -> dict:
    """Aggregate optional social memory without retaining any relationship edge."""

    if observed is None:
        _current_tick, observed = _snapshot_social_memory(snapshot)
    observed_ids = {owner_id for owner_id, _targets in observed}
    pair_directions = {}
    for owner_id, targets in observed:
        for target_id in targets:
            if target_id not in observed_ids:
                continue
            key = tuple(sorted((owner_id, target_id)))
            pair_directions.setdefault(key, set()).add(owner_id)
    reciprocal_pairs = sum(1 for directions in pair_directions.values() if len(directions) == 2)

    return validate_social_metrics({
        "socialMemoryPresent": bool(observed),
        "socialObservedAgents": len(observed),
        "socialAgentsWithMemory": sum(1 for _owner, targets in observed if targets),
        "socialMemoryEntries": sum(len(targets) for _owner, targets in observed),
        "socialReciprocalPairs": reciprocal_pairs,
        "socialMemoryFullAgents": sum(1 for _owner, targets in observed if len(targets) == OBSERVER_SOCIAL_MEMORY_LIMIT),
    })


def social_recency_metrics(snapshot: dict, *, observed=None, current_tick=None) -> dict:
    """Aggregate last-interaction recency without retaining edges or raw ticks."""

    if observed is None or current_tick is None:
        current_tick, observed = _snapshot_social_memory(snapshot)
    buckets = {
        "socialRecencyActiveEdges": 0,
        "socialRecencyRecentEdges": 0,
        "socialRecencyDormantEdges": 0,
    }
    memory_edges = 0
    for _owner_id, targets in observed:
        for interaction_tick in targets.values():
            age = current_tick - interaction_tick
            memory_edges += 1
            if age <= OBSERVER_SOCIAL_RECENCY_ACTIVE_TICKS:
                buckets["socialRecencyActiveEdges"] += 1
            elif age <= OBSERVER_SOCIAL_RECENCY_RECENT_TICKS:
                buckets["socialRecencyRecentEdges"] += 1
            else:
                buckets["socialRecencyDormantEdges"] += 1
    return validate_social_recency_metrics({
        "socialRecencyPresent": bool(observed),
        "socialRecencyMemoryEdges": memory_edges,
        **buckets,
    })


def validate_faction_metrics(value) -> dict:
    """Bounded per-faction census persisted inside ``metrics``."""

    if not isinstance(value, dict) or set(value) != {"factionsPresent", "factions"}:
        raise ObserverRuntimeError("faction metrics fields are invalid")
    if type(value.get("factionsPresent")) is not bool:
        raise ObserverRuntimeError("faction metrics presence flag is invalid")
    raw_entries = value.get("factions")
    if not isinstance(raw_entries, list) or len(raw_entries) > OBSERVER_FACTION_CAP:
        raise ObserverRuntimeError("faction metrics exceed the bounded cap")
    entries = [_faction_metric_entry(entry, "stored") for entry in raw_entries]
    ids = [entry["id"] for entry in entries]
    if ids != sorted(set(ids)):
        raise ObserverRuntimeError("faction metrics ids must be unique and ordered")
    if value["factionsPresent"] is not bool(entries):
        raise ObserverRuntimeError("faction metrics presence does not match its entries")
    return {"factionsPresent": value["factionsPresent"], "factions": entries}


def faction_metrics(snapshot: dict) -> dict:
    """Bounded faction census derived from authoritative snapshot state.

    ``factions`` are required WorldState keys upstream, but optional resource
    fields may be absent in older/minimal fixtures.  Missing optional resources
    mean "not observable"; malformed present values fail closed because a
    partial power census would be misleading.
    """

    raw_factions = snapshot.get("factions")
    if not isinstance(raw_factions, list) or len(raw_factions) > OBSERVER_FACTION_CAP:
        raise ObserverRuntimeError("snapshot factions exceed the bounded cap")
    entries = []
    for faction in raw_factions:
        if not isinstance(faction, dict):
            raise ObserverRuntimeError("snapshot faction must be an object")
        entry = {
            "id": _faction_text(faction.get("id"), "snapshot"),
            "name": _faction_text(faction.get("name"), "snapshot"),
            "population": 0,
            "activeStructures": 0,
            "buildingStructures": 0,
        }
        if "resources" in faction:
            entry["resources"] = _faction_resources(faction.get("resources"), "snapshot")
        if "credits" in faction:
            entry["credits"] = _faction_count(faction.get("credits"), "snapshot")
        entries.append(entry)
    entries.sort(key=lambda entry: entry["id"])
    ids = [entry["id"] for entry in entries]
    if len(ids) != len(set(ids)):
        raise ObserverRuntimeError("snapshot faction ids must be unique")
    if not entries:
        return {"factionsPresent": False, "factions": []}
    by_id = {entry["id"]: entry for entry in entries}

    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        faction_id = _faction_text(agent.get("factionId"), "snapshot agent")
        if faction_id not in by_id:
            raise ObserverRuntimeError("snapshot agent faction is absent from the faction census")
        by_id[faction_id]["population"] += 1

    structures = snapshot.get("structures")
    if not isinstance(structures, list):
        raise ObserverRuntimeError("snapshot structures must be a list")
    for structure in structures:
        if not isinstance(structure, dict):
            raise ObserverRuntimeError("snapshot structure must be an object")
        faction_id = _faction_text(structure.get("factionId"), "snapshot structure")
        if faction_id not in by_id:
            raise ObserverRuntimeError("snapshot structure faction is absent from the faction census")
        status = structure.get("status")
        if status == "active":
            by_id[faction_id]["activeStructures"] += 1
        elif status == "building":
            by_id[faction_id]["buildingStructures"] += 1
        else:
            raise ObserverRuntimeError("snapshot structure status is invalid")

    return validate_faction_metrics({"factionsPresent": True, "factions": entries})


def faction_deltas(previous_metrics, current_metrics) -> tuple:
    """Population/power movement between stored and current faction censuses."""

    if not isinstance(previous_metrics, dict) or not isinstance(current_metrics, dict):
        return ()
    if "factions" not in previous_metrics or "factions" not in current_metrics:
        return ()
    previous = validate_faction_metrics(previous_metrics.get("factions"))
    current = validate_faction_metrics(current_metrics.get("factions"))
    if not previous["factionsPresent"] or not current["factionsPresent"]:
        return ()
    before = {entry["id"]: entry for entry in previous["factions"]}
    after = {entry["id"]: entry for entry in current["factions"]}
    if len(set(before) | set(after)) <= 1:
        return ()
    rows = []
    for faction_id in sorted(set(before) | set(after)):
        old = before.get(faction_id)
        new = after.get(faction_id)
        before_population = old["population"] if old else 0
        after_population = new["population"] if new else 0
        population_delta = after_population - before_population
        if not population_delta:
            continue
        rows.append({
            "factionId": faction_id,
            "name": (new or old)["name"],
            "populationBefore": before_population,
            "populationAfter": after_population,
            "populationDelta": population_delta,
            "activeStructuresBefore": old["activeStructures"] if old else 0,
            "activeStructuresAfter": new["activeStructures"] if new else 0,
        })
    return tuple(rows)


def newsworthy_faction_deltas(rows) -> tuple:
    """Faction deltas that add power-shift information beyond raw demography."""

    rows = tuple(rows or ())
    has_growth = any(row["populationDelta"] > 0 for row in rows)
    has_decline = any(row["populationDelta"] < 0 for row in rows)
    redistributive = has_growth and has_decline
    return tuple(
        row for row in rows
        if redistributive or row["populationBefore"] == 0 or row["populationAfter"] == 0
    )


def living_agent_ids(snapshot: dict) -> tuple:
    """Living agents are derived observer-side: agents with hp > 0."""

    ids = []
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            continue
        agent_id = agent.get("id")
        hp = agent.get("hp")
        if isinstance(agent_id, str) and agent_id and _as_int(hp) is not None and hp > 0:
            ids.append(agent_id)
    return tuple(sorted(ids))


def normalize_observation(observation: dict) -> dict:
    """The observer-side record extracted from one bounded snapshot."""

    snapshot = observation["snapshot"]
    region_id = snapshot["regionId"]
    living = living_agent_ids(snapshot)
    if len(living) > OBSERVER_MAX_TRACKED_AGENT_IDS:
        raise ObserverRuntimeError("living agent id set exceeds the tracking cap")
    social_tick, social_observed = _snapshot_social_memory(snapshot)
    return {
        "tick": _as_int(snapshot.get("tick")),
        "regionId": region_id,
        "livingAgentIds": living,
        "haloAgentIds": halo_agent_id_entries(observation.get("halo")),
        "metrics": {
            "populationLiving": len(living),
            "regionPopulation": {region_id: len(living)},
            "lineage": lineage_metrics(snapshot),
            "traits": trait_metrics(snapshot),
            "factions": faction_metrics(snapshot),
            "migration": migration_metrics(snapshot),
            "roles": role_metrics(snapshot),
            "agentActivity": agent_activity_metrics(snapshot),
            "agentTaskAssignments": agent_task_assignment_metrics(snapshot),
            "agentTaskAge": agent_task_age_metrics(snapshot),
            "structures": structure_metrics(snapshot),
            "structureStorage": structure_storage_metrics(snapshot),
            "resources": resource_metrics(snapshot),
            "inventoryCapacity": inventory_capacity_metrics(snapshot),
            "inventoryComposition": inventory_composition_metrics(snapshot),
            "energyVitals": energy_vitals_metrics(snapshot),
            "vitals": vitals_metrics(snapshot),
            "social": social_metrics(snapshot, observed=social_observed),
            "socialRecency": social_recency_metrics(
                snapshot, observed=social_observed, current_tick=social_tick
            ),
            "halo": halo_metrics(snapshot, observation.get("halo")),
        },
        "events": tuple(observation["events"]),
        "health": dict(observation["health"]),
    }


def _map_position(value, *, width: int, height: int, owner: str) -> tuple[int, int]:
    if not isinstance(value, dict):
        raise ObserverRuntimeError(f"{owner} position must be an object")
    x = _as_int(value.get("x"))
    y = _as_int(value.get("y"))
    if x is None or y is None or not 0 <= x < width or not 0 <= y < height:
        raise ObserverRuntimeError(f"{owner} position is outside the bounded map")
    return x, y


def _validated_map_layers(snapshot: dict) -> dict:
    """Validate common bounded map inputs once and return positioned layers."""

    width = _as_int(snapshot.get("width"))
    height = _as_int(snapshot.get("height"))
    if (width is None or height is None
            or not 1 <= width <= OBSERVER_MAP_MAX_WIDTH
            or not 1 <= height <= OBSERVER_MAP_MAX_HEIGHT):
        raise ObserverRuntimeError("snapshot dimensions exceed the bounded map")
    tiles = snapshot.get("tiles")
    if not isinstance(tiles, list) or len(tiles) != width * height:
        raise ObserverRuntimeError("snapshot tiles do not cover the bounded map exactly")

    tile_symbols = {}
    occupied = set()
    for tile in tiles:
        if not isinstance(tile, dict):
            raise ObserverRuntimeError("snapshot tile must be an object")
        x, y = _map_position(tile, width=width, height=height, owner="snapshot tile")
        if (x, y) in occupied:
            raise ObserverRuntimeError("snapshot tile coordinates must be unique")
        occupied.add((x, y))
        terrain = tile.get("terrain")
        if not isinstance(terrain, str) or not 1 <= len(terrain) <= 32:
            raise ObserverRuntimeError("snapshot tile terrain is invalid")
        tile_symbols[(x, y)] = TERRAIN_SYMBOLS.get(terrain, "?")
    if len(occupied) != width * height:
        raise ObserverRuntimeError("snapshot tiles do not cover the bounded map exactly")

    structure_entries = []
    structures = snapshot.get("structures")
    if not isinstance(structures, list):
        raise ObserverRuntimeError("snapshot structures must be a list")
    for structure in structures:
        if not isinstance(structure, dict):
            raise ObserverRuntimeError("snapshot structure must be an object")
        x, y = _map_position(
            structure.get("position"), width=width, height=height, owner="snapshot structure"
        )
        kind = structure.get("type")
        if not isinstance(kind, str) or not 1 <= len(kind) <= 32:
            raise ObserverRuntimeError("snapshot structure type is invalid")
        structure_entries.append((x, y, STRUCTURE_SYMBOLS.get(kind, "#")))

    agent_positions = []
    for agent in snapshot.get("agents", []):
        if not isinstance(agent, dict):
            raise ObserverRuntimeError("snapshot agent must be an object")
        hp = _as_int(agent.get("hp"))
        if hp is None or hp <= 0:
            continue
        x, y = _map_position(
            agent.get("position"), width=width, height=height, owner="living snapshot agent"
        )
        agent_positions.append((x, y))

    return {
        "width": width,
        "height": height,
        "tiles": tile_symbols,
        "structures": structure_entries,
        "agents": agent_positions,
    }


def _topic_marker_positions(snapshot: dict, topics=()) -> list:
    """Resolve positional topic events in topic order, validating event identity."""

    if not topics:
        return []
    events = snapshot.get("events")
    if not isinstance(events, list):
        raise ObserverRuntimeError("snapshot events must be a list")
    events_by_id = {}
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("id"), str) or not event["id"]:
            raise ObserverRuntimeError("snapshot event identity is invalid")
        if event["id"] in events_by_id:
            raise ObserverRuntimeError("snapshot event identities must be unique")
        events_by_id[event["id"]] = event
    markers = []
    width = _as_int(snapshot.get("width"))
    height = _as_int(snapshot.get("height"))
    for index, topic in enumerate(topics[:OBSERVER_TOPIC_COUNT], start=1):
        if not isinstance(topic, dict):
            raise ObserverRuntimeError("map topic must be an object")
        event_id = topic.get("eventId")
        if event_id is None:
            continue
        event = events_by_id.get(event_id)
        if event is None:
            raise ObserverRuntimeError("map topic event is absent from the authoritative snapshot")
        position = event.get("position")
        if position is None:
            continue
        x, y = _map_position(position, width=width, height=height, owner="topic event")
        markers.append((x, y, str(index)))
    return markers


def render_world_map(snapshot: dict, topics=()) -> str:
    """Render one bounded ASCII map from the authoritative snapshot.

    The map is deterministic evidence, not an LLM input fixture.  Terrain forms
    the base layer, structures overwrite terrain, living agents overwrite both,
    and positional topic events are numbered in topic order.  Invalid
    coordinates fail closed because a partial map would present a misleading
    world state.
    """

    layers = _validated_map_layers(snapshot)
    width = layers["width"]
    height = layers["height"]
    grid = [["?" for _ in range(width)] for _ in range(height)]
    for (x, y), symbol in layers["tiles"].items():
        grid[y][x] = symbol
    for x, y, symbol in layers["structures"]:
        grid[y][x] = symbol
    for x, y in layers["agents"]:
        grid[y][x] = AGENT_SYMBOL

    markers = _topic_marker_positions(snapshot, topics)
    # Later topics are drawn first so the highest-priority topic wins overlaps.
    for x, y, symbol in reversed(markers):
        grid[y][x] = symbol

    return MAP_LEGEND + "\n" + "\n".join("".join(row) for row in grid)


def render_world_map_visual(snapshot: dict, topics=()) -> dict:
    """Render the same bounded world map as structured layers for an image view."""

    layers = _validated_map_layers(snapshot)
    width = layers["width"]
    height = layers["height"]
    grid = [["?" for _ in range(width)] for _ in range(height)]
    for (x, y), symbol in layers["tiles"].items():
        grid[y][x] = symbol

    structures = {}
    for x, y, symbol in layers["structures"]:
        structures[(x, y)] = symbol
    agents = {(x, y): AGENT_SYMBOL for x, y in layers["agents"]}
    markers = {}
    for x, y, symbol in _topic_marker_positions(snapshot, topics):
        markers.setdefault((x, y), symbol)

    def rows(items):
        return [
            [x, y, symbol]
            for (x, y), symbol in sorted(items.items(), key=lambda item: (item[0][1], item[0][0], item[1]))
        ]

    return {
        "schemaVersion": 1,
        "width": width,
        "height": height,
        "terrain": ["".join(row) for row in grid],
        "structures": rows(structures),
        "agents": rows(agents),
        "markers": rows(markers),
    }


def _hex_grid_geometry(width: int, height: int) -> tuple[int, int, int]:
    center_x = (width - 1) // 2
    center_y = (height - 1) // 2
    radius = max(1, min(center_x, width - 1 - center_x, center_y, height - 1 - center_y))
    return center_x, center_y, radius


def _hex_grid_distance(a: tuple[int, int], b: tuple[int, int]) -> int:
    dq = a[0] - b[0]
    dr = a[1] - b[1]
    ds = -dq - dr
    return max(abs(dq), abs(dr), abs(ds))


def _is_active_hex_cell(width: int, height: int, x: int, y: int) -> bool:
    center_x, center_y, radius = _hex_grid_geometry(width, height)
    return _hex_grid_distance((x, y), (center_x, center_y)) <= radius


def _hex_region_direction_offsets(radius: int) -> dict:
    return {
        "east": (radius * 2 + 1, -radius),
        "northEast": (radius + 1, -radius * 2 - 1),
        "northWest": (-radius, -radius - 1),
        "west": (-radius * 2 - 1, radius),
        "southWest": (-radius - 1, radius * 2 + 1),
        "southEast": (radius, radius + 1),
    }


def _majority_symbol(counts: dict, order: str) -> str:
    def key(symbol):
        try:
            rank = order.index(symbol)
        except ValueError:
            rank = len(order)
        return (-counts[symbol], rank, symbol)

    return min(counts, key=key)


def render_halo_world_map(observation: dict, topics=()) -> str:
    """Render a coarse combined center+halo map from public global-cell coordinates.

    Rectangular snapshot envelopes overlap in the compatibility layout.  Only
    tiles inside each region's active axial hex are composited as terrain.
    Living agents and structures must also stay inside that active hex; otherwise
    the rectangular compatibility corners would overlap neighboring regions and
    the composite would be misleading.  The resulting lattice is aggregated into
    the normal 64x32 display bound, so this is a coarse overview and not a
    replacement for the center detail map.
    """

    halo = observation.get("halo")
    layout = observation.get("worldLayout")
    if halo is None or layout is None or not halo.get("neighbors"):
        return COMBINED_MAP_UNAVAILABLE

    center_snapshot = observation["snapshot"]
    width = _as_int(center_snapshot.get("width"))
    height = _as_int(center_snapshot.get("height"))
    if (width is None or height is None
            or not 1 <= width <= OBSERVER_MAP_MAX_WIDTH
            or not 1 <= height <= OBSERVER_MAP_MAX_HEIGHT):
        raise ObserverRuntimeError("snapshot dimensions exceed the bounded map")
    _center_x, _center_y, radius = _hex_grid_geometry(width, height)
    expected_offsets = _hex_region_direction_offsets(radius)

    entries = {entry["regionId"]: entry["globalCellOrigin"] for entry in layout["regions"]}
    center_region = center_snapshot["regionId"]
    center_origin = entries[center_region]
    regions = [(center_region, None, center_snapshot)]
    for neighbor in halo["neighbors"]:
        regions.append((neighbor["regionId"], neighbor["direction"], neighbor["snapshot"]))

    terrain = {}
    structures = []
    agents = []
    for region_id, direction, snapshot in regions:
        if _as_int(snapshot.get("width")) != width or _as_int(snapshot.get("height")) != height:
            raise ObserverRuntimeError("halo map snapshots must share one rectangular extent")
        origin = entries[region_id]
        if direction is not None:
            actual = (origin["x"] - center_origin["x"], origin["y"] - center_origin["y"])
            if actual != expected_offsets[direction]:
                raise ObserverRuntimeError("halo map topology and global cell origins are inconsistent")

        layers = _validated_map_layers(snapshot)
        for (x, y), symbol in layers["tiles"].items():
            if not _is_active_hex_cell(width, height, x, y):
                continue
            global_position = (origin["x"] + x, origin["y"] + y)
            if global_position in terrain:
                raise ObserverRuntimeError("halo map active cells overlap in the shared cell lattice")
            terrain[global_position] = symbol
        for x, y, symbol in layers["structures"]:
            if not _is_active_hex_cell(width, height, x, y):
                raise ObserverRuntimeError("halo map structure is outside the active hex")
            structures.append((origin["x"] + x, origin["y"] + y, symbol))
        for x, y in layers["agents"]:
            if not _is_active_hex_cell(width, height, x, y):
                raise ObserverRuntimeError("halo map living agent is outside the active hex")
            agents.append((origin["x"] + x, origin["y"] + y, AGENT_SYMBOL if direction is None else "a"))

    markers = []
    for x, y, symbol in _topic_marker_positions(center_snapshot, topics):
        if _is_active_hex_cell(width, height, x, y):
            markers.append((center_origin["x"] + x, center_origin["y"] + y, symbol))

    all_x = (
        [x for x, _y in terrain]
        + [x for x, _y, _symbol in structures]
        + [x for x, _y, _symbol in agents]
        + [x for x, _y, _symbol in markers]
    )
    all_y = (
        [y for _x, y in terrain]
        + [y for _x, y, _symbol in structures]
        + [y for _x, y, _symbol in agents]
        + [y for _x, y, _symbol in markers]
    )
    if not all_x or not all_y:
        raise ObserverRuntimeError("halo map has no active terrain cells")
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    source_width = max_x - min_x + 1
    source_height = max_y - min_y + 1
    output_width = min(OBSERVER_MAP_MAX_WIDTH, source_width)
    output_height = min(OBSERVER_MAP_MAX_HEIGHT, source_height)

    def bucket_x(x):
        return (x - min_x) * output_width // source_width

    def bucket_y(y):
        return (y - min_y) * output_height // source_height

    terrain_counts = {}
    for (x, y), symbol in terrain.items():
        key = (bucket_x(x), bucket_y(y))
        counts = terrain_counts.setdefault(key, {})
        counts[symbol] = counts.get(symbol, 0) + 1
    structure_counts = {}
    for x, y, symbol in structures:
        key = (bucket_x(x), bucket_y(y))
        counts = structure_counts.setdefault(key, {})
        counts[symbol] = counts.get(symbol, 0) + 1
    agent_buckets = {}
    for x, y, symbol in agents:
        key = (bucket_x(x), bucket_y(y))
        if key not in agent_buckets or symbol == AGENT_SYMBOL:
            agent_buckets[key] = symbol
    marker_buckets = {}
    for x, y, symbol in markers:
        key = (bucket_x(x), bucket_y(y))
        marker_buckets[key] = min(symbol, marker_buckets.get(key, symbol))

    rows = []
    for y in range(output_height):
        row = []
        for x in range(output_width):
            key = (x, y)
            if key in terrain_counts:
                symbol = _majority_symbol(terrain_counts[key], "~.T^?")
            else:
                symbol = " "
            if key in structure_counts:
                symbol = _majority_symbol(structure_counts[key], "CSMW#")
            if key in agent_buckets:
                symbol = agent_buckets[key]
            if key in marker_buckets:
                symbol = marker_buckets[key]
            row.append(symbol)
        rows.append("".join(row).rstrip())
    return COMBINED_MAP_LEGEND + "\n" + "\n".join(rows)


def render_halo_world_map_visual(observation: dict, topics=()) -> dict | None:
    """Render the coarse combined map as structured layers for an image view."""

    halo = observation.get("halo")
    layout = observation.get("worldLayout")
    if halo is None or layout is None or not halo.get("neighbors"):
        return None

    center_snapshot = observation["snapshot"]
    width = _as_int(center_snapshot.get("width"))
    height = _as_int(center_snapshot.get("height"))
    if (width is None or height is None
            or not 1 <= width <= OBSERVER_MAP_MAX_WIDTH
            or not 1 <= height <= OBSERVER_MAP_MAX_HEIGHT):
        raise ObserverRuntimeError("snapshot dimensions exceed the bounded map")
    _center_x, _center_y, radius = _hex_grid_geometry(width, height)
    expected_offsets = _hex_region_direction_offsets(radius)

    entries = {entry["regionId"]: entry["globalCellOrigin"] for entry in layout["regions"]}
    center_region = center_snapshot["regionId"]
    center_origin = entries[center_region]
    regions = [(center_region, None, center_snapshot)]
    for neighbor in halo["neighbors"]:
        regions.append((neighbor["regionId"], neighbor["direction"], neighbor["snapshot"]))

    terrain = {}
    structures = []
    agents = []
    for region_id, direction, snapshot in regions:
        if _as_int(snapshot.get("width")) != width or _as_int(snapshot.get("height")) != height:
            raise ObserverRuntimeError("halo map snapshots must share one rectangular extent")
        origin = entries[region_id]
        if direction is not None:
            actual = (origin["x"] - center_origin["x"], origin["y"] - center_origin["y"])
            if actual != expected_offsets[direction]:
                raise ObserverRuntimeError("halo map topology and global cell origins are inconsistent")

        layers = _validated_map_layers(snapshot)
        for (x, y), symbol in layers["tiles"].items():
            if not _is_active_hex_cell(width, height, x, y):
                continue
            global_position = (origin["x"] + x, origin["y"] + y)
            if global_position in terrain:
                raise ObserverRuntimeError("halo map active cells overlap in the shared cell lattice")
            terrain[global_position] = symbol
        for x, y, symbol in layers["structures"]:
            if not _is_active_hex_cell(width, height, x, y):
                raise ObserverRuntimeError("halo map structure is outside the active hex")
            structures.append((origin["x"] + x, origin["y"] + y, symbol))
        for x, y in layers["agents"]:
            if not _is_active_hex_cell(width, height, x, y):
                raise ObserverRuntimeError("halo map living agent is outside the active hex")
            agents.append((origin["x"] + x, origin["y"] + y, AGENT_SYMBOL if direction is None else "a"))

    markers = []
    for x, y, symbol in _topic_marker_positions(center_snapshot, topics):
        if _is_active_hex_cell(width, height, x, y):
            markers.append((center_origin["x"] + x, center_origin["y"] + y, symbol))

    all_x = (
        [x for x, _y in terrain]
        + [x for x, _y, _symbol in structures]
        + [x for x, _y, _symbol in agents]
        + [x for x, _y, _symbol in markers]
    )
    all_y = (
        [y for _x, y in terrain]
        + [y for _x, y, _symbol in structures]
        + [y for _x, y, _symbol in agents]
        + [y for _x, y, _symbol in markers]
    )
    if not all_x or not all_y:
        raise ObserverRuntimeError("halo map has no active terrain cells")
    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    source_width = max_x - min_x + 1
    source_height = max_y - min_y + 1
    output_width = min(OBSERVER_MAP_MAX_WIDTH, source_width)
    output_height = min(OBSERVER_MAP_MAX_HEIGHT, source_height)

    def bucket_x(x):
        return (x - min_x) * output_width // source_width

    def bucket_y(y):
        return (y - min_y) * output_height // source_height

    terrain_counts = {}
    for (x, y), symbol in terrain.items():
        key = (bucket_x(x), bucket_y(y))
        counts = terrain_counts.setdefault(key, {})
        counts[symbol] = counts.get(symbol, 0) + 1
    structure_counts = {}
    for x, y, symbol in structures:
        key = (bucket_x(x), bucket_y(y))
        counts = structure_counts.setdefault(key, {})
        counts[symbol] = counts.get(symbol, 0) + 1
    agent_buckets = {}
    for x, y, symbol in agents:
        key = (bucket_x(x), bucket_y(y))
        if key not in agent_buckets or symbol == AGENT_SYMBOL:
            agent_buckets[key] = symbol
    marker_buckets = {}
    for x, y, symbol in markers:
        key = (bucket_x(x), bucket_y(y))
        marker_buckets[key] = min(symbol, marker_buckets.get(key, symbol))

    terrain_rows = []
    for y in range(output_height):
        row = []
        for x in range(output_width):
            key = (x, y)
            if key in terrain_counts:
                row.append(_majority_symbol(terrain_counts[key], "~.T^?"))
            else:
                row.append("?")
        terrain_rows.append("".join(row))
    return {
        "schemaVersion": 1,
        "width": output_width,
        "height": output_height,
        "terrain": terrain_rows,
        "structures": [
            [x, y, _majority_symbol(counts, "CSMW#")]
            for (x, y), counts in sorted(structure_counts.items())
        ],
        "agents": [
            [x, y, symbol]
            for (x, y), symbol in sorted(agent_buckets.items())
        ],
        "markers": [
            [x, y, symbol]
            for (x, y), symbol in sorted(marker_buckets.items())
        ],
    }


def review_predictions(previous_seeds, current: dict) -> tuple:
    """Resolve last observation's machine-readable watch items against current facts."""

    reviews = []
    living = set(current["livingAgentIds"])
    for seed in validate_prediction_seeds(previous_seeds):
        if seed["tick"] >= current["tick"]:
            continue
        kind = seed["kind"]
        if kind in ("births", "deaths"):
            ids = set(seed["agentIds"])
            total = len(ids)
            present = len(ids & living)
            if kind == "births":
                text = f"前回の新規{total}体のうち{present}体が現在も観測内。"
            else:
                absent = total - present
                text = (
                    f"前回消失{total}体のうち{present}体が再出現し、"
                    f"{absent}体は未観測のまま（死亡/移出は区別不能）。"
                )
            reviews.append({"kind": kind, "text": text})
        elif kind == "population":
            before = seed["populationLiving"]
            after = current["metrics"]["populationLiving"]
            delta = after - before
            reviews.append({
                "kind": kind,
                "text": f"人口は前回注目時の{before}体から{after}体（{delta:+d}）。",
            })
        elif kind == "event_followup":
            event_kind = seed["eventKind"]
            count = sum(
                1
                for event in current["events"]
                if event.get("kind") == event_kind
                and (_as_int(event.get("tick")) or 0) > seed["tick"]
            )
            reviews.append({
                "kind": kind,
                "text": f"{event_kind} の続報は観測イベント内で{count}件。",
            })
    return tuple(reviews)


def prediction_seeds(diff: dict, topics=()) -> tuple:
    """Create bounded machine-readable watch items for the next observation."""

    if not diff["hasDiffBasis"] or not has_changes(diff):
        return ()
    seeds = []
    if diff["births"] and len(diff["birthAgentIds"]) <= OBSERVER_PREDICTION_AGENT_CAP:
        seeds.append({
            "kind": "births",
            "tick": diff["tick"],
            "agentIds": list(diff["birthAgentIds"]),
        })
    if diff["deaths"] and len(diff["departedAgentIds"]) <= OBSERVER_PREDICTION_AGENT_CAP:
        seeds.append({
            "kind": "deaths",
            "tick": diff["tick"],
            "agentIds": list(diff["departedAgentIds"]),
        })
    if diff["populationDelta"]:
        seeds.append({
            "kind": "population",
            "tick": diff["tick"],
            "populationLiving": diff["populationLiving"],
        })
    shown = {topic["title"] for topic in topics}
    seen_event_kinds = set()
    for event in diff["unseenEvents"]:
        if event["message"] in shown or event["kind"] in seen_event_kinds:
            continue
        seen_event_kinds.add(event["kind"])
        seeds.append({
            "kind": "event_followup",
            "tick": diff["tick"],
            "eventKind": event["kind"],
        })
    return validate_prediction_seeds(seeds[:OBSERVER_PREDICTION_SEED_CAP])


def demographic_flow(
    snapshot: dict,
    *,
    previous_tick: int | None,
    current_tick: int,
    birth_agent_ids,
    departed_agent_ids,
    events,
) -> dict:
    """Classify window appearances/disappearances without changing population accounting.

    ``births`` / ``deaths`` in the diff remain exact set-difference counts so
    the population identity keeps holding.  This supplementary classification
    uses only authoritative evidence: a living newcomer's ``birthTick`` inside
    the window means a newborn, while an in-window upstream ``agent_died``
    event confirms that a departed resident died.  Missing evidence is not a
    migration proof, so the remainder stays explicitly unattributed.
    """

    empty = {
        "classificationPresent": False,
        "newborns": 0,
        "arrivals": 0,
        "confirmedDeaths": 0,
        "unattributedDepartures": 0,
        "deathCauses": {},
        "coveredEventIds": (),
    }
    if previous_tick is None:
        return empty

    agents = snapshot.get("agents", [])
    if not isinstance(agents, list):
        raise ObserverRuntimeError("snapshot agents must be a list")
    newborns = 0
    arrivals = 0
    for agent_id in birth_agent_ids:
        matches = [
            agent for agent in agents
            if isinstance(agent, dict) and agent.get("id") == agent_id
        ]
        if len(matches) != 1:
            raise ObserverRuntimeError("snapshot agents for window newcomers must be unique")
        agent = matches[0]
        birth_tick = agent.get("birthTick")
        if birth_tick is None:
            arrivals += 1
            continue
        birth_tick = _as_int(birth_tick)
        if birth_tick is None or birth_tick > current_tick:
            raise ObserverRuntimeError("snapshot newcomer birth tick is inconsistent with the window")
        if previous_tick < birth_tick <= current_tick:
            newborns += 1
        else:
            arrivals += 1

    death_events = {}
    for event in events:
        if not isinstance(event, dict) or event.get("kind") != "agent_died":
            continue
        event_tick = _as_int(event.get("tick"))
        if event_tick is None or event_tick < 0:
            raise ObserverRuntimeError("agent death event tick is invalid")
        if not previous_tick < event_tick <= current_tick:
            continue
        agent_id = event.get("agentId")
        if not isinstance(agent_id, str) or not agent_id:
            raise ObserverRuntimeError("agent death event must identify its agent")
        if agent_id in death_events:
            raise ObserverRuntimeError("agent death events must not duplicate an agent")
        event_id = event.get("id")
        if not isinstance(event_id, str) or not event_id:
            raise ObserverRuntimeError("agent death event must carry its event id")
        death_events[agent_id] = event

    confirmed_deaths = sum(1 for agent_id in departed_agent_ids if agent_id in death_events)
    covered_event_ids = tuple(sorted(
        death_events[agent_id]["id"] for agent_id in departed_agent_ids if agent_id in death_events
    ))
    death_cause_counts = {}
    for agent_id in departed_agent_ids:
        event = death_events.get(agent_id)
        if event is None:
            continue
        data = event.get("data")
        if data is None:
            cause = "unknown"
        else:
            if not isinstance(data, dict):
                raise ObserverRuntimeError("agent death event data is invalid")
            cause = data.get("cause", "unknown")
            if cause not in DEATH_CAUSE_LABELS:
                raise ObserverRuntimeError("agent death cause is invalid")
        death_cause_counts[cause] = death_cause_counts.get(cause, 0) + 1
    death_causes = {
        cause: death_cause_counts.get(cause, 0)
        for cause in DEATH_CAUSE_LABELS
        if death_cause_counts.get(cause, 0)
    }
    return {
        "classificationPresent": True,
        "newborns": newborns,
        "arrivals": arrivals,
        "confirmedDeaths": confirmed_deaths,
        "unattributedDepartures": len(departed_agent_ids) - confirmed_deaths,
        "deathCauses": death_causes,
        "coveredEventIds": covered_event_ids,
    }


def event_activity(events, *, previous_tick: int | None, current_tick: int) -> dict:
    """Count selected public interaction events inside the exact observation window.

    These are aggregate counts of the bounded public event tail, not raw messages
    or a claim that the tail necessarily contains every upstream event.  A strict
    previous/current tick boundary prevents overlap between successive windows.
    """

    empty = {"classificationPresent": False}
    empty.update({
        key: 0
        for key in (
            OBSERVER_ACTIVITY_HISTORY_KEYS
            + OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS
            + OBSERVER_TRADE_RESOURCE_HISTORY_KEYS
            + OBSERVER_RESOURCE_FLOW_HISTORY_KEYS
            + OBSERVER_CONSTRUCTION_HISTORY_KEYS
            + OBSERVER_MORTALITY_HISTORY_KEYS
            + OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS
            + OBSERVER_INTERVENTION_HISTORY_KEYS
        )
    })
    if previous_tick is None:
        return empty
    previous_tick = _as_int(previous_tick)
    current_tick = _as_int(current_tick)
    if previous_tick is None or current_tick is None or current_tick < previous_tick:
        raise ObserverRuntimeError("exchange activity observation window is invalid")

    counts = {key: 0 for key in OBSERVER_ACTIVITY_HISTORY_KEYS}
    topic_counts = {key: 0 for key in OBSERVER_CONVERSATION_TOPIC_COUNT_KEYS}
    trade_volumes = {key: 0 for key in OBSERVER_TRADE_RESOURCE_VOLUME_KEYS}
    flow_counts = {key: 0 for key in OBSERVER_RESOURCE_FLOW_EVENT_COUNT_KEYS}
    gathered_volumes = {key: 0 for key in OBSERVER_RESOURCE_FLOW_GATHERED_VOLUME_KEYS}
    depleted_counts = {key: 0 for key in OBSERVER_RESOURCE_FLOW_DEPLETED_COUNT_KEYS}
    deposited_volumes = {key: 0 for key in OBSERVER_RESOURCE_FLOW_DEPOSITED_VOLUME_KEYS}
    construction_counts = {key: 0 for key in OBSERVER_CONSTRUCTION_EVENT_COUNT_KEYS}
    construction_started_types = {key: 0 for key in OBSERVER_CONSTRUCTION_STARTED_TYPE_KEYS}
    construction_completed_types = {key: 0 for key in OBSERVER_CONSTRUCTION_COMPLETED_TYPE_KEYS}
    construction_started_classified = 0
    construction_completed_classified = 0
    mortality_count = 0
    mortality_cause_counts = {key: 0 for key in OBSERVER_MORTALITY_CAUSE_KEYS}
    mortality_stage_counts = {key: 0 for key in OBSERVER_MORTALITY_LIFE_STAGE_KEYS}
    mortality_cause_classified = 0
    mortality_stage_classified = 0
    pregnancy_loss_count = 0
    autonomy_changed_count = 0
    autonomy_changed_classified = 0
    autonomy_enabled_count = 0
    autonomy_disabled_count = 0
    goal_changed_count = 0
    pregnancy_loss_outcome_counts = {key: 0 for key in OBSERVER_PREGNANCY_LOSS_OUTCOME_KEYS}
    pregnancy_loss_cause_counts = {key: 0 for key in OBSERVER_PREGNANCY_LOSS_CAUSE_KEYS}
    pregnancy_loss_outcome_classified = 0
    pregnancy_loss_cause_classified = 0
    topic_classified = 0
    trade_classified = 0
    gathered_classified = 0
    depleted_classified = 0
    deposited_classified = 0
    kind_to_key = {kind: key for key, kind in OBSERVER_ACTIVITY_EVENT_KINDS.items()}
    flow_kind_to_key = {kind: key for key, kind in OBSERVER_RESOURCE_FLOW_EVENT_KINDS.items()}
    construction_kind_to_key = {kind: key for key, kind in OBSERVER_CONSTRUCTION_EVENT_KINDS.items()}
    topic_to_key = {topic: key for key, topic in OBSERVER_CONVERSATION_TOPIC_EVENT_TYPES.items()}

    def trade_amounts(value, owner):
        if not isinstance(value, dict) or set(value) != set(OBSERVER_RESOURCE_KINDS):
            raise ObserverRuntimeError(f"trade event {owner} resources are invalid")
        result = {}
        for kind in OBSERVER_RESOURCE_KINDS:
            amount = _as_int(value.get(kind))
            if amount is None or not 0 <= amount <= OBSERVER_AGENT_CAPACITY_MAX:
                raise ObserverRuntimeError(f"trade event {owner} resource amount is invalid")
            result[kind] = amount
        return result
    def flow_resource_kind(value, owner):
        if value not in OBSERVER_RESOURCE_KINDS:
            raise ObserverRuntimeError(f"resource flow event {owner} resource kind is invalid")
        return value

    def flow_amount(value, owner, *, positive=False):
        amount = _as_int(value)
        minimum = 1 if positive else 0
        if amount is None or not minimum <= amount <= OBSERVER_AGENT_CAPACITY_MAX:
            raise ObserverRuntimeError(f"resource flow event {owner} amount is invalid")
        return amount

    def construction_structure_type(value, owner):
        if value not in OBSERVER_STRUCTURE_TYPES:
            raise ObserverRuntimeError(f"construction event {owner} structure type is invalid")
        return value

    for event in events:
        if not isinstance(event, dict):
            raise ObserverRuntimeError("exchange activity events must be objects")
        event_tick = _as_int(event.get("tick"))
        key = kind_to_key.get(event.get("kind"))
        flow_key = flow_kind_to_key.get(event.get("kind"))
        construction_key = construction_kind_to_key.get(event.get("kind"))
        is_mortality = event.get("kind") == "agent_died"
        is_pregnancy_loss = event.get("kind") == "pregnancy_lost"
        is_autonomy_change = event.get("kind") == "autonomy_changed"
        is_goal_change = event.get("kind") == "goal_changed"
        if (key is None and flow_key is None and construction_key is None
                and not is_mortality and not is_pregnancy_loss
                and not is_autonomy_change and not is_goal_change):
            continue
        if event_tick is None or event_tick < 0:
            raise ObserverRuntimeError("exchange activity event tick is invalid")
        if not previous_tick < event_tick <= current_tick:
            continue
        if flow_key is not None:
            flow_counts[flow_key] += 1
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("resource flow event data is invalid")
            if flow_key == "resourceGatheredEvents":
                kind = flow_resource_kind(data.get("resource"), "gathered")
                amount = flow_amount(data.get("amount"), "gathered", positive=True)
                gathered_volumes[f"resourceGathered{kind.capitalize()}"] += amount
                gathered_classified += 1
            elif flow_key == "resourceDepletedEvents":
                kind = flow_resource_kind(data.get("resource"), "depleted")
                depleted_counts[f"resourceDepleted{kind.capitalize()}"] += 1
                depleted_classified += 1
            elif flow_key == "resourcesDepositedEvents":
                deposited = data.get("deposited")
                if not isinstance(deposited, dict) or set(deposited) != set(OBSERVER_RESOURCE_KINDS):
                    raise ObserverRuntimeError("resource flow event deposited resources are invalid")
                total = 0
                for kind in OBSERVER_RESOURCE_KINDS:
                    amount = flow_amount(deposited.get(kind), "deposited")
                    deposited_volumes[f"resourcesDeposited{kind.capitalize()}"] += amount
                    total += amount
                if total == 0 or total > OBSERVER_AGENT_CAPACITY_MAX:
                    raise ObserverRuntimeError("resource flow event deposited total is invalid")
                deposited_classified += 1
            continue
        if construction_key is not None:
            construction_counts[construction_key] += 1
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("construction event data is invalid")
            if construction_key == "constructionProgressEvents":
                progress = _as_int(data.get("progress"))
                if progress is None or not 0 <= progress <= OBSERVER_CONSTRUCTION_PROGRESS_MAX:
                    raise ObserverRuntimeError("construction event progress is invalid")
                continue
            structure_type = construction_structure_type(data.get("structureType"), construction_key)
            suffix = structure_type.capitalize()
            if construction_key == "constructionStartedEvents":
                construction_started_types[f"constructionStarted{suffix}Events"] += 1
                construction_started_classified += 1
            else:
                construction_completed_types[f"constructionCompleted{suffix}Events"] += 1
                construction_completed_classified += 1
            continue
        if is_mortality:
            mortality_count += 1
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("agent death event data is invalid")
            cause = data.get("cause")
            if cause is not None:
                if cause not in OBSERVER_MORTALITY_DEATH_CAUSES:
                    raise ObserverRuntimeError("agent death event cause is invalid")
                mortality_cause_counts[OBSERVER_MORTALITY_CAUSE_KEY_BY_CAUSE[cause]] += 1
                mortality_cause_classified += 1
            life_stage = data.get("lifeStage")
            if life_stage is not None:
                if life_stage not in OBSERVER_LIFE_STAGES:
                    raise ObserverRuntimeError("agent death event life stage is invalid")
                mortality_stage_counts[f"agentDied{life_stage.capitalize()}Events"] += 1
                mortality_stage_classified += 1
            continue
        if is_autonomy_change:
            autonomy_changed_count += 1
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
                raise ObserverRuntimeError("autonomy change event data is invalid")
            autonomy_changed_classified += 1
            if data["enabled"]:
                autonomy_enabled_count += 1
            else:
                autonomy_disabled_count += 1
            continue
        if is_goal_change:
            goal_changed_count += 1
            continue
        if is_pregnancy_loss:
            pregnancy_loss_count += 1
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("pregnancy loss event data is invalid")
            outcome = data.get("outcome")
            if outcome is not None:
                if outcome not in OBSERVER_PREGNANCY_LOSS_OUTCOMES:
                    raise ObserverRuntimeError("pregnancy loss event outcome is invalid")
                pregnancy_loss_outcome_counts[OBSERVER_PREGNANCY_LOSS_OUTCOME_KEY_BY_OUTCOME[outcome]] += 1
                pregnancy_loss_outcome_classified += 1
            cause = data.get("parentDeathCause")
            if cause is not None:
                if cause not in OBSERVER_MORTALITY_DEATH_CAUSES:
                    raise ObserverRuntimeError("pregnancy loss parent death cause is invalid")
                pregnancy_loss_cause_counts[OBSERVER_PREGNANCY_LOSS_CAUSE_KEY_BY_CAUSE[cause]] += 1
                pregnancy_loss_cause_classified += 1
            continue
        counts[key] += 1
        if key == "agentConversationEvents":
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("conversation event data is invalid")
            topic_key = topic_to_key.get(data.get("topic"))
            if topic_key is None:
                raise ObserverRuntimeError("conversation event topic is invalid")
            topic_counts[topic_key] += 1
            topic_classified += 1
        elif key == "tradeCompletedEvents":
            data = event.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                raise ObserverRuntimeError("trade event data is invalid")
            offer = trade_amounts(data.get("offer"), "offer")
            request = trade_amounts(data.get("request"), "request")
            for kind in OBSERVER_RESOURCE_KINDS:
                suffix = kind.capitalize()
                trade_volumes[f"tradeOffer{suffix}"] += offer[kind]
                trade_volumes[f"tradeRequest{suffix}"] += request[kind]
            trade_classified += 1
    result = {"classificationPresent": True}
    result.update(counts)
    result["conversationTopicClassifiedEvents"] = topic_classified
    result.update(topic_counts)
    result["tradeResourceClassifiedEvents"] = trade_classified
    result.update(trade_volumes)
    result.update(flow_counts)
    result["resourceGatheredClassifiedEvents"] = gathered_classified
    result.update(gathered_volumes)
    result["resourceDepletedClassifiedEvents"] = depleted_classified
    result.update(depleted_counts)
    result["resourcesDepositedClassifiedEvents"] = deposited_classified
    result.update(deposited_volumes)
    result.update(construction_counts)
    result["constructionStartedClassifiedEvents"] = construction_started_classified
    result.update(construction_started_types)
    result["constructionCompletedClassifiedEvents"] = construction_completed_classified
    result.update(construction_completed_types)
    result["agentDiedEvents"] = mortality_count
    result["agentDiedCauseClassifiedEvents"] = mortality_cause_classified
    result.update(mortality_cause_counts)
    result["agentDiedLifeStageClassifiedEvents"] = mortality_stage_classified
    result.update(mortality_stage_counts)
    result["pregnancyLostEvents"] = pregnancy_loss_count
    result["pregnancyLostOutcomeClassifiedEvents"] = pregnancy_loss_outcome_classified
    result.update(pregnancy_loss_outcome_counts)
    result["pregnancyLostDeathCauseClassifiedEvents"] = pregnancy_loss_cause_classified
    result.update(pregnancy_loss_cause_counts)
    result["autonomyChangedEvents"] = autonomy_changed_count
    result["autonomyChangedClassifiedEvents"] = autonomy_changed_classified
    result["autonomyEnabledEvents"] = autonomy_enabled_count
    result["autonomyDisabledEvents"] = autonomy_disabled_count
    result["goalChangedEvents"] = goal_changed_count
    return result


def diff_observation(
    observation: dict,
    previous: dict | None = None,
    seen_event_ids=(),
) -> dict:
    """Window diff against the previous stored record.

    ``births`` / ``deaths`` are window increments from the agent-id set
    difference (migration included).  They are ``None`` when no complete
    previous id set exists, which the caller must surface instead of guessing.
    """

    current = normalize_observation(observation)
    seen = set(seen_event_ids)
    unseen = tuple(event for event in current["events"] if event["id"] not in seen)

    basis = previous is not None
    metrics_history = ()
    halo_population_history = ()
    journal = ()
    chronicle = ()
    focus_tracks = ()
    focus_family_tracks = ()
    if basis:
        validate_previous(previous, current["regionId"])
        focus_tracks = validate_focus_agent_tracks(previous.get("focusAgentTracks"))
        focus_family_tracks = validate_focus_family_tracks(previous.get("focusFamilyTracks"))
        metrics_history = validate_metrics_history(previous.get("metricsHistory"))
        if not metrics_history:
            metrics_history = _seed_metrics_history(previous)
        halo_population_history = validate_halo_population_history(previous.get("haloPopulationHistory"))
        if not halo_population_history:
            halo_population_history = _seed_halo_population_history(previous)
        journal = validate_journal(previous.get("journal"))
        if not journal:
            journal = _seed_journal(previous)
        chronicle = validate_chronicle(previous.get("chronicle"))
        if metrics_history and current["tick"] < metrics_history[-1]["tick"]:
            raise ObserverRuntimeError("observation tick regressed across the metrics history")
        if journal and current["tick"] < journal[-1]["tick"]:
            raise ObserverRuntimeError("observation tick regressed across the journal")
        if chronicle and current["tick"] < chronicle[-1]["lastTick"]:
            raise ObserverRuntimeError("observation tick regressed across the chronicle")

    if basis:
        previous_living = set(previous["livingAgentIds"])
        current_living = set(current["livingAgentIds"])
        birth_agent_ids = tuple(sorted(current_living - previous_living))
        departed_agent_ids = tuple(sorted(previous_living - current_living))
        births = len(birth_agent_ids)
        deaths = len(departed_agent_ids)
        previous_tick = _as_int(previous.get("tick"))
        population_delta = current["metrics"]["populationLiving"] - _as_int(
            previous["metrics"].get("populationLiving")
        )
        faction_delta_rows = faction_deltas(previous["metrics"], current["metrics"])
        prediction_reviews = review_predictions(previous.get("predictionSeeds"), current)
        previous_halo_ids = (
            validate_halo_agent_ids(previous["haloAgentIds"])
            if "haloAgentIds" in previous else ()
        )
        cross_region = cross_region_flow(
            previous_living,
            current_living,
            previous_halo_ids,
            current["haloAgentIds"],
        )
        halo_deltas = halo_population_deltas(previous["metrics"], current["metrics"])
        role_delta = role_deltas(previous["metrics"], current["metrics"])
        structure_delta = structure_deltas(previous["metrics"], current["metrics"])
        resource_delta = resource_deltas(previous["metrics"], current["metrics"])
        vitals_delta = vitals_deltas(
            previous["metrics"], current["metrics"],
            same_living_agents=previous_living == current_living,
        )
        flow = demographic_flow(
            observation["snapshot"],
            previous_tick=previous_tick,
            current_tick=current["tick"],
            birth_agent_ids=birth_agent_ids,
            departed_agent_ids=departed_agent_ids,
            events=current["events"],
        )
        activity = event_activity(
            current["events"],
            previous_tick=previous_tick,
            current_tick=current["tick"],
        )
    else:
        birth_agent_ids = ()
        departed_agent_ids = ()
        births = None
        deaths = None
        previous_tick = None
        population_delta = None
        faction_delta_rows = ()
        prediction_reviews = ()
        cross_region = {
            "classificationPresent": False,
            "arrivals": 0,
            "departures": 0,
            "regions": (),
        }
        halo_deltas = {"classificationPresent": False, "totalDelta": 0, "regions": ()}
        role_delta = {"classificationPresent": False, "rows": ()}
        structure_delta = {"classificationPresent": False, "activeDelta": 0, "buildingDelta": 0, "rows": ()}
        resource_delta = {
            "classificationPresent": False,
            "energyZeroBefore": 0,
            "energyZeroAfter": 0,
            "energyZeroDelta": 0,
        }
        vitals_delta = vitals_deltas(None, None, same_living_agents=False)
        flow = demographic_flow(
            observation["snapshot"],
            previous_tick=None,
            current_tick=current["tick"],
            birth_agent_ids=(),
            departed_agent_ids=(),
            events=(),
        )
        activity = event_activity((), previous_tick=None, current_tick=current["tick"])

    return {
        "tick": current["tick"],
        "previousTick": previous_tick,
        "regionId": current["regionId"],
        "populationLiving": current["metrics"]["populationLiving"],
        "populationDelta": population_delta,
        "factionDeltas": faction_delta_rows,
        "births": births,
        "deaths": deaths,
        "birthAgentIds": birth_agent_ids,
        "departedAgentIds": departed_agent_ids,
        "demographicFlow": flow,
        "crossRegionFlow": cross_region,
        "haloPopulationDeltas": halo_deltas,
        "roleDeltas": role_delta,
        "structureDeltas": structure_delta,
        "resourceDeltas": resource_delta,
        "vitalsDeltas": vitals_delta,
        "eventActivity": activity,
        "predictionReviews": prediction_reviews,
        "hasDiffBasis": basis,
        "metricsHistory": metrics_history,
        "haloPopulationHistory": halo_population_history,
        "journal": journal,
        "chronicle": chronicle,
        "focusAgentTracks": focus_tracks,
        "focusFamilyTracks": focus_family_tracks,
        "unseenEvents": unseen,
        "seenEventIds": tuple(seen_event_ids),
    }


def _topic_sort_key(topic: dict):
    return (-topic["score"], topic["tick"], topic["eventId"] or "")


def _death_cause_text(flow: dict) -> str:
    causes = flow.get("deathCauses") if isinstance(flow.get("deathCauses"), dict) else {}
    cause_parts = [
        f"{DEATH_CAUSE_LABELS[cause]}{causes[cause]}"
        for cause in DEATH_CAUSE_LABELS
        if cause in causes
    ]
    return f"（{'・'.join(cause_parts)}）" if cause_parts else ""


def _permille_percent_text(value: int) -> str:
    return f"{value // 10}.{value % 10}%"


def _demographic_flow_texts(diff: dict) -> tuple[str, str, bool]:
    flow = diff.get("demographicFlow")
    if not isinstance(flow, dict) or flow.get("classificationPresent") is not True:
        return "出生または移住", "死亡または移住", False
    arrivals_text = f"出生{flow['newborns']}・流入{flow['arrivals']}"
    cause_text = _death_cause_text(flow)
    departures_text = (
        f"死亡確認{flow['confirmedDeaths']}{cause_text}・"
        f"原因不明{flow['unattributedDepartures']}"
    )
    return arrivals_text, departures_text, True


def select_topics(diff: dict, limit: int = OBSERVER_TOPIC_COUNT) -> tuple:
    """Deterministic importance ranking: score desc, tick asc, eventId asc."""

    if limit < 0 or limit > OBSERVER_TOPIC_COUNT:
        raise ObserverRuntimeError("topic limit must stay within the corner bound")
    tick = diff["tick"] if _as_int(diff["tick"]) is not None else 0
    candidates = []
    arrivals_text, departures_text, flow_classified = _demographic_flow_texts(diff)
    if flow_classified:
        births_title = f"観測窓で{diff['births']}体出現（{arrivals_text}）"
        deaths_title = f"観測窓で{diff['deaths']}体消失（{departures_text}）"
    else:
        births_title = f"観測窓で新たに {diff['births']} 体が現れた（{arrivals_text}）"
        deaths_title = f"観測窓で {diff['deaths']} 体が観測から消えた（{departures_text}）"

    if diff["births"]:
        candidates.append(
            {
                "kind": "births",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["births"],
                "tick": tick,
                "title": births_title,
            }
        )
    if diff["deaths"]:
        candidates.append(
            {
                "kind": "deaths",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["deaths"],
                "tick": tick,
                "title": deaths_title,
            }
        )
    for faction in newsworthy_faction_deltas(diff.get("factionDeltas", ())):
        kind = "faction_growth" if faction["populationDelta"] > 0 else "faction_decline"
        candidates.append(
            {
                "kind": kind,
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS[kind],
                "tick": tick,
                "title": (
                    f"観測内の勢力{faction['name']}の人口が"
                    f"{faction['populationBefore']}→{faction['populationAfter']}"
                    f"（{faction['populationDelta']:+d}）"
                ),
            }
        )
    halo_deltas = diff.get("haloPopulationDeltas")
    if (isinstance(halo_deltas, dict)
            and halo_deltas.get("classificationPresent") is True
            and halo_deltas.get("regions")):
        direction_order = {direction: index for index, direction in enumerate(OBSERVER_HALO_DIRECTIONS)}
        rows = sorted(
            halo_deltas["regions"],
            key=lambda row: (
                -abs(row["populationDelta"]),
                direction_order.get(row["direction"], len(direction_order)),
                row["regionId"],
            ),
        )
        parts = [
            f"{OBSERVER_HALO_DIRECTION_TOPIC_LABELS.get(row['direction'], row['direction'])}"
            f"{row['populationDelta']:+d}（{row['populationBefore']}→{row['populationAfter']}）"
            for row in rows[:2]
        ]
        if len(rows) > 2:
            parts.append(f"他{len(rows) - 2}地域")
        candidates.append(
            {
                "kind": "halo_population_shift",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["halo_population_shift"],
                "tick": tick,
                "title": "周辺リージョン人口に観測間変化: " + "・".join(parts),
            }
        )
    cross_region = diff.get("crossRegionFlow")
    if (isinstance(cross_region, dict)
            and cross_region.get("classificationPresent") is True
            and (cross_region.get("arrivals", 0) > 0 or cross_region.get("departures", 0) > 0)):
        candidates.append(
            {
                "kind": "cross_region_migration",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["cross_region_migration"],
                "tick": tick,
                "title": (
                    "隣接地域との個体集合一致から、"
                    f"流入{cross_region['arrivals']}・流出{cross_region['departures']}の移住が示唆される"
                ),
            }
        )
    role_delta = diff.get("roleDeltas")
    if (isinstance(role_delta, dict)
            and role_delta.get("classificationPresent") is True
            and role_delta.get("rows")):
        rows = list(role_delta["rows"])
        parts = [
            (
                f"{row['role']} {_permille_percent_text(row['beforeSharePermille'])}"
                f"→{_permille_percent_text(row['afterSharePermille'])}"
                f"（{row['before']}→{row['after']}体）"
            )
            for row in rows[:2]
        ]
        if len(rows) > 2:
            parts.append(f"他{len(rows) - 2}役割")
        candidates.append({
            "kind": "role_shift",
            "eventId": None,
            "score": DERIVED_TOPIC_WEIGHTS["role_shift"],
            "tick": tick,
            "title": "役割構成比が変化: " + "・".join(parts),
        })
    structure_delta = diff.get("structureDeltas")
    construction_event_visible = any(
        event.get("kind") in {"construction_started", "construction_completed"}
        for event in diff.get("unseenEvents", ())
    )
    if (isinstance(structure_delta, dict)
            and structure_delta.get("classificationPresent") is True
            and structure_delta.get("rows")
            and not construction_event_visible):
        rows = list(structure_delta["rows"])
        status_labels = {"active": "稼働", "building": "建設中"}
        parts = [
            (
                f"{row['type']}{status_labels[row['status']]}"
                f"{row['before']}→{row['after']}（{row['delta']:+d}）"
            )
            for row in rows[:3]
        ]
        if len(rows) > 3:
            parts.append(f"他{len(rows) - 3}種別")
        candidates.append({
            "kind": "structure_shift",
            "eventId": None,
            "score": DERIVED_TOPIC_WEIGHTS["structure_shift"],
            "tick": tick,
            "title": "構造物censusが変化: " + "・".join(parts),
        })
    if diff["populationDelta"]:
        sign = "増加" if diff["populationDelta"] > 0 else "減少"
        candidates.append(
            {
                "kind": "population_delta",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["population_delta"],
                "tick": tick,
                "title": (
                    f"{diff['regionId']} の人口が前回比 "
                    f"{abs(diff['populationDelta'])} 体{sign}"
                ),
            }
        )
    covered_event_ids = set(_covered_event_ids(diff))
    resource_delta = diff.get("resourceDeltas")
    if isinstance(resource_delta, dict) and resource_delta.get("classificationPresent") is True:
        before = resource_delta["energyZeroBefore"]
        after = resource_delta["energyZeroAfter"]
        delta = resource_delta["energyZeroDelta"]
        if delta > 0:
            if before == 0:
                title = f"エネルギー0の個体が新たに観測された（0→{after}体）"
                score = DERIVED_TOPIC_WEIGHTS["resource_pressure"]
            else:
                title = f"エネルギー0の個体が増加（{before}→{after}体）"
                score = DERIVED_TOPIC_WEIGHTS["resource_pressure"] - 4
            candidates.append({
                "kind": "resource_pressure",
                "eventId": None,
                "score": score,
                "tick": tick,
                "title": title,
            })
        elif before > 0 and after == 0:
            candidates.append({
                "kind": "resource_pressure",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["resource_pressure"] - 13,
                "tick": tick,
                "title": f"エネルギー0の個体が観測上いなくなった（{before}→0体）",
            })

    vitals_delta = diff.get("vitalsDeltas")
    if isinstance(vitals_delta, dict) and vitals_delta.get("classificationPresent") is True:
        total_before = vitals_delta["hpTotalBefore"]
        total_after = vitals_delta["hpTotalAfter"]
        under_before = vitals_delta["hpUnder20Before"]
        under_after = vitals_delta["hpUnder20After"]
        total_delta = vitals_delta["hpTotalDelta"]
        under_delta = vitals_delta["hpUnder20Delta"]
        if total_delta < 0 or under_delta > 0:
            title = (
                "同じ居住者集合のHP総量が低下"
                if total_delta < 0
                else "同じ居住者集合でHP20未満の個体数が増加"
            )
            candidates.append({
                "kind": "health_pressure",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["health_pressure"],
                "tick": tick,
                "title": (
                    f"{title}"
                    f"（HP総量{total_before}→{total_after}、HP20未満{under_before}→{under_after}体）"
                ),
            })
        elif total_delta > 0:
            candidates.append({
                "kind": "health_pressure",
                "eventId": None,
                "score": DERIVED_TOPIC_WEIGHTS["health_pressure"] - 14,
                "tick": tick,
                "title": (
                    "同じ居住者集合のHP総量が上昇"
                    f"（{total_before}→{total_after}、HP20未満{under_before}→{under_after}体）"
                ),
            })

    for event in diff["unseenEvents"]:
        kind = event["kind"]
        # Confirmed resident deaths are already represented by the aggregate
        # deaths topic.  Keep unmatched/transient death events visible because
        # they may be the only evidence of a life that began and ended inside
        # the observation window.
        if kind == "agent_died" and event.get("id") in covered_event_ids:
            continue
        candidates.append(
            {
                "kind": kind,
                "eventId": event["id"],
                "score": EVENT_KIND_WEIGHTS.get(kind, DEFAULT_EVENT_WEIGHT),
                "tick": _as_int(event.get("tick")) or 0,
                "title": event["message"],
            }
        )

    candidates.sort(key=_topic_sort_key)
    return tuple(candidates[:limit])


def _covered_event_ids(diff: dict) -> tuple:
    flow = diff.get("demographicFlow")
    if not isinstance(flow, dict):
        return ()
    event_ids = flow.get("coveredEventIds")
    if not isinstance(event_ids, (list, tuple)):
        return ()
    return tuple(event_id for event_id in event_ids if isinstance(event_id, str) and event_id)


def update_seen_event_ids(
    seen_event_ids, topics, cap: int = OBSERVER_SEEN_EVENT_CAP, covered_event_ids=()
) -> tuple:
    """Add event ids introduced or deterministically covered this run."""

    if cap <= 0:
        raise ObserverRuntimeError("seen event cap must be positive")
    ordered = [event_id for event_id in seen_event_ids if isinstance(event_id, str) and event_id]
    for event_id in covered_event_ids:
        if isinstance(event_id, str) and event_id and event_id not in ordered:
            ordered.append(event_id)
    for topic in topics:
        event_id = topic.get("eventId")
        if isinstance(event_id, str) and event_id and event_id not in ordered:
            ordered.append(event_id)
    return tuple(ordered[-cap:])


def topic_seeds(topics) -> tuple:
    return tuple(
        {
            "eventId": topic["eventId"],
            "kind": topic["kind"],
            "title": topic["title"],
            "firstSeenTick": topic["tick"],
        }
        for topic in topics
        if topic.get("eventId")
    )


def has_changes(diff: dict) -> bool:
    if diff["births"] or diff["deaths"] or diff["populationDelta"]:
        return True
    resource_delta = diff.get("resourceDeltas")
    if (isinstance(resource_delta, dict)
            and resource_delta.get("classificationPresent") is True
            and resource_delta.get("energyZeroDelta")):
        return True
    vitals_delta = diff.get("vitalsDeltas")
    if (isinstance(vitals_delta, dict)
            and vitals_delta.get("classificationPresent") is True
            and (vitals_delta.get("hpTotalDelta") or vitals_delta.get("hpUnder20Delta"))):
        return True
    role_delta = diff.get("roleDeltas")
    if (isinstance(role_delta, dict)
            and role_delta.get("classificationPresent") is True
            and role_delta.get("rows")):
        return True
    structure_delta = diff.get("structureDeltas")
    if (isinstance(structure_delta, dict)
            and structure_delta.get("classificationPresent") is True
            and structure_delta.get("rows")):
        return True
    activity = diff.get("eventActivity")
    if (isinstance(activity, dict)
            and activity.get("classificationPresent") is True
            and any(activity.get(key, 0) for key in OBSERVER_ACTIVITY_HISTORY_KEYS)):
        return True
    return bool(newsworthy_faction_deltas(diff.get("factionDeltas"))) or bool(diff["unseenEvents"])


def next_focus(diff: dict, topics=()) -> tuple:
    """1-3 concrete things to watch next time (0 when nothing changed)."""

    if not has_changes(diff):
        return ()
    focus = []
    if diff["births"]:
        focus.append("出生・移入した個体が定着するか")
    if diff["deaths"]:
        focus.append("消えた個体が死亡か移住かの切り分け")
    for faction in newsworthy_faction_deltas(diff.get("factionDeltas", ())):
        focus.append(f"勢力{faction['name']}の人口推移")
    if diff["populationDelta"]:
        focus.append(f"{diff['regionId']} の人口推移")
    resource_delta = diff.get("resourceDeltas")
    if isinstance(resource_delta, dict) and resource_delta.get("classificationPresent") is True:
        if resource_delta.get("energyZeroDelta", 0) > 0:
            focus.append("エネルギー0の個体数が続くか")
        elif resource_delta.get("energyZeroBefore", 0) > 0 and resource_delta.get("energyZeroAfter") == 0:
            focus.append("エネルギー0の個体が再び現れるか")
    vitals_delta = diff.get("vitalsDeltas")
    if isinstance(vitals_delta, dict) and vitals_delta.get("classificationPresent") is True:
        if vitals_delta.get("hpTotalDelta", 0) < 0 or vitals_delta.get("hpUnder20Delta", 0) > 0:
            focus.append("同じ居住者のHP低下が続くか")
        elif vitals_delta.get("hpTotalDelta", 0) > 0:
            focus.append("同じ居住者のHP上昇が続くか")
    role_delta = diff.get("roleDeltas")
    if (isinstance(role_delta, dict)
            and role_delta.get("classificationPresent") is True
            and role_delta.get("rows")):
        focus.append("役割構成比の変化が定着するか")
    structure_delta = diff.get("structureDeltas")
    if (isinstance(structure_delta, dict)
            and structure_delta.get("classificationPresent") is True
            and structure_delta.get("rows")):
        focus.append("構造物の増設・完成が続くか")
    activity = diff.get("eventActivity")
    if (isinstance(activity, dict) and activity.get("classificationPresent") is True
            and any(activity.get(key, 0) for key in OBSERVER_ACTIVITY_HISTORY_KEYS)):
        focus.append("会話・交易イベントが継続するか")
    shown = {topic["title"] for topic in topics}
    for event in diff["unseenEvents"]:
        if event["message"] in shown:
            continue
        focus.append(f"{event['kind']} の続報")
    return tuple(focus[:OBSERVER_TOPIC_COUNT])


def build_diary_draft(observation: dict, diff: dict, topics=(), focus=()) -> dict:
    """The structured diary draft a later (separate) LLM step would narrate."""

    current = normalize_observation(observation)
    lines = []
    if diff["hasDiffBasis"]:
        lines.append(
            f"tick {diff['previousTick']} から {diff['tick']} までの観測窓の差分。"
        )
        lines.append(
            f"人口は {diff['populationLiving']} 体（前回比 {diff['populationDelta']:+d}）、"
            f"新規 {diff['births']} 体 / 消失 {diff['deaths']} 体。"
        )
        flow = diff.get("demographicFlow")
        if isinstance(flow, dict) and flow.get("classificationPresent") is True:
            lines.append(
                f"内訳は出生{flow['newborns']}・流入{flow['arrivals']} / "
                f"死亡確認{flow['confirmedDeaths']}{_death_cause_text(flow)}・"
                f"流出または未観測死亡{flow['unattributedDepartures']}。"
            )
    else:
        lines.append(
            f"tick {diff['tick']} の初回観測。前回の完全な living agent id 集合が無いため、"
            "出生・死亡の窓増分は計算不能。"
        )
    if topics:
        lines.extend(f"・{topic['title']}" for topic in topics)
    else:
        lines.append("・今回は紹介すべき変化なし。")

    world_map_visual = render_world_map_visual(observation["snapshot"], topics)
    halo_map_visual = render_halo_world_map_visual(observation, topics)
    metrics = current["metrics"]
    structures = metrics.get("structures") if isinstance(metrics.get("structures"), dict) else {}
    observed_structures = structures.get("observedStructures", 0)
    world_map_narration = (
        f"{current['regionId']} の簡易地図です。tick {current['tick']}、"
        f"生存個体 {metrics.get('populationLiving', 0)} 体、"
        f"構造物 {observed_structures} 件。数字は今回の注目イベントの位置です。"
    )
    if halo_map_visual is None:
        halo_map_narration = COMBINED_MAP_UNAVAILABLE
    else:
        halo = metrics.get("halo") if isinstance(metrics.get("halo"), dict) else {}
        halo_regions = halo.get("regions") if isinstance(halo.get("regions"), list) else []
        halo_map_narration = (
            f"周辺を含む合成地図です。中心 {current['regionId']} と周辺{len(halo_regions)}地域を表示しています。"
            "A は中心、a は周辺の生存個体、数字は中心の注目イベント位置です。"
        )

    return {
        "corner": CORNER_ID,
        "isSynthetic": is_synthetic(observation),
        "source": observation["source"],
        "scenario": observation["scenario"],
        "regionId": current["regionId"],
        "tick": current["tick"],
        "metrics": current["metrics"],
        "previousTick": diff["previousTick"],
        "populationDelta": diff["populationDelta"],
        "births": diff["births"],
        "deaths": diff["deaths"],
        "eventActivity": dict(diff.get("eventActivity") or {}),
        "metricsHistory": [dict(entry) for entry in diff.get("metricsHistory", ())],
        "haloPopulationHistory": [
            {"regionId": entry["regionId"], "direction": entry["direction"], "points": [dict(point) for point in entry["points"]]}
            for entry in diff.get("haloPopulationHistory", ())
        ],
        "predictionReviews": [dict(review) for review in diff.get("predictionReviews", ())],
        "haloPopulationDeltas": [dict(row) for row in diff.get("haloPopulationDeltas", {}).get("regions", ())],
        "worldMap": render_world_map(observation["snapshot"], topics),
        "haloWorldMap": render_halo_world_map(observation, topics),
        "worldMapVisual": world_map_visual,
        "haloWorldMapVisual": halo_map_visual,
        "worldMapNarration": world_map_narration,
        "haloWorldMapNarration": halo_map_narration,
        "topics": [dict(topic) for topic in topics],
        "nextFocus": list(focus),
        "lines": lines,
    }


def build_record(
    observation: dict,
    *,
    observed_at: str,
    source_base_url: str,
    diff: dict,
    topics=(),
    seen_event_ids=(),
    preferred_focus_agent_id=None,
) -> dict:
    """The persisted diff record (doc: ai_civ_observer_last.json)."""

    current = normalize_observation(observation)
    metrics = dict(current["metrics"])
    # births/deaths stay absent (not null) when no complete previous id set
    # exists: the stored record schema only carries integers for them.
    if diff["births"] is not None and diff["deaths"] is not None:
        metrics["births"] = diff["births"]
        metrics["deaths"] = diff["deaths"]

    history = list(validate_metrics_history(diff.get("metricsHistory")))
    current_point = {
        "tick": current["tick"],
        "observedAt": observed_at,
        "populationLiving": metrics["populationLiving"],
    }
    if diff["births"] is not None and diff["deaths"] is not None:
        current_point["births"] = diff["births"]
        current_point["deaths"] = diff["deaths"]
    flow = diff.get("demographicFlow")
    if isinstance(flow, dict) and flow.get("classificationPresent") is True:
        for key in OBSERVER_FLOW_HISTORY_KEYS:
            if key not in flow:
                raise ObserverRuntimeError("demographic flow history fields are incomplete")
            current_point[key] = flow[key]
    cross_region = diff.get("crossRegionFlow")
    if isinstance(cross_region, dict) and cross_region.get("classificationPresent") is True:
        for key in OBSERVER_CROSS_REGION_HISTORY_KEYS:
            source_key = "arrivals" if key == "crossRegionArrivals" else "departures"
            if type(cross_region.get(source_key)) is not int or isinstance(cross_region.get(source_key), bool):
                raise ObserverRuntimeError("cross-region migration history fields are incomplete")
            current_point[key] = cross_region[source_key]
    activity = diff.get("eventActivity")
    if isinstance(activity, dict) and activity.get("classificationPresent") is True:
        for key in (OBSERVER_ACTIVITY_HISTORY_KEYS + OBSERVER_CONVERSATION_TOPIC_HISTORY_KEYS
                    + OBSERVER_TRADE_RESOURCE_HISTORY_KEYS + OBSERVER_RESOURCE_FLOW_HISTORY_KEYS
                    + OBSERVER_CONSTRUCTION_HISTORY_KEYS + OBSERVER_MORTALITY_HISTORY_KEYS
                    + OBSERVER_PREGNANCY_LOSS_HISTORY_KEYS + OBSERVER_INTERVENTION_HISTORY_KEYS):
            count = activity.get(key)
            if type(count) is not int or isinstance(count, bool):
                raise ObserverRuntimeError("exchange activity history fields are incomplete")
            current_point[key] = count
    resources = metrics.get("resources")
    if isinstance(resources, dict):
        resources = validate_resource_metrics(resources)
        current_point["tileFood"] = resources["tile"]["food"]
        current_point["tileFoodCapacity"] = resources["tileCapacity"]["food"]
        current_point["tileWood"] = resources["tile"]["wood"]
        current_point["tileStone"] = resources["tile"]["stone"]
        if "tilePositive" in resources:
            for kind in OBSERVER_RESOURCE_KINDS:
                suffix = kind.capitalize()
                current_point[f"tile{suffix}PositiveTiles"] = resources["tilePositive"][kind]
                current_point[f"tile{suffix}DepletedTiles"] = resources["tileDepleted"][kind]
        if resources["factionResourcesPresent"]:
            current_point["storedFood"] = resources["stored"]["food"]
            current_point["storedWood"] = resources["stored"]["wood"]
            current_point["storedStone"] = resources["stored"]["stone"]
        if resources["agentFieldsPresent"]:
            current_point["carriedFood"] = resources["carried"]["food"]
            current_point["carriedWood"] = resources["carried"]["wood"]
            current_point["carriedStone"] = resources["carried"]["stone"]
            current_point["noCarriedFoodAgents"] = resources["noCarriedFoodAgents"]
            current_point["energyZeroAgents"] = resources["energyZeroAgents"]
    inventory_capacity = metrics.get("inventoryCapacity")
    if isinstance(inventory_capacity, dict):
        inventory_capacity = validate_inventory_capacity_metrics(inventory_capacity)
        current_point["inventoryCapacityObservedAgents"] = inventory_capacity["observedAgents"]
        current_point["inventoryCapacityTotal"] = inventory_capacity["totalCapacity"]
        current_point["inventoryLoadTotal"] = inventory_capacity["totalLoad"]
        current_point["inventoryFullAgents"] = inventory_capacity["fullAgents"]
    inventory_composition = metrics.get("inventoryComposition")
    if isinstance(inventory_composition, dict):
        inventory_composition = validate_inventory_composition_metrics(inventory_composition)
        current_point["inventoryCompositionObservedAgents"] = inventory_composition["observedAgents"]
        current_point["inventoryEmptyAgents"] = inventory_composition["emptyAgents"]
        current_point["inventoryFoodOnlyAgents"] = inventory_composition["foodOnlyAgents"]
        current_point["inventoryMaterialOnlyAgents"] = inventory_composition["materialOnlyAgents"]
        current_point["inventoryMixedAgents"] = inventory_composition["mixedAgents"]
    energy_vitals = metrics.get("energyVitals")
    if isinstance(energy_vitals, dict):
        energy_vitals = validate_energy_vitals_metrics(energy_vitals)
        current_point["energyObservedAgents"] = energy_vitals["observedAgents"]
        current_point["energyTotal"] = energy_vitals["energyTotal"]
        for key in OBSERVER_ENERGY_BUCKET_KEYS:
            current_point[key] = energy_vitals[key]
    vitals = metrics.get("vitals")
    if isinstance(vitals, dict):
        vitals = validate_vitals_metrics(vitals)
        for key in OBSERVER_VITALS_HISTORY_KEYS:
            current_point[key] = vitals[key]
    traits = metrics.get("traits")
    if isinstance(traits, dict):
        traits = validate_trait_metrics(traits)
        current_point["traitObservedAgents"] = traits["observedAgents"]
        current_point["traitVitalityAverageMilli"] = traits["vitalityAverageMilli"]
        current_point["traitCarryingCapacityAverageMilli"] = traits["carryingCapacityAverageMilli"]
    lineage = metrics.get("lineage")
    if isinstance(lineage, dict):
        lineage = validate_lineage_metrics(lineage)
        lineage_history_values = {
            "lineageRecords": lineage["lineageRecords"],
            "lineageParentedAgents": lineage["parented"],
            "lineageMaxGeneration": lineage["maxGeneration"],
            "lineageFamilyGroups": lineage["familyGroups"],
            "lineageLargestSiblingGroup": lineage["largestSiblingGroup"],
            "lineagePregnancies": lineage["pregnancies"],
        }
        for stage, key in zip(OBSERVER_LIFE_STAGES, OBSERVER_LINEAGE_LIFE_STAGE_HISTORY_KEYS):
            lineage_history_values[key] = lineage["lifeStages"][stage]
        for key in OBSERVER_LINEAGE_HISTORY_KEYS:
            current_point[key] = lineage_history_values[key]
        if all(key in lineage for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS):
            for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
                current_point[key] = lineage[key]
    social = metrics.get("social")
    if isinstance(social, dict):
        social = validate_social_metrics(social)
        if social["socialMemoryPresent"]:
            for key in OBSERVER_SOCIAL_HISTORY_KEYS:
                current_point[key] = social[key]
    social_recency = metrics.get("socialRecency")
    if isinstance(social_recency, dict):
        social_recency = validate_social_recency_metrics(social_recency)
        if social_recency["socialRecencyPresent"]:
            for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
                current_point[key] = social_recency[key]
    structures = metrics.get("structures")
    if isinstance(structures, dict):
        structures = validate_structure_metrics(structures)
        current_point["observedStructures"] = structures["observedStructures"]
        current_point["activeStructures"] = structures["active"]
        current_point["buildingStructures"] = structures["building"]
        for structure_type in OBSERVER_STRUCTURE_TYPES:
            row = structures["counts"].get(structure_type, {"active": 0, "building": 0})
            current_point[f"{structure_type}ActiveStructures"] = row["active"]
            current_point[f"{structure_type}BuildingStructures"] = row["building"]
    migration = metrics.get("migration")
    if isinstance(migration, dict):
        migration = validate_migration_metrics(migration)
        current_point["migrationPioneerAgents"] = migration["pioneerAgents"]
        current_point["migrationFamilyFollowerAgents"] = migration["familyFollowers"]
        current_point["migrationAgentsInvolved"] = migration["agentsInvolved"]
    roles = metrics.get("roles")
    if isinstance(roles, dict):
        roles = validate_role_metrics(roles)
        current_point["roleObservedAgents"] = roles["observedAgents"]
        for role, key in OBSERVER_ROLE_HISTORY_KEY_BY_ROLE.items():
            current_point[key] = roles["counts"].get(role, 0)
    agent_activity = metrics.get("agentActivity")
    if isinstance(agent_activity, dict):
        agent_activity = validate_agent_activity_metrics(agent_activity)
        current_point["agentActivityObservedAgents"] = agent_activity["observedAgents"]
        current_point["agentActivityAutonomyEnabledAgents"] = agent_activity["autonomyEnabled"]
        current_point["agentActivityAutonomyDisabledAgents"] = agent_activity["autonomyDisabled"]
        for category, key in OBSERVER_AGENT_ACTIVITY_CATEGORY_HISTORY_KEY_BY_CATEGORY.items():
            current_point[key] = agent_activity["counts"].get(category, 0)
    agent_tasks = metrics.get("agentTaskAssignments")
    if isinstance(agent_tasks, dict):
        agent_tasks = validate_agent_task_assignment_metrics(agent_tasks)
        current_point["agentTaskAssignmentObservedAgents"] = agent_tasks["observedAgents"]
        for category, key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEY_BY_CATEGORY.items():
            current_point[key] = agent_tasks["counts"].get(category, 0)
    task_age = metrics.get("agentTaskAge")
    if isinstance(task_age, dict):
        task_age = validate_agent_task_age_metrics(task_age)
        current_point["agentTaskAgeObservedAgents"] = task_age["observedAgents"]
        for bucket, key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEY_BY_BUCKET.items():
            current_point[key] = task_age["counts"].get(bucket, 0)
    structure_storage = metrics.get("structureStorage")
    if isinstance(structure_storage, dict):
        structure_storage = validate_structure_storage_metrics(structure_storage)
        current_point["structureStorageObservedStructures"] = structure_storage["observedStructures"]
        current_point["structureStorageCapacityTotal"] = structure_storage["capacityTotal"]
        current_point["structureStorageStoredWood"] = structure_storage["storedWood"]
        current_point["structureStorageStoredStone"] = structure_storage["storedStone"]
        current_point["structureStorageStoredFood"] = structure_storage["storedFood"]
        current_point["structureStorageFullStructures"] = structure_storage["fullStructures"]
        current_point["structureStorageFoodPositiveStructures"] = structure_storage["foodPositiveStructures"]
    current_point = _metrics_history_entry(current_point)
    if not history or current["tick"] > history[-1]["tick"]:
        history.append(current_point)
    elif current["tick"] < history[-1]["tick"]:
        raise ObserverRuntimeError("observation tick regressed across the metrics history")
    else:
        latest = history[-1]
        for key in OBSERVER_RESOURCE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick resource history changed inconsistently")
        for material_keys in (
            OBSERVER_RESOURCE_HISTORY_TILE_MATERIAL_KEYS,
            OBSERVER_RESOURCE_HISTORY_AGENT_MATERIAL_KEYS,
            OBSERVER_RESOURCE_HISTORY_STORED_MATERIAL_KEYS,
        ):
            latest_material_present = any(key in latest for key in material_keys)
            current_material_present = any(key in current_point for key in material_keys)
            if not latest_material_present and current_material_present:
                # Material totals are derived from the same already-validated tile,
                # faction and agent aggregates.  Backfill this exact same-tick
                # census once rather than inventing older points.
                for key in material_keys:
                    latest[key] = current_point[key]
                history[-1] = _metrics_history_entry(latest)
                latest_material_present = True
            if latest_material_present != current_material_present:
                raise ObserverRuntimeError("same-tick material resource history presence changed inconsistently")
        latest_availability_present = any(key in latest for key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS)
        current_availability_present = any(key in current_point for key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS)
        if not latest_availability_present and current_availability_present:
            # Tile availability is derived from the same already-validated
            # resource objects.  Backfill this exact same-tick census once
            # rather than inventing older points.
            for key in OBSERVER_RESOURCE_HISTORY_TILE_AVAILABILITY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_availability_present = True
        if latest_availability_present != current_availability_present:
            raise ObserverRuntimeError("same-tick tile availability history presence changed inconsistently")
        latest_vitals_present = any(key in latest for key in OBSERVER_VITALS_HISTORY_KEYS)
        current_vitals_present = any(key in current_point for key in OBSERVER_VITALS_HISTORY_KEYS)
        if not latest_vitals_present and current_vitals_present:
            # HP is a required snapshot field, so a same-tick point without it
            # can only be a pre-vitals record.  Backfill the exact same-tick
            # census once instead of stalling the corner until the next tick.
            for key in OBSERVER_VITALS_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_vitals_present = True
        if latest_vitals_present != current_vitals_present:
            raise ObserverRuntimeError("same-tick vitals history presence changed inconsistently")
        for key in OBSERVER_VITALS_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick vitals history changed inconsistently")
        latest_trait_present = any(key in latest for key in OBSERVER_TRAIT_HISTORY_KEYS)
        current_trait_present = any(key in current_point for key in OBSERVER_TRAIT_HISTORY_KEYS)
        if not latest_trait_present and current_trait_present:
            # A same-tick point without these keys can only predate the trait
            # history rollout.  Backfill that exact census once rather than
            # waiting for a tick boundary or inventing older points.
            for key in OBSERVER_TRAIT_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_trait_present = True
        if latest_trait_present != current_trait_present:
            raise ObserverRuntimeError("same-tick trait history presence changed inconsistently")
        for key in OBSERVER_TRAIT_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick trait history changed inconsistently")
        latest_reproductive_present = any(key in latest for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS)
        current_reproductive_present = any(key in current_point for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS)
        if not latest_reproductive_present and current_reproductive_present:
            # Reproductive fields are optional upstream data.  A same-tick
            # point without these keys can only predate this rollout, so
            # backfill that exact census once rather than inventing older points.
            for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_reproductive_present = True
        if latest_reproductive_present != current_reproductive_present:
            raise ObserverRuntimeError("same-tick reproductive history presence changed inconsistently")
        for key in OBSERVER_REPRODUCTIVE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick reproductive history changed inconsistently")
        latest_lineage_present = any(key in latest for key in OBSERVER_LINEAGE_HISTORY_KEYS)
        current_lineage_present = any(key in current_point for key in OBSERVER_LINEAGE_HISTORY_KEYS)
        if not latest_lineage_present and current_lineage_present:
            # Lineage demographics are derived from the same already-validated
            # snapshot.  Backfill this exact same-tick census once rather than
            # inventing older points.
            for key in OBSERVER_LINEAGE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_lineage_present = True
        if latest_lineage_present != current_lineage_present:
            raise ObserverRuntimeError("same-tick lineage history presence changed inconsistently")
        for key in OBSERVER_LINEAGE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick lineage history changed inconsistently")
        latest_capacity_present = any(key in latest for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS)
        current_capacity_present = any(key in current_point for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS)
        if not latest_capacity_present and current_capacity_present:
            # Capacity is a required current protocol field but absent from
            # legacy/minimal observations.  A same-tick point without these
            # keys can only predate this rollout, so backfill that exact
            # census once rather than inventing older points.
            for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_capacity_present = True
        if latest_capacity_present != current_capacity_present:
            raise ObserverRuntimeError("same-tick inventory capacity history presence changed inconsistently")
        for key in OBSERVER_INVENTORY_CAPACITY_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick inventory capacity history changed inconsistently")
        latest_composition_present = any(key in latest for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS)
        current_composition_present = any(key in current_point for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS)
        if not latest_composition_present and current_composition_present:
            # Inventory is required by the current protocol but absent from
            # legacy/minimal observations.  Backfill this exact same-tick
            # census once rather than inventing older points.
            for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_composition_present = True
        if latest_composition_present != current_composition_present:
            raise ObserverRuntimeError("same-tick inventory composition history presence changed inconsistently")
        for key in OBSERVER_INVENTORY_COMPOSITION_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick inventory composition history changed inconsistently")
        latest_energy_present = any(key in latest for key in OBSERVER_ENERGY_HISTORY_KEYS)
        current_energy_present = any(key in current_point for key in OBSERVER_ENERGY_HISTORY_KEYS)
        if not latest_energy_present and current_energy_present:
            # Energy is required by the current protocol but absent from
            # legacy/minimal observations.  A same-tick point without these
            # keys can only predate this rollout, so backfill that exact
            # census once rather than inventing older points.
            for key in OBSERVER_ENERGY_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_energy_present = True
        if latest_energy_present != current_energy_present:
            raise ObserverRuntimeError("same-tick energy history presence changed inconsistently")
        for key in OBSERVER_ENERGY_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick energy history changed inconsistently")
        latest_structure_present = any(key in latest for key in OBSERVER_STRUCTURE_HISTORY_KEYS)
        current_structure_present = any(key in current_point for key in OBSERVER_STRUCTURE_HISTORY_KEYS)
        if not latest_structure_present and current_structure_present:
            # Structures are a required snapshot field, so a same-tick point
            # without them can only be a pre-structure-history record.
            # Backfill the exact same-tick census once instead of waiting for
            # a tick boundary after this rollout.
            for key in OBSERVER_STRUCTURE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_structure_present = True
        if latest_structure_present != current_structure_present:
            raise ObserverRuntimeError("same-tick structure history presence changed inconsistently")
        for key in OBSERVER_STRUCTURE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick structure history changed inconsistently")
        latest_storage_present = any(key in latest for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS)
        current_storage_present = any(key in current_point for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS)
        if not latest_storage_present and current_storage_present:
            # Structure storage is required by the current protocol but absent
            # from legacy/minimal observations.  Backfill this exact same-tick
            # census once rather than inventing older points.
            for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_storage_present = True
        if latest_storage_present != current_storage_present:
            raise ObserverRuntimeError("same-tick structure storage history presence changed inconsistently")
        for key in OBSERVER_STRUCTURE_STORAGE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick structure storage history changed inconsistently")
        latest_migration_present = any(key in latest for key in OBSERVER_MIGRATION_HISTORY_KEYS)
        current_migration_present = any(key in current_point for key in OBSERVER_MIGRATION_HISTORY_KEYS)
        if not latest_migration_present and current_migration_present:
            # Migration markers are derived from the same already-validated
            # snapshot.  Backfill this exact same-tick census once rather than
            # inventing older points.
            for key in OBSERVER_MIGRATION_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_migration_present = True
        if latest_migration_present != current_migration_present:
            raise ObserverRuntimeError("same-tick migration history presence changed inconsistently")
        for key in OBSERVER_MIGRATION_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick migration history changed inconsistently")
        latest_role_present = any(key in latest for key in OBSERVER_ROLE_HISTORY_KEYS)
        current_role_present = any(key in current_point for key in OBSERVER_ROLE_HISTORY_KEYS)
        if not latest_role_present and current_role_present:
            # Roles are derived from the same already-validated snapshot.
            # Backfill this exact same-tick census once rather than inventing
            # older points.
            for key in OBSERVER_ROLE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_role_present = True
        if latest_role_present != current_role_present:
            raise ObserverRuntimeError("same-tick role history presence changed inconsistently")
        for key in OBSERVER_ROLE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick role history changed inconsistently")
        latest_activity_present = any(key in latest for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS)
        current_activity_present = any(key in current_point for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS)
        missing_refinement = (
            latest_activity_present
            and current_activity_present
            and any(key not in latest for key in OBSERVER_AGENT_ACTIVITY_GATHER_TARGET_HISTORY_KEYS)
        )
        if (not latest_activity_present and current_activity_present) or missing_refinement:
            # Activity/autonomy categories are derived from the same already-
            # validated snapshot.  Backfill this exact same-tick census once
            # rather than inventing older points.  A pre-refinement point also
            # receives the full refined key group atomically because its old
            # gathering key used the pre-split meaning.
            for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_activity_present = True
        if latest_activity_present != current_activity_present:
            raise ObserverRuntimeError("same-tick agent activity history presence changed inconsistently")
        for key in OBSERVER_AGENT_ACTIVITY_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick agent activity history changed inconsistently")
        latest_task_present = any(key in latest for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS)
        current_task_present = any(key in current_point for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS)
        if not latest_task_present and current_task_present:
            # Task assignments are derived from the same already-validated
            # snapshot.  Backfill this exact same-tick census once rather than
            # inventing older points.
            for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_task_present = True
        if latest_task_present != current_task_present:
            raise ObserverRuntimeError("same-tick agent task assignment history presence changed inconsistently")
        latest_age_present = any(key in latest for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS)
        current_age_present = any(key in current_point for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS)
        if not latest_age_present and current_age_present:
            # Task ages are derived from the same already-validated snapshot.
            # Backfill this exact same-tick census once rather than inventing
            # older points.
            for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_age_present = True
        if latest_age_present != current_age_present:
            raise ObserverRuntimeError("same-tick agent task age history presence changed inconsistently")
        for key in OBSERVER_AGENT_TASK_AGE_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick agent task age history changed inconsistently")
        for key in OBSERVER_AGENT_TASK_ASSIGNMENT_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick agent task assignment history changed inconsistently")
        latest_social_present = any(key in latest for key in OBSERVER_SOCIAL_HISTORY_KEYS)
        current_social_present = any(key in current_point for key in OBSERVER_SOCIAL_HISTORY_KEYS)
        if latest_social_present != current_social_present:
            raise ObserverRuntimeError("same-tick social history presence changed inconsistently")
        for key in OBSERVER_SOCIAL_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick social history changed inconsistently")
        latest_recency_present = any(key in latest for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS)
        current_recency_present = any(key in current_point for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS)
        if not latest_recency_present and current_recency_present:
            # A same-tick point with social memory but without recency can only
            # predate this rollout.  Backfill that exact census once rather
            # than inventing older points or waiting for a tick boundary.
            for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
                latest[key] = current_point[key]
            history[-1] = _metrics_history_entry(latest)
            latest_recency_present = True
        if latest_recency_present != current_recency_present:
            raise ObserverRuntimeError("same-tick social recency history presence changed inconsistently")
        for key in OBSERVER_SOCIAL_RECENCY_HISTORY_KEYS:
            if key in latest and key in current_point and latest[key] != current_point[key]:
                raise ObserverRuntimeError("same-tick social recency history changed inconsistently")
        # Activity counts, conversation topics, resource-flow and construction event
        # counts are window increments, not a same-tick census.  Once the baseline advances to
        # this tick the same events are outside the new zero-length window, so
        # the original point is intentionally kept.
    history = history[-OBSERVER_METRICS_HISTORY_CAP:]

    journal = list(validate_journal(diff.get("journal")))
    journal_entry = {
        "tick": current["tick"],
        "observedAt": observed_at,
        "populationLiving": metrics["populationLiving"],
        "topics": [
            {"kind": topic["kind"], "title": topic["title"]}
            for topic in topics[:OBSERVER_TOPIC_COUNT]
        ],
    }
    if diff["populationDelta"] is not None:
        journal_entry["populationDelta"] = diff["populationDelta"]
    if diff["births"] is not None and diff["deaths"] is not None:
        journal_entry["births"] = diff["births"]
        journal_entry["deaths"] = diff["deaths"]
    journal_entry = _journal_entry(journal_entry)
    if not journal or current["tick"] > journal[-1]["tick"]:
        journal.append(journal_entry)
    elif current["tick"] == journal[-1]["tick"]:
        previous_entry = journal[-1]
        if previous_entry["populationLiving"] != journal_entry["populationLiving"]:
            raise ObserverRuntimeError("same-tick journal population changed inconsistently")
        merged_topics = list(previous_entry["topics"])
        seen_topics = {(topic["kind"], topic["title"]) for topic in merged_topics}
        for topic in journal_entry["topics"]:
            key = (topic["kind"], topic["title"])
            if key not in seen_topics and len(merged_topics) < OBSERVER_JOURNAL_TOPIC_CAP:
                merged_topics.append(topic)
                seen_topics.add(key)
        merged_entry = dict(previous_entry)
        merged_entry["topics"] = merged_topics
        journal[-1] = _journal_entry(merged_entry)
    else:
        raise ObserverRuntimeError("observation tick regressed across the journal")
    journal = list(validate_journal(journal[-OBSERVER_JOURNAL_CAP:]))
    chronicle_input = dict(journal[-1])
    # The merged journal entry carries all topics ever shown at this tick, but
    # the chronicle must count only topics introduced by this observation run.
    chronicle_input["topics"] = journal_entry["topics"]
    chronicle = list(update_chronicle(diff.get("chronicle"), chronicle_input))
    halo_population_history = list(update_halo_population_history(
        diff.get("haloPopulationHistory"),
        metrics["halo"],
        observed_at,
    ))
    focus_tracks = list(update_focus_agent_tracks(
        diff.get("focusAgentTracks"),
        observation["snapshot"],
        diff,
        topics,
        preferred_agent_id=preferred_focus_agent_id,
    ))
    focus_family_tracks = list(update_focus_family_tracks(
        diff.get("focusFamilyTracks"),
        observation["snapshot"],
    ))

    return {
        "schemaVersion": RECORD_SCHEMA_VERSION,
        "observedAt": observed_at,
        "sourceBaseUrl": source_base_url,
        "regionId": current["regionId"],
        "tick": current["tick"],
        "metrics": metrics,
        "metricsHistory": history,
        "haloPopulationHistory": halo_population_history,
        "journal": journal,
        "chronicle": chronicle,
        "focusAgentTracks": focus_tracks,
        "focusFamilyTracks": focus_family_tracks,
        "livingAgentIds": list(current["livingAgentIds"]),
        "haloAgentIds": [
            {"regionId": entry["regionId"], "direction": entry["direction"], "agentIds": list(entry["agentIds"])}
            for entry in current["haloAgentIds"]
        ],
        "topicSeeds": list(topic_seeds(topics)),
        "predictionSeeds": [dict(seed) for seed in prediction_seeds(diff, topics)],
        "seenEventIds": list(update_seen_event_ids(
            seen_event_ids,
            topics,
            covered_event_ids=_covered_event_ids(diff),
        )),
    }


def should_persist(observation: dict, previous: dict | None) -> bool:
    """Decide whether a new record must be written.

    A same-tick / same-region / same-living-set observation is idempotent
    when nothing new would be introduced, so the old record is kept.  But
    topic ids introduced during that same tick still have to be persisted
    (with the original ``observedAt`` kept by the caller): otherwise the
    introduced event would be re-selected on every reload.  So persistence
    is also required when the unseen-event set would grow ``seenEventIds``.
    """

    if previous is None:
        return True
    current = normalize_observation(observation)
    if _as_int(previous.get("tick")) != current["tick"]:
        return True
    if previous.get("regionId") != current["regionId"]:
        return True
    if list(previous.get("livingAgentIds") or ()) != list(current["livingAgentIds"]):
        return True
    previous_metrics = previous.get("metrics") if isinstance(previous.get("metrics"), dict) else {}
    current_halo = current["metrics"]["halo"]
    if "halo" in previous_metrics or current_halo["haloPresent"]:
        if previous_metrics.get("halo") != current_halo:
            return True
    if "haloAgentIds" in previous or current["haloAgentIds"]:
        previous_halo_ids = validate_halo_agent_ids(previous.get("haloAgentIds") or ())
        if previous_halo_ids != current["haloAgentIds"]:
            return True
    if current_halo["haloPresent"] and "haloPopulationHistory" not in previous:
        return True
    # Same tick / region / living set: persist only if a new topic would be
    # introduced, i.e. the persisted seen-event set would grow.
    if "seenEventIds" not in previous:
        # Legacy/minimal record without seen-tracking: preserve the original
        # same-tick idempotent behaviour.
        return False
    seen = tuple(previous.get("seenEventIds") or ())
    try:
        diff = diff_observation(observation, previous, seen)
        topics = select_topics(diff)
    except (ObserverRuntimeError, ValueError, TypeError, KeyError):
        return False
    new_seen = update_seen_event_ids(
        seen,
        topics,
        covered_event_ids=_covered_event_ids(diff),
    )
    return tuple(new_seen) != tuple(seen)


def save_record(state_dir: Path, record: dict) -> Path:
    """Atomically persist one region's record inside the configured state dir."""

    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / RECORD_FILENAME
    payload = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp = path.with_name(f".{RECORD_FILENAME}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_record(state_dir: Path) -> dict | None:
    path = Path(state_dir) / RECORD_FILENAME
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def render_overlay(draft: dict) -> dict:
    """Minimal overlay payload for the observer corner."""

    return {
        "corner": CORNER_ID,
        "title": "AI文明観察日記",
        "isSynthetic": draft["isSynthetic"],
        "source": draft["source"],
        "regionId": draft["regionId"],
        "tick": draft["tick"],
        "metrics": dict(draft["metrics"]),
        "previousTick": draft["previousTick"],
        "populationDelta": draft["populationDelta"],
        "metricsHistory": [dict(entry) for entry in draft.get("metricsHistory", ())],
        "haloPopulationHistory": [
            {"regionId": entry["regionId"], "direction": entry["direction"], "points": [dict(point) for point in entry["points"]]}
            for entry in draft.get("haloPopulationHistory", ())
        ],
        "predictionReviews": [dict(review) for review in draft.get("predictionReviews", ())],
        "worldMap": draft["worldMap"],
        "haloWorldMap": draft.get("haloWorldMap", COMBINED_MAP_UNAVAILABLE),
        "worldMapVisual": draft.get("worldMapVisual"),
        "haloWorldMapVisual": draft.get("haloWorldMapVisual"),
        "worldMapNarration": draft.get("worldMapNarration") or "世界の簡易地図です。",
        "haloWorldMapNarration": draft.get("haloWorldMapNarration") or COMBINED_MAP_UNAVAILABLE,
        "topics": [dict(topic) for topic in draft["topics"]],
        "nextFocus": list(draft["nextFocus"]),
    }


def progress_frames(overlay: dict) -> tuple:
    """Bounded start -> topic -> end frames; an unchanged run is start/end only."""

    topics = overlay["topics"]
    total = len(topics) + 2
    if total > MAX_PROGRESS_FRAMES:
        raise ObserverRuntimeError("observer progression exceeds the bounded frame budget")
    frames = [
        {
            "index": 0,
            "total": total,
            "kind": "start",
            "key": "start",
            "heading": overlay["title"],
            "text": f"tick {overlay['tick']} / region {overlay['regionId']}",
        }
    ]
    for order, topic in enumerate(topics, start=1):
        frames.append(
            {
                "index": order,
                "total": total,
                "kind": "topic",
                "key": topic["kind"],
                "heading": topic["title"],
                "text": topic["kind"],
            }
        )
    changed = bool(topics)
    frames.append(
        {
            "index": total - 1,
            "total": total,
            "kind": "end",
            "key": "end",
            "heading": overlay["title"],
            "text": (
                " / ".join(overlay["nextFocus"]) if changed else "今回は紹介すべき変化なし"
            ),
        }
    )
    return tuple(frames)


def status_overlay_entry(overlay: dict, frames=None) -> dict:
    if frames is None:
        frames = progress_frames(overlay)
    frames = tuple(frames)
    if not frames:
        raise ObserverRuntimeError("observer progression has no frames")
    return {
        "corner": CORNER_ID,
        "title": overlay["title"],
        "isSynthetic": overlay["isSynthetic"],
        "tick": overlay["tick"],
        "totalFrames": len(frames),
        "startIndex": frames[0]["index"],
        "endIndex": frames[-1]["index"],
        "startKind": frames[0]["kind"],
        "endKind": frames[-1]["kind"],
    }


def validate_progression(overlay: dict, frames=None) -> dict:
    """Re-check that the shown frames and the status entry still agree."""

    frames = tuple(progress_frames(overlay) if frames is None else frames)
    if not frames:
        raise ObserverRuntimeError("observer progression has no frames")
    entry = status_overlay_entry(overlay, frames)
    if len(frames) > MAX_PROGRESS_FRAMES:
        raise ObserverRuntimeError("observer progression exceeds the bounded frame budget")
    if [frame.get("index") for frame in frames] != list(range(len(frames))):
        raise ObserverRuntimeError("observer frames are not a contiguous bounded sequence")
    if frames[0].get("kind") != "start" or frames[-1].get("kind") != "end":
        raise ObserverRuntimeError("observer progression must open and close with its own frames")
    if len(frames) != entry["totalFrames"]:
        raise ObserverRuntimeError("observer frames do not match the status overlay length")
    if frames[0]["index"] != entry["startIndex"] or frames[-1]["index"] != entry["endIndex"]:
        raise ObserverRuntimeError("observer start/end indices do not match the status overlay")
    topic_frames = [frame for frame in frames[1:-1] if frame.get("kind") == "topic"]
    if len(topic_frames) != len(overlay["topics"]):
        raise ObserverRuntimeError("observer topic frames do not match the overlay topics")
    return entry
