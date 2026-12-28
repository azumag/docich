# Runtime diagnostics（read-only, owner-only）

production VM の runtime 状態を、Desktop Commander や対話 SSH に依存せず、
ChatGPT / GitHub Actions から安全に直接診断するための正規経路。

```
ChatGPT → GitHub Actions → owner-only VM gateway → sanitized read-only diagnostics → production VM
```

正本コード:

- `ops/vm_actions/gateway.py` — `diagnostics` operation（allowlist・検証・出力sanitize）
- `ops/vm_actions/authorize.py` — owner-only 認可
- `ops/vm_actions/collect_diagnostics.py` — VM 上で動く固定 collector（read-only）
- `ops/vm_actions/runtime_registry.py` — 診断カバレッジの正本 registry
- `.github/workflows/vm-operations.yml` — `diagnostics` 手動実行

## Operation 契約

- `diagnostics docich production <sha>` のみ許可。preview は拒否（preview に live runtime は存在しない）。
- SSH forced command は 4 要素固定。arbitrary shell command を渡す経路は存在しない。
  diagnostics は stdin を読まない。
- owner-only 認可は維持する（actor / triggering_actor / ref / workflow_ref の検証）。
  read-only のため production confirm は不要。
- gateway は collector が production git HEAD と一致する tracked-clean であることを
  毎回検証する。不一致なら fail-closed（`VM operation rejected`）。
- collector は固定 argv（soren root のみ）・scrubbed env・timeout 60s で実行される。
- 出力は gateway が型・サイズ・secret-like key を再検証してから返す。
  stdout 上限 64 KiB、最終 JSON 上限 49 KiB、文字列 500 字、list 100 件、深さ 8。
- production exec の stdout 秘匿境界は不変。diagnostics 以外の経路で
  production の任意コマンド結果を Actions へ公開してはならない。
- `stream_title_sync` は Soren の owner-only journal 1ファイルだけを読む。最大32KiB、最新行だけを許可schemaで検証し、現在の Soren gitlink SHA と一致し15分以内の記録に限って platform enum / skip reason を表示する。
- `severity_triggers` は固定 enum の boolean だけを持つ帰属表。collector は budget 適用後、gateway は sanitize/projection 後の最終出力で、`status` が `warn` / `critical` なら少なくとも1つの trigger が boolean `true` であることを再検査する。既知 trigger が全て false の warn/critical だけを `severity_unattributed=true` にし、正常系や既に帰属済みの trigger を上書きしない。
- `channel_point_requests` はチャネルポイントのリクエスト引き換えを issue 化する oneshot poller の固定 health だけを投影する。`status`、時刻、件数、fixed enum の errors/reward kinds に限定し、issue URL・reward ID・視聴者名・視聴者入力は出さない。未認可や reward title conflict は runtime 全体の severity へ直接結合せず、同 section の status として観測する。
- `stream` は gateway_entry が直接配信の `size` / `fps` / `video_kbps` だけを secret なしで投影する。旧 soviet_now owner 専用の `configure_linux_stream_profile.sh` は direct-stream  ownership 移行で退役したため、その reference 側だけが欠ける `stream_profile_comparison_unavailable` は観測不能の情報として扱い、runtime severity を上げない。effective 値の欠落、または完全な reference に対する drift は従来どおり warn で、`stream_profile_comparison_unavailable` / `stream_profile_drift` trigger に帰属する。

## ゲスト OS 無応答時は diagnostics を使えない

diagnostics は SSH gateway とゲスト OS 上の collector に依存する。SSH の banner exchange が
タイムアウトし管理 WebUI も応答しない状態では、この経路は復旧にも原因調査にも使えない。
その場合は `docs/operations/vm-guest-unresponsive-recovery.md` の帯域外通常再起動
（オーナー明示承認・通常再起動・公開 A/V 再受入）に従う。

復旧後は diagnostics の固定 field と時刻を Issue へ転記する。Actions の run 履歴は
失われることがあり、run ID だけでは後から証拠を再取得できない。

## 汎用 PID helper の診断専用契約（#2469 follow-up）

`ops/vm_actions/safe_pid_cleanup.py` は、既存 API 名
`safe_unlink_pid_file()` / `safe_cleanup_stale_pid_files()` を維持するが、
PID ファイルを unlink しない。戻り値の success は常に `False`。
dead/zombie PID と観測しても `cleanup_disabled:no_writer_lock` を返す。
live PID は `pid_alive`、その他の guard 不成立は従来の理由コードを返す。
`dry_run=True` も同じ診断であり、`deleted` / `would_delete` は返さない。

writer と共有する排他契約がないため、存在・stat・inode の再確認だけでは
最終検査から unlink までの置換競合を防げない。診断結果は観測時点の情報であり、
後から同じパスを削除してよい根拠にしない。実際の cleanup は、writer との協調を
含む別途レビュー済みの所有 lifecycle に属する。この helper は gateway の
`diagnostics` collector に組み込まれておらず、soviet_now の専用 cleanup helper とも別実装。

ローカル fixture での CLI 例:

```sh
python3 ops/vm_actions/safe_pid_cleanup.py /path/to/test-root
python3 ops/vm_actions/safe_pid_cleanup.py --dry-run /path/to/test-root
```

root 省略時は `/home/ubuntu/soren`。`--dry-run` は互換引数で、指定の有無・順序によらず
診断のみ。走査対象は `tmp/state/*.pid` と `tmp/.soren_loop.lock/pid`。
結果は `SKIP: <path> (<reason>)` と表示する。終了コード 0 は走査の完了を示し、
cleanup の成功・対象の不存在・すべての読み取りの成功を保証しない。

## Output 契約

```json
{
  "status": "ok",
  "meta": {"generated_at": 0, "window_sec": 900, "docich_head": null, "soviet_head": null, ...},
  "stream_title_sync": {"record_status": "fresh", "occurred_at": "2026-10-02T12:00:00Z",
                        "age_sec": 30, "event": "result",
                        "run_soren_sha": "<40-hex>", "same_soren_sha": true,
                        "skip_reason": "none", "youtube": "updated", "kick": "not_live"},
  "tracked_drift": {"parent_tracked_dirty": 0, "owned_submodule_head_mismatch": 0,
                    "owned_submodule_tracked_dirty": 0,
                    "owned_submodule_missing_or_invalid": 0,
                    "scan_complete": 1, "unknown": 0, "drift_detected": 0},
  "host_metrics": {"status": "ok", "points": 8, "points_available": 137,
                   "oldest_age_sec": 420, "newest_age_sec": 18,
                   "boots": 2, "current_boot": "<12-hex>", "spans_reboot": true,
                   "unit_order": ["<fixed unit name>", "..."],
                   "retention": {"interval_sec": 60, "max_points": 240,
                                 "max_bytes": 262144},
                   "stream_recent": [[18, "o", 20, 3644.5, 16, 14, 1, "o", 8414, 0]],
                   "samples": [{"age_sec": 18, "t": 0, "load1": 0.42,
                                "mem_available_kb": 0, "swap_free_kb": 0,
                                "cpu_busy_pct": 12.5, "psi_io_some10": 0.0,
                                "disk_write_sectors": 0, "units": 0,
                                "down_units": []}]},
  "workers": {"expected": 19, "running": 6, "stopped": [], "paused": [],
              "duplicates": [], "zombies": [], "stale_pid_files": [],
              "unregistered": [], "required_down": [], "required_stale": [], "details": {},
              "chat_worker": {"pid": 1234, "alive": true, "stale_pid_file": false}},
  "worker_severity_summary": {"required_down_categories": {"radio": 0},
                              "required_stale_categories": {"radio": 0}},
  "ab_rejection_streak": {"present": true, "readable": true, "streak": 2,
                          "age_sec": 42},
  "semantic_decision": {"present": true, "readable": true,
                        "comment_classifier_backend": "jev", "backend": "jev",
                        "route": "direct", "requested_model": "jev-1.13.0",
                        "credential": "present", "fallback_route": "vercel",
                        "fallback_credential": "present"},
  "queues": {"lanes": {"radio": {"locked": true, "owner_alive": true, "age_sec": 43}},
             "stale_locks": 0, "queue_giveups_15m": 0},
  "ai": {"attempts_15m": 0, "failures_15m": 0, "rate_limits_15m": 0,
         "fallbacks_15m": 0, "all_failed_15m": 0, "recent_events": [],
         "anomalous_components": {}},
  "improvement": {"running": false, "stale": false,
                  "persist": {"present": true, "clone_present": true, "readable": true,
                              "result": "ok", "reason": "none", "rc": 0,
                              "origin_main": "<40-hex>",
                              "last_success_at": 1792765266,
                              "last_success_age_sec": 42,
                              "age_sec": 42, "stale": false,
                              "branch": "runtime/eloop-improve",
                              "commit": "<40-hex>", "last_failure": null},
                  ...},
  "corners": {"state_dir_found": true,
              "game_switch": {"present": true, "phase": "ready", "active_game": "sorengame",
                              "last_status": "succeeded", "last_error_code": null, ...},
              "weather_corner": {"present": true, "status": "completed",
                                 "selection_kind": "automatic",
                                 "rotation_request_matches_last_result": true,
                                 "started_at": 1790942400, "completed_at": 1790942580,
                                 "start_receipt": {"status": "succeeded",
                                                   "result_matches_owner": true,
                                                   "runtime_matches_owner": true,
                                                   "generation_matches_owner": true},
                                 "restore_receipt": {"status": "succeeded",
                                                     "result_matches_owner": true,
                                                     "runtime_matches_owner": true,
                                                     "generation_matches_owner": true}, ...},
              "soren_game": {"present": true, "readable": true, "state": "MOVE",
                             "age_sec": 2, "founding_seen": false,
                             "founding_marker_current": false,
                             "founding_marker_stale": false,
                             "make_soren_count": 0, "game_count": 12,
                             "score": 117, "pieces_count": 16,
                             "runner_pid": 1234, "runner_alive": true},
              "game_switch_fifo": {"present": true, "readable": true,
                                    "queued_count": 0, "head": null, ...},
              "retro_corner": {"present": true, "status": "active", "game": "gnurobots", ...},
              "paper_corner": {"present": false, "readable": false},
              "presentation": {"present": true, "mode": "detailed", ...},
              "boundary": {"improvement": {"present": true, "completed_at": 0, "age_sec": 0},
                           "prediction": {"present": false, "completed_at": null, "age_sec": -1}},
              "ab": {"state_present": true, "pattern": "ABBA", "games_lines": 12,
                     "games_tainted": 0, "games_age_sec": 42, "candidate_pending": true, ...}},
  "runtime_presentation": {"present": true, "readable": true, "reason": "ok",
                           "active_runtime": true, "status": "ready",
                           "display": ":1", "window": "2097160",
                           "width": 299, "height": 224, "age_sec": 12},
  "encoder": {"schema_version": 1, "present": true, "readable": true,
              "source": "twica_common", "state": "running", "ready": true,
              "frames_sent": 123456, "fps": 29.97, "progress_age_sec": 2,
              "out_time_sec": 98765, "output_bytes": 123456789,
              "bitrate_kbps": 2500.5, "dup_frames": 0, "drop_frames": 0,
              "speed": 1.0, "reason": "ok"},
  "relay_egress": {"status": "ok", "scan_complete": true,
                   "connections": 2, "established": 2, "connecting": 0,
                   "closing": 0, "other_state": 0,
                   "tx_queue_bytes_total": 0, "tx_queue_bytes_max": 0,
                   "rx_queue_bytes_total": 0, "rx_queue_bytes_max": 0,
                   "retransmissions_total": 0, "retransmissions_max": 0},
  "webui": {"unit_file": true, "unit_active": true, "unit_enabled": true,
            "main_pid": 1234, "n_restarts": 0, "served_port": 8787,
            "served_reachable": true, "served_matches_deployed": true,
            "listener_is_unit": true}
}
```

- `status` は `ok` / `warn` / `critical` に正規化する。
- critical: required worker の停止（pause 中を除く）/ required の stale PID。
- lifecycle制御: lifecycle_pause.active=true かつ waiting_for="lifecycle_handover" / "fresh_launch" の required worker 停止は証拠ありで warn、証拠なしで critical（fail-safe）。`fresh_launch` は旧generation停止後に次のgame起動を待つ正常な terminal park であり、active evidenceがある停止を通常crashと同じcriticalへ戻さない。
- warn: paused worker、未登録 PID、重複、zombie、stale lock、直近 all_failed /
  queue give-up、改善ループの stale・retry 滞留、
  および `corners.corner_rotation.status == "recovery_required"`
  （共有面は健全でも全自動cornerが止まる latch。#986）。
- 単発の rate-limit だけで critical にしない。rate-limit は件数のみ報告する。
- queue waiter 数は lock 形式から観測できないため報告しない（不明は不明と扱う）。
- 診断は stale lock を削除しない。観測のみ。WARNへ上げるのはowner生存が確認できる stale lock、またはowner不明で安全に self-heal すると証明できないものだけ。owner PIDの死亡が確認できる残骸は次回acquire時にqueueが回収するため、固定contextには出すが単独ではWARNにしない。
- `hanjuku_tactical.last_house_deferral` は直近1件の修理処理の保留記録です。
  同じrun identity・章・月、400tick以内に限り、`age_ticks` と固定コードだけを出します。
  `position_unread` は現在の屋根配置から位置を確認できず、`alignment_limit` は位置合わせ上限、
  `route_unverified` は経路の安全性を確認できず保留した判定です。その他の保留は `other`。
  `phase` は `castle_confirm` / `house_view` / `house_confirm` / `other` です。
  close後も残る履歴であり、現在もキャンセル中、物理的に危険、または修理成功という証明ではありません。
  名前・自由文・identityは出力せず、古い世代や月・不正な記録はnull、容量削減時も固定形式だけを維持します。
- `hanjuku_tactical.policy.march` は進軍の停滞を直接示す固定要約です。
  `state` は `active`（実行中の注文あり）/ `overdue`（出撃済み注文の到着が未実測）/
  `parked`（到着未実測のまま出し直し上限に達して待機）/ `idle` のいずれかです。
  併せて `overdue` / `exhausted` の step、最も古い到着未実測の `oldest_age_ticks`、
  出撃ごとの `sorties.<step>.age_ticks` / `relaunch` / fixed enum の `purpose` /
  未確定出撃の `planned_target`、実測済みの四季王サイト
  `boss_victories.count` / `sites` を返します。`sites` は固定4地点名だけを出します。
  `launched_orders` は発射台帳の新しい順最大8件で、fixed enum の `purpose` と
  `target` / `source` / 許可リスト済みの `general` だけを返します。行軍中の
  `sorties` 行は戦闘や月次処理で観測を逃す一過性のものですが、台帳は行軍解決後も
  残るため、目的の記録が働いているかを非一過性に確認できます（docich#7257）。
  headroom 圧縮時は新しい4件を残し、`launched_orders_omitted` に落とした件数を出します。
  あわせて章の `captured_count` / `castle_loss_count` / `home_taken`、`boss_defeated`、
  注文ごとの再試行回数 `retries` を返し、サイト出撃が出ていないのか、敗戦後に
  再試行中なのか、城を失って前提が崩れているのかを切り分けます。城名・将軍名の
  自由な配列は出さず、個別名が必要な場合は既存の `garrison` の既知キーだけを使います。`parked` は「いま進軍が止まっている」
  候補であり、戦闘中・月次処理中・単なる到着待ちを区別しないため、`active` と
  `screen_kind` / `phase` を併読します。`bot_version` は観測時点のbot記録が名乗る
  版で、deploy済みコードとの一致を単独では保証しません。自由文・理由・identityは出しません。
- `hanjuku_tactical.policy.selection_loop` は城の将軍一覧での選択エピソードのうち
  最新の1件を示す固定要約です。`state` は `watching` / `exhausted` / `other`、
  `last_action` は `a` / `move` / `scan` / `hold` / `other` だけを返します。
  `obs`（同一キーで観測した回数）、`limit`（打ち切り観測上限）、`roster_size`、
  `target_slot`（一覧内の序数。0〜64）、`target_switches`、`direction_flips`、
  `confirm_without_transition`（A送信後も同じ将軍にカーソルが残った回数。遷移フェードとして
  直後の1観測は含めない）、
  `unconfirmed_visits`（Aを送った来訪が一覧の遷移に至らないまま繰り返された回数。
  0〜8にクリップ。付き添い待ちなど有限の待ちで終わった来訪は数えない）、
  `strikes_max`（論理選択キーごとの strike 数の最大値。0〜64にクリップ）、
  `backoff_active`（strike 後のバックオフ待機中にあるキー数。最大16）、
  `visit_sent_a`（直近の来訪でAを送ったか。Aを送らない hold は false）、
  `age_ticks` は上限付きの整数です。キー（城名を含む）・step・将軍名・カーソル名は
  出しません。watch が無い、または `last_tick` が不正なら null です。
  `general_select_strikes` が無い旧botでは `strikes_max` / `backoff_active` は0、
  `visit_sent_a` は false です。
  この値は `general_select_watch` が同時4キーに有界で、注文が
  launched / launched_unconfirmed / done になった時、600 tick 観測が無い時、
  章替わりで消えるため、null は「選択ループが無い」ではなく「いま記録が無い」
  を意味します。
  「一覧→カード→取り消し（`sortie_actor_unconfirmed` 等）→一覧」の繰り返しは、
  一覧へ戻るたびに来訪を区切ってカウンタを戻すため、この選択予算では捕まえません。
  その種のループは取り消し・再試行側の予算（`sortie_retry_guard` 等）に任せる設計です。
- `hanjuku_tactical.policy.general_jump` は X→しょうぐん名簿ジャンプの匿名要約です。
  `active` / `phase`（`menu` / `list` / `confirm`、それ以外は null）、`age` / `total` /
  `scrolls`、`skips_active`（将軍ごとのskip窓が有効な件数）、`absent_active`
  （不在skip窓が有効な件数）、`absent_locked`（不在が再確認されてロックされた
  将軍数。期限なしskip。最大64）、`budget_spent_sorties`（3回上限に達した行軍数）、
  `last_why`（`limit` / `menu_not_open` / `unexpected_menu` / `hand_hidden` /
  `roster_missing` / `list_not_open` / `unexpected_list` / `general_missing` /
  `select_opens_status` / `month_menu` / `confirm` / `other` のみ）、
  `last_age_ticks` を返します。将軍名・名簿の行・自由文は出しません。
- `hanjuku_tactical.policy.orders_duplicates` は `policy.orders` の step を
  `step.rsplit(':',1)[-1]` のローカルstepで集計し、`orders_total` / `local_steps` /
  `duplicated_local_steps` / `max_prefixes_per_local_step` を返します。同じ論理注文が
  別の `A:` / `I:` prefix で再発行されているかを、step文字列を追加で出さずに示します。
- `hanjuku_tactical.policy.plan_repeats` は `retro_corner.decision_plans` の
  `top_signature` と `trailing_repeat` だけを再掲したものです。1KiB未満で、
  `corners` が hard ceiling で `output_omitted` になっても `policy` と一緒に残ります。
  `trailing_repeat.period` は1〜4（末尾で繰り返していなければ null）、`repeats` は
  末尾の反復数、`signatures` は最大4件です。screen kindは固定語彙、buttonsは
  許可リスト（未知は `other`）に閉じ、最大8 tokenです。release用の `wait` を含む
  計画は `with_wait: true` を付けて、同じボタン列の wait 無し計画と別シグネチャに
  します（`wait` 自体は buttons に含めません）。decision理由・step・将軍/城名・
  frame/decision hash・runtime名・hold_ms・log本文は出しません。`decision_plans` は
  同じ gate と窓の全量版ですが、headroom compaction または `corners` の hard ceiling
  縮退では `status=output_omitted, reason=headroom_compact` / hard-ceiling skeleton へ
  置き換わるため、メニューの反復だけを見るときは `policy.plan_repeats` を使ってください。
- `recent_decisions` の各行には、`action_plan` の `planned_actions` から
  許可リストのpadボタン名だけを最大8 tokenで `buttons` として付けます
  （release用の `wait` は読み飛ばし、未知のボタンは `other`）。生の行動列は
  16件まで、pad行動は4件までを受け付け、それを超える形は null です。decision行や
  読めない行動形では null です。将軍名・cursor座標・step・理由は出しません。
