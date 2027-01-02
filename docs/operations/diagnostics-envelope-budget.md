# VM diagnostics envelope section 予算設計 (#3328)

`ops/vm_actions/collect_diagnostics.py` が生成し `ops/vm_actions/gateway.py` が公開する VM diagnostics envelope の、section 別予算・段階縮退方針・両 cap の整合仕様をまとめる。

## 1. cap と帯域の整合

| 層 / 定数 | 値 | gateway 64 KiB 比 | 役割 |
|---|---:|---:|---|
| `runtime_registry.MAX_JSON_BYTES` | 36 KiB (36,864 B) | 56.3% | soft detail 縮退の目標値（optional な配列・履歴を先に削る） |
| `collect_diagnostics.HEADROOM_COMPACT_BYTES` | 43 KiB (44,032 B) | 67.2% | headroom 帯の軽量 compaction 発動閾値（#5754 / PR #5929, #6055） |
| `vm-diagnostics-headroom-monitor.yml` `WARN_PERCENT` | 80% (52,429 B) | 80.0% | monitor の `headroom_low` アラート発火 / 未満で自動 close |
| `collect_diagnostics.HARD_JSON_BYTES` | 56 KiB (57,344 B) | 87.5% | collector の hard ceiling 保証（丸ごと drop の最終防波堤） |
| `gateway.DIAGNOSTICS_STDOUT_MAX` / `DIAGNOSTICS_JSON_MAX` | 64 KiB (65,536 B) | 100.0% | gateway の stdout 読み取り / sanitize 後再直列化の fail-closed 上限 |

### 両 cap の整合条件

- `MAX_JSON_BYTES < HEADROOM_COMPACT_BYTES < WARN_PERCENT(80%) < HARD_JSON_BYTES < DIAGNOSTICS_JSON_MAX == DIAGNOSTICS_STDOUT_MAX` を不変条件とする。
- collector hard ceiling（56 KiB）と gateway cap（64 KiB）の差分 **8,192 B** は、gateway 側で後付けする top-level key（`bundle_storage` / `ops_brief_projection`、条件付きで `projection_paths_needing_review` / `projection_deferred` / `projection_advanced`、および drift 時の `severity_triggers` 更新）と再直列化の予約枠として維持する。
- gateway の sanitizer（`DIAGNOSTICS_STR_MAX=500`, `DIAGNOSTICS_LIST_MAX=100`）は縮める方向にのみ効くため、collector 側バイト数は gateway 側本体サイズの上界になる。
- monitor の 80% アラート（52,429 B）は hard ceiling（57,344 B）より先に発火するため、「evidence 欠落前にアラート」の順序を保つ。headroom compaction の目標帯（43 KiB 付近）により、通常運用時は 80% 閾値に対して約 8 KiB の谷を確保する。

## 2. section 構成と実測配分

`collect_diagnostics.py` の `main()` は `status` + **65 section**（計 66 top-level key）を組み立て、gateway が後付け key を加える。

| 時点 / 計測元 | envelope (gateway) | section_bytes total | usage | 主要 section 内訳 |
|---|---:|---:|---:|---|
| 2026-11-08 直接取得（Phase 1 前・#3328 記録） | 53,432 B | 52,051 B | 81% | `storage_breakdown` 9,890 B / `host_metrics` 4,755 B / `corners` 3,626 B / `hanjuku_tactical` 3,507 B / `soren91_drop_profile` 2,638 B / `others` 27,635 B |
| 2026-12-13 monitor run `49158621448`（Phase 1 後） | 44,835 B | 44,686 B | 68% | `corners` 6,342 B / `host_metrics` 4,983 B / `storage_breakdown` 3,986 B / `hanjuku_tactical` 3,423 B / `market_paper` 1,913 B / `others` (30 section) 4,536 B |
| 2026-12-14 monitor run `49250961410`（Phase 1 後） | 44,116 B | 43,967 B | 67% | `corners` 6,342 B / `host_metrics` 4,975 B / `storage_breakdown` 3,836 B / `hanjuku_tactical` 2,737 B / `market_paper` 1,913 B / `others` (30 section) 4,586 B |

### 計測境界の定義

- collector 側 `meta.section_bytes`（`_compute_section_bytes`, `_SECTION_BYTES_TOP_N = 5`）: `_diagnostics_budget` 適用後に top-level key 単位で計測し `meta` に埋め込む。注入によって `HARD_JSON_BYTES` を超える場合のみ `meta.section_bytes` を取り下げて envelope を守る。
- gateway / monitor 側 `ops/vm_actions/diagnostics_headroom.py`（`summarize_section_bytes`, `_MAX_TOP_SECTIONS = 32`）: gateway が sanitize・後付けした最終 document から上位 32 section の key 名とバイト数のみを再計測して出力する。値・path・生 diagnostics は公開しない。

## 3. Tier 分類と per-section 予算表（v2 確定値 + 現行実測）

