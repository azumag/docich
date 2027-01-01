#!/usr/bin/env python3
"""Render fixed-category storage metrics from sanitized production diagnostics."""
import json
import re
import sys

DB_FAMILIES = ("opencode_default", "opencode_worker")
OPENCODE_CALLER_BUCKETS = (
    "radio_prepass",
    "radio_main",
    "corner",
    "comment",
    "improvement",
    "soren91",
    "probe",
    "other",
)
OPENCODE_ATTRIBUTION_METRICS = (
    "sessions",
    "messages",
    "message_data_chars",
    "message_max_chars",
    "parts",
    "part_data_chars",
    "part_max_chars",
    "events",
    "event_data_chars",
    "event_max_chars",
)
OPENCODE_COVERAGE_METRICS = (
    "all_sessions",
    "attributed_sessions",
    "unattributed_sessions",
    "unattributed_latest_age_sec",
    "unattributed_15m_sessions",
    "unattributed_1h_sessions",
    "unattributed_2h_sessions",
    "unattributed_6h_sessions",
)

TREE_CATEGORIES = (
    "opencode_default_total",
    "opencode_worker_total",
    "soren_logs",
    "soren_tmp",
    "say_queue",
    "browser_profile",
    "strategy_archive",
    "docich_git",
    "soren_live_git",
    "soren_persist_git",
    "voicevox_root",
    "voicevox_archive",
)

# Version 2 fixed roots (azumag/docich#2583): the share of a decline window
# that version 1 could not attribute. Same key shape as TREE_CATEGORIES, same
# overlap rule (system_log contains system_journal, docich_git contains the
# object subcategories). A version 1 payload (old collector) simply does not
# carry them, so nothing is invented and the shared incomplete flag stays
# untouched until the reviewed collector is deployed.
V2_TREE_CATEGORIES = (
    "gateway_state",
    "alt_checkout_tmp_sync",
    "alt_checkout_soren_src",
    "system_journal",
    "system_log",
    "swapfile",
    "sys_tmp",
    "docich_git_objects",
    "docich_git_objects_pack",
)

# Subtrees of gateway_state (azumag/docich#365). Optional: emitted only when
# the collector publishes them, and never charged to the shared incomplete
# flag, so a collector deployed before this split cannot look incomplete.
GATEWAY_SUBTREE_CATEGORIES = (
    "gateway_bundles",
    "gateway_releases",
)

# Subtrees of the opencode default data dir (azumag/docich#3140). Same
# opt-in contract as GATEWAY_SUBTREE_CATEGORIES: emitted only when the
# collector publishes them, and never charged to the shared incomplete flag,
# so a collector deployed before this split cannot look incomplete.
OPENCODE_SUBTREE_CATEGORIES = (
    "opencode_default_snapshot",
    "opencode_default_storage",
    "opencode_default_tool_output",
    "opencode_default_log",
    "opencode_default_other",
)

# run-soren-live per-generation Chromium profile cache (docich#6092). Unlike
# the subtree splits above, this is a top-level attributable category: when the
# collector emits it, a partial scan must flag the shared incomplete bit or a
# truncated profile tree would read as reclaimed bytes. An older collector
# that never emits the key stays untouched.
RUN_SOREN_LIVE_CATEGORIES = (
    "docich_run_soren_live_profiles",
)

# Staged host reclaim evidence (azumag/docich#6851) is already reduced by the
# collector to this closed vocabulary. Repeating the validation here keeps the
# public alert fixed-shape even if this summarizer is pointed at a handcrafted
# diagnostics fixture instead of collector output.
STORAGE_RECLAIM_STAGES = (
    "journal_vacuum",
    "apt_clean",
    "snap_disabled",
    "snapd_cache",
    "docker_prune",
    "logrotate_install",
    "logrotate_run",
    "sys_tmp_test_artifacts",
)
STORAGE_RECLAIM_RESULTS = frozenset({"ok", "failed"})
STORAGE_RECLAIM_REASONS = frozenset({
    "none", "sudo_denied", "command_failed", "not_present", "skipped",
})