- `hanjuku_tactical.last_card_assessment` はv132以降の最後の札判断を、一件の固定形式で示す。
  `prediction_only=true`、判断からの `age_ticks`、固定32札の名前、対象種別、敵HP・双方の兵数、
  総威力下限・敵兵士HP上限・将軍へ届く下限・残HP上限、`lethal` / `egg_drop_fit` / `allowed`
  と固定の判断理由のみを返す。`lethal=false` は「下限で撃破を保証できない」であり、
  実際の使用・卵落下・撃破の結果ではない。未知の値はnull、自由文・将軍名・入力列は出さない。
  他の戦術情報と同じactive identity、30秒以内のbot記録、読取り前後の世代一致を確認する。
  第2〜12話でもこの札判断は返せるが、城一覧は第1話のみのため `status=unsupported_chapter`
  のままであり、後半の所有城を第1話の名前から推測しない。
- `hanjuku_tactical.egg_outcomes` は卵救済と敗北時の卵残しの効果確認用の固定カウンタ集計です。
  現在のruntimeの `hanjuku_decisions.previous.jsonl` と `hanjuku_decisions.jsonl`
  の末尾（各最大4MiB、合計最大8MiB）をactive identityと一致する `decision` 行だけに限定し、
  `bot_version` 別（形式外は `unknown`、最大8版で超過分は `versions_omitted` に件数）に
  `rows` / `egg_rescue` / `egg_rescue_dying`（`dying_with_egg=true` のみ）/
  `hero_recheck` / `battle_results` / `battle_losses` /
  `loss_egg_available_unused` / `loss_egg_white_seen`（`egg_selected` がintの0のみ）と
  主人公（どうし/しゅじんこう）のみの部分集合 `hero_*`（救済側は `general`、
  戦闘結果側は `ally` で内部判定）も数えます。
  将軍名・城名・identityは出力せず、版キーワードと整数カウンタだけを出します。
  `window_rows` は数えた行の総数、`window_sec` は最も古い集計行の `at` から診断時点までの秒数です
  （行が無ければ0）。どちらかのファイルが読めれば0行でも `status=ok`、両ファイルとも読めなければ
  `unavailable` です。`battle_result` の `egg_available_unused` は卵台帳ではなく、
  実画面で使用可能な卵を観測した実測証拠ベースのフラグです。
- `hanjuku_tactical.battle_observability` は `egg_outcomes` と同じ decision-log
  走査を再利用し、#6972 の追跡用に固定カウンタだけを返します。対象は
  `battle_occlusion_readthrough`（件数、`attack_plan`/`garrison` 文脈一致件数、
  `voiced_mark_fade` 件数）、`attack_successor_capture_evidence`（件数と
  `roof`/`world_map`/`other` の固定source別件数）、`battle_transition_frame`
  （件数、`screen=unknown` 件数、`dark25>=0.8` 件数、battle panel欠損・hand欠損・
  text存在件数、後継確認系/`command_open_pending`/`card_flow` のpending別件数）、
  返却札を持つ `sortie_outcome`（件数、未計上件数、receipt不一致件数、
  receipt確認tick欠損件数）です。
  各系列の最終発生からの秒数だけを `last_age_sec` に返し、将軍名・城名・札名・
  fragment・card_flow段階・log本文は出しません。`window_rows` と `status` は親の走査結果に従います。
- `prediction` は予想王の read-only 観測を、hard ceiling で落ちない top-level
  セクションとして持つ（#2805）。台帳・Soren handoff・半熟英雄の予想ラウンド・
  yoso コーナー実行・予想境界はすべて `corners` の中にあり、`corners` は
  hard ceiling の whole-section drop の先頭なので、envelope が予算を超えてからは
  予想王の状態を実測できなかった。
  これは `corners` の**移動ではなく二重投影**である: `corners.prediction_leaderboard`
  / `corners.soren_predictions` / `corners.hanjuku_predictions` /
  `corners.yoso_corner` / `corners.boundary` は従来どおりのキー・形・意味を保ち、
  既存の読み手と回帰テストを壊さない。`prediction` は同じ bounded dict を参照する
  exempt 側の写しで、1つの envelope 内で両者が食い違うことはなく、ファイルを
  二度読むこともない。
  `leaderboard` は counts-only（`schema` / `rounds` / `graded_rounds` / `viewers` /
  `predictor_rows` / `canceled` / `soren_canceled` / `viewers_won_gt0` /
  `viewers_used_gt0` / `viewers_hit_rate_eligible` / `last_round_ended_at` /
  `last_round_age_sec` / `min_rounds` / `min_participations`）で、視聴者名・login・
  title は出さない。判定に使う閾値は本番実値（`min_rounds=3` /
  `min_participations=1`、yoso adapter は override を渡さない）を値として併記する。
  `graded_rounds` は `RESOLVED` のラウンド数、`predictor_rows` は記録された参加行の
  総数で、`rounds>0` かつ `graded_rounds=0` なら的中率・得pt・失pt の各部門が
  契約上空になること、`rounds>0` かつ `predictor_rows=0` なら参加行そのものが
  記録されていないことを区別できる。`viewers_hit_rate_eligible` は graded 3 回以上
  の人数、`viewers_won_gt0` / `viewers_used_gt0` は得点・消費のある人数。
  `last_round_ended_at` は台帳内で最も新しいラウンド終了時刻（ISO-8601 UTC、
  40文字以内）とその経過秒で、報告時点の空と現在の空を1つの envelope で切り分ける。
  `soren_handoff` / `hanjuku` / `corner` / `boundary` は `corners` 側と同じ
  bounded 射影（handoff の件数、半熟の status/mode/health と last_ok 経過秒、
  yoso コーナーの status/game/end_reason/recovery_required/完了時刻と経過秒、
  予想境界の完了時刻と経過秒）だけを写す。
  `state_dir_found` も `corners` から消えないよう `prediction.state_dir_found` として
  併せて出す（「state dir が見つからない」と「台帳が空」を区別する唯一の信号）。
  このセクションは soft/hard の予算縮退でも落とさない（`meta` と同じ扱い）。
  変更は collector の投影のみで、streaming・worker・queue・model・音声の動作は
  変えない。envelope 自体が 56KiB を超えて肥大している根因（`corners` が
  whole-section drop の先頭に来るまでの他セクション増加）は #2756 の姉妹
  follow-up として分離し、この投影では扱わない。
- `corners` はコーナー/番組のライフサイクル観測。`retro_corner` が
  `status=failed` かつ `recovery_required=true` の場合だけ severity を `warn` にし、
  owner-only の固定 `recover-failed` 操作を許可する。`draining` / `recovery_required`
  のcanonical phaseは自動でリセットしない。
- `corners.nethack_corner` / `corners.nethack_corner_manual` の `finish_reason` は
  保存済みの `terminal` / `stalled` / `recover` / `force_recover` だけを投影する（#2579）。
  `completed` やコーナーの所要時間から理由を補わない。
  NetHack の画面監視が `terminal` / `stalled` を判定した時点で、同じ state に
  `screen_unchanged_seconds` と `screen_readable` を記録する。
  秒数は最後に異なる画面を取得してからの stall guard 経過時間で、まだ一度も取得できて
  いなければ監視開始から計測する。取得失敗中も時間は進むため、同じ画面を継続して
  視認できた時間や、ゲーム入力が無かった時間を証明する値ではない。
  `screen_readable=true` は判定時の画面取得が成功したこと（空文字も含む）、`false` は
  その取得が `None` だったことを示す。state ファイル自体の読取可否 `readable` とは別。
  terminal 画面への変化を検出した場合は通常 `0.0` / `true` になる。
  新規実行では前回値を引き継がず、同じ終了境界の復帰待ち・再試行では観測値を保つ。
  時間指定の終了、画面を観測していない停止、旧バージョンの state は値を補わず `null`。
  秒数は有限・非負の数値だけ、取得可否は boolean だけを許可し、欠落・型違いは `null`。
  画面本文は保存・投影せず、監視中の定期書込や追加の画面取得も行わない。
- `runtime_presentation` は **canonical が active とする runtime** の投影状態
  （`<state_dir>/runtimes/<runtime_id>/presentation.json`）だけを bounded に投影する。
  `reason` は `present=false` / `readable=false` の理由を固定enumで示す
  （`ok` / `status_unknown` / `no_active_runtime` / `active_unreadable` /
  `runtime_id_invalid` / `record_absent` / `record_unreadable`）。
  `status` は `starting` / `ready` / `presentation_failed` / `cleanup_failed` / `stopped` の
  固定enumに限定し、`display` / `window` / `width` / `height` は形式検証済みの値、
  `age_sec` は記録ファイルのmtimeからの経過秒。`groups`（pid）・argv・path・自由文は出さない。
  共有display再起動後に投影が復帰したことは、`status` が `presentation_failed` から
  `ready` へ戻り `age_sec` が更新されることで確認する（#2097）。
- `corners.<id>.end_reason` は固定enumのみを出す。`interrupted` で
  `switch-terminal-before-corner-active` の場合、その枠は**ゲーム切替が起動前に
  terminal へ到達して中断した**ことを意味し（#1044）、他の中断と区別して読む。
  通常の完了や停止で起きた中断ではないため、以降の `recover-failed` と
  `corner-rotation recover` の2操作でのみ確定する。severity は変えない。
- `corners.<id>.end_reason` が `start-budget-insufficient` の場合、その枠は
  **投入前 admission gate（#3174）が残り slot 予算（drain 見積 360s + probe
  下限 40s = 400s 未満）を不足と判定し、switch request を submit せずに
  早期 expire した**ことを意味する。claim 前の拒否なので hanjuku-resume の
  claim 残留はなく、timeout/rollback による失敗ではない点で
  `switch-terminal-before-corner-active` や `start-deadline-expired` と
  区別して読む。対象は hanjuku-hero の切替のみ。
- `corners.soren91_corner` は meriken（soren91）枠のライフサイクルと、その枠を
  終わらせた切替の結果を出す（#1221）。`status` / `game` / `previous_game` /
  `completed_at` / `end_reason` は他コーナーと同じ固定射影で、加えて
  `switch_status`（`queued` / `succeeded` / `failed` / `rolled_back` の固定enum、
  未知は `null`）と `switch_error_code`（枠が記録した切替エラーコード。
  `readiness_timeout` 等。64文字上限・redact済み）を返す。`last_error` は
  200文字上限・redact済みの詳細で、`readiness_timeout` の場合は
  **原因**（例 `status=viewer_timeout, viewer_wait_sec=240`）を含む。
  presenter の pane は tmux window ごと消えるため、この記録が失敗理由を
  後から確認できる唯一の正規経路になる。request ID・runtime identity・
  自由文の本文は出さない。
- `corners.tsuitate_corner` は同じ理由で `switch_error_code` を返す（#1992）。
  衝立将棋の view は世代session（tmux）で動き、その pane は session ごと
  消えるため、枠自身の state file に保存された `start_failed` /
  `readiness_timeout` / `rollback_failed` などの切替エラーコードを正規の診断へ
  投影する。値は
  **固定の producer 語彙（GameSwitch の `ERROR_*` と ControlError のコード）の
  allowlist に一致するときだけ**出し、未知・型違いは `null` にする。64文字に
  収まる任意のトークンはメッセージ・識別子・資格情報を含み得るため、
  bounded であっても生値は echo しない。soren91 と違い `switch_status` は
  射影しない。`last_error` は保存済みの文言を200文字上限・redact済みで返すが、
  起動失敗の根因詳細が含まれるとは限らない。失敗時に固定文だけが保存される
  経路もあり、切替 receipt とは別の証拠として扱う。他コーナーの `last_error_code` は
  `recovery_required` 以外を `null` に落とす射影なので、生の切替エラーコードを
  読むときは `switch_error_code` を使う。
- `pulse_sink_inputs` は PulseAudio の playback stream 状態を read-only で出す
  （#968）。各要素は `index` / `sink` / `role` / `mute` / `corked` /
  `volume_percent` / `player` の固定キーのみで、`player` は
  `bridge-ffplay` / `retroarch` / `browser` / `speech-worker` /
  `monitor-capture` / `stream-capture` / `other` の固定カテゴリに落とす。
  `application.name` の生値・PID・module/client id・stream プロパティの平文は
  **出さない**。`corked` は daemon が報告しない環境では `null`（= 未報告）で
  「corked していない」とは言わない。`muted > 0` は BGM/SE が無音になり得る
  状態だが、意図的な mute と区別できないため severity は変えない。
  `readable=false` のときは「無音なし」ではなく **観測できなかった** として読む
  （`reason` は `pactl_unavailable` / `pactl_failed` / `unbounded_output` /
  `unparsable`）。gateway は `XDG_RUNTIME_DIR` を渡さないため、collector は
  `/run/user/<uid>/pulse/native` が socket のときだけそこを明示する。
  固定(owner-only)な mute 解除 operation は本 projection に含めない。
  `attribution` は同じ stream 集合の固定軸集計で、`by_player`（`bridge-ffplay` /
  `retroarch` / `browser` / `speech-worker` / `monitor-capture` /
  `stream-capture` / `other` / `unknown`）と `by_role`（`media.role` の13語彙のうち
  実在するもの + `unattributed`）を返す。`media.role` は通常設定されないため
  `by_role` は補助で、所有主体の切り分けは `by_player` で行う。
  `streams` が出力予算で省略されても `attribution` は残す（`output_omitted=true`）。
  詳細リストは `PULSE_SINK_INPUTS_MAX`（8件）で打ち切り、`truncated` で示す。
- `external_video` は receiver の状態と `frame_fresh` に加え、最終フレームの
  mtime からの経過秒を `frame_age_sec` として返す（0〜604800秒にクランプ、
  フレームが無い/未来時刻は `null`）。`frame_fresh=false` は「受信していない」を
  意味し、`frame_age_sec=null` は「フレームが存在しない」を意味する。
- `encoder` はエンコーダの送信ハートビートを固定射影する。供給元は TwiCa 共通
  アダプタの `run/twica-common/pipeline.json` と Soren `direct_stream` の
  `tmp/state/direct_stream/status.json` で、fresh な方を優先する（TwiCa 5秒、
  direct_stream 15秒）。`state` / `ready` / `frames_sent` / `fps` /
  `progress_age_sec` / `out_time_sec` / `output_bytes` / `bitrate_kbps` /
  `dup_frames` / `drop_frames` / `speed` のみを返し、`source` は
  `twica_common` / `direct_stream` / `none`。`reason` は `ok` / `absent` /
  `stale` / `unreadable` / `invalid_schema`。供給元の記録には配信設定と
  再接続先チャンネルが含まれるため、**allowlistの数値・enumキーだけを写し、
  元のdictは保持しない**。URL・キー・チャンネル名・PIDは出さない。
- `relay_egress` は relay 専用ユーザー `soren-relay` が持つ非loopback TCP socket
  を `/proc/net/tcp*` から固定集計する。対象unitは reviewed nginx / stunnel relay
  だけなので、外部送出の滞留をencoder手前のloopback入力と分けて観測できる。
  出力は接続数、state別件数、tx/rx queue bytes、retransmissionsの合計・最大だけで、
  remote/local address、port、inode、PID、stream key、channel名は出さない。
  `status` は `ok` / `user_missing` / `proc_unavailable`。
- `game_switch_fifo` は `game-switch/requests` のreceiptを固定上限で読み、queued件数と
  FIFO先頭の operation/target/age だけを出す。`accepted`/`allocating` のまま止まった
  receiptは `pending`（最大5件、status/operation/target/generation/age のみ）として出す。
  `head` と `pending` 各行の `hard_deadline_expired` は、hard deadlineを持つrequestが
  期限超過なら true、期限内なら false、deadline非設定なら null を返す（#4356）。
  request ID、payload、生成本文、秘密情報は
  出さない。malformed receiptやscan未完了は復旧せず、監視側で要対応として扱う。
- `corners.soren_game` は試合状態の固定enum（`MOVE`/`DROP`/`WAITING`/`STOP`/
  `GAMEOVER`）、state更新からの秒数、建国markerの有無と帰属、試合数、score、駒数、
  試合runnerのPID/生存だけを出す。盤面内容、ログ、入力、生成文は出さない。
  markerの帰属は `founding_marker_current` / `founding_marker_stale` で判定する。
  `founding_seen` は実在のみを表し、前の試合のmarkerでも `true` になる
  （#2345 では前の試合のmarkerを実在だけで建国中と誤判定し、復旧が約15時間
  遅れた）。`STOP` が古くても `founding_marker_current=true`（現試合の建国）の
  場合は通常の試合終了と判定しない。`founding_marker_stale=true` なら通常の
  試合終了として扱ってよい。`founding_marker_current` / `founding_marker_stale`
  が `null`（ruleを取得できず帰属が不明）のときは、`founding_seen=true` を
  建国中の疑いとして従来どおり通常の試合終了と判定しない。
- `tracked_drift` は deploy を拒否させる `git_clean(root)==false` の内訳を、
  **固定カテゴリとcounterだけ**で帰属する（#412）。`parent_tracked_dirty` /
  `owned_submodule_head_mismatch` / `owned_submodule_tracked_dirty` /
  `owned_submodule_missing_or_invalid` は 0|1。`scan_complete=0` のときは
  `unknown=1`・`drift_detected=1` とし、失敗したscanを drift なしの0件扱いにしない。
  path・filename・diff・file bytes・raw exception は出さない。severity は変えない。
  `/home/ubuntu/docich` 上での `gh pr merge` や開発作業で checkout が別 branch / 非祖先
  commit / 古い submodule HEAD に残った場合も同じ tracked drift として扱う。復旧は
  production checkout 上の merge・開発を止め、checkout を変えない merge 経路と承認済み
  正規化手順を使う。

- gatewayの `ops_brief_projection.status` は親コミットの公開用生成物とVMの
  実バイト/modeを比較した `matched` / `drift` / `unmanaged` / `unknown`。
  `drift` / `unknown` は少なくともwarnとする。mapping欠落時はcollectorを動かさず
  `collection.status=unavailable` / `reason=projection_missing` を返し、worker等の
  未観測項目を健全と推測しない。`unmanaged` は親生成物への移行前で同期成功を
  意味しない。ソース本文・生成本文・SHAは返さない。詳細は [ops-brief.md](ops-brief.md)。

### browser_processes（#970 follow-up）

Chromium のCPU消費をサブシステム単位で見る固定ラベル集計。プロセスの
cmdlineの生バイト・URL・パス・PIDは出さず、argv/生バイトはプロセス内の分類にだけ使う。

- `total` / `cpu_pct_total` / `rss_mb_total` / `oldest_age_sec`
- `by_type`: `browser` / `gpu` / `renderer` / `utility` / `other` の件数
- `by_owner`: `soren-shared-overlay` / `soren-game` / `twica` /
  `nethack-tiles` / `obs` / `webui` / `other` ごとの `count` / `cpu_pct` /
  `rss_mb` / `renderer_rss_mb`。RSS は各プロセスの VmRSS をowner別に合算し、renderer_rss_mb はrendererだけの内訳を示す。
  `gpu_cpu_pct` / `renderer_cpu_pct` は0でない場合だけ出す。
- `type_sources`: `type_arg` / `no_type_arg` の件数。`cmdline_bytes_max` と
  `max_type_arg_offset` は型判定の切り分け用（見つからない場合は後者を出さない）。
- CPUは0.5秒の2サンプル差分（100 = 1コア）。`/proc` を列挙できない場合は
  `status=unknown` / `scan_complete=0`。

### shared overlay renderer memory alert（#5112 follow-up）

`browser_processes.by_owner.soren-shared-overlay.renderer_rss_mb` は、固定ownerに分類された
Chromium rendererだけの VmRSS 合計（MiB）。`.github/workflows/vm-storage-monitor.yml` は
既存の owner-only read-only diagnostics を使い、毎時2回この値を評価する。

- 4096 MiB 以上: WARN
- 8192 MiB 以上: CRITICAL
- 完全な `/proc` scan と固定owner値が得られない場合: unknown。既存alertを閉じない。
- しきい値未満へ戻った場合だけ既存alertを閉じる。severity変更時は旧alertを閉じて新しいseverityを作る。
- 公開Issueにはrenderer RSS・固定しきい値・workflow URLだけを載せる。PID・argv・URL・path・生diagnosticsは載せない。

この alert は検知・通知のみで、service restart は実行しない。restart は #5113 の
cooldown付き guard（`ops/vm_actions/shared_overlay_memory_guard.py`）が担う。

- user unit `docich-shared-overlay-memory-guard.{service,timer}`（`scripts/systemd/`）を、
  production deploy の hook `ops/vm_actions/ensure_shared_overlay_memory_guard_timer.sh` が
  配置して timer を enable する。hook は service を直接 start しない（deploy 中の
  即時再起動を避ける）。