| Tier | 対象 section | soft 目標 | hard 上限 | 2026-12-14 実測 | 超過時の縮小・drop 方針 |
|---|---|---:|---:|---:|---|
| Tier A（不減 `_HARD_KEEP`） | `meta`, `prediction`, `lawsim`, `severity_triggers`, `worker_severity_summary`, `ab_rejection_streak`, `soren_deadline_audit`, `soren_landing_residuals`, `soren_merge_passup`, `opencode_retention`, `opencode_session_file`, `twitch_oauth`, `kick_oauth`, `tracked_drift` | — | section key は不減 | `severity_triggers` 1,065 B / `prediction` 917 B / `meta` 865 B | hard ceiling でも section key は落とさない。内部detailは個別 ladder で縮退し得る（`soren_deadline_audit` は最新盤面と全件の scalar を優先）。`corners` 内の `_CORNER_HARD_KEEP`（`game_switch`, `corner_rotation` + `corner_states` 骨格）と `hanjuku_tactical` の `policy`/`chart_worker`/`chapter`/`age_sec` も `_section_omission_stub` で保全する |
| Tier B（主要 section） | `corners` | 8 KiB | 12 KiB | 6,342 B (14%) | headroom 帯: `retro_corner.decision_plans` を `reason=headroom_compact` へ畳み、nested `retro_scores` では integrity counters（records/invalid/sources/truncated/age/max_same_score_run）を残して older tail samples だけを最新1件へ畳む。null/empty 既定値も除去。hard 帯: `decision_plans` / `retro_scores` 省略 → `_corners_hard_trim` で大きい entry から `_corner_stub` 化（`_CORNER_HARD_KEEP` 維持）→ 最終段のみ whole-section stub |
| Tier B（主要 section） | `storage_breakdown` | 6 KiB | 9 KiB | 3,836 B (8%) | headroom 帯: `_compact_storage_headroom` で `sys_tmp_top_level.by_extension` を上位 `SYS_TMP_EXTENSION_KEEP` (4) + `other_extensions` に集計し、`scan_complete` を残して 0/false 既定値を除去。`fixed_shapes` は closed vocabulary（最大21族）と順位リストだけで、headroom 帯では上位 `SYS_TMP_SHAPE_KEEP` (5) + `other_shapes` 集計へ畳み、alert context でも上位5族まで投影。`other_dir_tail_features` の age histogram は monitor が公開する byte-heaviest 1族だけを残し、軽い族では row totals を残して age detail だけを畳む。hard 帯: 既存の上位3行縮退後も 9 KiB を超える場合は、byte-ranked な investigative tail を2行→1行へ段階的に絞る（#8927） |
| Tier B（主要 section） | `host_metrics` | 4 KiB | 6 KiB | 4,975 B (11%) | headroom 帯: `_compact_host_metrics_headroom` で `HEADROOM_HOST_SAMPLES` (3) + boot 境界点へ trim し null/empty 除去。hard 帯: `_host_metrics_hard_trim` で最新点 + boot 境界 floor まで最古点から trim（floor が収まらない場合は境界点を焼かずに保持） |
| Tier B（主要 section） | `hanjuku_tactical` | 3 KiB | 4 KiB | 2,737 B (6%) | soft 帯: `output_omitted` stub 化しつつ `policy`/`chart_worker`/`chapter`/`age_sec`/`refill`/`last_house_deferral` を保持。headroom 帯: `recent_decisions` 2 件、`orders`/`retries`/`sorties` 4 件（active / boss step 優先）、`chart_worker.recent` 1 件へ trim し null/empty 除去 |
| Tier B / C（補助・optional） | `soren91_drop_profile`, `stream_title_attempts`, `opencode_session_attribution`, `opencode_retention` | 1–2 KiB | 4 KiB | 各 <1 KiB（headroom 帯で 1 KiB 以上なら stub 化） | soft 帯で `soren91_drop_profile` の `groups`/`games`/`slowest` を省略。headroom 帯（43 KiB 超〜56 KiB 以下）で `HEADROOM_AUX_SECTIONS` のうち 1 KiB 以上の section を `reason=headroom_compact` へ stub 化 |
| Tier C（optional detail） | `ai`, `workers`, `cpu_profile`, `pulse_sink_inputs`, `pulse_source_outputs`, `nethack_history`, `nethack_xlog` | 各 1–2 KiB（`nethack_*` 計 4 KiB） | 各 2–4 KiB（`nethack_*` 計 8 KiB） | `ai` 1,451 B / `workers` 814 B / `cpu_profile` 910 B / `nethack_*` 計 ~4.5 KiB | soft 帯（36 KiB）で `recent_events`/`workers.details` → `anomalous_components` → `cpu_profile` 10行→5行→0行（1行要約は保持）→ `pulse.*.streams`（`attribution` は保持）→ `nethack_xlog` detail → `nethack_history` 旧→最新の順に縮小。hard 帯で `_HARD_DROP_ORDER`（`corners` → `ai` → `workers` → `nethack_history` → `soren91_drop_profile` → `host_metrics`）→ largest-first fallback |