# Fixed recursive /tmp shape families (azumag/docich#6851). Shape names are a
# closed vocabulary, and only the five largest non-empty families are rendered
# so the identity-free alert context stays bounded.
SYS_TMP_FIXED_SHAPES = frozenset({
    "devin_overflow",
    "evaluation_artifact",
    "test_artifact",
    "reproducible_env",
    "pytest_run",
    "git_worktree",
    "worktree_rescue",
    "agent_ops_file",
    "agent_log_file",
    "runtime_probe_file",
    "runtime_probe_dir",
    "agent_ops_dir",
    "cache_file",
    "cache_dir",
    "visual_eval_evidence",
    "runtime_evidence_file",
    "runtime_evidence_dir",
    "agent_workspace_dir",
    "runtime_scratch_dir",
    "generic_temp_dir",
    "runtime_audio_file",
    "runtime_scratch_file",
    "generic_temp_file",
    "other_dir",
    "other_file",
    "symlink",
})
SYS_TMP_SHAPE_RANK_LIMIT = 5
SYS_TMP_OTHER_SHAPE_RANK_LIMIT = 3
SYS_TMP_ROOT_OTHER_DIR_FEATURES = frozenset({
    "hidden",
    "uuid_like",
    "hex_32",
    "hex_16",
    "decimal",
    "alnum_6_8",
    "alnum_9_16",
    "alnum_17_plus",
    "kebab_alnum_tail",
    "snake_alnum_tail",
    "dotted_alnum_tail",
    "separated_simple",
    "simple_name",
    "other",
})
SYS_TMP_ROOT_OTHER_FILE_FEATURES = frozenset({
    "hidden",
    "no_extension",
    "json_like",
    "log_like",
    "media",
    "text_like",
    "archive",
    "script",
    "other_extension",
})
SYS_TMP_ROOT_FEATURE_RANK_LIMIT = 3
SYS_TMP_ROOT_CROSSTAB_RANK_LIMIT = 3
SYS_TMP_RANDOM_TAIL_FEATURE_ORDER = (
    "node_mkdtemp_6",
    "python_tempfile_8",
    "other_tail",
    "no_random_tail",
)
SYS_TMP_RANDOM_TAIL_FEATURES = frozenset(SYS_TMP_RANDOM_TAIL_FEATURE_ORDER)
SYS_TMP_RANDOM_TAIL_RANK_LIMIT = 3
SYS_TMP_TAIL_REFERENCE_FEATURES = frozenset({"python_tempfile_8"})
SYS_TMP_TAIL_REFERENCE_RANK_LIMIT = 2
SYS_TMP_TAIL_REFERENCE_SCAN_KEYS = (
    "scan_processes",
    "scan_same_user_processes",
    "scan_foreign_processes",
    "scan_stat_errors",
    "scan_cmdline_errors",
    "scan_cwd_errors",
    "scan_fd_errors",
    "scan_fds",
    "scan_fd_cap_exceeded",
)
SYS_TMP_OPENCODE_LAYOUTS = frozenset({"home_xdg", "xdg_root", "nested_home_xdg", "nested_xdg_root"})
SYS_TMP_OPENCODE_LAYOUT_RANK_LIMIT = 4
SYS_TMP_TREE_SIGNATURES = frozenset({
    "docich_export", "soviet_tree", "browser_profile", "nested_home", "home_root",
})
SYS_TMP_TREE_SIGNATURE_RANK_LIMIT = 5
SYS_TMP_ROOT_JSON_EXTENSIONS = ("json", "jsonl", "ndjson")
SYS_TMP_JSON_DEPTH_KEYS = ("root", "depth1", "deeper")
SYS_TMP_ROOT_JSON_ARTIFACT_TOKENS = (
    "tsuitate",
    "ab",
    "exp",
    "lab",
    "devin",
    "dsh",
    "eval",
    "audit",
    "evidence",
    "decisions",
    "events",
    "checkpoint",
    "session",
    "message",
    "part",
    "chart",
    "rta",
    "run",
    "game",
    "state",
    "manifest",
    "snapshot",
    "export",
    "capture",
    "probe",
    "candidate",
    "trial",
    "seed",
    "iteration",
    "variant",
    "baseline",
    "final",
    "live",
    "independent",
    "verification",
    "verify",
    "result",
    "report",
    "summary",
    "artifact",
    "request",
    "response",
    "prompt",
    "output",
    "trace",
    "invocation",
    "tool",
    "opencode",
    "claude",
    "codex",
    "hanjuku",
    "speedrun",
    "soren",
    "soren91",
    "sorengame",
    "soviet",
    "nethack",
    "docich",
    "radio",
    "news",
    "corner",
    "trpg",
    "kenbun",
    "geography",
    "jiji",
    "twica",
    "moyogarden",
    "irlight",
    "ninvaders",
    "rensa",
    "podcast",
    "english",
    "research",
    "paper",
    "astra",
    "awkaster",
    "chess",
    "wumpus",
    "pokete",
    "gnurobots",
    "energy",
    "civ",
    "observer",
    "rotation",
    "overlay",
    "briefing",
    "units",
    "descent",
    "ascension",
    "egg",
    "card",
    "bijin",
    "merchant",
    "sortie",
    "castle",
    "melee",
    "summon",
    "month",
    "wave",
    "kit",
    "march",
    "defender",
    "stock",
    "ledger",
    "census",
    "bargain",
    "shop",
    "gold",
    "window",
    "autocarry",
    "kifuda",
    "tamago",
    "attack",
    "boss",
    "match",
    "replay",
    "log",
    "turn",
    "score",
    "move",
    "board",
    "piece",
    "fix",
    "feat",
    "test",
    "review",
    "analysis",
    "agent",
    "worker",
    "task",
    "plan",
    "code",
    "tmp",
    "temp",
    "harness",
    "workspace",
    "worktree",
    "build",
    "batch",
    "compare",
    "comparison",
    "look",
)
SYS_TMP_ROOT_JSON_NAME_FEATURES = (
    tuple(f"token_{token}" for token in SYS_TMP_ROOT_JSON_ARTIFACT_TOKENS)
    + (
        "uuid_like",
        "timestamped",
        "decimal",
        "hex",
        "random_tail",
        "snake_words",
        "kebab_words",
        "single_token",
        "separated_mixed",
        "other",
    )
)
SYS_TMP_ROOT_JSON_NAME_RANK_LIMIT = 5
SYS_TMP_ROOT_PREFIX_FEATURES = (
    tuple(f"token_{token}" for token in SYS_TMP_ROOT_JSON_ARTIFACT_TOKENS)
    + (
        "snake_words",
        "kebab_words",
        "single_token",
        "separated_mixed",
        "other",
    )
)
SYS_TMP_ROOT_PREFIX_RANK_LIMIT = 4
SYS_TMP_ROOT_AGE_BUCKETS = (
    "future",
    "lt_1h",
    "1h_1d",
    "1d_7d",
    "7d_30d",
    "gte_30d",
)
SYS_TMP_ROOT_TREE_AGE_BUCKETS = (
    "future",
    "lt_1h",
    "1h_1d",
    "1d_2d",
    "2d_3d",
    "3d_4d",
    "4d_5d",
    "5d_6d",
    "6d_7d",
    "7d_30d",
    "gte_30d",
)
SYS_TMP_ROOT_FILE_ALLOCATED_BUCKETS = (
    "zero",
    "lt_4k",
    "4k_1m",
    "1m_16m",
    "gte_16m",
)
SYS_TMP_ROOT_DIR_ENTRY_BUCKETS = (
    "empty",
    "one",
    "2_10",
    "11_100",
    "gt_100",
    "unknown",
)
SYS_TMP_ROOT_DIR_TREE_ALLOCATED_BUCKETS = (
    "zero",
    "lt_64k",
    "64k_1m",
    "1m_16m",
    "16m_256m",
    "gte_256m",
    "incomplete",
)
SYS_TMP_RECLAIM_PRE_FAMILIES = frozenset({
    "devin_overflow",
    "evaluation_artifact",
    "test_artifact",
    "pytest_run",
    "reproducible_env",
    "cache_file",
    "runtime_evidence_file",
    "agent_log_file",
    "runtime_scratch_dir",
    "tsuitate_work",
})
SYS_TMP_RECLAIM_PRE_FAMILY_RANK_LIMIT = 2
TSUITATE_GATE_COUNT_KEYS = (
    "seen_count",
    "pre_reference_candidate_count",
    "reject_type_count",
    "reject_owner_count",
    "reject_git_present_count",
    "reject_hardlink_count",
    "reject_not_idle_count",
    "reject_not_idle_root_count",
    "reject_not_idle_descendant_count",
    "first_not_idle_probe_age_future_count",
    "first_not_idle_probe_age_lt1h_count",
    "first_not_idle_probe_age_1h_1d_count",
    "first_not_idle_probe_age_1d_3d_count",
    "reject_scan_incomplete_count",
)

SUPPORTED_BREAKDOWN_VERSIONS = (1, 2)

# Fixed on-disk formats of the strategy permanent archive. The split is what
# makes "growth stays bounded" checkable without reading any strategy content.
STRATEGY_ARCHIVE_FORMATS = ("plain", "compressed")