- 初回判定は timer 有効化の15分後、以後は10分ごと。
- overlay unit の cgroup memory が 4 GiB 以上の場合だけ reload する。cooldown は6時間で、
  reload の直前に `attempted_at` を記録するため、失敗した試行も cooldown に数える
  （ゲーム切替中などで再起動前に中止した場合も同じ）。

## 収集元（すべて read-only）

- common rotation: `corner_rotation.json` の固定projectionを
  `corners.corner_rotation`へ出す。status、slot、next_due_at、last_seen_at、
  eligible_count、pending有無、`queued_manual`（ledgerまたは固定inboxに手動予約があるboolean）、および設定由来の `schedule_mode` / `cooldown_seconds`
  のみ。seed・request payload・自由文は出さない。
  `excluded` は直近のtickが `CornerRotationManager._eligible()` で自動抽選から外した
  corner idを固定理由（`disabled-or-paused` / `manual-only` / `adapter-unavailable`、
  想定外は`unknown`）へ対応づけたboundedなmap（最大32件、id順。無ければnull）。
  **有効化はここで読める**: 手動予約を受け付けるcornerは`manual-only`、無効・休止中は
  `disabled-or-paused`になるため、予約を実行しなくてもcatalogの有効化を実測できる。
  validなcatalog id以外は出さず、理由の自由文は出さない。
  さらに、`error_kind`（`docich.corner_rotation.ERROR_KINDS` と同一の固定enum。
  例外本文はstateにもdiagnosticsにも書かない。欠落はnull、不正値は`unknown`。
  直近のlatch分類として次にlatchし直すまで残る）と、予約（`pending`）が在る限り
  （latch中かどうかを問わず）次を足す:
  `pending_corner`、`pending_phase`（`selected`/`dispatched`/`unknown`）、
  `pending_age_sec`（-1は不明）、`pending_owner`（固定9種のcorner stateのうち
  同じrequestを記録したstate名。該当なし`none`、読取不可`unknown`、予約なし`absent`）、
  `pending_owner_status`。request UUIDは固定stateとの照合にだけ使い出力には含めない。
  これで「まだ起動していない」「既に終了している」「実行中・corner側の復旧が要る」を
  証跡から区別できる（#986）。
  失敗したcornerの記録として `failed_corners`（直近8件、`corner` / `at` /
  `resolution`（`released-unverified`＝記録して他cornerのローテーションを継続、
  `recovery-required`＝共有slotの安全が証明できずlatch維持、不正値は`unknown`）/
  `reason_code`（`failed-corner-slot-released` / `execution-or-state-unverified` /
  `base-game-unrestored`（終了済みcornerの枠を取り戻して継続したがbase gameが未復帰）/
  `restore-recovery-exhausted` の固定enum。欠落はnull、不正値は`unknown`）/
  `error_kind`（固定enum））を出す（#2187）。request identity・例外本文・自由文は出さない。
  end失敗の自動restore再実行の予算を `auto_restore_corner` / `auto_restore_attempts` /
  `auto_restore_attempt_limit` / `auto_restore_next_at` / `auto_restore_status`
  （固定enum）で出す（#2187）。request identityは出さない。
  terminal phaseに残った共有planeへの自動復旧の予算も同様に `auto_plane_recovery_corner` /
  `auto_plane_recovery_attempts` / `auto_plane_recovery_attempt_limit` /
  `auto_plane_recovery_next_at` / `auto_plane_recovery_status`（固定enum）で出す（#4349）。
  request identityは出さない。
  game-switchが終了済みcornerのgameをactive保持している場合（switch phaseが
  `idle`/`ready` で、corner stateが `idle`/`completed`/`interrupted`/`expired`/`failed`）、
  各corner state投影へ `retained_active`（boolean）と `retained_reason` を出す（#4226）。
  `retained_reason` は `failed_corners` の固定 reason_code（`base-game-unrestored` 等）を
  そのgameへ結び付けた最新のもの、無記録や不正値は `corner-terminal-game-retained`。
  overlay cardは `unavailable` としか示せないため、operatorが保持理由を診断で区別する。
  自動予約とは別に `manual_pending`（bool）、`manual_pending_corner`（固定enum）、
  `manual_pending_state_file`（固定8種のstate名、拡張子なし）、
  `manual_pending_age_sec`（未観測/未来時刻は-1）、`manual_pending_owner`、
  `manual_pending_owner_status` を出す。手動予約が指定した固定allowlist内のstateで
  requestが一致した場合だけownerを報告する。別state内の一致を代用しない。
  ownerは予約なし`absent`、指定state不在/別requestなら`none`、
  不正予約・allowlist外・読取不可は`unknown`。request UUID・任意pathは公開しない。
  `pending=false/pending_owner=absent`だけでは手動予約の不在を意味しない。
  `manual-execution-pending`は手動executorのqueued/waiting/already-running返却、
  `manual-request-needs-resume-or-recovery`はtimerによる未完了手動予約の保持を表す。
  両者の変化や保持された`error_kind`だけで新しい実行失敗と断定しない。
  queueモードの過去`next_due_at`やcanonical `ready`も枠の解放を証明しない。
  `corners.retro_corner.status`と`corners.retro_corner.game_audio.status`は別物で、
  `applied`は後者の音量適用結果。これらの診断値は復旧/再開の許可ではない。
  `recovery_required`は次cornerを停止する実行契約であり、診断自体は復旧操作をしない。
  `nethack_rotation_evidence` は、このautomatic NetHack pendingのownerに結び付く
  元restore receipt、元runtimeのrequest付き終了境界、rollback復元世代の唯一のruntime、
  現在canonicalの復帰receipt・終了境界・lease/result一致を固定booleanで投影する。
  ownerに`previous_game`がある場合、欠落を入口条件とするlegacy契約を適用可能とは表示しない。
  保存済みrestore recovery/cleanup記録は有無だけを出す。UUID、runtime/lease/player、
  path、prompt、argv、任意JSON本文・例外本文は出さない。

  `contract_conditions` は同じ読取済みレコードから契約入力の内訳だけを追加する。
  `previous_game` は `absent/null/sorengame/other/invalid`、`finish_reason` は
  `absent/null/terminal/other/invalid`。キー不在と明示的nullは区別する。
  `pending_source_absent`、元receiptの`original_source_absent` /
  `original_restored_identity_absent`、復帰receiptの`return_source_absent`、
  `restore_request_distinct`（元restore requestとrotation予約の相違）はboolean。
  `original_cleanup_pending` は `absent/null/pending/clear`。
  従来の`cleanup_clear=false`だけからcleanupがpendingだと推定しない。
  legacy producerの履歴条件は `automatic_dispatch_history=matched/missing/invalid/scan_limit` と
  `manual_reservation_since_selection=absent/present/invalid/scan_limit` に分ける。
  ledger内のhistory最大512件、selected/started/last_seenと全履歴の時刻を確認し、
  選択以降・開始以前のautomatic reservationと、選択以降のNetHack manual-reservationを
  観測する。欠損・不正時刻・未来履歴・上限超過では部分的な肯定値を保持しない。
  `legacy_contract_applicable`は入口条件の集約であり、全guardの成功を意味しない。
  この内訳は現在の入力の観測であって、過去のexit 70の実際の拒否理由や
  lock下での復旧可否を返すものではない。新しい読取対象・process走査は追加しない。

  読取は固定state rootからdirfd/no-followで行い、regular JSON 64KiB以下・duplicate key拒否、
  runtime探索4096 entries以下に制限する。resource probeの後に、読んだ全レコードと
  runtime listingを再確認する。変更があれば肯定的投影を破棄し`snapshot_stable=false`。
  欠落、不正schema/identity、曖昧なruntime、scan上限、読取拒否は固定理由とunknownで返す。
  状態・lockを作らず、recover/coordinator/teardownを呼ばず、signalやtmux入力を送らない。
  playerの比較元は固定のレビュー済み`config/games/nethack.toml`であり、証拠側のpathを使わない。

  各runtimeの`presentation_stopped`、identity一致したtile manifestの`tiles_cleanup_complete`、
  exact generationの既存tmux target不在を別々に出す。いずれか否定なら
  `all_resources_released=false`。全て肯定でも、これらの記録からdetached/unregisteredな
  game childや改善workerの不在を証明できないため`all_resources_released=null`を維持する。
  各resourceの`unknown_reasons`は固定列挙値のみ。release記録の欠落は
  `presentation_record_missing` / `tiles_record_missing`、identity一致したtile記録に
  booleanのcleanup値がない場合は`tiles_cleanup_unproven`、tmux読取失敗・非boolean値は
  `tmux_probe_unavailable`。既存観測の範囲外である`detached_children_unobserved` /
  `unregistered_workers_unobserved`は常に残す。別資源に否定証拠がある場合も、
  未観測範囲の理由を消さない。全レコードの再確認が失敗すれば内訳も破棄する。
  `terminal_chain_matches`は終了証拠の一致のみであり、全資源解放や運用解除の許可ではない。
  `recovery_authority`は常にfalse。安定した前後読取も原子的snapshotや将来のfenceではなく、
  正規operatorは別承認後にwriter lock下で適用契約を再照合する必要がある。

  `corners.corner_rotation_timer` は支配的なtimer unit名（移行後は
  `docich-corner-rotation.timer`）、active/enabled、旧名が正しいaliasかを示す
  bounded boolean `legacy_alias` のみを出す。unit path・alias target・state pathは出さない。
  さらに system scope の手置き legacy owner（`docich-soren91-corner.service` /
  `docich-soren91-corner.timer`）の active/enabled を `system_legacy` として投影し、
  canonical timer と legacy が同時に active な場合だけ `duplicate_owner` を true にする。
  unit path・unit 本文・command line は出さない。corner health は同じ条件を
  `rotation_owner_duplicate` 行として報告する。
  alias pair投影も支配timer選択と同じ`PROD_ROOT.parent`のuser unit rootを使う。
  gatewayのscrubbed `HOME=/tmp` をunit欠損の判定元にしない。
  時刻指定manual予約がある場合は、UUIDや任意payloadを出さずに
  `scheduled_manual`、固定corner名、`scheduled_manual_trigger_at`、`scheduled_manual_due`、
  7日で上限化したoverdue秒、固定 `scheduled_manual_blocked_reason`（`not_due` /
  `waiting_slot`）だけを追加投影する。独立inboxに残る時刻前予約も同じ投影へ含める。

- `corners.weather_corner` は固定 `weather_corner.json` からstatus、request/start/restore/completion時刻、
  固定enumの終了理由、前のgame名、rotation予約/完了記録とのrequest一致booleanに加え、
  音声deliveryの固定statusと `next_index`（0〜13）だけを出す。音声本文・request payload・item keyは出さない。
  開始・復元GameSwitch receiptはweather ownerが保持するcanonical UUIDと一致するときだけ、
  その固定UUIDのreceiptファイルを一件ずつbounded/no-followで読む。出力するのはstatus・operation・
  時刻・ownerとのresult/runtime/generation一致booleanのみ。request UUID、runtime ID、lease ID、
  forecast、音声queueや本文、payload、自由文エラー、パスは出さない。`restored_runtime_matches_current`
  は保存された復元identityと現在のGameSwitch canonical identityの一致を示す。後続の切替後にfalseでも、
  保存されたrestore receiptが成功している事実は変わらない。読み取りは順次行うため単一snapshotではない。
  projectionは観測のみで、corner予約・GameSwitch・runtimeを操作しない。

- `corners.retro_program_queues` は既存Soren rootの固定2 queueを、種類`scheduled`/`manual`と
  `present`・`readable`・`status`だけへ投影する。`present=false`は読取時の欠落、`null`は
  symlink/アクセス不成立など存在を確認できない場合。存在する不正JSON・非object・非regular・
  上限超過は`present=true/readable=false`。読取成立でもstatus欠落・不正型・未知値は`unknown`。
  既知statusは`waiting/waiting_boundary/waiting_turn/running/done/expired/cancelled/error`のみ。
  既存の全経路no-follow・regular file・256 KiB上限readerを使い、queueの一覧走査やlock取得・
  state作成・cleanupはしない。本文・パス・識別子・時刻・自由文例外は出さない。
  2ファイルは独立snapshotであり、対象要求との一致や取消/管理解除の適格性を証明しない。
- rotation 待機の補助証跡: `corners.rotation_evidence` に固定8種の
  corner state（retro/PAPER/Soren91/NetHackの通常・manual）と固定10種の
  改善結果（9ゲーム＋PAPER）を出す。状態enum、ゲームenum、完了時刻、
  improve起動boolean、明示的なrecovery_requiredを観測する。改善結果は
  status、started_at、completed_at、失敗理由の固定enum `reason_code` / `phase`
  （欠落・未知は `unknown`）と既存lockの `held/free/absent/unknown` のみ。
  Pac-Manは候補生成後の次回改善ジョブでゲーム本体をheadless起動し、現行/候補をABBA順に
  各設定試合数ずつ評価する（配信中の実試合ではない）。全試合でスコアが取れたときだけ
  平均を比較し、高い方を選ぶ。同点または不成立なら現行を維持する。`ab-pending` /
  `ab-incomplete` はA/Bの保留/不成立、
  `ab-adopted` / `ab-rejected` はABBA評価後の採用/見送り、`ab-stale` は基準戦略変更による
  無効化、`ab-invalid` / `ab-eval` は状態/評価の失敗を示す。
  `spawned=true` と正常なrequired workerだけでは、改善の終了証跡を確認できない。
  改善status欠落・failed・running・corner完了より古いstarted_at・保持中lockを
  区別し、`other-corner-needs-finish-or-recovery` の調査に用いる。
  status/lock単独から子プロセス終了・復旧可否を断定しない。
  存在しないlockは作成せず、既存lockを非待機でprobeして即解放する。
  state由来パス、catalog由来パス、request ID、PID、ログ、prompt、save本文は出さない。
  ファイルは64KiB上限、リンク・非regular fileは拒否、不正な値はunknown/null。
  読み取りを順に行う観測なので、一つの原子的な状態スナップショットではない。
  この追加は待機条件・FIFO・scheduler・復旧操作を変更しない。

- `corners.rotation_evidence.moon_buggy_ab` は Moon Buggy のA/B状態について、
  `staged` / `running` / `completed` / `promoted` / `kept`、完了済み試合数、
  目標4試合を返す。完了後は勝者と両腕の平均スコアも出す。候補重みやスコアログ本文は出さない。

- NInvaders改善は通常の2数値重み比較ではなく、生成方策を静的ゲートとworkerで
  検証し、実ゲームを使う6試合ずつの incumbent/candidate 評価後にだけ昇格する。
  `policy-promoted` / `policy-incomplete` / `policy-faults` / `policy-below-margin` /
  `policy-not-significant` / `policy-identical` / `policy-invalid` / `policy-eval` は
  固定理由コードで、生成コード・プロンプト・例外本文は診断へ出さない。昇格ポインタは
  `<state_dir>/resolver/ninvaders/current.json`、ライブrunnerは次試合の開始時に読む。
  workerは別プロセス、空の環境、math importだけ、CPU/file-descriptor/address-space上限を
  使うが、これはOSレベルの隔離ではない。診断だけで実際の候補実行やキー入力を証明しない。

- worker: `tmp/state/*.pid`（+ `tmp/.soren_loop.lock/pid`、
  `tmp/state/.soviet_watchdog.lock/owner`）、`*.paused` マーカー、
  `worker_duplicates.json`（supervisor 報告、10 分以内のみ採用）。
  生死判定は `src/docich/runtime_backend.py` の helper を再利用する。
- queue: `tmp/state/.ai_generation_locks/<lane>/owner`
 （token は出さず PID 生死・age のみ）。stale 閾値は 900s。
  `*.owner_guard.lock` / `*.owner_guard.d` は mutex guard のため lane 扱いしない。
- semantic_decision（#882）: 登録済み `chat_worker` が生きている場合のみ、その
  `/proc/<pid>/environ` から固定4キー名（`COMMENT_CLASSIFIER_BACKEND` /
  `DOCICH_JEV_ROUTE` / `TYPESAFE_API_KEY` / `DOCICH_JEV_VERCEL_API_KEY`）だけを読む。
  いずれも docich のコメント分類器（`docich.comment_classifier`）が実際に読む
  キーで、レビュー済みの `docich.semantic_decision.diagnostics.describe()` へ
  そのまま通す。出力は `backend`（`jev` = `COMMENT_CLASSIFIER_BACKEND=jev` で
  Jev を呼ぶ / `heuristic` = heuristic のみ / `unknown`）/ `route` /
  `requested_model` / `credential`（`present`/`absent`/`not_applicable`/`unknown`
  のみ、値は不可）/ `fallback_route` / `fallback_credential` の固定6項目。
  `route` は優先経路。`DOCICH_JEV_ROUTE=direct,vercel` のように予備経路が
  設定されているときは、`fallback_route` と、その経路自身の鍵の有無を
  `fallback_credential` に出す（予備経路が無いときは `null` / `not_applicable`）。`COMMENT_CLASSIFIER_BACKEND` は非秘密の enum
  なので `comment_classifier_backend` として値そのまま（64字上限）も出す。
  旧 soviet_now adapter だけが読んでいた `DOCICH_SEMANTIC_BACKEND` は廃止済みで、
  読まない。
  生 environ・他の環境変数名・credential の値は一切出さない。
  worker不在／死亡時は `present:false`、environ読み取り失敗時は
  `present:true, readable:false`（未確認を"heuristic"と誤認しない）。
  `DIAGNOSTICS_FILES`（gateway.py）にこの projection とそのroute解決先
  （`src/docich/semantic_decision/{diagnostics,routes}.py`）も追加し、
  drift検証の対象に含めている。
- comment_screen: 登録済み `chat_worker` の固定9キー（`COMMENT_SCREEN_*` /
  `SOREN_DIRECT_STREAM_DISPLAY` / `SOREN_DIRECT_STREAM_SIZE` /
  `DOCICH_LLM_IMAGE_AGENTS`）だけから、画面参照の有効化・取得元・キャプチャ承認・
  表示/寸法一致・canonical scene一致・画像対応モデル宣言を固定boolean/enumで投影する。
  加えて `tmp/state/comment_screen_probe.json` と
  `tmp/state/comment_screen_configure.json`（どちらもmode 0600、symlink不可、
  16KiB上限）から、probeのPillow/ffmpeg/scene/モデル結果と、設定操作の
  status/reason/PID/バックアップ有無だけを読む。さらに `logs/ai_stderr.log` の
  末尾256KiBから `"component":"comment_screen"` のJSON行だけを選び、
  `screen_status` / `required_count` / `prepared_image_bytes` /
  `reply_images_sent` / `image_dispatch_requested` / `capture_ms` の固定fieldを
  直近5件まで `comment_screen.recent` として投影する。画像本体・base64・
  プロンプト・本文・パス・資格情報・生例外・ログ全文は一切出さない。
- AI: `tmp/state/ai_stats/YYYYMMDD.jsonl`（当日＋前日按分、直近 900s）。
  `attempt` / `ok` は件数のみ。`recent_events` は fail/winner/all_failed/
  queue_giveup/giveup 系のみ直近 20 件。error は 200 字に丸め・redact。
  fallback 成功は「同一 label に fail と別 agent の winner」の heuristic。
  `queue_acquired` は `wait=<bounded int>;lane=<comment|radio|improve|other>` の
  固定grammarだけを件数・合計/最大待ち・lane別件数へ集計し、recent_eventsへは出さない。
  ラジオ生成の `radio_generation` は `rg<epoch>-<pid>-<random>` だけを受理し、ID自体は出さず、
  生成開始・queue取得/giveup・model attempt/failure・deferred queue投入・render ready・
  再生開始/完了/retry/discard を固定件数と stage別秒数へ集計する
  （`ai.radio_generation_correlation`）。窓外で欠けたイベントは incomplete stage の
  固定件数として扱い、radio worker は alive/paused/zombie/stale/pid_present の固定booleanだけを
  併記する。本文・ファイル名・topic・provider・tokenは投影しない。
- improve: `improve_state.json`、running/started_at と `improve_last_run.json` の
  fixed epoch (`started_at` / `ended_at` / `duration_sec`) だけを相関集計へ使う。
  `tmp/improve.lock`、`improve_monitor_status.json`、`rate_limit_backoff` と retry batch は
  存在・時刻などの固定metadataのみ。running かつ更新停滞／PID 死亡なら stale。