### 合計予算の運用指標

- **通常運用目標**: gateway envelope **≤ 44 KiB (≤ 67%)**（2026-12-14 実測 44,116 B = 67% で達成済み）。
- **要注意帯**: **48 KiB (73%) 超**（80% アラート 52,429 B まで残り約 4 KiB）。
- **アラート発火**: **80% (52,429 B) 以上**、または hard ceiling で省略された section が **30 以上**（`vm-diagnostics-headroom-monitor.yml`）。省略カスケードは envelope を 80% のすぐ下に収めるため、バイト数だけでは飽和を検知できない（#8446）。

## 4. 段階導入の進捗と今後のトリガ

- **Phase 0（計測・完了）**: `meta.section_bytes`（PR #3342, #3421）、monitor summary 出力（PR #3428）、gateway 側上位 32 section 集計 `diagnostics_headroom.summarize_section_bytes`（PR #5178, #5526, #5550）。
- **Phase 1（大物の headroom compaction と hard 保全・完了）**: `HEADROOM_COMPACT_BYTES = 43 KiB` と 4 大 section の compaction・`HEADROOM_AUX_SECTIONS`（PR #5929）、配列 cap 引き締め（PR #6055）、hard cascade 後の再 compaction（#6269）、hard ceiling 時の `hanjuku_tactical` / `corners` 完了証拠保全（PR #4205, #6674）。本番 envelope は 81–82%（53–54 KiB）から **67–68%（44–45 KiB）** へ低下し、headroom アラートの反復発火は解消した。
- **#8446（2026-12-27・hard ceiling 飽和の緩和）**: 本番の予算適用前 payload は 204 KB（`storage_breakdown` 69.9 KB / `corners` 35.6 KB / `soren91_drop_profile` 19.9 KB / `soren_deadline_audit` 12.4 KB）で、毎回 41〜44 section が省略されていた。原因は (1) `_hard_compact_storage_breakdown` が `root_census` の1階層上を見ていて空振りしていた、(2) `soren_deadline_audit` が過去3件の盤面を常に保持していた、の2点。hard ceiling 超過時は、section を丸ごと落とす前に両者を縮める。過去インシデントの盤面は1時間ごとに1件ずつ交代で載せ（`pieces_truncated`）、最新1件の盤面と全件のスカラー証拠は常に残す。`soren_landing_residuals` の群別統計は、監視が公開する値だけ残す。section を省略した envelope は `SHED_TARGET_JSON_BYTES`（compact 50 KiB）以下に収める。`HARD_JSON_BYTES` は空白込みの長さで判定するため、それだけでは compact 52 KiB 台で止まり 80% アラートに触れる。初回反映後の本番実測3回で省略は 19〜25 section（反映前は 41〜44）。
- **#8927（2026-12-30・Phase 2 の初回実装）**: 48 KiB 帯の継続超過ではなく、51,591 B / 78% で 30 section が hard ceiling 省略となった1回の飽和を契機に、既存設計の drop 順を崩さない pre-drop ladder を追加する。順序は (1) monitor 表示上すでに有界な `corner_rotation.excluded` の先頭8件 / `timetable_skips` の末尾4件だけを残す、(2) `HEADROOM_AUX_SECTIONS` を hard 直前でも `reason=headroom_compact` へ畳む、(3) それでも超過する場合だけ `soren_deadline_audit` の過去盤面ローテーションをさらに畳み、最新盤面と過去件の scalar/count を残す、(4) `storage_breakdown` は hard 9 KiB 上限へ向けて investigative tail を段階的に絞る。実装上は rotation/aux の次に storage・通常の deadline compaction が走り、corner entry 単位の縮退後も超える場合だけ deadline severe rung へ進む。いずれも whole-section drop より前に発動し、固定 skeleton 再設計や cap 値変更は行わない。効果は次回以降の monitor で `shed_sections` と usage が下がるかを受動確認する。
- **#9272（compaction 後も残った headroom 飽和）**: headroom 帯では nested `corners.retro_scores` の older tail samples を最新1件へ畳む。#2392 の integrity counters（records/invalid/sources/truncated/age/max_same_score_run）は残し、daily command-brain games の public monitor 向け5件 tail は hard-kept top-level projection が保持する。`storage_breakdown` では monitor が公開する byte-heaviest 1族の age histogram だけを残し、軽い族は row totals を保持したまま age detail を畳む。効果は monitor の `envelope_bytes` / `shed_sections` で受動確認する。
- **Phase 2 / Phase 3（必要時のみ実施）**:
  - 実施トリガ: 新規 section 追加や固定 skeleton 増加により、compaction 後の通常 envelope が継続的に **48 KiB (73%)** を超える場合。
  - 候補施策: 汎用 per-section ladder のテーブル駆動化、top-level 複製（`prediction`/`lawsim`）や固定 skeleton 群（`others`）の棚卸し。