def _uint(mapping, key):
    value = mapping.get(key) if isinstance(mapping, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _uint_value(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def render(data):
    if not isinstance(data, dict):
        return 0, 1, "storage_breakdown_unavailable=1"
    breakdown = data.get("storage_breakdown")
    if not isinstance(breakdown, dict) or breakdown.get("version") not in SUPPORTED_BREAKDOWN_VERSIONS:
        return 0, 1, "storage_breakdown_unavailable=1"

    parts = ["overlap=1"]
    incomplete = False
    for family in DB_FAMILIES:
        item = breakdown.get(family)
        complete = isinstance(item, dict) and item.get("scan_complete") is True
        incomplete = incomplete or not complete
        parts.append(f"{family}_complete={int(complete)}")
        for suffix in ("db", "wal", "shm"):
            leaf = item.get(suffix) if isinstance(item, dict) else None
            leaf_complete = isinstance(leaf, dict) and leaf.get("scan_complete") is True
            incomplete = incomplete or not leaf_complete
            parts.append(f"{family}_{suffix}_bytes={_uint(leaf, 'allocated_bytes')}")
        # The db/wal/shm family sum. It must not flatten to
        # `{family}_total_bytes`: the `<family>_total` tree category below
        # already publishes that key, so the two different byte totals would
        # collide in the flat `key=value` context and make category-wise
        # attribution ambiguous (azumag/docich#866).
        parts.append(f"{family}_family_bytes={_uint(item, 'allocated_bytes')}")

    for category in TREE_CATEGORIES:
        item = breakdown.get(category)
        complete = isinstance(item, dict) and item.get("scan_complete") is True
        incomplete = incomplete or not complete
        parts.append(f"{category}_complete={int(complete)}")
        parts.append(f"{category}_bytes={_uint(item, 'allocated_bytes')}")
        parts.append(f"{category}_count={_uint(item, 'count')}")

    # Version 2 fixed roots (azumag/docich#2583). Version 1 payloads never
    # reach this block, so an old collector cannot look incomplete here.
    if breakdown.get("version") == 2:
        for category in V2_TREE_CATEGORIES:
            item = breakdown.get(category)
            complete = isinstance(item, dict) and item.get("scan_complete") is True
            incomplete = incomplete or not complete
            parts.append(f"{category}_complete={int(complete)}")
            parts.append(f"{category}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"{category}_count={_uint(item, 'count')}")

    if breakdown.get("version") == 2:
        for category in GATEWAY_SUBTREE_CATEGORIES:
            item = breakdown.get(category)
            if not isinstance(item, dict):
                continue
            parts.append(f"{category}_complete={int(item.get('scan_complete') is True)}")
            parts.append(f"{category}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"{category}_count={_uint(item, 'count')}")

    if breakdown.get("version") == 2:
        for category in OPENCODE_SUBTREE_CATEGORIES:
            item = breakdown.get(category)
            if not isinstance(item, dict):
                continue
            complete = item.get("scan_complete") is True
            parts.append(f"{category}_complete={int(complete)}")
            if category == "opencode_default_other" and not complete:
                # The remainder is derived by subtraction. When any input was
                # truncated it is meaningless, so emit no bytes/count at all:
                # absent = unknown. Publishing a number here reads either as
                # new growth or as reclamation, both of which are wrong.
                continue
            parts.append(f"{category}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"{category}_count={_uint(item, 'count')}")

    if breakdown.get("version") == 2:
        for category in RUN_SOREN_LIVE_CATEGORIES:
            item = breakdown.get(category)
            if not isinstance(item, dict):
                continue
            complete = item.get("scan_complete") is True
            incomplete = incomplete or not complete
            parts.append(f"{category}_complete={int(complete)}")
            parts.append(f"{category}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"{category}_count={_uint(item, 'count')}")

    top_level = breakdown.get("sys_tmp_top_level")
    fixed_shapes = top_level.get("fixed_shapes") if isinstance(top_level, dict) else None
    if isinstance(fixed_shapes, dict):
        complete = isinstance(top_level, dict) and top_level.get("scan_complete") is True
        parts.append(f"sys_tmp_shapes_complete={int(complete)}")
        order = top_level.get("fixed_shape_order")
        order = order if isinstance(order, list) else []
        rank = 0
        for shape in order:
            if shape not in SYS_TMP_FIXED_SHAPES or rank >= SYS_TMP_SHAPE_RANK_LIMIT:
                continue
            item = fixed_shapes.get(shape)
            item = item if isinstance(item, dict) else {}
            rank += 1
            parts.append(f"sys_tmp_shape{rank}={shape}")
            parts.append(f"sys_tmp_shape{rank}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"sys_tmp_shape{rank}_count={_uint(item, 'count')}")
        parts.append(f"sys_tmp_shape_ranked={rank}")
        rest_rows = []
        nonempty_rest = 0
        for shape in order[SYS_TMP_SHAPE_RANK_LIMIT:]:
            if shape not in SYS_TMP_FIXED_SHAPES:
                continue
            item = fixed_shapes.get(shape)
            item = item if isinstance(item, dict) else {}
            count = _uint(item, "count")
            allocated = _uint(item, "allocated_bytes")
            if not count and not allocated:
                continue
            nonempty_rest += 1
            if len(rest_rows) < SYS_TMP_OTHER_SHAPE_RANK_LIMIT:
                rest_rows.append({"shape": shape, "count": count,
                                  "allocated_bytes": allocated})
        omitted = max(0, nonempty_rest - len(rest_rows))
        if not rest_rows:
            other = fixed_shapes.get("other_shapes")
            other = other if isinstance(other, dict) else {}
            rows = other.get("shape_breakdown")
            rows = rows if isinstance(rows, list) else []
            valid_rows = 0
            for row in rows:
                if not isinstance(row, dict) or row.get("shape") not in SYS_TMP_FIXED_SHAPES:
                    continue
                valid_rows += 1
                if len(rest_rows) < SYS_TMP_OTHER_SHAPE_RANK_LIMIT:
                    rest_rows.append(row)
            omitted = max(0, valid_rows + _uint(other, "breakdown_omitted_shapes")
                          - len(rest_rows))
        if rest_rows:
            for other_rank, row in enumerate(rest_rows, 1):
                parts.append(f"sys_tmp_other_shape{other_rank}={row['shape']}")
                parts.append(
                    f"sys_tmp_other_shape{other_rank}_bytes={_uint(row, 'allocated_bytes')}")
                parts.append(
                    f"sys_tmp_other_shape{other_rank}_count={_uint(row, 'count')}")
            parts.append(f"sys_tmp_other_shape_ranked={len(rest_rows)}")
            parts.append(f"sys_tmp_other_shape_omitted={omitted}")

    root_census = top_level.get("root_census") if isinstance(top_level, dict) else None
    if isinstance(root_census, dict):
        complete = root_census.get("scan_complete") is True
        incomplete = incomplete or not complete
        parts.append(f"sys_tmp_root_complete={int(complete)}")
        parts.append(f"sys_tmp_root_count={_uint(root_census, 'total_count')}")
        root_shapes = root_census.get("shapes")
        root_shapes = root_shapes if isinstance(root_shapes, dict) else {}
        parts.append(
            f"sys_tmp_root_other_dir_count={_uint_value(root_shapes.get('other_dir'))}")
        parts.append(
            f"sys_tmp_root_other_file_count={_uint_value(root_shapes.get('other_file'))}")
        for kind, fixed_features in (
                ("dir", SYS_TMP_ROOT_OTHER_DIR_FEATURES),
                ("file", SYS_TMP_ROOT_OTHER_FILE_FEATURES)):
            features = root_census.get(f"other_{kind}_features")
            features = features if isinstance(features, dict) else {}
            ranked = sorted(
                ((name, _uint_value(count)) for name, count in features.items()
                 if name in fixed_features and _uint_value(count)),
                key=lambda item: (item[1], item[0]),
                reverse=True,
            )
            rank = 0
            for name, count in ranked[:SYS_TMP_ROOT_FEATURE_RANK_LIMIT]:
                rank += 1
                parts.append(f"sys_tmp_root_other_{kind}_feature{rank}={name}")
                parts.append(f"sys_tmp_root_other_{kind}_feature{rank}_count={count}")
            parts.append(f"sys_tmp_root_other_{kind}_feature_ranked={rank}")
            parts.append(
                f"sys_tmp_root_other_{kind}_feature_omitted={max(0, len(ranked) - rank)}")
            if kind == "dir" and isinstance(root_census.get("other_dir_feature_tree_bytes"), dict):
                tree_bytes = root_census["other_dir_feature_tree_bytes"]
                incomplete_trees = root_census.get("other_dir_feature_tree_incomplete")
                incomplete_trees = incomplete_trees if isinstance(incomplete_trees, dict) else {}
                byte_ranked = sorted(
                    ((name, _uint_value(total)) for name, total in tree_bytes.items()
                     if name in fixed_features and _uint_value(total)),
                    key=lambda item: (item[1], item[0]),
                    reverse=True,
                )
                byte_rank = 0
                for name, total in byte_ranked[:SYS_TMP_ROOT_FEATURE_RANK_LIMIT]:
                    byte_rank += 1
                    parts.append(f"sys_tmp_root_other_dir_feature_bytes{byte_rank}={name}")
                    parts.append(
                        f"sys_tmp_root_other_dir_feature_bytes{byte_rank}_bytes={total}")
                    parts.append(
                        f"sys_tmp_root_other_dir_feature_bytes{byte_rank}_count="
                        f"{_uint_value(features.get(name))}")
                    parts.append(
                        f"sys_tmp_root_other_dir_feature_bytes{byte_rank}_incomplete="
                        f"{_uint_value(incomplete_trees.get(name))}")
                parts.append(f"sys_tmp_root_other_dir_feature_bytes_ranked={byte_rank}")
                parts.append(
                    f"sys_tmp_root_other_dir_feature_bytes_omitted={max(0, len(byte_ranked) - byte_rank)}")
        for kind in ("dir", "file"):
            key = "other_dir_mtime_age_buckets" if kind == "dir" else "other_file_age_buckets"
            metric = "mtime_age" if kind == "dir" else "age"
            ages = root_census.get(key)
            ages = ages if isinstance(ages, dict) else {}
            for bucket in SYS_TMP_ROOT_AGE_BUCKETS:
                parts.append(
                    f"sys_tmp_root_other_{kind}_{metric}_{bucket}={_uint_value(ages.get(bucket))}")
        sizes = root_census.get("other_file_allocated_buckets")
        sizes = sizes if isinstance(sizes, dict) else {}
        for bucket in SYS_TMP_ROOT_FILE_ALLOCATED_BUCKETS:
            parts.append(
                f"sys_tmp_root_other_file_alloc_{bucket}={_uint_value(sizes.get(bucket))}")
        entries = root_census.get("other_dir_entry_buckets")
        entries = entries if isinstance(entries, dict) else {}
        for bucket in SYS_TMP_ROOT_DIR_ENTRY_BUCKETS:
            parts.append(
                f"sys_tmp_root_other_dir_entries_{bucket}={_uint_value(entries.get(bucket))}")
        tree_sizes = root_census.get("other_dir_tree_allocated_buckets")
        tree_sizes = tree_sizes if isinstance(tree_sizes, dict) else {}
        for bucket in SYS_TMP_ROOT_DIR_TREE_ALLOCATED_BUCKETS:
            parts.append(
                f"sys_tmp_root_other_dir_tree_alloc_{bucket}={_uint_value(tree_sizes.get(bucket))}")
        crosstab = root_census.get("other_dir_tree_crosstab")
        crosstab = crosstab if isinstance(crosstab, dict) else {}
        tuples = []
        fixed_features = SYS_TMP_ROOT_OTHER_DIR_FEATURES
        for key, item in crosstab.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            fields = key.split("|")
            if len(fields) != 3:
                continue
            feature, size_bucket, age_bucket = fields
            if (feature not in fixed_features
                    or size_bucket not in SYS_TMP_ROOT_DIR_TREE_ALLOCATED_BUCKETS
                    or age_bucket not in SYS_TMP_ROOT_TREE_AGE_BUCKETS):
                continue
            count = _uint(item, "count")
            allocated = _uint(item, "allocated_bytes")
            if count:
                tuples.append((key, count, allocated))
        tuples.sort(key=lambda item: (-item[2], -item[1], item[0]))
        distinct = _uint(root_census, "other_dir_tree_crosstab_distinct")
        parts.append(f"sys_tmp_root_other_dir_tree_tuple_distinct={distinct}")
        rank = 0
        for key, count, allocated in tuples[:SYS_TMP_ROOT_CROSSTAB_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_root_other_dir_tree_tuple{rank}={key}")
            parts.append(f"sys_tmp_root_other_dir_tree_tuple{rank}_count={count}")
            parts.append(f"sys_tmp_root_other_dir_tree_tuple{rank}_bytes={allocated}")
        parts.append(f"sys_tmp_root_other_dir_tree_tuple_ranked={rank}")
        parts.append(
            f"sys_tmp_root_other_dir_tree_tuple_omitted={max(0, distinct - rank)}")
        content_crosstab = root_census.get("other_dir_tree_content_crosstab")
        content_crosstab = content_crosstab if isinstance(content_crosstab, dict) else {}
        content_tuples = []
        for key, item in content_crosstab.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            fields = key.split("|")
            if len(fields) != 2:
                continue
            feature, category = fields
            if (feature not in fixed_features
                    or category not in SYS_TMP_ROOT_OTHER_FILE_FEATURES):
                continue
            files = _uint(item, "files")
            allocated = _uint(item, "allocated_bytes")
            trees = _uint(item, "trees")
            incomplete_trees = _uint(item, "incomplete_trees")
            if files or allocated:
                content_tuples.append((key, files, allocated, trees, incomplete_trees, item))
        content_tuples.sort(key=lambda item: (-item[2], -item[1], item[0]))
        content_distinct = _uint(root_census, "other_dir_tree_content_crosstab_distinct")
        parts.append(
            f"sys_tmp_root_other_dir_tree_content_tuple_distinct={content_distinct}")
        rank = 0
        for key, files, allocated, trees, incomplete_trees, item in content_tuples[:SYS_TMP_ROOT_CROSSTAB_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_root_other_dir_tree_content_tuple{rank}={key}")
            parts.append(f"sys_tmp_root_other_dir_tree_content_tuple{rank}_files={files}")
            parts.append(f"sys_tmp_root_other_dir_tree_content_tuple{rank}_bytes={allocated}")
            parts.append(f"sys_tmp_root_other_dir_tree_content_tuple{rank}_trees={trees}")
            parts.append(
                f"sys_tmp_root_other_dir_tree_content_tuple{rank}_incomplete_trees={incomplete_trees}")
            if rank != 1:
                continue
            size_buckets = item.get("size_buckets")
            size_buckets = size_buckets if isinstance(size_buckets, dict) else {}
            for bucket in SYS_TMP_ROOT_FILE_ALLOCATED_BUCKETS:
                bucket_item = size_buckets.get(bucket)
                bucket_item = bucket_item if isinstance(bucket_item, dict) else {}
                parts.append(
                    f"sys_tmp_root_other_dir_tree_content_tuple1_size_{bucket}_files="
                    f"{_uint(bucket_item, 'files')}")
                parts.append(
                    f"sys_tmp_root_other_dir_tree_content_tuple1_size_{bucket}_bytes="
                    f"{_uint(bucket_item, 'allocated_bytes')}")
            if not key.endswith("|json_like"):
                continue
            extensions = item.get("json_extensions")
            extensions = extensions if isinstance(extensions, dict) else {}
            for extension in SYS_TMP_ROOT_JSON_EXTENSIONS:
                extension_item = extensions.get(extension)
                extension_item = extension_item if isinstance(extension_item, dict) else {}
                parts.append(
                    f"sys_tmp_root_other_dir_tree_content_tuple1_ext_{extension}_files="
                    f"{_uint(extension_item, 'files')}")
                parts.append(
                    f"sys_tmp_root_other_dir_tree_content_tuple1_ext_{extension}_bytes="
                    f"{_uint(extension_item, 'allocated_bytes')}")
        parts.append(f"sys_tmp_root_other_dir_tree_content_tuple_ranked={rank}")
        parts.append(
            f"sys_tmp_root_other_dir_tree_content_tuple_omitted={max(0, content_distinct - rank)}")
        parts.append(
            f"sys_tmp_root_other_dir_tree_scan_entries={_uint(root_census, 'tree_scan_entries')}")
        tail_features = root_census.get("other_dir_tail_features")
        tail_features = tail_features if isinstance(tail_features, dict) else {}
        tail_rows = []
        for feature, item in tail_features.items():
            if feature not in SYS_TMP_RANDOM_TAIL_FEATURES or not isinstance(item, dict):
                continue
            trees = _uint(item, "trees")
            allocated = _uint(item, "allocated_bytes")
            json_files = _uint(item, "json_files")
            json_allocated = _uint(item, "json_allocated_bytes")
            incomplete_trees = _uint(item, "incomplete_trees")
            same_user_trees = _uint(item, "same_user_trees")
            same_user_allocated = _uint(item, "same_user_allocated_bytes")
            depth_stats = {
                depth: (_uint(item, f"exact_json_{depth}_files"),
                        _uint(item, f"exact_json_{depth}_allocated_bytes"))
                for depth in SYS_TMP_JSON_DEPTH_KEYS
            }
            age_buckets = item.get("age_buckets")
            fixed_age_buckets = None
            if isinstance(age_buckets, dict):
                fixed_age_buckets = {}
                for age_bucket in SYS_TMP_ROOT_TREE_AGE_BUCKETS:
                    age_item = age_buckets.get(age_bucket)
                    if not isinstance(age_item, dict):
                        continue
                    fixed_age_buckets[age_bucket] = (
                        _uint(age_item, "trees"), _uint(age_item, "allocated_bytes"))
            root_prefix_feature = item.get("root_prefix_feature")
            if root_prefix_feature not in SYS_TMP_ROOT_PREFIX_FEATURES:
                root_prefix_feature = None
            root_prefix_allocated = _uint(item, "root_prefix_allocated_bytes")
            if trees or allocated or json_files or json_allocated:
                tail_rows.append((feature, trees, allocated, json_files, json_allocated,
                                  incomplete_trees, same_user_trees, same_user_allocated,
                                  depth_stats, fixed_age_buckets,
                                  root_prefix_feature, root_prefix_allocated))
        tail_rows.sort(key=lambda item: (-item[2], -item[4], -item[1], item[0]))
        rank = 0
        for feature, trees, allocated, json_files, json_allocated, incomplete_trees, same_user_trees, same_user_allocated, depth_stats, age_buckets, root_prefix_feature, root_prefix_allocated in tail_rows[:SYS_TMP_RANDOM_TAIL_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_tail_feature{rank}={feature}")
            parts.append(f"sys_tmp_tail_feature{rank}_trees={trees}")
            parts.append(f"sys_tmp_tail_feature{rank}_bytes={allocated}")
            parts.append(f"sys_tmp_tail_feature{rank}_json_files={json_files}")
            parts.append(f"sys_tmp_tail_feature{rank}_json_bytes={json_allocated}")
            parts.append(f"sys_tmp_tail_feature{rank}_incomplete={incomplete_trees}")
            parts.append(f"sys_tmp_tail_feature{rank}_same_user_trees={same_user_trees}")
            parts.append(f"sys_tmp_tail_feature{rank}_same_user_bytes={same_user_allocated}")
            if root_prefix_feature is not None:
                parts.append(f"sys_tmp_tail_feature{rank}_root_prefix={root_prefix_feature}")
                parts.append(f"sys_tmp_tail_feature{rank}_root_prefix_bytes={root_prefix_allocated}")
            for depth in SYS_TMP_JSON_DEPTH_KEYS:
                depth_files, depth_allocated = depth_stats[depth]
                parts.append(f"sys_tmp_tail_feature{rank}_exact_json_{depth}_files={depth_files}")
                parts.append(f"sys_tmp_tail_feature{rank}_exact_json_{depth}_bytes={depth_allocated}")
            if rank == 1 and age_buckets is not None:
                for age_bucket in SYS_TMP_ROOT_TREE_AGE_BUCKETS:
                    age_trees, age_allocated = age_buckets.get(age_bucket, (0, 0))
                    parts.append(f"sys_tmp_tail_feature1_age_{age_bucket}_trees={age_trees}")
                    parts.append(f"sys_tmp_tail_feature1_age_{age_bucket}_bytes={age_allocated}")
        parts.append(f"sys_tmp_tail_feature_ranked={rank}")
        parts.append(f"sys_tmp_tail_feature_omitted={max(0, len(tail_rows) - rank)}")
        tail_references = root_census.get("other_dir_tail_references")
        tail_references = tail_references if isinstance(tail_references, dict) else {}
        reference_rows = []
        for feature, item in tail_references.items():
            if feature not in SYS_TMP_TAIL_REFERENCE_FEATURES or not isinstance(item, dict):
                continue
            trees = _uint(item, "trees")
            allocated = _uint(item, "allocated_bytes")
            referenced_trees = _uint(item, "referenced_trees")
            referenced_allocated = _uint(item, "referenced_allocated_bytes")
            complete = item.get("scan_complete") is True
            scope = item.get("process_scope")
            if scope != "same_user":
                continue
            if trees or allocated or referenced_trees or referenced_allocated:
                reference_rows.append((feature, trees, allocated, referenced_trees,
                                       referenced_allocated, complete, scope, item))
        reference_rows.sort(key=lambda item: (-item[2], -item[3], -item[1], item[0]))
        reference_rank = 0
        for feature, trees, allocated, referenced_trees, referenced_allocated, complete, scope, item in reference_rows[:SYS_TMP_TAIL_REFERENCE_RANK_LIMIT]:
            reference_rank += 1
            parts.append(f"sys_tmp_tail_reference{reference_rank}={feature}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_scope={scope}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_complete={int(complete)}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_trees={trees}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_bytes={allocated}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_referenced_trees={referenced_trees}")
            parts.append(f"sys_tmp_tail_reference{reference_rank}_referenced_bytes={referenced_allocated}")
            parts.append(
                f"sys_tmp_tail_reference{reference_rank}_unreferenced_trees={max(0, trees - referenced_trees)}")
            if not complete:
                for scan_key in SYS_TMP_TAIL_REFERENCE_SCAN_KEYS:
                    parts.append(
                        f"sys_tmp_tail_reference{reference_rank}_{scan_key}={_uint(item, scan_key)}")
        parts.append(f"sys_tmp_tail_reference_ranked={reference_rank}")
        parts.append(
            f"sys_tmp_tail_reference_omitted={max(0, len(reference_rows) - reference_rank)}")
        name_crosstab = root_census.get("other_dir_root_json_name_crosstab")
        name_crosstab = name_crosstab if isinstance(name_crosstab, dict) else {}
        name_rows = []
        for key, item in name_crosstab.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            fields = key.split("|")
            if len(fields) != 2:
                continue
            tail_feature, name_feature = fields
            if (tail_feature not in SYS_TMP_RANDOM_TAIL_FEATURES
                    or name_feature not in SYS_TMP_ROOT_JSON_NAME_FEATURES):
                continue
            files = _uint(item, "files")
            allocated = _uint(item, "allocated_bytes")
            trees = _uint(item, "trees")
            incomplete_trees = _uint(item, "incomplete_trees")
            if files or allocated:
                name_rows.append((key, files, allocated, trees, incomplete_trees))
        name_rows.sort(key=lambda item: (-item[2], -item[1], item[0]))
        name_distinct = _uint(root_census, "other_dir_root_json_name_crosstab_distinct")
        parts.append(f"sys_tmp_root_json_name_distinct={name_distinct}")
        rank = 0
        for key, files, allocated, trees, incomplete_trees in name_rows[:SYS_TMP_ROOT_JSON_NAME_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_root_json_name{rank}={key}")
            parts.append(f"sys_tmp_root_json_name{rank}_files={files}")
            parts.append(f"sys_tmp_root_json_name{rank}_bytes={allocated}")
            parts.append(f"sys_tmp_root_json_name{rank}_trees={trees}")
            parts.append(f"sys_tmp_root_json_name{rank}_incomplete={incomplete_trees}")
        parts.append(f"sys_tmp_root_json_name_ranked={rank}")
        parts.append(f"sys_tmp_root_json_name_omitted={max(0, name_distinct - rank)}")
        prefix_crosstab = root_census.get("other_dir_root_prefix_crosstab")
        prefix_crosstab = prefix_crosstab if isinstance(prefix_crosstab, dict) else {}
        prefix_rows = []
        for key, item in prefix_crosstab.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            fields = key.split("|")
            if len(fields) != 2:
                continue
            tail_feature, prefix_feature = fields
            if (tail_feature not in SYS_TMP_RANDOM_TAIL_FEATURES
                    or prefix_feature not in SYS_TMP_ROOT_PREFIX_FEATURES):
                continue
            trees = _uint(item, "trees")
            allocated = _uint(item, "allocated_bytes")
            incomplete_trees = _uint(item, "incomplete_trees")
            if trees or allocated:
                prefix_rows.append((key, trees, allocated, incomplete_trees))
        # The diagnostics projection already retains leading rows per tail
        # family. The public monitor has fewer lines, so rank only the leading
        # row of each fixed family; global byte order alone can hide the
        # byte-dominant tempfile family when its semantic prefixes fragment.
        grouped_prefix_rows = {feature: [] for feature in SYS_TMP_RANDOM_TAIL_FEATURE_ORDER}
        for row in prefix_rows:
            grouped_prefix_rows[row[0].split("|", 1)[0]].append(row)
        prefix_rows = []
        for tail_feature in SYS_TMP_RANDOM_TAIL_FEATURE_ORDER:
            family_rows = grouped_prefix_rows[tail_feature]
            family_rows.sort(key=lambda item: (-item[2], -item[1], item[0]))
            prefix_rows.extend(family_rows[:1])
        prefix_rows.sort(key=lambda item: (-item[2], -item[1], item[0]))
        prefix_distinct = _uint(root_census, "other_dir_root_prefix_crosstab_distinct")
        parts.append(f"sys_tmp_root_prefix_distinct={prefix_distinct}")
        prefix_rank = 0
        for key, trees, allocated, incomplete_trees in prefix_rows[:SYS_TMP_ROOT_PREFIX_RANK_LIMIT]:
            prefix_rank += 1
            parts.append(f"sys_tmp_root_prefix{prefix_rank}={key}")
            parts.append(f"sys_tmp_root_prefix{prefix_rank}_trees={trees}")
            parts.append(f"sys_tmp_root_prefix{prefix_rank}_bytes={allocated}")
            parts.append(f"sys_tmp_root_prefix{prefix_rank}_incomplete={incomplete_trees}")
        parts.append(f"sys_tmp_root_prefix_ranked={prefix_rank}")
        parts.append(f"sys_tmp_root_prefix_omitted={max(0, prefix_distinct - prefix_rank)}")
        opencode_layouts = root_census.get("other_dir_opencode_session_diff")
        opencode_layouts = opencode_layouts if isinstance(opencode_layouts, dict) else {}
        layout_rows = []
        for layout, item in opencode_layouts.items():
            if layout not in SYS_TMP_OPENCODE_LAYOUTS or not isinstance(item, dict):
                continue
            trees = _uint(item, "trees")
            allocated = _uint(item, "allocated_bytes")
            json_files = _uint(item, "json_files")
            json_allocated = _uint(item, "json_allocated_bytes")
            incomplete_trees = _uint(item, "incomplete_trees")
            if trees or allocated or json_files or json_allocated:
                layout_rows.append((layout, trees, allocated, json_files, json_allocated, incomplete_trees))
        layout_rows.sort(key=lambda item: (-item[2], -item[4], -item[1], item[0]))
        rank = 0
        for layout, trees, allocated, json_files, json_allocated, incomplete_trees in layout_rows[:SYS_TMP_OPENCODE_LAYOUT_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_opencode_layout{rank}={layout}")
            parts.append(f"sys_tmp_opencode_layout{rank}_trees={trees}")
            parts.append(f"sys_tmp_opencode_layout{rank}_bytes={allocated}")
            parts.append(f"sys_tmp_opencode_layout{rank}_json_files={json_files}")
            parts.append(f"sys_tmp_opencode_layout{rank}_json_bytes={json_allocated}")
            parts.append(f"sys_tmp_opencode_layout{rank}_incomplete={incomplete_trees}")
        parts.append(f"sys_tmp_opencode_layout_ranked={rank}")
        parts.append(f"sys_tmp_opencode_layout_omitted={max(0, len(layout_rows) - rank)}")
        signatures = root_census.get("other_dir_tree_signatures")
        signatures = signatures if isinstance(signatures, dict) else {}
        signature_rows = []
        for signature, item in signatures.items():
            if signature not in SYS_TMP_TREE_SIGNATURES or not isinstance(item, dict):
                continue
            trees = _uint(item, "trees")
            allocated = _uint(item, "allocated_bytes")
            json_files = _uint(item, "json_files")
            json_allocated = _uint(item, "json_allocated_bytes")
            incomplete_trees = _uint(item, "incomplete_trees")
            if trees or allocated or json_files or json_allocated:
                signature_rows.append((signature, trees, allocated, json_files, json_allocated, incomplete_trees))
        signature_rows.sort(key=lambda item: (-item[2], -item[4], -item[1], item[0]))
        rank = 0
        for signature, trees, allocated, json_files, json_allocated, incomplete_trees in signature_rows[:SYS_TMP_TREE_SIGNATURE_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_tree_signature{rank}={signature}")
            parts.append(f"sys_tmp_tree_signature{rank}_trees={trees}")
            parts.append(f"sys_tmp_tree_signature{rank}_bytes={allocated}")
            parts.append(f"sys_tmp_tree_signature{rank}_json_files={json_files}")
            parts.append(f"sys_tmp_tree_signature{rank}_json_bytes={json_allocated}")
            parts.append(f"sys_tmp_tree_signature{rank}_incomplete={incomplete_trees}")
        parts.append(f"sys_tmp_tree_signature_ranked={rank}")
        parts.append(f"sys_tmp_tree_signature_omitted={max(0, len(signature_rows) - rank)}")

    precandidates = breakdown.get("sys_tmp_reclaim_precandidates")
    if isinstance(precandidates, dict):
        complete = precandidates.get("scan_complete") is True
        incomplete = incomplete or not complete
        parts.append(f"sys_tmp_reclaim_pre_complete={int(complete)}")
        gate = precandidates.get("reference_gate")
        parts.append(f"sys_tmp_reclaim_pre_gate={gate if gate == 'required' else 'unknown'}")
        parts.append(f"sys_tmp_reclaim_pre_count={_uint(precandidates, 'count')}")
        parts.append(f"sys_tmp_reclaim_pre_bytes={_uint(precandidates, 'allocated_bytes')}")
        parts.append(f"sys_tmp_reclaim_pre_delete_count={_uint(precandidates, 'delete_count')}")
        parts.append(
            f"sys_tmp_reclaim_pre_delete_bytes={_uint(precandidates, 'delete_allocated_bytes')}")
        parts.append(f"sys_tmp_reclaim_pre_compress_count={_uint(precandidates, 'compress_count')}")
        parts.append(
            f"sys_tmp_reclaim_pre_compress_bytes={_uint(precandidates, 'compress_allocated_bytes')}")
        families = precandidates.get("families")
        families = families if isinstance(families, dict) else {}
        ranked = sorted(
            ((name, item) for name, item in families.items()
             if name in SYS_TMP_RECLAIM_PRE_FAMILIES and isinstance(item, dict)
             and (_uint(item, "count") or _uint(item, "allocated_bytes"))),
            key=lambda item: (_uint(item[1], "allocated_bytes"), _uint(item[1], "count"), item[0]),
            reverse=True,
        )
        rank = 0
        for name, item in ranked[:SYS_TMP_RECLAIM_PRE_FAMILY_RANK_LIMIT]:
            rank += 1
            parts.append(f"sys_tmp_reclaim_pre_family{rank}={name}")
            parts.append(
                f"sys_tmp_reclaim_pre_family{rank}_bytes={_uint(item, 'allocated_bytes')}")
            parts.append(f"sys_tmp_reclaim_pre_family{rank}_count={_uint(item, 'count')}")
        parts.append(f"sys_tmp_reclaim_pre_family_ranked={rank}")
        parts.append(f"sys_tmp_reclaim_pre_family_omitted={max(0, len(ranked) - rank)}")

    tsuitate_gate = breakdown.get("sys_tmp_tsuitate_reclaim_gate")
    if isinstance(tsuitate_gate, dict):
        complete = tsuitate_gate.get("scan_complete") is True
        incomplete = incomplete or not complete
        parts.append(f"sys_tmp_tsuitate_gate_complete={int(complete)}")
        gate = tsuitate_gate.get("reference_gate")
        parts.append(f"sys_tmp_tsuitate_gate_reference={gate if gate == 'required' else 'unknown'}")
        parts.append(f"sys_tmp_tsuitate_gate_idle_sec={_uint(tsuitate_gate, 'idle_seconds')}")
        for key in TSUITATE_GATE_COUNT_KEYS:
            parts.append(f"sys_tmp_tsuitate_gate_{key}={_uint(tsuitate_gate, key)}")

    formats = breakdown.get("strategy_archive_formats")
    formats = formats if isinstance(formats, dict) else {}
    formats_complete = formats.get("scan_complete") is True
    incomplete = incomplete or not formats_complete
    parts.append(f"strategy_archive_formats_complete={int(formats_complete)}")
    buckets = formats.get("formats") if formats_complete else None
    buckets = buckets if isinstance(buckets, dict) else {}
    for name in STRATEGY_ARCHIVE_FORMATS:
        bucket = buckets.get(name)
        bucket = bucket if isinstance(bucket, dict) else {}
        parts.append(
            f"strategy_archive_{name}_count="
            f"{_uint(bucket, 'count') if formats_complete else 0}"
        )
        parts.append(
            f"strategy_archive_{name}_bytes="
            f"{_uint(bucket, 'allocated_bytes') if formats_complete else 0}"
        )
    if formats_complete:
        plain_bytes = _uint(buckets.get("plain"), "allocated_bytes")
        compressed_bytes = _uint(buckets.get("compressed"), "allocated_bytes")
        total_bytes = plain_bytes + compressed_bytes
        share = (compressed_bytes * 100) // total_bytes if total_bytes else 0
    else:
        share = 0
    parts.append(f"strategy_archive_compressed_share_pct={share}")

    attribution = data.get("opencode_session_attribution")
    attribution_complete = (
        isinstance(attribution, dict)
        and attribution.get("version") == 1
        and attribution.get("scan_complete") is True
        and attribution.get("schema_supported") is True
        and isinstance(attribution.get("buckets"), dict)
    )
    parts.append(f"opencode_attr_complete={int(attribution_complete)}")
    parts.append(
        f"opencode_attr_window_sec={_uint(attribution, 'window_sec') if attribution_complete else 0}"
    )
    buckets = attribution.get("buckets") if attribution_complete else {}
    for bucket in OPENCODE_CALLER_BUCKETS:
        item = buckets.get(bucket) if isinstance(buckets, dict) else None
        item = item if isinstance(item, dict) else {}
        for metric in OPENCODE_ATTRIBUTION_METRICS:
            parts.append(
                f"opencode_attr_{bucket}_{metric}="
                f"{_uint(item, metric) if attribution_complete else 0}"
            )

    coverage = attribution.get("coverage") if attribution_complete else None
    coverage_complete = (
        isinstance(coverage, dict)
        and coverage.get("scan_complete") is True
    )
    parts.append(f"opencode_attr_coverage_complete={int(coverage_complete)}")
    for metric in OPENCODE_COVERAGE_METRICS:
        parts.append(
            f"opencode_attr_{metric}="
            f"{_uint(coverage, metric) if coverage_complete else 0}"
        )

    retention = data.get("opencode_retention") or {}
    for label in ("attempt", "default", "worker"):
        item = retention.get(label) or {}
        state = item.get("status")
        if state not in {"running", "completed", "gate_timeout", "disabled", "deferred", "failed"}:
            state = "unknown"
        reason = item.get("reason")
        if not isinstance(reason, str) or not re.fullmatch(r"[a-z0-9_]{1,80}", reason):
            reason = "unknown"
        parts.append(f"retention_{label}={state}")
        parts.append(f"retention_{label}_present={int(item.get('present') is True)}")
        parts.append(f"retention_{label}_readable={int(item.get('readable') is True)}")
        parts.append(f"retention_{label}_age_sec={_uint(item, 'age_sec')}")
        parts.append(f"retention_{label}_reason={reason}")

    timer = retention.get("timer") or {}
    active = timer.get("active")
    enabled = timer.get("enabled")
    parts.append(
        "retention_timer_active="
        + ("active" if active is True else "inactive" if active is False else "unknown")
    )
    parts.append(
        "retention_timer_enabled="
        + ("enabled" if enabled is True else "disabled" if enabled is False else "unknown")
    )

    reclaim = data.get("storage_reclaim_staged")
    reclaim = reclaim if isinstance(reclaim, dict) else {}
    reclaim_status = reclaim.get("status")
    if reclaim_status not in {"missing", "unreadable", "invalid", "ok"}:
        reclaim_status = "unknown"
    parts.append(f"storage_reclaim_status={reclaim_status}")
    parts.append(f"storage_reclaim_present={int(reclaim.get('present') is True)}")
    parts.append(f"storage_reclaim_readable={int(reclaim.get('readable') is True)}")
    reclaim_apply = reclaim.get("apply")
    parts.append(
        "storage_reclaim_apply="
        + ("1" if reclaim_apply is True else "0" if reclaim_apply is False else "unknown")
    )
    parts.append(f"storage_reclaim_age_sec={_uint(reclaim, 'age_sec')}")
    parts.append(f"storage_reclaim_stale={int(reclaim.get('stale') is True)}")
    reclaim_stages = reclaim.get("stages")
    reclaim_stages = reclaim_stages if isinstance(reclaim_stages, dict) else {}
    for stage in STORAGE_RECLAIM_STAGES:
        item = reclaim_stages.get(stage)
        item = item if isinstance(item, dict) else {}
        result = item.get("result")
        if result not in STORAGE_RECLAIM_RESULTS:
            result = "unknown"
        reason = item.get("reason")
        if reason not in STORAGE_RECLAIM_REASONS:
            reason = "unknown"
        parts.append(f"storage_reclaim_{stage}={result}")
        parts.append(f"storage_reclaim_{stage}_reason={reason}")

    # File-stage retention (azumag/docich#3140). Only fixed enums and numbers
    # are rendered; the helper's plan paths never reach diagnostics.
    session_file = data.get("opencode_session_file") or {}
    state = session_file.get("status")
    if state not in {"completed", "failed", "gate_timeout"}:
        state = "unknown"
    reason = session_file.get("reason")
    if not isinstance(reason, str) or not reason.replace("_", "").isalnum():
        reason = "unknown"
    mode = session_file.get("mode")
    if mode not in {"dry-run", "apply"}:
        mode = "unknown"
    parts.append(f"session_file_retention={state}")
    parts.append(f"session_file_retention_reason={reason}")
    parts.append(f"session_file_retention_mode={mode}")
    parts.append(f"session_file_retention_age_sec={_uint(session_file, 'age_sec')}")
    parts.append(f"session_file_retention_planned={_uint(session_file, 'entries_planned')}")
    parts.append(f"session_file_retention_removed_bytes={_uint(session_file, 'bytes_removed')}")
    return 1, int(incomplete), ",".join(parts)


def main(argv):
    if len(argv) != 2:
        print("usage: summarize_storage.py <runtime-diagnostics.json>", file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as handle:
            wrapper = json.load(handle)
    except (OSError, ValueError):
        print("storage_breakdown_available=0")
        print("storage_breakdown_incomplete=1")
        print("storage_context=storage_breakdown_unavailable=1")
        return 0

    diagnostics = wrapper.get("diagnostics") if isinstance(wrapper, dict) else None
    available, incomplete, context = render(diagnostics)
    print(f"storage_breakdown_available={available}")
    print(f"storage_breakdown_incomplete={incomplete}")
    print(f"storage_context={context}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