- corner: 本番 `state_dir` 配下の `game_switch.json` / `game-switch/requests/*.json` /
  `retro_corner.json` /
  `paper_corner.json` / `trading/presentation.json`。status・時刻・announce 件数のみで、
  announce/台本本文は読まない・出さない。FIFOはqueued件数・先頭の固定項目だけを出す。
  `paper_corner.json` の `degraded` は
  固定boolean `corner_paper_degraded` としてのみ要約する。state_dir は固定 config
  (`config/docich.soren-live.toml`) の `paths.state_dir` から解決し、
  production checkout 内に制約する。同 `state_dir` 配下の `scores/<game>.jsonl` は
  固定6ゲームの末尾 64 KiB だけを読み、件数・連続重複長・直近5件に要約する
  （`corners.retro_scores`。後述「レトロ枠のスコアログ投影」）。
- Hanjukuの `retro_corner.bot_version` は固定許可値だけを表示する。従来の v1/v2 に加え、
  `hanjuku-chart-v129-battle-card-progress` / `hanjuku-chart-v130-summer-cursor-evidence` /
  `hanjuku-chart-v131-defense-month-economy` を許可する。
  未知の値は `null` のままとし、prefix一致による任意文字列の公開はしない。この値はbot状態の
  自己申告であり、表示だけで入力適用や勝率改善を実測したことにはならない。
- Hanjuku実況再生: retro_corner が status=active / game=hanjuku-hero の場合だけ、
  Soren の tmp/.say_queue/debug.log 末尾を最大128KiB・2048行で読み、半熟英雄キューに
  限った queue_started / queue_completed / queue_failed / queue_unmatched_starts と、
  明示的な external_kill_markers / truncated_playback_suspected /
  partial_audio_retry_suppressed の件数を retro_corner.narration_playback に出す。
  `queue_failed_fence_rejection` は、同じキュー項目の汎用失敗より前に
  `say_enqueue` の固定「runtime fence失効」マーカーを観測した失敗件数。
  重複マーカーは1件に数え、完了した項目や別項目のマーカーは流用しない。
  残りは `queue_failed_unclassified` とし、2値の合計は `queue_failed` と一致する。
  期限切れ・世代変更・終了・読取失敗の内訳はこのマーカーだけでは判定できない。
  音声再生後の期限確認でも失敗になり得るため、失敗件数を無音件数とみなさない。
  実行中ログはメモリ内だけで解析し、本文・行・ファイル名・パス・tokenは返さない。
  固定ディレクトリをsymlinkなしで開き、通常ファイル以外や読取失敗は
  status=unavailable と各値nullにする。tail_truncated=true はcollectorによる末尾制限を
  示す。Sorenも上流でdebug.logを500行超から末尾200行へ切り詰めるため、falseでも
  ラン全履歴とは限らず、開始数と完了・失敗数の合計が一致しないことがある。
  開始前・claim直後の一部fence拒否には原因ログがなく、collectorだけでは分類できない。
  queue_unmatched_starts は観測範囲で終端記録が見つからない数で、
  再生中またはログ切替でも起きるため、キャンセル確定数ではない。
  queue_completed も音声全体が聞こえた証明ではなく、リスナー側の実聴確認を代替しない。
- Hanjuku場面実況: `retro_corner.scene_narration` は現在のcanonical runtimeを直接読み、
  schema=1の `hanjuku_scene.json`（producer）、`hanjuku_scene_worker.json`（worker）、
  `hanjuku_scene_commentary.jsonl`（event log）を別々に投影する。ゲーム・runtime・世代・leaseを
  照合し、playing中で終端候補がないrunだけを対象とする。読み取り前後でcanonicalを再確認し、
  切替があれば `status=identity_changed` と全component nullへ戻す。
  JSONは各256KiB、logは末尾128KiB・2048行まで。全path要素でsymlinkを拒否し、通常ファイル
  以外は読まない。facts・本文・event key・scene hash・lease・runtime名・パスは返さない。
  producerはenabled・観測age・最新request seq/age・scope（scene/history）・期限内か・現在のsceneと一致するかだけ、
  workerは固定status/reason/role・age・処理seq・固定counterだけを返す。roleは
  BATCH_COMMENTARY_AGENTS/RADIO_AGENTS/AI_COMMON_AGENTSのいずれかで、モデル一覧は公開しない。
  `request_matches_scene=false` は観測値であり、sourceの取得失敗を意味しない。
  history scopeの完成事実はfieldへ移っても有効な場合があるため、scope・期限・worker結果と併せて読む。
  epoch hashやsource_sceneの内容は返さない。
  event enumはrequested/skipped/generate_started/generate_succeeded/generate_failed/
  deliver_enqueued/deliver_failed。既知reasonごとの件数も別に集計し、自由形式reasonは返さない。
  logはmatched/rejected件数、範囲制限、最新event/reason/age/seq・latency_ms・char_countを出す。
  request確定前のskipはseqがnullのまま件数へ含める。workerの通常reason=noneは独立counterを
  持たないためcounter列から除き、log側のreason別集計では記録されたnoneも数える。
  logの件数は観測末尾の窓であり、workerの保存counterと同じ累計ではない。
  source欠損・不正・identity不一致ではcomponentのread_status/statusをunavailableにし、
  counterはnullに保つ。有効なworkerの空counterと読める空logだけを0件とする。
  混在logでは確認できる行だけを数えてstatus=partialとし、全行不正なら件数をnullにする。
  各ageはsource読取後の小数時刻で計算した保存記録の鮮度であり、古いworker値を現在進行中の証拠として扱わない。
  前段の診断開始時刻は使わず、同じ秒の正常な更新を未来扱いしない。実際の未来時刻は不正として扱う。
  deliver_enqueuedは既存音声キュー関数の正常終了で、実キュー作成・再生完了の受領記録ではない。
  出力予算を超える場合は場面実況詳細をstatus=output_omittedへ置き換え、ゲーム戦況を優先する。
- Hanjuku操作の繰り返し: `retro_corner.decision_plans` は同じgate（status=active /
  game=hanjuku-hero かつ game_switch.active_game=hanjuku-hero）で、現在のcanonical runtimeの
  `hanjuku_decisions.jsonl` を末尾128KiB・1024行で読み、identity（game/runtime/世代/lease）と
  schema=1・event・atを照合した `action_plan` 行だけを集計する。chartのcounterは購入・戦闘・月だけで
  進むため、同じ入力を返し続けていても動かず、カーソルが点滅する限りstall判定も発火しない。
  このprojectionは繰り返している操作そのものを返す:
  固定screen kind語彙（`hanjuku_screen.classify_text` と `screen.kind` のリテラル上書きが所有。
  テストがソースから再導出するので、追加されたkindは`other`に閉じる）、許可リストのpadボタン名
  （a/b/x/y/l/r/up/down/left/right/start/select、未知は`other`）、件数、age、
  そして末尾で繰り返している単位 `trailing_repeat`（`period`=1で単一操作の連打、2〜4で
  交互/周期的なフォールバック、`null`は末尾で繰り返していない）。
  `top_signature` は窓内で最多の署名、`screen_kind_counts`/`button_counts`/`distinct_signatures`/
  `distinct_screen_kinds` は窓（最新128 plan）の内訳、`window_plans` は集計した窓、`plan_records` は
  末尾範囲内で照合したplan行数、`last_plan_age_sec` は最新planの保存 age。
  decision理由・chart step・将軍/城名・frame/decision hash・runtime名・hold_ms・log本文は読まない。
  読み取り前後でcanonicalを再確認し、切替があれば `status=identity_changed` と全値nullへ戻す。
  窓は観測末尾でありコーナー全体の履歴ではない。`tail_truncated` はcollectorの末尾制限を示す。
  外部lease・不正行は件数だけ数えて `status=partial`、全行不正なら集計をnullのまま `unavailable` にする。
  有効なplan行が無い場合は集計をnullに保つ（0件の正常を意味しない）。
  本projectionは固定の出力予算（36KiB）を超えても保持する。1KiB未満で固定・
  自動利用無く、「進んでいるcornerか同じ操作のループか」だけを区別できる唯一の
  証拠のため。gatewayのhard上限（stdout 64KiB / sanitize後64KiB）に近づく場合
  のみstatus=output_omittedへ置き換える（`HARD_JSON_BYTES` = 56KiB）。
- 出力予算とcpu_profile: 固定envelope（`runtime_registry.MAX_JSON_BYTES` = 36KiB）は
  gatewayの64KiB sanitize後capより小さい値で、24KiBのSoren91 evidence chunkが
  base64/JSON展開後も収まる量を確保する。本番の通常payloadはこの上限を超えるため、
  予算超過時は `ai.recent_events`・`workers.details`・`ai.anomalous_components`・
  `cpu_profile`の行・Soren91のgroup・`scene_narration`・`hanjuku_tactical`・
  `pulse_sink_inputs`（`streams`のみ。`attribution` は残す）の順に削る。
  `encoder` はこの予算では削らない。`decision_plans` はこの soft 予算では削らない。
  さらに #5754 の headroom 帯（compact envelope が 43 KiB を超え、hard ceiling 手前）では、
  whole-section drop の前に軽量 compaction を行う: storage の既定値（欠損時に 0/false と
  同義な count/bytes/present 等）、null/empty の固定欄、重複する `decision_plans`、
  tactical の古い配列末尾、host metrics の古い点だけを落とす。`scan_complete`・最新点・
  boot 境界点・boss/active order は落とさない。`decision_plans` を hard ceiling より前に
  畳むのはこの headroom compaction だけで、通常 envelope では全量を保持する。
  section 別予算・各 cap 帯域の整合仕様は `docs/operations/diagnostics-envelope-budget.md`（#3328）を参照。
  残る最大要素が `cpu_profile` なので、
  ゲーム証拠より**前**に `components`/`spawns` を先頭10行へ縮める
  （producerはbusiest順に並べるので先頭が重い行）。さらに5行へ縮める
  floor（`CPU_PROFILE_FLOOR_COMPONENTS`/`CPU_PROFILE_FLOOR_SPAWNS` = 5）を
  適用する。NetHackの古い履歴を落としても収まらない場合は、
  **latest NetHack結果より先に** `components`/`spawns` を全削除する
  （`_cpu_profile_detail_drop`。latest結果は optional な CPU/audio 詳細より
  後に落とす優先順位）。omitted行数は `components_omitted`/`spawns_omitted`
  として累積し、既存 `components_truncated` は書き換えない。
  一方で1行要約はこの予算の全段階で削除対象外です: `cpu_top`（上位3
  components＋others集計）、`spawn_top`（上位3 spawn経路）、`other_top`
  （`other` の comm 上位5）。合成fixtureでの
  値部分は `cpu_top` が通常58B・長ラベル条件217B、`spawn_top` が通常75B・
  長ラベル条件375B（JSONキー等の増分は別）。これらはpayload全体の本番上限
  保証ではないため、lists が全削除されても上位消費と spawn 経路は読める
  （azumag/docich#970）。
  縮めても収まらない場合、`HARD_JSON_BYTES`（56KiB）を超えたまま返すと gateway が
  診断操作ごと closed で拒否するため、最後に `corners` を先頭とする
  `_HARD_DROP_ORDER` の順にセクション単位で `status=output_omitted` へ落とす
  （#2533）。それでも収まらない場合は残りの top-level セクションを大きい順に
  落とす（`meta` は残す）。
  profileは既に上限（各30行）付きであり、この縮小は出力圧時のみ効く。
- boundary: Soren `tmp/state/corner_boundary_improvement.json` /
  `corner_boundary_prediction.json` の `completed_at` と age のみ。コーナーの
  境界待ちの可否を判定できる。
- boundary.prediction.round: 予想round（v2）が存在するときだけ、その進捗を固定キーで投影する
  （`current_prediction.json` が無い場合はキー自体を出さず、既存のenvelopeを増やさない）。
  `present` / `readable` / `round_version` / `games_completed` / `max_games` /
  `remaining_games` / `target_first_game` / `last_game_num` / `created_age_sec` /
  `progress_age_sec`（state mtimeからの経過）/ `fence_present` / `fence_age_sec` /
  `retry`（`attempt` / `next_retry_at` / `retry_active` / `http_code`）/
  `complete` / `settlement_pending` / `settlement_pending_sec`。
  `complete=true` かつ `settlement_pending=true` は「48/48まで到達したが、
  その後に `corner_boundary_prediction.json` が更新されていない」ことを表す。
  prediction id・outcome id・本文は出さない。同じ投影はhard ceilingで `corners` が
  落ちても残るよう top-level `prediction.boundary.round` にも複製される。
- boundary.audio: 共有オーディオキュー（`COMMENT_QUEUE_DIR`、既定
  `<soren>/tmp/.comment_queue`）の `comment_*.txt` / `comment_*.playing` の
  件数、最古itemのage、固定enum `reason`（`quiet` / `queued` / `playing` /
  `queued+playing` / `unreadable`）、`present` / `readable`。item名・本文・
  queue内のログは読まない・出さない。Soren `.env` は読まない（secretを含むため。
  本番は既定値）。キューが無い・読めない場合は `quiet=true`（#2236の境界は
  塞がない）。**どのコーナーが何で待っているか**は、この `reason` と
  `corner_boundary_prediction.json` の age、worker健全性の組み合わせで読む。
- A/B: Soren `tmp/state/ab_state.json`（pattern / started_at / 件数 / mtime）、
  `ab_games.jsonl`（行数・tainted 数・最終 arm）、`ab_candidate/`（有無）。
  hash・env 文字列・戦略本文は読まない・出さない。A/B 中は improvement
  boundary が保留されるため、コーナー遅延の直接原因になる。
- `ab_rejection_streak`: Soren `tmp/state/ab_rejection_streak.json` の
  `present` / `readable` / `streak`（0〜1,000,000 の整数）/ `age_sec`
  （state ファイルの mtime からの経過秒）だけを top-level に投影する。
  `streak` は B 候補が連続で棄却された回数で、3回以上で次の改善が
  WILDCARD になる。欠損・破損・bool・負数・範囲外は `0` ではなく `null`
  として区別する。path・hash・自由文は出さない。`corners` は soft stub と
  hard ceiling の削減で落ち得るため、この section は soft 縮小の対象外とし、
  hard ceiling では `_HARD_KEEP` で常に残す。
- meta: デプロイ済み docich HEAD と soviet_now gitlink（検証用。secret ではない）。
- `supervisor_identity`: 固定system unit `soren-runtime.service` のMainPIDと
  `tmp/state/start_all.pid` が一致し、同じuserの生存中Bashである場合だけ、
  `/proc` の開始ticks＋boot時刻から `process_started_at` を観測する。
  配備済み `start_all.sh`、gitlinkの期待blob、Bashの固定script FD 255の
  SHA-256を別々に返す。FDは同じ固定script path（削除済みinodeも含む）だけを
  許可し、512KiB上限・regular file・所有user・変更検査を行う。
  root/tmp/state、procのPID/fdディレクトリはno-followで開き、proc handleを保持して
  相対readを行う。PID再利用時に別processのFDを読むことはなく、再照合不一致は不明になる。
  PID、start ticks、proc comm、FDのpath/inode、argv、環境変数、本文は出力しない。
  取得前後にunit/PID/start ticks/pidfileを再照合し、変化・終了ならprocess証跡を
  捨てて `identity_changed` とする。欠測・unsafe・FDなしは不明として返す。
  `deployed_script_mtime/ctime` は配備fileの時刻であり、deploy完了時刻や起動時hashではない。
  **hash一致・開始時刻だけでは既に定義済みのBash関数を証明しない**。in-place更新や
  同じPIDのexecがあり得るため、`loaded_functions_status` は常に `unverified`。
  `status=observed` もsource証跡の取得だけを意味する。既存shellの起動時attestationは
  存在せず、この診断は追加書込・signal・reload・休止変更を行わない。
  FDが期待hashと異なる場合は `reason=open_script_differs_expected` として旧source保持等を
  積極的に示すが、未知のsourceを特定の旧commitやloaded関数の版と断定しない。
  停止なしの確実なreload経路がない間は、効果測定を自然の次回supervisor起動まで待つ。
  この診断を理由にhotpatch・kill・service restartで適用を強制しない。
- workers: 登録workerの `expected`/`running`/`stopped`/`paused`/`duplicates`/`zombies`/
  `stale_pid_files`/`required_down`/`required_stale` と、名前ごとの `details`。
  サイズ予算は `details` を丸ごと落とすため、**登録chat workerの同一性だけは
  `details` の外側**（`workers.chat_worker` の `pid`/`alive`/`stale_pid_file`）にも出す。
  分類器のproviderを切り替えるowner（#2301）が置換前後を比較するために必要で、
  PID・生存・pid fileのstaleはsecretではなく、`webui.main_pid` と同じ扱い。
  `workers` 全体が hard ceiling で落ちても severity trigger の意味が失われないよう、
  required down/stale だけは worker 名を含まない固定category countとして
  top-level `worker_severity_summary` にも複写し、hard ceiling fallbackから保護する。
- webui: `docich-webui.service` の固定 projection と「配信 UI がデプロイ済み UI と一致するか」の観測。
  `unit_file`（unit ファイル有無）、`unit_active` / `unit_enabled`（`systemctl --user is-active /
  is-enabled`）、`main_pid` / `n_restarts`（`systemctl --user show`、再起動ループの検出用）、
  `served_port`（`config/docich.toml` の `[webui].port`、読めなければ既定 8787）、
  `served_reachable`（`http://127.0.0.1:<port>/` をプロキシ不使用・4秒・1MiB 上限で読み取れるか）、
  `served_matches_deployed`（配信 HTML とデプロイ済み `src/docich/webui.py` の `INDEX_HTML` の sha256
  一致。到達不能・ソース読込不能は `null`）、`listener_is_unit`（unit の MainPID がそのポートの LISTEN
  所有者か。`/proc/net/tcp[6]` と `/proc/<pid>/fd` の読み取りのみ。判定不能は `null`）。
  path・cmdline・HTML bytes は出さず、値は bool / int / null だけ。
  **severity には加算しない**（webui は任意コンポーネント）。deploy 済みなのに
  別プロセスがポートを掴んで旧 UI を出し続ける case を `served_matches_deployed=false` +
  `listener_is_unit=false` で検出する（`restart_webui` operation の終了コード14と同じ状態）。
- `host_metrics`: 再起動をまたいで残る固定サイズのホスト指標リング
  （`~/.local/state/docich/host-metrics/ring.jsonl`、毎分 1 点・最大 240 点・
  256 KiB 上限）の**直近 8 点 + 直前 boot の最終点の固定 field 投影**（#2578）。
  読むだけであり、
  collector 自身は 1 バイトも書かない。ファイル全体（256 KiB 上限）を 1 回の
  bounded read で読み、v1 以外・壊れた行・symlink・通常ファイルでない path は捨てて
  固定 status（`absent` / `unreadable` / `invalid` / `stale` / `ok`）へ落とす。
  path・生の行・journal 本文は出さず、`unit_order` の固定 unit 名と数値 field だけを出す。
  `runtime` は sampler unit 自身の健康（`is-active` / `is-enabled` / `show` の
  固定 enum と、bounded な journal 末尾の固定分類）。deploy hook の失敗理由は
  VM 側 private log にしか残らないため、sampler が止まっている・落ちている
  場合の正規の読み戻し経路として使う。journal 本文・path は出さない。
  `spans_reboot` は保持点に複数 boot が含まれることの証明で、受入条件
  「再起動後に直近の指標が取得できる」をこの 1 field で確認できる。
  投影は最新 8 点に加えて**直前 boot の最終点を最大 2 点まで必ず含める**。
  再起動後に sampler が窓を埋めても、障害直前の点が隠れないようにするため。
  さらに `stream_recent` として、最新最大15点の encoder/relay 判別子だけを
  positional compact copy で残す。full sampleがhard ceilingで畳まれても、
  さらにsection全体が落ちたomission markerでも、deploy中やviewer報告直前の
  bitrate/fps/speed/drop/txq/retr を読める。
  `down_units` は inactive/failed の固定 unit 名だけで、`unknown`
  （activating・未導入・probe 失敗）は含めない。
  契約・サイズ・導入手順は [host-metrics-ring.md](host-metrics-ring.md)。

## レトロ枠のスコアログ投影（#2392）

`diagnostics.corners.retro_scores` は、配信のスコア統計パネルの元になる
`<state_dir>/scores/<game>.jsonl`（1試合終了につき1レコード）の**末尾だけ**を
固定ゲーム集合（`gnurobots` / `robots` / `ninvaders` / `nsnake` / `bastet` / `moon-buggy` /
`pacman4console` / `twenty48` / `minesweeper` / `sokoban` / `connect4` / `astroterm` /
`chess-tui` / `pokete` / `wumpus` / `awkaster` / `astra`）について投影する。
試合終了画面が残ったまま wrapper が
在プレイと誤認し続けると、同じ確定スコアが poll ごとに追記される。この回帰を
正規の read-only 経路で照合できるようにするのが目的で、public リポジトリでは
`exec` が使えないため、この投影が唯一の観測点になる。

- ゲーム名は固定タプルからのみ導出し、state・リクエスト由来のパスや basename を使わない。
- regular file のみ（symlink は `present=false`）。読むのは末尾 64 KiB（行数上限 2000 は
  極端に短い行への安全弁。実レコードは約 70〜90 バイトのため通常は全行走査）。
  窓を外れた場合は `truncated=true` とし、欠落を不在として扱わない。
- ログが存在しない・symlink の場合は `{"present": false, "readable": false}` の
  最小形だけを出し、固定ゲーム集合の全件を省略せず列挙する（診断予算の消費を抑える）。
- 出すのは `present` / `readable` / `records`（窓内の有効レコード数）/
  `invalid`（解釈できない行数）/ `truncated` / `sources`（`agent` / `live` /
  `wrapper` と、それ以外をまとめた `other` の件数のみ）/
  `max_same_score_run`（同一スコアが連続した最長長。重複記録の署名）/
  `last`（直近5件の `ts` / `score` / `source`）/ `age_sec`。
- `score` は 0〜10^9 の整数のみ有効。0点の試合も1レコードとして数える。
  ts 以外の自由文・clip id・hash・path・例外本文・追加フィールドは出さない。
- `records` と `max_same_score_run` は**走査窓の中の集計**であり、
  「重複した試合数」そのものではない。
  `truncated=false`（ログ全体を走査）なら、コーナー実行前後の
  **`records` の差分**が追記レコード数そのものになる。受入はこの差分で読み、
  `max_same_score_run` は poll ごとの重複追記の署名として読む。
  `truncated=true` のとき `records` は下限値にしかならないため差分の基準にせず、
  `last` と `max_same_score_run` を主に見る。
- severity には加算しない。HARD_JSON_BYTES を超える場合だけ
  `{"status": "output_omitted"}` に縮退する（通常は数 KiB 未満）。
  縮退の判定は直前の `decision_plans` 縮退を再計測した後に行う
  （同縮退だけで hard ceiling 以下に戻る場合は `retro_scores` を保持する）。

## Soren91 投下間の read-only 集計

`diagnostics.soren91_drop_profile` は固定ファイル
`<soren_root>/soren91/tmp/state/soren91_loop_metrics.json` の v1
`dropProfile.records` を集計する。戦略・設定・入力・撮影は変更せず、
新しいスクリーンショットや計測プロセスも起動しない。

- 最大2MiB、regular fileのみ、Soren root以下のsymlink拒否、読取失敗は固定status。
- 公開するのは固定数値・UUID session・分類のみ。生records・自由文は出さない。
- `all.phasesSeconds` は投下間総時間と10フェーズの mean / median（nearest rank） /
  p95 / max / total（秒）、合計時間構成比、合計call数。空集団はnull。
- 同一区間の内訳合計と総時間を検証。不整合はinvalidまたはexcludedとし、
  `missingSamples`（ringから追い出された数）と区別する。
- HOLD有無、fromTurn<10/≥10、認識保留有無、直近最大4試合、最遅1区間の
  固定数値集計を含む。保留分類はstable/stable-slow-advance以外のreasonが
  一つ以上ある区間（non-move/otherも含む）。原因確定ではない。
- プロファイル集計の24KB予算を超えたら試合別→比較別を省略し、
  omittedGameGroups / omittedComparisonGroupsで明示する。全体49KB予算に
  達した場合も比較/試合/代表を省略する。既存診断のredactionは不変。
- session / firstSample / lastSample / firstEndedAtMs / latestDropAtMs /
  fileMtimeMs / updatedAtMsで範囲と鮮度を追跡する。重なるスナップショットの
  集計同士を足してはいけない（分位点は再結合できない）。生データを取得できる
  承認済み経路が別にない限り、Nodeサマライザの複数snapshot再集計は未実施となる。
- sinceDropSentMsは最後のflush時点の未完了末尾であり、現在の停滞時間ではない。
  実行revision・撮影方式・プロセス開始時刻・計測負荷はこのJSONだけでは証明しない。
  送信完了間隔であってゲーム側の受理率・投下数の計測ではない。
- `current` は同じファイルの**未完了の1試行**（top-levelのlegacyカウンタ）を
  そのままbounded projectionしたもの。投下を一度も送らない試合は
  `dropProfile.records` が空で `all` が全部nullになるため、停滞中のループを
  観測できるのはこの節だけになる（2026-10-14の投下ゼロ実測が契機）。
  - 公開するのは固定enumと有限数値のみ: `outcome`
    （observe / hold-sent / drop-sent / error / unknown）、`observations`、
    `holds`、`stageMs`（capture/analyze/ranking/decide/input/cooldown/poll）、
    `reasonCounts`（v1の固定10 reason）、`dropSentIntervals`
    （samples/last/p50/p95/max）、`lastFailure`（stage ×
    errorClass。errorClassは `soren91/loop_metrics.mjs` の
    SAFE_FAILURE_CLASSESを写した固定enumで、未知値は`unknown`）。
  - 想定外の型・範囲・自由文はすべてnullまたは`unknown`へ劣化させ、生の
    エラー文・パス・reason文字列は出さない。schemaが未知でprofileが
    `missing`/`invalid`でも`current`だけは返す。
  - `observations`/`reasonCounts`は最後の`begin()`以降の観測で、turn遷移で
    リセットされる。したがって「その試行で何を見ていたか」の証拠であり、
    試合の受理・進行・投下数の証明ではない。値は最大1秒ごとに上書きされ、
    プロセス停止後は最後のflush時点のスナップショットが残る。
- 24KB予算の間引き対象は従来どおり試合別→比較別で、`current`は残す。
- Actions maskingで数値が`***`になった場合は欠測扱い。復元や推定をしない。
  フェーズ中央値を足して全体中央値と比較しない。

## NetHack manual runner の失敗理由の read-only 投影（#2666）

`nethack_manual_log` は、`nethack-corner-operator --start` が起動した
`docich-nethack-corner-manual` の private log の末尾を返す。
operator は起動後1秒以内に child が終了すると generic error（exit code 2）に
まとめ、production の exec 出力は gateway が返さないため、**なぜ manual run が
start しなかったのか**が従来は読めなかった。

- 収集元は `state_dir/logs/nethack-manual-<epoch>-<hex8>.log` の**最新1件のみ**。
  名前は固定 regex で完全一致させ、それ以外（`agent.log` 等）は開かない。
- `os.scandir` は最大256エントリ、`O_NOFOLLOW` + `fstat` で regular file のみ。
  symlink・directory・8MiB超は候補から除外する。
- 読むのは末尾 8KiB だけ。行は最大8行・1行300文字に丸め、
  既存の `_redact_text`（token/password等の値レダクト）を通す。
  生の path・行全文・file 名は返さない。
- `tail_truncated` は末尾8KiBより前を読んでいないことを示す。
  `present=false` は「manual run が一度も走っていない」ではなく
  「該当名の log が無い」の意味であり、成否の証明には使わない。
- 予算は他の optional detail と同じく soft/hard の縮退対象。hard ceiling では
  `nethack_history` などと同じ最終段で落ちうる。

## NetHack 日次結果・終了履歴の読み取り投影

`nethack_history` は既存owner-only `diagnostics` のJSON（VM operations Actionsログ）で取得する。
新しいtimer、公開Issueへの自動転載、artifact、production exec経路は追加しない。
**この変更をmainへ統合しcanonical deployするまでは、新フィールドは実環境で使えない。**

固定収集元はproduction設定から解決した `state_dir/nethack/daily-improvements/YYYY-MM-DD.json`
と `state_dir/nethack/runs/<uuid>.json` のみ。候補catalog、raw progress JSONL、TTY、
xlogfile、dump、advisory、lockは開かず、既に保存されたretrospectiveの数値集計だけを読む。
run終了処理や日次処理を起動しない。owner境界・既存lock・稼働中ゲームに介入しない。

- 各source最大128ディレクトリエントリ、各JSON最大64KiB。directory/fileは
  dirfd相対openと`O_NOFOLLOW`で全階層のsymlinkを拒否、regular fileのみ。
  schema v1のみを投影し、JSON不正・過大・リンク・非regular・日時不正は除外する。
- 日次は観測した有効結果のうち生成日時の新しい7件。statusは`review_ready` /
  `no_new_runs`、run_count、固定candidate category件数、`pending_canary_evaluation` /
  `no_change` / `unknown`、policy_effect=none、automatic_promotion=falseのみ。
  policy変更や自動昇格を示す不正なreportは受理しない。
- 終了runは観測した有効結果のうち終了日時の新しい8件。`dead` / `ascended` /
  `ended` / `ended_unknown`、expedition、score/turns/max_depth、開始・終了日時、
  retrospective有無・生成日時、同種死因件数とprogressのsample/不正行/反復送信/turn/depth/
  HP比率/phase集計だけ。run ID・death reason/signature・候補本文・path・hashは出さない。
  同種死因件数や反復送信は観測パターンであり、失敗原因・改善効果の確定ではない。
- `collected_at`、`generated_at` / `ended_at` / `started_at`、`file_mtime` はUTC epoch秒。
  `ended_at` はproducerのroot `last_finished_at`（終了処理時刻）を投影する。
  session内の`ended_at`やxlogの死亡時刻とは区別する。
  日次`date`はproducer設定のローカル日付。日次結果が無い日は失敗・成功を推測しない。
- 各sourceのstatusは`missing` / `unavailable` / `empty` / `ok` / `partial`。
  `invalid_records`、`excluded_active`、`scanned_entries`、`scan_complete`と
  `omitted_records`を返す。`scan_complete=false`なら全履歴・全体の最新記録を証明しない。
  active/suspended等は結果から除外。nullable数値・`unknown`・progressの`missing`を0件の成功にしない。
  retrospectiveが無ければprogressや同種死因は不明。bounded JSONに含まれる余分な自由文は
  メモリ内のparseだけに留め、allowlist projectionで除去する。
- collector全体の既存36KiB予算を超えた場合は古いrecordsから段階的に省略し、
  各sourceの最新1件を残した状態で既存のAI詳細・worker詳細・Soren比較詳細の
  縮退を適用する。それでも上限超過なら最新1件も省略する。実際に省略したsourceだけ
  `output_omitted=true`と`omitted_records`に記録する。gatewayの49KiB上限・型・深さ・
  secret-redactionは維持。複数ファイルの逐次観測であり原子的snapshotではない。
  遠征・日次の一覧は互いに独立した観測なので、同じ終了runを二重加算しない。
- `completed_runs`は予算縮退でrecordsが全て省略されても比較できるよう、
  scan中に観測した**全ての**有効terminal recordに対する集計`summary`
  （`terminal_status_counts` / `score_present_count` / `analysis_error_counts`）を
  常に返す。recordsの省略はこのsummaryに影響しない。さらに`recent_runs`として
  終了日時の新しい最大5件の`ended_at` / `terminal_status` / `max_depth` / `turns` /
  `progress_max_depth` / `progress_last_turn`だけを固定形で残す（#2666）。recordsが
  予算で全滅しても「そのrunがDlvl 1を出たか」を診断から判定できるようにするための
  投影で、run ID・死因・path・自由文は追加しない。terminal recordごとの
  `analysis_error`は、run producerの固定理由コード（`xlogfile-missing` /
  `xlogfile-truncated` / `no-new-player-xlog-record`）のみそのまま投影し、
  未知のproducer値は固定token `other` に集約して出力しない。型も検証し、
  list/dict 等の非文字列値は frozenset 照合に入らず `other` に集約されるため、
  1 record の不正値で診断全体が落ちることはない（#2515 review）。

## NetHack xlogfile writer 契約の read-only 投影（#753）

`nethack_xlog` は、terminal facts の正本である xlogfile への書込みが
生産側（NetHack 3.6.x の `topten()`）で静かに失われる条件を、
owner-only `diagnostics` の固定 collector から観測する。

NetHack 3.6.x (Linux) の xlog 書込みは `link(xlogfile, xlogfile_lock)` の成功が前提で、
(1) xlogfile が存在しない場合は ENOENT で書込みを skip し自動作成もしない、
(2) 残置された `xlogfile_lock` hard link（プロセス死亡時の残骸）がある場合は
EEXIST リトライ 10 秒後に無言で skip する。どちらも run store 側からは
`ended_unknown` + `analysis_error` としてしか観測できないため、
この投影が path/permission 契約の第一次証拠になる。

- 収集元は production の tracked `config/games/nethack.toml` から解決した固定 path
  （既定は `/var/games/nethack/` 配下）と、その兄弟契約ファイル
  （`xlogfile` / `xlogfile_lock` / `logfile` / `logfile_lock` / `record`）、
  親 playground・save_dir・dump_dir のみ。任意 path・環境変数・argv は追わない。
- 各 path は `lstat`（symlink を追わない）で存在/種別/size/mtime/mode/uid/gid/nlink のみ。
  不在は `{"exists": false}` だけを返し、null の羅列で予算を消費しない。
  `xlogfile_lock`・`logfile_lock` には対象との同 inode 判定（dev+ino 一致 boolean）を付け、
  残置 lock と共有 hard link を区別する。path 名・内容・hash は出力しない。
- `launchers` は固定 2 path（`/usr/games/nethack` / `/usr/local/bin/nethack`）の
  lstat・symlink 先（文字種検証済み）・script 先頭 4KiB からの allowlist 変数
  （`HACKDIR` 等 4 key）のみ。`alternates` は固定 2 path
  （`/var/lib/nethack/xlogfile` / `/usr/games/lib/nethackdir/xlogfile`）の lstat のみ。
- `xlog_siblings` は playground の `xlogfile*` 名（字種検証済み、最大8件、名前順）の
  size/mtime のみ。`binaries` は `dpkg-query -L`（固定2 package）と launcher symlink 先から
  実体 binary（最大2件）を解決し、8MiB 上限で `xlogfile` という文字列の compile-in 有無を
  見る（binary 内容は出力しない）。読み取り量は残り byte 数で制限し、needle は
  256KiB read 境界を跨いでも needle長-1 byte の重なり保持で検出する。
  `binary_scan_complete=false` は上限打切りや file 短縮で全文走査ではないことを示し、
  その negative は確定値ではない。
- `save_dir_entries` は dirfd + `O_NOFOLLOW` で player save file の個数と最新 mtime だけを
  数える（最大128エントリ、symlink は数えない）。
- `processes` は `/proc` の `comm` が `nethack` の稼働 process（最大4件）について
  pid / 実効 uid / 実効 gid / starttime ticks のみ。cmdline・environment・fd は読まない。
- `packages` は固定2 package 名（`nethack-common` / `nethack-console`）の
  `dpkg-query -W` 結果（package / version / installed）のみ。失敗時は `available=false`。
- `sysconf` は `/etc/nethack/sysconf` から `xlogfile` / `logfile` / `dumplogfile` の
  3 key だけを case-insensitive に読み、安全な文字種の value のみ投影する
  （それ以外は `configured` に key 名だけ残し value は `null`）。
  他の key・コメント・行数は出力しない。
- `xlog` は xlogfile の末尾最大64KiBを読み、**完全行のみ**から
  完全行数・先頭切詰め有無・最終/先頭 record の数値 field（starttime / endtime / points /
  turns / maxlvl / achieve）と `name_matches_player` boolean だけを導出する。
  先頭切詰め時は window 先頭の行途中断片を完全行として数えず、最初の改行以降だけを
  対象化する（改行が無ければ完全行 0）。読めない xlogfile は `{"readable": false}` のみ。
  `record_span`（最古 record の `starttime` / 最新 record の `endtime` / 完全行数）は
  #753 の timeline 証拠であり、soft budget の縮退でも落とさない。
  death 文字列・player 名・生の行内容は出力しない。
- `findings` は導出 boolean（`xlog_lock_present` / `xlog_lock_shares_inode` /
  `xlog_file_shared_hardlink`）のみ。原因の確定は人間の判断であり、
  collector は修復・削除・権限変更を一切行わない。
- 予算縮退では、stat 系の lock/permission 証拠と `record_span` が最後まで残る。省略対象は
  tail の先頭/最終 record 詳細・binaries・siblings・processes・sysconf values の
  各 optional detail（`*_omitted` marker 付き）だけで、それらは他の optional detail と
  同じ段階で先に落ちる。セクション全体の collapse は hard ceiling の最終手段のみ。

## tmux サーバ所有と resolver daemon の read-only 投影（#1286 follow-up）

`tmux_servers` は本番コーナーが使う tmux 既定サーバと評価ジョブ専用サーバ
`docich-eval` の読取成否・セッション数・確認できた有無を投影する（`schema_version` は2）。
本番サーバのサーバ名は `default`。tmux は `-L` を付けないときソケットを `default` と
名付けるので `tmux -L default` が本番サーバそのものを読む。`docich` はその既定サーバ内の
**セッション名**であり、サーバ名ではない。以前の `-L docich` は VM 上に存在せず、
本番サーバを常に「不在」（`readable=false`）と誤報していた（2026-10-08 実測）。
セッション名は取得せず、`list-sessions -F 1` の固定マーカーだけを数える。
出力は4KiBまでを検証し、不正な行、上限超過、timeout、実行失敗、非zero終了は
`readable=false / present=null / session_count=null` とする。不在や0件に推測変換しない。
正常終了した空出力だけが `readable=true / present=false / session_count=0` になる。
旧 `sessions` フィールドは出力しない。各サーバの結果は独立している。
#1284 で評価用 tmux を専用サーバへ隔離したが、分離はプロセスツリーからは直接観測できなかった。
この投影で「eval セッションが `docich-eval` 上に作られ、本番 `default` サーバに現れない」ことを
diagnostics で直接確認できる。`tmux -L <server> list-sessions` は read-only（入力送信なし）。

`resolver_daemon` は `docich-resolver-improve.service` と
`docich-resolver-improve-gnurobots.service` の active / enabled 状態を投影する
（`schema_version` は2）。これらの長命 daemon が稼働していると、次回再起動まで
本番既定 tmux サーバを共有し続ける（#1284 の対象外経路）。
2026-10-08 の VM 実測では両 unit は **system manager**（`/etc/systemd/system`、
root所有、`WantedBy=default.target`）に install されており、`systemctl --user` だけを
見ると `not-found`（= 未稼働に見える）になっていた。実際には
`docich-resolver-improve.service` は 2026-10-01 06:18 JST から稼働中だった。
そのため `active` / `enabled` は system / user 両 manager の集約（いずれかが true なら true、
既知の false は unknown に隠されない）とし、manager ごとの生値は `scopes` に残す。
`systemctl is-active` / `is-enabled`（system / `--user`）は read-only。


## YouTube / Kick title sync の read-only 投影

`stream_title_sync` は Soren の `tmp/state/stream_title_sync/events.jsonl` を最大32KiBだけ読み、
親の`tmp` / `state` / 専用journal directoryと末尾ファイルの各segmentをdirfd + nofollowで開き、
専用directory・regular fileのowner/mode、最大32KiB、最新レコードの厳密schema・固定enum・
時刻・SHAを検証する。出力するのは時刻、年齢、記録イベント、実行時Soren SHAと現在の
gitlink SHA一致、固定skip reason、YouTube/Kickの固定結果enumだけ。追加フィールド、
不正enum、親/末尾symlink、owner-onlyでないdirectory/file、過大・不完全・古い記録は結果を
公開せず固定状態として返す。新しい状態項目はdiagnosticのoverall severityに影響しない。

`youtube_stream_id_present` / `kick_broadcaster_id_present` はhelper実行時の
`YOUTUBE_BROADCAST_STREAM_ID` / `KICK_BROADCASTER_USER_ID` が非空だったかだけを
表す厳密なboolean。空文字・未設定はfalse、空白だけでも非空はtrue。ID値やcredentialの
存在は記録・投影しない。collector自身の環境から補完しない。追加済みschemaは両項目を
必須とし、従来の2schemaも受理するが未記録項目は`null`（unknown）。freshかつ現在の
gitlinkに対応するsource fingerprintが一致する記録だけでbooleanを表示し、stale / future /
malformed / source_unavailable / source_mismatchでは`null`を維持する。最大行512bytes、
journal最大32KiBは維持する。存在だけではIDの正当性や認証・配信成功を証明しない。

`event=skipped` は `skip_reason` が示す早期終了を表し、両platformは `not_run`。
`event=started` のままならhelper開始後に結果行が残らなかった状態。
`event=result` の `updated` はAPI read-backが依頼したtitleと一致したことを示すだけで、
視聴者に見える実表示は保証しない。Twitchのtitle/categoryはこのjournalへ保存しない。
この journal 投影自体は統合ログを読まない。次節の固定ログ観測は別の証拠として扱う。

## タイトル更新の停止段階の read-only 観測（#789）

`stream_title_attempts` は、既存の固定3ログ（Soren の
`tmp/logs/stream_game.log` / `tmp/logs/stream_title_day.log` と、既存 docich
state directory の `logs/stream-game.log`）の末尾だけを読む。環境変数による
ログパス変更は追跡しない。設定済みrootの祖先を含めた全segmentをnofollowで開き、
root以下の同一owner・他者書込不可、regular file・単一link、読取前後と再openの
inode/metadata一致を要求する。1source最大32KiB・256行・末尾1行4KiB。
`read_rejection` は既存の拒否を弱めず、root/子directoryのowner不一致・他者書込、
fileの非regular・owner不一致・複数link・他者書込、root形式不正だけを固定enumで分離する。
UID・path・例外本文は出さない。OSのopen失敗等は `unknown` のまま、読取guardを
通過した場合は `none` とする。複数条件が不適合なら最初の拒否だけであり、全属性の証明や
更新停止原因の診断ではない。`day_script` も同じ拒否理由だけを返し、既存statusは変えない。
内容・URL・login・ID・path・HTTP bodyは返さず、公開producerの既知literalから
固定の `observed_outcome` / `observed_reason` だけを生成する。最後の行が未知、
途中書込、過大、不正UTF-8なら古い失敗を探し直さない。時刻が逆行した尾部も
`ambiguous_order` としてunknownへ戻す。後続成功は旧失敗を上書きする。

`record_status=fresh/stale` と `age_sec` はproducerのoffset無し時刻をhost localと
仮定した値であり、`time_basis=host_local_unverified` を必ず付ける。staleでも
最後に観測された既知理由は保持するが、現在の原因とはしない。journalのinvokedと
120秒以内でも `journal_relation=time_window_only` に留め、同一runの証明にしない。
`current_failure` は常に `unknown`。`credential_validation_failed` はproducerの
client ID解決失敗文言の観測であり、token失効・ネットワーク失敗等を区別しない。
ログのmtime、ファイル一致、古いresultだけで現在の原因や更新成功を断定しない。

`day_script` は日次scriptの実modeとowner実行bitを観測するだけで、起動の証明では
ない。`day_units` はsystem/user両scopeの既存 `soren-title-day.service` / `.timer` に
固定propertyのread-only `systemctl show` を計4回（各timeout 1秒）実行し、許可enumと
通常終了時のexit statusだけを返す。`Result` / `ExecMainStatus` は最後の実行の値で
あり `result_freshness=unknown`。当日のtickと結び付けない。unitの追加・enable・restart、
updater/API実行、credential読取、gateway/installer変更は含まない。overall severityと
既存journal契約は変更しない。未知・読取不能はunknownとして残す。

`stream_title_day` は、この大きめな `stream_title_attempts` から日次timer/logの
最小事実だけを取り出す hard-kept projection である。fixed enum の log `status` /
`outcome`、整数 `age_sec`、system/user scopeのtimer active/enabled stateだけを保持し、
unit名・path・title本文・credential情報は含めない。headroom帯で
`stream_title_attempts` が省略されてもこの小さいprojectionは残るため、byte budgetの
削減をtimer/log欠失と誤読しない。public summaryでも固定の freshness/outcome/ageと
system/user timer active/enabled booleanだけを出す。日次timerは1日1回なので、
`stale` や大きな `age_sec` だけでは失敗と断定しない。

## radio archive timer/state の read-only 投影

`radio_archive` は、radio原稿archiveのunit/timer移管判断に必要な最小事実だけを保持する
fixed projection である。severity説明用の健康証拠ではないため hard keep には入れず、
hard ceiling超過時のfallbackでは省略されうる。`tmp/state/radio_archive_pushed.json` から fixed enum の
`record` / `outcome`、整数 `age_sec` / `file_count` だけを投影し、state本文・date・pathは
出さない。stateはpush成功時だけ更新されるため、absentや大きな `age_sec` だけでは失敗と
断定しない（radio原稿なし・無効設定・dry-run相当のskipでは更新されない）。timerは
system/user両scopeの `radio-archive.timer` に固定propertyのread-only `systemctl show` を
計2回実行し、active/enabled stateだけを返す。serviceの追加・enable・restart、archive実行、
runtime config変更は含まない。public summaryでは `radio_archive_section_present` で
section欠落を区別し、固定のrecord/outcome/ageとsystem/user timer active/enabled booleanだけを出す。

## Strategy persist の read-only 投影（#2489）

soviet_now の `strategy/persist.sh` は採用のたびに `soren-persist/.git/persist-status.json`
へ固定 schema の結果を書く。diagnostics は `improvement.persist` として読むだけで、
git 操作・修復・runtime 変更は行わない。

- 収集元: `<soren>/../soren-persist/.git/persist-status.json` と
  `<soren>/tmp/state/strategy_persist_last_failure.json`。パスは production の
  既定配置に固定しており、`SOREN_PERSIST_REPO` を変更した環境は対象外。
- `result` は `ok` / `no-change` / `no-op` / `fail` / `unknown` の固定 enum。
  `reason` は `none`, `clone_missing`, `invalid_message`, `invalid_branch`,
  `gh_missing`, `identity_setup_failed`, `fetch_failed`, `remote_head_failed`,
  `checkout_failed`, `reset_failed`, `copy_failed`, `add_failed`, `commit_failed`,
  `tree_failed`, `push_failed`, `pr_failed` のみ。未知値は `unknown`。
- `rc` は persist の戻り値（0=候補作成/更新、3=変更なし、1=失敗）。
- `origin_main` は最後に fetch した origin/main の sha、`last_success_at` は
  最後に candidate 作成/更新へ成功した epoch。失敗 status でも引き継がれるため、
  clone が main から取り残される停止（#2489 の HEAD 停止型）を機械的に検知できる。
- status file の age が 7 日を超えると `stale=true` として warn に上げる
  （persist が呼ばれ続けていれば no-change でも毎回更新されるため）。
- 生の `message` / `error` は VM 外へ出さない。`branch` と `commit` は形式検証を
  通った場合だけ出す。
- 失敗（`result=fail`）、status file の破損（`present` かつ `readable=false`）、
  未解消の durable failure record、`stale=true` は `status=warn` に上げる。
  次の成功/no-change で status が上書きされ、durable record も消えるため
  fail 由来の warn は自然に解消する。
- clone が無いこと自体は production projection では正常で、producer は clone 不在時に
  status を書かず 0 を返す（durable failure record には `reason=clone_missing`, `rc=0`
  を残す）。`result=no-op` は repo ディレクトリはあるが `.git` が無い部分 clone 状態でのみ
  書かれる。
- `clone_present=false` かつ `improvement.running=true` は、loop が動いているのに
  persist clone が無い異常として `status=warn` に上げる（#2489 の clone 消失検知）。
  `last_failure.reason=clone_missing` も loop が動いている間だけ warn 対象にする
  （idle な projection 配備では warn にしない）。status file は clone 内にあるため
  clone 消失時は `last_success_at` も同時に消えるが、別経路で残っていれば追加の根拠に使う。



## 出さないもの

secrets・token・raw environment・prompt 本文・生成本文・HTTP header・
ファイル内容。lock owner の token、retry batch の中身は読まない・出さない。
key 名に `API_KEY` / `TOKEN` / `SECRET` / `STREAM_KEY` / `PASSWORD` /
`AUTHORIZATION` / `COOKIE` / `PRIVATE_KEY` を含む値は gateway 側でも `***` 化する。

## Registry / manifest

`ops/vm_actions/runtime_registry.py` が診断カバレッジの正本。
worker 追加時はここへ 1 行（name / required / category / pid 特殊形）を足す。
queue lane は lock dir スキャンで自動検出されるため登録不要（代表 lane のみ列挙）。

半熟の場面実況は `HANJUKU_SCENE_ONESHOT` に module・runtime内のproducer/state/lock/log・
診断key・既存radio laneを登録する。確認済みfactがある時だけ最大1件を処理するゲーム所属の
短命processなので `start_all.sh` の常駐worker表へは追加しない。待機中にPIDが無いことは正常。
healthは同じruntime/世代の `scene_narration` の鮮度と `generate_*` / `deliver_*` の進行で判断する。
半熟の15分定期実況は `HANJUKU_PERIODIC_ONESHOT` に request/state/result/lock/log と
既存radio laneを登録する。cornerが起動するゲーム所属の短命workerであり、待機中に
PIDが無いことは正常。同じruntime identityの `hanjuku_periodic.json` の
`next_at` / `pending_seq` / `last_result_seq` / `recent_texts` 件数と、
`hanjuku_periodic_result.json` のstatusを読む。本文・prompt・provider出力は出さない。
詳細は [hanjuku-periodic-commentary.md](hanjuku-periodic-commentary.md)。

初回のlauncher receiptだけでworker journalが未完成の間は、workerのstatusは `unavailable` になる。

CI は以下を検査する（`ops/vm_actions/tests/test_runtime_registry.py`）：

- registry schema と required の保守性。
- `start_all.sh` の `WORKER_NAMES` / `_pidfile_for_worker` / `_pattern_for_worker`
  にある worker が全て registry に存在すること。
  `start_all.sh` は CI が soviet_now main から取得する（取得失敗時は skip）。
- 「diagnostics ファイルの diff 必須」のような雑な check はしない。

## 実行方法

```console
gh workflow run "VM operations" --repo azumag/docich --ref main \
  -f operation=diagnostics -f target=production -f ref=main
```

固定 run id は public repo の retention で消えるため（#1881）、正規参照としては
pin しない。次の helper が、完了した `workflow_dispatch` run のうち最新の
read-only diagnostics run を解決する。

```console
python3 ops/vm_actions/resolve_canonical_diagnostics_run.py
python3 ops/vm_actions/resolve_canonical_diagnostics_run.py --dump-json <databaseId>
```

解決条件は run 成功・`main`・latest attempt の全 job 成功、
`Query read-only runtime diagnostics` 成功、`Deploy staged code` /
`Execute owner command on VM` が skipped、authorization log が
`diagnostics / production / main` かつ `INPUT_CONFIRM` が空であること。
sanitized structured output が無い候補は採用しない。`--dump-json` は log の
JSON をそのまま出し、`***` マスクを復元しない。deploy / exec / 別 operation の
job を診断代替にしない。

結果 JSON は Actions ログに出る（sanitized・bounded のため安全）。
GitHub 側の secret masking により、PID や commit SHA の一部が `***` 表示に
なる場合がある（secret 断片との偶然一致。漏洩ではない）。
定期監視を追加する場合は healthy → 通知なし、warning / critical → 結果を残す
運用にし、noisy な schedule を増やさないこと。

### 解決器の限界（実測）

参照を pin しない代わりに解決器へ依存するときは、次の限界を前提にする。

- **探索範囲は run の発生量に依存する。** `--scan`（既定 30）は完了した
  `workflow_dispatch` run を新しい順に調べるため、30 件が遡る範囲は実測で
  約 5 時間分だった（2026-10-16 の 12 時間で `vm-operations.yml` は 68 run）。
  それより古い diagnostics run を探すときは `--scan` を明示的に増やすか、
  対象の `databaseId` を直接使う。
- **`--dump-json` の出力は JSON として再パースできない場合がある。** secret
  masking は数値や日付の途中にも `***` を入れるためで、実測した 1 回の出力に
  35 箇所あった（`"at":1792176165.***7505`、`"ends_at":"2026-10-16T***:14:58"` 等）。
  `***` を保持したまま必要な固定 field を抜き出す消費側を前提にする。この性質は
  回帰テストが固定する既知契約で、パース失敗は不具合ではない。
- **最後の diagnostics run が古いと log の保持期限で解決できないことがある。**
  artifact/log retention は 1 日（`actions/permissions/artifact-and-log-retention`
  の実測値）で、log を読めない候補は解決器が skip する。実測では 1.6 日前の run は
  取得でき、15 日前の run は HTTP 410 だった。長期間 diagnostics run が無いと
  「run は存在するのに正規参照を解決できない」状態になりうる。run の消滅（#1881）
  と合わせ、古い参照を保存して使い回さない。

owner起動の evidence workflow（`.github/workflows/soren91-evidence-export.yml`、
`.github/workflows/hanjuku-evidence-query.yml`、
`.github/workflows/hanjuku-evidence-export.yml`）はそれぞれ専用の concurrency group
（`soren91-evidence-export-<repo>` / `hanjuku-evidence-query-<repo>` /
`hanjuku-evidence-export-<repo>`）を持ち、scheduled `vm-storage-monitor` と同一 group
を共有しない。#1922 のとおり、開始しない queued run が shared group を占有して
以降の owner 起動要求をすべて cancel させ、証跡を取得できなくなるからである。
monitor 側は `vm-storage-monitor-v2-<repo>` を持つ。VM 操作の直列化は
gateway の固定 `vm-operations.lock` が担うため、group は二重の防御であり、失敗時に
owner の read-only 証跡取得まで止める必要はない。

旧名 `vm-storage-monitor-<repo>` は 2026-10-15 まで owner 起動 evidence workflow と
共有していた group で、その間に開始しない queued run が占有した状態が残り、evidence
側が専用 group へ移った後も monitor だけが同じ group へ到着し続けた。結果として
scheduled monitor の run は 2026-10-02 以降 job を作らない `pending` / `cancelled`
のまま停止した（#2376）。group 名は 2026-10-17 に `vm-storage-monitor-v2-<repo>` へ
更新し、wedge した group 状態から離脱した。production control lane を
`vm-operations-v2-<repo>` へ移した #1875 と同じ処置である。旧名は再利用しない。

`.github/workflows/vm-storage-monitor.yml` は storage / runtime health に加えて、
diagnostics の `tracked_drift.drift_detected=1`（= canonical deploy を塞ぐ
`git_clean(root)==false`）を **`[VM deploy] tracked drift alert` 1件の open Issue**
へ dedup して通知する。復旧（`drift_detected=0`）で自動 close する。通知本文は
固定カテゴリと counter だけで、path / filename / diff / bytes / raw exception を
含めない。診断が取得できない・`tracked_drift` が無い場合はアラートを変更しない。

同 monitor は production の `status` も見て、`configured` でない状態
（out-of-band な HEAD/baseline 移動、`recovery_required`、`bootstrap_required`）を
**`[VM deploy] production baseline alert`** として1件に dedup して通知する。
tracked drift の形（`drift_detected=1`）は tracked drift alert が扱うため二重通知
しない。`configured` へ戻ると自動 close する。本文は固定 status enum・counter・
commit SHA のみで、path・diff・bytes・raw exception を含めない。

## CPU profiling

CPU 消費・wake-up・spawn 経路の短時間 baseline は diagnostics とは別の read-only
profiler で取る。通常 `diagnostics` は保存済みprofileのfreshnessを示すだけ。
owner-only `cpu_profile / production / main` workflow dispatch は固定条件のone-shot計測を
実行し、freshなsanitized projectionを返す。契約と実行方法は [cpu-profiling.md](cpu-profiling.md)（#970）。

NetHack tiles の `nethack_tiles.json` はruntime固有のprivate ownership manifestである。
diagnostics は active runtime と manifest のgeneration/ownership一致、固定status/mode/reason、
更新からの経過秒、cleanup完了だけを投影する。PID、argv、profile path、例外本文は公開しない。

## ホスト指標リング（#2578）

ゲスト OS が無応答になると diagnostics（SSH 依存）は使えず、実行時点の値しか持たない
collector では障害直前のホスト状態を復元できない（#2278）。そこで
`ops/vm_actions/host_metrics.py` が **root disk 上に固定サイズのリング**を書き、
通常の `diagnostics` はその直近 8 点を読むだけにした。

- 採取: `docich-host-metrics.timer`（user unit、毎分 `*:*:00`）→ oneshot service →
  `host_metrics.py` が 1 サンプル追記。保存先は
  `~/.local/state/docich/host-metrics/ring.jsonl`（0600・dir 0700）で、runtime の
  `state_dir` や tmpfs には置かない。
- 上限: 最大 240 点 / 256 KiB / 1 行 4096 B。超過時は最新 200 行へ temp+`os.replace` で
  圧縮する。書き込みは 1 サンプル 1 回の `O_APPEND`。
- 記録するのは load / meminfo 6 項目 / PSI some・full avg10 / root device の
  diskstats 累積 / uptime / boot_id 先頭 / 固定 6 unit の状態ビットだけ。
  secret・環境変数・argv・path・ログ本文は記録しない。
- 投影は `status`（`ok` / `absent` / `unreadable` / `invalid` / `stale`）、
  `spans_reboot`、`boots`、`current_boot`、`unit_order`、`points` /
  `points_available`、`oldest_age_sec` / `newest_age_sec`、直近 8 点と
  boot 境界点の数値 field。
  `cpu_busy_pct` と disk 差分は同一 boot の連続 2 点から計算し、boot をまたぐ先頭点は
  `null` にする（起動で累積値がリセットされるため）。
- 出力は最新 8 点 + 直前 boot の最終点（最大 2 boot 分）で 8 KiB 未満。再起動後に窓が
  埋まっても障害直前の点を隠さない。縮小は hard ceiling に触れた時だけ古い点から
  1 点ずつ（最新点と boot 境界を残す）。soft target（36 KiB）では縮めない
  （production envelope はもともと soft target を超えており、soft で縮めても届かない
  うえ既存 section を小さな超過で落とすため）。hard ceiling でも収まらない時だけ
  `_HARD_DROP_ORDER` の**最後**に落とす。#2578 の事後調査証拠そのもの
  なので、他の optional detail より優先して残す。whole-section drop が必要な極端な
  envelope でも、omission marker には fixed enum/count だけの sampler runtime と最新 1 点を
  残す（systemd/journal の本文や path は残さない）。これにより section drop と sampler 停止を
  区別できる。既存キーの形・意味は変えない。
- 導入は deploy hook `ops/vm_actions/ensure_host_metrics_timer.sh` のみ
  （手動 `systemctl`・SSH コピーを正規経路にしない）。
- 詳細・受入の確認手順・戻し方は [host-metrics-ring.md](host-metrics-ring.md)。

## Runtime 変更 checklist

通常コーナーの共通BGMは、独立した `corner_bgm` 要約で確認する。
対象 unit は `DOCICH_BGM_OWNER`、未設定時は単一 active unit、どちらも無ければ legacy default で
`soren-bgm.service` / `docich-bgm.service` の正しい方へ解決し、固定 enum の `unit` と
`ownership`（`single_active` / `none_active` / `split_brain` / `unknown`）を投影する。
両 unit が active の split-brain は異常として `ownership=split_brain` と WARN trigger
`corner_bgm_split_brain` にし、owner 未設定なら unit 解決も fail-closed の `unresolved` にする。
解決した unit の状態、workerの30秒heartbeatと MainPIDの一致、開始判定の固定reason、所有ffplayの
生存・終了コード・終了回数、専用Pulse識別子と親子関係で確認したstreamの
mute/corked/音量/`soren_null`への接続を投影する。古いworkerのsnapshotは `stale` とし、
その判定を現在の状態に流用しない。一般の `pulse_sink_inputs.streams` が出力予算で
省略されてもこの要約は保持する。`running` や `mute=false` は信号・配信音声の確認を意味しない。
読み取り不能は不明として扱い、raw環境変数・argv・音源パス・playerのstderrは出力しない。
`DOCICH_BGM_OWNER` の値そのものではなく、解決結果の固定 unit 名だけを出力する。

worker / queue / model / provider / fallback / runtime component を変えたら：

- [ ] runtime registry / manifest（`runtime_registry.py`）
- [ ] worker health 契約（pid file・pause・pattern）
- [ ] queue registry（lane・owner 形式・stale 閾値）
- [ ] structured telemetry（`ai_stats` event・return code）
- [ ] diagnostics coverage（collector＋回帰テスト）
- [ ] regression tests（正常・停止・stale・重複・未登録・malformed・redact・bound）
- [ ] secret-redaction（新規 field が出ていないか）
- [ ] deploy 影響（collector はデプロイ済み main から動くこと）

### News PAPER worker（N07）

docich-local の研究worker（`src/docich/trading/news_paper/worker.py`）は
`ops/vm_actions/runtime_registry.py`（soviet_now側のworker/queue lane/pid規約）へは登録しない。
health/status/queue の契約は `docs/operations/news-paper-worker.md` を正本とする。

- statusは専用 `paper.sqlite3` を **`mode=ro`** で読むallowlist投影で、DB/ディレクトリを作成・変更しない。
- heartbeatは `health.json` の durable な `heartbeat_at` から age を計算し、mtimeを鮮度に使わない。
- 診断へ出すのは固定codeと投影値のみ。raw記事・prompt・モデル出力・URL・秘密を出さない。
- VM配備時のhealth/queue/diagnostics統合とOS隔離の実測は N09 で審査する（未統合をruntime readyと
  呼ばない）。

## Twitch OAuth status observation

`twitch_oauth` は固定の `state_dir/twitch_oauth/status.json` だけを最大4096 bytesで読み、
`present/readable`、固定enumの `status/action`、UTC日時の `checked_at/expires_at`、
有界な `age_sec`、`checked_at_future`、既知scopeだけの `missing_scopes` と
`missing_scopes_known` を返す。未知・不正なscope一覧は空配列かつknown=falseであり、
scope不足なしの証明にはしない。親・末端symlink、非regular、複数hardlink、他者書込可能な
state directory/file、読取中のfile差替え・変更は拒否する。

これは記録時点の観測であり、現在のトークン有効性や実失効を判定しない。エラー時のproducerは
expiryを保持しないため、nullを失効と解釈しない。未来のchecked_atはage=null・future=true、
不正日時はnullとする。古い記録を新しい正常状態へ読み替えない。
login、token、secret、認可URL、任意文字列・pathは出力しない。OAuth moduleの操作や外部API、
認証ファイル、unit照会・設定、通知、全体severityは変更しない。#2636のdiagnostics投影のみで、
owner通知・連続一時障害の実失効判定・本番受入は別途残る。出力は1KiB未満、既存の56KiB
hard ceilingを維持する。`twitch_oauth` / `kick_oauth` / `tracked_drift` は
`vm-storage-monitor.yml` がアラートIssueの起票・クローズに使うため `_HARD_KEEP` とし、
hard ceilingでも省略しない（#8440/#8441）。監視側は `output_omitted` とOAuthの `unknown` を
「未観測」として扱い、アラートを新しく開かず、既存のアラートも閉じない。

## OpenCode retention health

`opencode_retention` は固定stateの `attempt` / `default` / `worker` と専用timerのactive/enabledを返す。
statusは `running/completed/gate_timeout/disabled/deferred/failed`、reason/stageは固定enum、前後bytes・page数・削除件数・日時だけを許可する。
最新attemptが失敗/延期/ロック待機切れ、3時間超stale、timer停止ならWARN。古いDB単位のcompletedを最新attemptの成功とみなさない。
WARNは `severity_trigger_opencode_retention_attempt_unreadable` / `severity_trigger_opencode_retention_attempt_stale` / `severity_trigger_opencode_retention_attempt_unhealthy_status` / `severity_trigger_opencode_retention_timer_inactive` のbooleanとして公開summaryへ投影し、top-levelだけの無属名WARNを残さない。
秘密・prompt・DB行の内容・例外本文は出力しない。DBファイルサイズと実際のroot空き容量は別に実測する。

`docich-opencode-retention.timer` はゲームから独立した1時間毎のoneshot maintenanceで、supervisor worker / AI queueは追加しない。
直近1日のOpenCode実行履歴を残す（認証・ゲーム結果・戦略履歴は別管理）。3日分で5GB級に再増加したため、#1337の回復後も1日保持を定期適用する。
既存のdefault DB retention opt-outは維持する。timerはcanonical deployだけで導入し、ゲーム・配信・共通音声を再起動しない。
status 75は未実行/延期であり、serviceの異常終了ループを避けてもdiagnosticsで成功には変換しない。

回収は1GiBの空きを確保し、gate→SQLite EXCLUSIVE→transactional prune→checkpoint→private VACUUM INTO→transactional backup→checkpointを使う。
各段の見込み容量と途中の空きを判定する。コピーのサイズを実測してから書き戻しを予算化する。ライブDB/WALをrename/unlinkしない。
デプロイepoch=3の1回回収後はtimerが継続担当する。回収が失敗/延期ならcanonical runも非成功になり、`diagnostics`で段階・理由と容量を確認する。

OpenCodeの `compact_storage` は `disk` / `memory` を区別する。圧縮コピーにtmpfsを利用した場合も、root空き1GiB・利用可能RAM4GiB（cgroup制限込み）を予約する。`insufficient_memory` / `memory_unknown` は成功ではなく延期で、次回の定期実行へ持ち越す。

### 半熟英雄の停滞終了checkpoint

`retro_corner.saved_checkpoint`は、cornerのruntime/generation/leaseと一致した固定保存境界を
`save_status=waiting/failed/saved_receipt/unverified`へ投影する。ファイル存在・サイズ・保存時の
metadataとの一致は別フィールドで示す。`saved_receipt`だけでは現ファイルのSHA再検証や復元成功を
証明しない。ゲーム終了を許可するadapter側はpause・実ファイルSHAを再検証する。
診断は保存ゲームの内容を読まず、checkpoint名を入力パスとして使用せず、ファイル名・パス・
SHA・request/lease/runtime識別子・自由文を出力しない。worker/queue/manifestは追加しない。

`hanjuku_resume` は固定保存再開のmetadataだけを報告します。`prepared` は未公開snapshotのみ、`queued` は標準manual queueに対応する予約、`claimed` は同候補への移行途中、`verified_receipt` は同active runtimeのcore roundtrip/native章/PLAYING検査を記録したreceiptです。公開直後に中断してprivate receiptが`prepared`のままでも、同IDの実manual queueがあれば`queued`を報告します。現在の保存の完全性やライブ画面の進行は別確認です。identity不一致・欠落はunavailable/unverifiedで、保存データ・ROM・source path・SHA・request/lease識別子・自由本文は出力しません。停止済みruntimeのreceiptを現在進行中として表示しません。


半熟の投影採用は `HANJUKU_PROJECTION_RECOVERY` に登録する既存game windowに属するguard paneです。共有19worker表やAI queueを増やしません。`hanjuku_projection_recovery` は同active identityのreceiptとguard/playerのkernel起動時刻を照合し、固定status・presence・identity一致・生存booleanだけを返します。PID・argv・native source・runtime/lease識別子・自由文は出力しません。`healthy` はready receiptとlive process birth/投影stateの一致であり、公開映像・音声の視聴証明ではありません。別epoch・欠落・symlink・PID再利用・state不同はunavailable/unverifiedです。

### 半熟英雄 スピードランチャレンジ RTA 記録（hanjuku_speedrun）

`hanjuku_speedrun` は `run-soren-live/speedrun/hanjuku-speedrun/` にある
speedrun RTA の保存記録を、読み取り専用で固定語彙へ投影する。collector は
`docich.hanjuku_speedrun.rta.*` を import せず、timer / records / attempts.jsonl /
attempts 配下の manifest と archive_state、直近2試走の segments.json だけを bounded に読む。repair、
quarantine、書き込み、mkdir、lock 取得、archive.lock / attempts.jsonl.lock の probe は
行わない。runtime_id・attempt_id・ファイル名・パス・`reason`・`bot_version`・
`chart_edition`・その他の自由文は出力しない。

トップレベルの `status` は `ok` / `absent` / `unavailable`。`absent` はデータ
ディレクトリ未作成、`unavailable` は symlink・非ディレクトリ・読み取り不能・
想定外例外である。`active` は `game_switch.json` が `phase=ready` かつ
`active.game=hanjuku-speedrun` のときだけ true で、読めなければ false である。
`active=false` では縮約形になり、`timer.status` / `timer.attempt_no` /
`archive.{pending,failed,r2_env}` / `storage.apparent_bytes` /
`quarantined_files` / `recent_segments` だけを返す。storage の走査が incomplete のときだけ
`storage.scan_incomplete=true` を出し、完走時の `scan_complete` は出さない。
どちらの形でも、null・false・0・空 dict のキーは省略し、空になった入れ子
dict 自体も省略する。ただしトップレベルの `status` と `active` だけは常に出し、
入れ子の `status` はこの例外に含めない。読む側は、欠けたキーを
null / false / 0 と解釈する（`recent_segments[].segments` の行配列は例外で、
下記のとおり null と 0 を位置ごとに保つ）。compact JSON の上限は、データディレクトリ無しで
64B、`recent_segments` を除く本体が active=falseの最悪構成で256B、active=trueの最悪構成で
1088B、`recent_segments` を含めて active=false で3200B、active=true で4000Bである。
節が4000Bを超える場合は最初に `recent_segments` を落とし、
`recent_segments_omitted=true` を出す。

`timer` の `state` は timer.json の `ok` / `absent` / `invalid` で、symlink、
64KiB超過、JSON破損、schema/game/status/runtime_id の不一致を `invalid` とする。
有効なときだけ `status`（`pending` / `running` / `finished` / `dnf`）、`env`
（`soren` / `local`）、`attempt_no`、`generation`、現在セグメントの
`current_index`（0〜12）、`splits_count`、`start_source`（`name_screen` か
その他を示す `other`）、`dnf_reason`（`game_over` / `stalled` / `stopped` か
その他を示す `other`）、`pb_eligible`、終了済みだけの `total_ms` を返す。
`runtime_matches_active` は active な runtime と timer の runtime が一致するかだけ、
`attempt_id_consistent` は attempt_id が `aNNNN-runtime_id` 形と一致するかだけを示し、
識別子そのものは出さない。

`heartbeat_age_sec` は heartbeat の経過秒（上限7日）、`heartbeat_future` は
heartbeat が60秒より先の未来にあること、`file_age_sec` は timer.json の mtime の
経過秒（負値を0にクランプし、上限7日）である。`stale` は次の3条件をすべて満たすときだけ boolean になる:
`env=soren`、`status` が `pending` / `running`、`active=true`。このとき
`heartbeat_age_sec > 30` なら true である。heartbeat が未来なら fresh/stale を
判定せず null（省略）とする。`heartbeat_age_sec` だけ古く `file_age_sec` が新しい
場合は screenshot 観測が更新されていない可能性、両方古い場合は bot の観測ループが
止まっている可能性として読み分ける。

`records` は records.json の `state`（`ok` / `absent` / `invalid`）、
`next_attempt_no`、`pb_total_ms`、`sum_of_best_ms`、復旧再構築フラグ `rebuilt`
だけを返す。`history` は attempts.jsonl の `state`（`ok` / `absent` / `damaged` /
`oversize` / `invalid`）、読めた dict 行数 `rows`（上限2000）、ファイルサイズ
`bytes` を返す。store と同じく最新2000行を保持し、改行を含めて16KiBを超える行や
壊れた行があれば `damaged` とするが、collector は修復せず、読めた行だけを archive
集計に使う。4MiB超過では `oversize` で内容を読まない。

`archive.pending` / `archived` / `failed` は
`python3 -m docich.hanjuku_speedrun.rta.archive status` と同じ定義である。
finished/dnf のうち archived かつ spool にファイルが無いものを `archived`、それ以外を
`pending`、archive_state に `last_error` があるものを `failed` と数える。
`backoff_active` は `next_retry_at_ms` が未来の件数、`dropped_for_cap` は cap で
落とされた件数の合計（上限10^9）である。`last_errors` は固定エラーコードと
`http_[1-5][0-9][0-9]` だけを件数の多い順に最大4種出し、残りと未知・自由文は
`other` に合算する。現行 `archive.py` は多くの SigV4 エラーを
`put_failed` / `head_failed` に包むため、`last_errors` に直接現れるのは主に
`put_failed` / `head_failed` や endpoint 系コードである。`attempt_dirs` は走査した
有効な attempt ディレクトリ数（上限256）、`attempt_dirs_truncated` は上限に達したことである。lock 状態は出さない。
この CLI は r2.env を読み、archive.lock を取得しうるため、診断の代わりに本番で
実行してはいけない。collector は manifest を 4MiB ではなく 256KiB で打ち切るため、
履歴行も無い孤児 attempt が巨大な manifest を持つ場合だけ、CLIでは archived と
読めるものを pending 側に数える差がありうる。また `attempts/` や `attempts/<id>` が
symlink の場合も collector はリンク先を辿らないため、symlink を含む異常配置では CLI と
件数が異なりうる。

`r2_env` は `<home>/.config/docich/r2.env` の `lstat` だけから、
`absent` / `present` / `insecure_mode` / `not_regular` / `unreadable` を返す。
collector はこのファイルを open しない。存在と権限が正しくても認証情報や endpoint の
正しさは保証しない。設定不正は最初の upload 失敗後に `last_errors` の固定コードとして
現れる。

`storage` はデータディレクトリ全体（attempt spool を含む）について、走査完了の
`scan_complete`、エントリ数 `files`、見掛けバイト `apparent_bytes`、割当バイト
`allocated_bytes`、symlink エントリ数 `symlink_entries` を返す。symlink は辿らず、
走査は有界である。`quarantined_files` はデータディレクトリ直下の regular fileで、
名前に `.corrupt-` を含むものの件数だけを返し、名前は出さない。

`recent_segments` は、attempts.jsonl で `finished` / `dnf` の試走を新しい順に最大2件
並べる（該当が無ければキー自体を省略する）。各要素は次の値だけを持つ。

- `state`: `ok` / `absent`（segments.json が無い。未生成かローカル保持の対象外）/
  `invalid`（symlink・非通常ファイル・空・256KiB超過・JSON破損・schema/game/
  attempt_id の不一致・`segments` が配列でない）。`ok` 以外は `attempt_no` と
  `result` だけを併せて返す。
- `attempt_no` / `result`（`finished` / `dnf`）: attempts.jsonl の行から。
- `total_ms`: segments.json から。
- `measurement`: ログ実測の可否 `ok` / `absent` / `dropped` / `local_clock` /
  `read_error` / `budget`。`llm`: `ok` / `rotated` / `absent` / `deferred`。
  どちらも未知の文字列は `other` とし、フィールドが無い（実測追加前の
  segments.json）ときは省略する。
- `segments`: 区間ごとの配列の配列。列は順に
  `[index, end_index, segment_ms, battles, sorties, sortie_failures, hold_ms,
  stall_ms, llm_wait_ms, observations]`。`index` / `end_index` は0〜11、他は
  0〜10^10の整数で、欠損・型違い・範囲外は null。null は未計測、0 は実測値0である
  （`observations` だけは trace が無くても writer が0を書くため、0 は観測なしも含む）。
  区間が無ければ省略する。最大12区間で、超過分を捨てた場合は `truncated=true`。
  確定した split の区間だけが並ぶ。

segments.json はパスの全階層を nofollow で開いて256KiBまで読む。attempt_id は
ファイルの特定と照合にだけ使う。`phase_ms`・`months`・`verdict`・`source`・
`bot_versions` などの自由文を含みうる値は出さない。

この節は severity の計算を変えない。`hanjuku_tactical.reason=record_not_ready` は
speedrun active 時にも従来どおり返るが、これは壊れではなく tactical 節が
`hanjuku-hero` 専用のためである。`game_switch.active_game` と併せて読み、
speedrun の記録はこの `hanjuku_speedrun` 節で見る。


### 半熟英雄の予想が所有する round の停滞分類

`hanjuku_predictions` に `ownership` を足す（round を所有している＝`round` が在り state が読める場合だけ）。
`hanjuku_predictions` は外部記録が検証を通らなくなると round の所有を維持したまま
`error=invalid_state` で固定300秒の retry を回すため、「どの記録が決定的か」と
「次の poll が retry backoff（約300秒）か通常 poll（約30秒）か」を固定 enum /
boolean / 有界整数だけで示す。出すのは `retry_delay_seconds`（0〜86400に clamp）、
`blocker`（`runtime-identity-invalid` / `runtime-missing` / `run-record-missing` /
`run-record-unreadable` / `run-record-identity-mismatch` / `terminal-evidence-malformed` /
`result-record-unreadable` / `result-record-mismatch` / `progress-record-unreadable`、
決定的な記録が無ければ null）、`runtime_present` / `run_record_present` /
`run_record_readable` / `result_record_present` / `progress_record_present`、
`terminal_reason`（`game_over` / `screen_stalled` / `input_stalled` のみ）。

読み取りは runtime 配下の `hanjuku_run.json` / `hanjuku_prediction_result.json` /
`hanjuku_progress.json` の3つだけで、各16KiB上限・regular file・symlink拒否・
`runtime_id` は `..` と区切り文字を拒否する。`runtime_id`・lease・frame SHA・
記録の本文・視聴者名は出力しない。これは検証ロジックの再実装ではなく、
決定的な記録の所在を示す有界な分類であり、修正の要否は実測と
`docs/features/yosou-oh-corner.md` の記録契約に従って判断する。

### 半熟英雄の予想 tick の連続失敗（#2216）

`hanjuku_predictions` に `health` を足す（`hanjuku_predictions_health.json` が在る場合だけ）。
ledger 自体を `_load` が拒否すると tick は ledger を書き換えられないため、連続失敗は
別の有界記録に残す。出すのは `present` / `readable` と、`consecutive_errors`
（0〜1000000。error mode の tick で +1、error 以外の tick で 0）、
`last_error`（`error` と同じ固定語彙、無ければ null）、`last_ok_at`
（最後に error 以外で tick が完了した時刻、無ければ null）だけ。
health の読み書き失敗は予想の結果・ledger・API 呼び出しを変えない。
health 記録は regular file・symlink拒否・16KiB上限で読み、記録の本文や
任意文字列は投影しない。

### 共有PIDの保存済み診断比較（#2444）

対象はSorenの固定 `tmp/state/direct_stream/status.json` の `pid` / `ffmpeg_pid` と
`tmp/state/audio_worker.pid` です。全process走査やargv部分一致は行いません。
所有者・生存start ticks・実行ファイル・固定script・親PIDを確認します。
通常のencoderはdirect-stream runnerの子であるnative FFmpegを記録します。
共通encoder経由では `ffmpeg_pid` はadapterなので、固定
`run/twica-common/pipeline.json` のschema・adapter PID・boot/start ticks・ready・
3秒未満のmonotonic heartbeatを照合し、runner → adapter → guardian → native FFmpeg
の親子関係を確認します。`encoder` は実際のnative PID、`shared_stream` はrunnerと
存在するadapter/guardianを含みます。argvやpathは診断結果に出しません。
source・heartbeatで指すencoder・各processの同一性を再確認します。
boot UUIDも取得前後で一致を要求します。読み取り失敗・停止・PID再利用・symlink・
取得中の切替はpartialです。PulseAudio daemonだけの存続をaudio worker維持と扱いません。

`ops/local/compare_shared_runtime_pids.py` はproductionへ接続せず、正規diagnosticsで
保存したbefore/after JSONだけを比較します。`shared_runtime_pids` のschema 2、同じboot UUID、
必須3役割の非空集合、PIDとstart ticks（ある場合はstarted_atも）の一致が必要です。
役割や配列の順序には依存しません。欠落・旧schema・部分取得・不正な数値・重複PID・
count/entries/pidsの不整合は、両側が同じでも成功になりません。

1. 個別に実行権限を確認したadopt/recoverの直前に正規VM operationsのread-only
   `diagnostics` を取得し、sanitized JSONを `before.json` に保存します。
2. 対象と権限を確認した既存operatorでadopt/recoverを実行します。この比較CLIは
   operatorの実行や実failed窓の作成、restart/kill/cleanupを行いません。
3. 直後の同じ正規diagnosticsを `after.json` に保存し、次を実行します。

```sh
python3 ops/local/compare_shared_runtime_pids.py --before before.json --after after.json
```

両ファイルは診断全体、`status=diagnosed` のgateway envelope、または対象sectionを渡せます。
1 MiB上限で読み、結果は固定reason・不一致役割・matchだけです。exit 0だけが一致、
非0は受入不成立です。元run/attempt/SHAとbefore/after、固定結果を関連付けて保存してください。
ActionsのmaskでJSONやPIDが欠落した場合も、不明値を補って成功扱いしないでください。
PID一致だけで公開映像・音声・ユーザー休止維持を証明したことにはせず、それぞれの
受入証拠を別に残します。実failed窓での自然な受入証拠がなければIssueは未完了です。

半熟の補充要約 `hanjuku_tactical.refill.roster` は、募集の `roster.fresh` と同じraw/completed-survey選択契約を、collector内で
構造検証した名簿の確認状態です（botモジュールの追加importなし）。型を含むscope照合と
契約比較テストを行います。`unavailable` は有効な現在名簿なし、
`partial` は全件確認未完、`complete_no_pending` は全件確認済み・在籍確認待ちなし、
`complete_all_seen` は全件確認済み・待ち対象が全て名簿に存在、`complete_missing` は
全件確認済みでも待ち対象の一部が名簿に存在しない状態です。将軍名・人数・理由本文は
公開せず、不正な待ち対象は `unknown` とします。この診断は待ちフラグを解除せず、
解雇や戦死を推定しません。出力予算による圧縮時も再検証して固定enumだけを残します。

部分取得（scan_complete=false）時だけ、shared_runtime_pids.failure_stage に固定の検証段階名を出します。例は producer_sources、stream_process、audio_process、encoder_process、pipeline_receipt、native_encoder_process、guardian_process、source_recheck、identity_recheck です。例外本文・argv・ファイルパスは出しません。失敗段階は原因の断定やプロセス停止の証明ではなく、追加調査箇所の手掛かりです。成功時のschema 2と比較契約は不変で、部分取得同士を一致と扱いません。

固定producer記録の取得で拒否した場合は、`failure_source`（stream/audio/identities/unknown）と
`failure_reason`（既存の安全検査拒否理由、missing/permission_denied/io_error/changed/oversized/invalid_json/not_running/invalid_pid/unknown）も返します。
記録本文・path・例外本文は出さず、安全検査の条件も変更しません。再読取時の拒否は
`failure_stage=source_recheck`を維持します。成功時はこれらのfailure欄を追加しません。

## 固定カテゴリ別 storage breakdown（#866 / #868、#2583 で version 2）

`storage_breakdown` は production の空き減少を固定カテゴリへ帰属させる read-only 集計です。
カテゴリは設計上重複するため合算してはならない。scan は bounded（`max_entries_per_tree`）、
symlink は追従せず、一部だけ取得できた場合は `scan_complete=false` を明示します。
path・ファイル名・内容・権限情報は出力しません。

hard ceiling の whole-section 縮退では、`storage_breakdown` を opaque な omission にせず、
headroom compaction と同じ固定shape圧縮を適用した valid な versioned breakdown へ置き換えます。
この縮退形には `detail_omitted=hard_ceiling` を付け、カテゴリ別の `scan_complete` / bytes / count と
`/tmp` の固定shape集計を優先して残します。長い histogram は byte 上位3件へ絞り、scan 完了flagと上位行の年代・容量集計を落としません。host metrics は従来どおり drop order の最後です。

- version 1（#868）: opencode の default/worker DB family と合計ツリー、`soren_logs`、`soren_tmp`、
  `say_queue`、`browser_profile`、`strategy_archive`（plain/compressed 形式別）、`docich_git`、
  `soren_live_git`、`soren_persist_git`、`voicevox_root`、`voicevox_archive`。
- version 2（#2583）: version 1 では帰属できなかった減少分を固定 root で分解します。
  `gateway_state`（gateway の state tree = bundles と preview release）、
  `alt_checkout_tmp_sync`（/tmp/opencode/docich-sync）、`alt_checkout_soren_src`（~/soren-src）、
  `system_journal`（/var/log/journal）、`system_log`（/var/log。journal を内包し重複を許容）、
  `swapfile`、`sys_tmp`（/tmp）、`docich_git_objects` と `docich_git_objects_pack`
  （production .git の repack churn と保持履歴を区別する subcategory）、
  `docich_run_soren_live_profiles`（#6092: `run-soren-live/runtimes/g*/`
  の `browser-profile` / `*-browser-profile` cache だけを数える。証拠の
  `hanjuku_frames` や他 artifact は含めない。optional key だが top-level
  category なので、collector が出した場合は `scan_complete=false` を共通の
  incomplete に反映する）。
- version 1 の payload（旧 collector）では version 2 の key を生成しないため、
  deploy 過渡期に breakdown が不完全扱いになることはありません。未知の version は unavailable です。
- `/var/lib/docker` は意図的に対象外です: collector の uid が traverse できず、恒久的に
  unreadable な root は共通の incomplete フラグを永久に立てるため bytes の帰属になりません。
  `/tmp` の一時 `.so` family は既存の tmp shared objects 投影が担当します。

### `/tmp` fixed shape 分解（#6851）

`sys_tmp_top_level` には、従来の top-level `git_worktree` / `by_extension` / `other` に加えて、
recursive な `fixed_shapes` と allocated bytes 降順の `fixed_shape_order` が含まれます。
fixed shape は `devin_overflow`、`evaluation_artifact`、`test_artifact`、`reproducible_env`、
`pytest_run`、`git_worktree`、`worktree_rescue`、`agent_ops_file`、`agent_log_file`、
`runtime_probe_file`、`runtime_probe_dir`、`agent_ops_dir`、`cache_file`、
`cache_dir`、`visual_eval_evidence`、`runtime_evidence_file`、`runtime_evidence_dir`、
`agent_workspace_dir`、`other_dir`、`other_file`、`symlink` の closed vocabulary だけです。
実際の path・ファイル名は出力しません。`agent_ops_file` / `agent_ops_dir` は issue/PR/scan/workflow 系の
固定 prefix、`agent_log_file` は remote/vmops/workflow watch の固定 log prefix、
`runtime_probe_file` / `runtime_probe_dir` は docich probe の固定 file名・directory名だけを意味し、
分類は観測専用で削除 allowlist ではありません。`evaluation_artifact` には offline evaluation の
固定 output prefix（lossless gzip 後の `.gz` を含む）が入り、`cache_file` / `cache_dir` は再生成可能な
固定 cache shape、`visual_eval_evidence` と `runtime_evidence_*` は証拠 artifact、
`agent_workspace_dir` は agent の固定 experiment workspace です。

この分解は `sys_tmp` 本体と同じ 1 回の bounded scan で集計し、top-level entry を先に shape へ
帰属させてから descendants を数えます。`scan_complete=false` のときの count/bytes は
証明できた範囲の lower bound であり、回収量や完全な残量として読んではいけません。
headroom compaction では大きい順に最大 5 件 + `other_shapes` 集計へ畳まれます。
`other_shapes.shape_breakdown` には畳まれた側の nonempty fixed shape が最大 5 件、
closed vocabulary の shape 名と count/allocated bytes だけで残り、`breakdown_omitted_shapes`
はその先に残った nonempty shape 数です。実際の path・ファイル名はここにも出しません。
`summarize_storage.py` は alert context が膨らまないよう、大きい順に最大 5 件だけを
`sys_tmp_shape<N>` / `_bytes` / `_count` として投影します。畳まれた側の
`shape_breakdown` はさらに最大 3 件だけを `sys_tmp_other_shape<N>` / `_bytes` / `_count`
として投影し、投影されなかった nonempty shape 数を `sys_tmp_other_shape_omitted` に入れます。
compaction 前の診断でも、top 5 に入らなかった nonempty fixed shape を同じ上限で投影します。

unknown tree の `feature|tree容量bucket|tree年代bucket` histogram では、tree年代だけを
`1d_7d` へ粗く畳まず `1d_2d` / `2d_3d` / … / `6d_7d` へ分解します。これは特定日の
batch生成と継続生成を切り分けるための固定bucketであり、exact timestamp・path・名前は出しません。
1時間未満・1日未満・7日以降の外側は従来どおりの粗いbucketです。

`root_census` は recursive scan が上限に達しても root child を別途 bounded に数え、
`other_dir` / `other_file` だけを固定の structural feature（文字種・suffix形状・拡張子族）へ
分けます。`other_dir` では feature ごとの count に加え、同じ bounded tree scan で得た
allocated bytes の feature 合計と incomplete tree 数を返します。per-entry の byte total、
path、ファイル名、prefix は出しません。tree scanが途中で切れた場合の bytes は観測できた
範囲の lower bound で、incomplete count と一緒に読みます。feature 合計は tree ごとの
測定を足す帰属指標なので、hardlinkが複数treeへまたがる場合は重複しえます。alert context では count順の
feature に加えて、byte順の上位 feature も `sys_tmp_root_other_dir_feature_bytes<N>` /
`_bytes` / `_count` / `_incomplete` として最大3件だけ投影します。

同じ bounded tree scan は、unknown tree 内の regular file だけを固定 content category
（`media` / `archive` / `json_like` / `log_like` / `text_like` / `script` /
`no_extension` / `hidden` / `other_extension`）へ集計し、root name feature との
`feature|category` histogram として返します。ファイル名や tree 識別子は出しません。
1つのtree内では hardlinkされた同じinodeを1回だけ数え、incomplete tree由来の行は
観測できた範囲の lower bound として `incomplete_trees` を伴います。diagnostics では
byte順上位3件のcontent rowにだけ、固定allocated-size bucket分布と、`json_like`では
exact extension（`json` / `jsonl` / `ndjson`）の固定分布を保持します。これらも同じ
lower boundです。alert context ではbyte順の上位最大3件だけを
`sys_tmp_root_other_dir_tree_content_tuple<N>` / `_files` / `_bytes` / `_trees` /
`_incomplete_trees` として投影し、上位1件についてだけ `_size_<bucket>_files` /
`_size_<bucket>_bytes` と、`json_like`なら `_ext_<json|jsonl|ndjson>_files` /
`_ext_<json|jsonl|ndjson>_bytes` を投影します。

`other_dir` の名前が random tail を持つ場合、同じ tree scan では tail の固定生成元 family shape
（Node `mkdtemp` 様の6文字英数字 `node_mkdtemp_6`、Python `tempfile` 様の8文字小文字英数字/underscore
`python_tempfile_8`、その他のtail `other_tail`、random tailなし `no_random_tail`）ごとの
tree数・allocated bytes・`json_like` file数/bytes・incomplete tree数も aggregate します。
これは tempdir API の形状に過ぎず、生成元の証明ではありません。小文字 alphabet だけの末尾は普通の hyphen/underscore 名と区別できないため `other_tail` に残します。alert context ではbyte順の上位最大3件だけを
`sys_tmp_tail_feature<N>` / `_trees` / `_bytes` / `_json_files` / `_json_bytes` / `_incomplete`
として投影し、prefix・suffix・pathは出しません。byte順1位のfamilyについてだけ、root entry mtimeを
fixed tree-age bucketへ分けた `_age_<bucket>_trees` / `_age_<bucket>_bytes` も出します。これは
生成時刻そのものではなく、root mtimeの粗い分布です。同じ row には exact `.json` regular fileだけを
tree root直接 `root`、第一階層の直下 `depth1`、それより深い `deeper` の固定depthに分けた
`_exact_json_<depth>_files` / `_exact_json_<depth>_bytes` も出します。file bodyやfile名は読まず、
incomplete treeではこれらも観測できた範囲のlower boundです。root直下の exact `.json` については、file名そのものではなくstemの固定shape
（reviewed artifact token由来の `token_tsuitate` / `token_eval` / `token_checkpoint` /
game・corner・match語彙の `token_*`、または
`uuid_like` / `timestamped` / `decimal` / `hex` / `random_tail` / `snake_words` / `kebab_words` /
`single_token` / `separated_mixed` / `other`）だけをtail familyとクロス集計し、byte順上位最大5件を
`sys_tmp_root_json_name<N>` / `_files` / `_bytes` / `_trees` / `_incomplete` として投影します。
このshapeも生成元の証明ではなく、衝突しうる lexical 分類です。

`python_tempfile_8` family については、tree pathを保持せず `/proc` の cmdline/cwd/fd参照だけを走査し、
live processがrootを参照しているかを fixed count/bytes で集計します。対象processはdiagnostics実行者と
同じuidに限定した `same_user` scopeで、他uidのcmdlineまで読むことはしません。tail family rowには
root entryがdiagnostics実行者と同じuidの `_same_user_trees` / `_same_user_bytes` も出し、
参照scanの対象外だった可能性を固定countで切り分けます。alert context では
`sys_tmp_tail_reference<N>` / `_scope` / `_complete` / `_trees` / `_bytes` / `_referenced_trees` /
`_referenced_bytes` / `_unreferenced_trees` だけを出し、pid・argv・path・fd対象は出しません。
正の参照はlive processとの関連を示しますが、0件は writer終了の証明ではありません
（writerはrootをopenし続けず、argvにもpathを残さないため）。scan不能時は `_complete=0` で
lower boundであることを明示し、storage本体の `scan_complete` とは分離します。`_complete=0` のときだけ、
走査したprocess数・same/foreign内訳・stat/cmdline/cwd/fd error数・fd走査数・fd cap到達flagを
`_scan_*` の固定数値で出し、incompleteの原因类别を切り分けます。process名やerror本文は出しません。

さらに unknown tree が temporary HOME または XDG data root として使われた場合に現れる固定 OpenCode layout
（`<tree>/.local/share/opencode/storage/session_diff` は `home_xdg`、`<tree>/opencode/storage/session_diff` は
`xdg_root`、`<tree>/home/.local/share/opencode/storage/session_diff` は `nested_home_xdg`、
`<tree>/home/opencode/storage/session_diff` は `nested_xdg_root`）だけを structural fingerprint として数えます。symlinked layout component はたどらず、
session filenameやfile bodyは読みません。direct regular fileの allocated bytesと、そのうち exact `.json` の
file数/bytesだけを fixed layout ごとに aggregate し、alert context ではbyte順の上位最大4件だけを
`sys_tmp_opencode_layout<N>` / `_trees` / `_bytes` / `_json_files` / `_json_bytes` / `_incomplete`
として投影します。これは OpenCode 系一時homeの存在証拠であって、呼び出し元cornerやmodelの証明ではありません。

加えて同じ tree scan は、unknown tree の第一階層だけを固定 structural signature
（docich export らしい `ops`+`src`+`scripts`+`tests` は `docich_export`、soviet tree らしい
`strategy.py`+`eloop_lib.sh` は `soviet_tree`、browser profile らしい
`Default`+`Local State` は `browser_profile`、第一階層の `home` は `nested_home`、第一階層の
`.local` は `home_root`）として aggregate します。signature は排他ではなく、
symlinked child はたどらず signature にも使いません。first-level child名を raw で保持せず、
tree全体の allocated bytes・`json_like` file数/bytes・incomplete tree数だけを fixed signature ごとに
集計します。incomplete treeでは第一階層を全部読めていないことがあるため、0件や不一致は否定証拠ではなく、
1件以上は構造が似ている証拠に過ぎません。alert context ではbyte順の上位最大5件だけを
`sys_tmp_tree_signature<N>` / `_trees` / `_bytes` / `_json_files` / `_json_bytes` / `_incomplete`
として投影し、個別tree識別子やpathは出しません。

### `/tmp` reviewed artifact pre-candidates（#7108）

`sys_tmp_reclaim_precandidates` は、reviewed scanner `scan_sys_tmp_test_artifacts.py` と同じ fixed shape・所有権・idle gate を通った非 git artifact の **pre-candidate** だけを aggregate した読み取り専用指標です。scanner は collector と同じく gateway の drift-verified diagnostics input でなければならず、drift時は read-only diagnostics 自体が fail-closed で拒否されます。対象 family は `devin_overflow`、`evaluation_artifact`、`test_artifact`、`pytest_run`、`reproducible_env`、`cache_file`、`runtime_evidence_file`、`agent_log_file` の closed vocabulary だけで、candidate path・ファイル名・内容は出力しません。

保持するのは `scan_complete`、`reference_gate=required`、総 `count` / `allocated_bytes`、削除方向の `delete_count` / `delete_allocated_bytes`、gzip 方向の `compress_count` / `compress_allocated_bytes`、family ごとの count/allocated bytes だけです。diagnostics envelope の byte budget を守るため、0 の count/bytes と空 family は省略し、完全 scan で候補0件なら key 自体も省略します。key 不在は新 collector の候補0件または旧 collector を意味し、どちらでも nonzero candidate の証拠が無いものとして扱います。diagnostics は非特権 probe として全プロセスの argv/cwd/fd を証明できないため、ここでは最終 reference scan を実行しません。したがってこの件数は owner-only reclaim helper が最終確認する前の上限に近い観測値であり、実際の削除対象として確定ではありません。削除・圧縮の可否は従来どおり owner-only staged helper の参照検査・冪等 gate が正本です。

`summarize_storage.py` は key が存在する場合だけ、この aggregate を `sys_tmp_reclaim_pre_*` として alert context へ投影し、最終参照検査が未実施であることも `sys_tmp_reclaim_pre_gate=required` で示します。大きい family から最大2件だけを `sys_tmp_reclaim_pre_family<N>` / `_bytes` / `_count` で示します。投影されなかった nonempty family 数は `sys_tmp_reclaim_pre_family_omitted` に入ります。scanner 不在・scan 上限超過・usage 測定不能では `scan_complete=false` となり、共通の storage incomplete に反映されます。

### opencode session ファイルのサブパス指標（#3140）

`storage_breakdown` の version 2 には、opencode 既定データディレクトリ（`~/.local/share/opencode/`）
の固定サブパス指標が optional で含まれます。旧 collector の payload には存在せず、共通の
incomplete フラグにも影響しません。

- `opencode_default_snapshot`（`snapshot/`）、`opencode_default_storage`（`storage/`）、
  `opencode_default_tool_output`（`tool-output/`）、`opencode_default_log`（`log/`）:
  `present` / `scan_complete` / `count` / `allocated_bytes`。
  headroom compaction 適用時だけ、欠損と 0/false が同義な既定欄（`present=false`、
  `count=0`、`allocated_bytes=0`、symlink/hardlink 異常ゼロなど）は省略されることがある。
  `scan_complete` は省略しないため、完全 scan の欠損カテゴリは bytes/count 0 として
  従来どおり描画できる。`/tmp` extension histogram は上位 4 件（`SYS_TMP_EXTENSION_KEEP`） + `other_extensions` 集計へ
  畳まれる。
- `opencode_default_other`: `opencode_default_total` から上記 4 サブパスと db family を引いた残差。
  未知サブパスの検知用ですが、**減算指標のため truncate 時は数値が意味を持ちません**。
  `scan_complete=false` のときは `_complete=0` だけを描画し、`_bytes` / `_count` 行は出しません
  （欠落 = unknown。数値を出すと「未知の増加」または「回収済み」と逆誤読されるため）。
  100,000 entry の scan cap は意図的な bound で、`complete=1` への復帰は初回 apply で
  tree が縮んだ後に monitor で確認します。

### opencode session ファイル retention の status 投影（#3140）

`opencode_session_file` は、hourly retention の **file pass** が残す
`soren/tmp/state/opencode_session_file_retention.json`（mode 0600）を固定 field だけで投影します。
helper の dry-run JSON に含まれる plan（session path を含む）は転記しません。

- `present` / `readable`: status file の有無と schema 一致。
- `status`（`completed` / `failed` / `gate_timeout`）、`mode`（`dry-run` / `apply`）、
  `reason`（helper の固定理由コード。未知値は `unknown`）、`age_sec` / `stale`（3 時間）。
- `entries_planned` / `entries_confirmed` / `entries_selected` / `bytes_planned` /
  `bytes_removed` / `truncated` / `state_written` / `auto_apply` / `cutoff_seconds`。
- status file の書き込みは best-effort で、失敗しても retention unit の成否は変わりません。

### staged storage maintenance の evidence 投影（#6851）

`storage_reclaim_staged` は、reviewed staged helper が各 stage 完了時に更新する
`/tmp/docich-storage-reclaim-staged.json`（mode 0600）を固定 field だけで投影します。
この経路は root-owned installed gateway の更新を待たずに使えます。`output_enums` は
installed gateway が更新済みの環境での補助入力で、raw stdout/stderr は従来どおり公開しません。

- `status`（`ok` / `missing` / `unreadable` / `invalid`）、`present` / `readable`、
  `apply`、`completed_at`、`age_sec`、`stale`（24時間）、公開 workflow run を示す固定数値形式の `run`。
- `stages` は固定 stage 名だけを key に持ち、各値は `result`（`ok` / `failed`）と
  `reason`（`none` / `sudo_denied` / `command_failed` / `not_present` / `skipped`）だけです。
  未知 stage・未知 enum・schema 不正・symlink・oversize は fail-closed で `invalid` または
  `unreadable` にし、内容を転記しません。
- evidence は stage ごとに atomic に更新されるため、timeout で helper が落ちても直前まで完了した
  stage は欠けたまま観測できます（未完 stage は key がありません）。
- reclaim workflow は自分の run id/attempt と一致し、960 秒以内の evidence だけを固定 grammar で
  再検証し、最大32行を step summary へ写します。path、削除対象名、削減 bytes、コマンド出力は projection に含めません。
