# 共通配信・半熟英雄の docich 移行台帳（ADR 0006 第2〜4段階）

- 作成: 2026-11-09 / 更新: 2026-12-28（2026-12-19/20 は PR 12/14/16/18/21/22 の実測・撤去を反映。2026-12-28 は `generate_improve_overlay.sh` / `corner_notice_state.py` / `model_output_guard.py` / `overlay_machine_rows.py` / `overlay_dashboard_cards.py` / `docich_corner_stats.py` のleaf委譲と旧fallback撤去、corner text正本の validated package import 有効化、重複overlay corner bridge撤去、`soren_overlay_render.py` / `broadcast_event_overlay.py` / broadcast state runtime fallback撤去、`generate_soren_overlay.sh` / `overlay_soren_render_entry.py` のworker/entrypoint委譲、`codex_work_indicator.sh` / `generate_status_overlay.sh` / `generate_show_status_overlay.sh` 委譲、radio archive push implementation委譲と日次live path実測、podcast移管scope評価、title day implementation委譲の台帳補正、ADR 0007 段階F/G撤去済み実態の補正、NetHack broadcast feed正本化とdead legacy builder撤去、direct overlay runtime implementationのcanonical委譲とpost-deploy probe観測、runtime process owner証拠の本番観測、goal worker implementation委譲とproduction restartを反映。それ以外の VM 実測は §2.2 の時点のまま）
- 正本: ADR 0006（リポジトリ境界）と ADR 0007（encoder の単一所有者）
- 注意（2026-12-20）: owner 決定で docich gateway の A/B deploy hold（`AB_PROTECTED_*`・共変保持・部分投影）は撤廃された。本台帳内の「A/B の co-change hold で未投影」「部分投影が drift で拒否」「`AB_INDEPENDENT_*` への登録」等の記述は当時の運用記録であり、現在は deploy が常に全範囲を投影する。実験世代の分離は soviet_now `strategy/ab_integrity.sh` の責務（soviet_now #1084）。`soren_radio_activation_scope.py` / `extract_compare_commit_shas.py` は撤廃に伴い削除済み。
- 目的: soviet_now を**ソ連ゲーム専用**にし、他ゲームの表示・配信共通基盤を docich へ移す。移行中の重複は期限付きで許容し、本番実測後に旧経路を削除する。

## 1. 最終形（soviet_now に残すもの）

soviet_now に残すのは、ソ連ゲームの盤面・ルール・戦略・ゲーム固有の入力と評価、およびそれらの公開インターフェースだけとする。

- 残す: `soren_loop.sh`、`strategy.py` / `strategy_runner.py`、`analyze_board.py`、`soviet_local.mjs` の Unity WebGL 入出力、`soren91/`（ソ連ゲーム91 本体）、ゲーム固有の観測・評価・改善ループ。
- 残さない: 半熟英雄・NetHack など他ゲームの表示と制御、配信共通の overlay service、音声・ラジオ・コメント・BGM、status 表示の renderer、旧互換の重複実装。
- game adapter は、ゲーム固有の値を docich の公開契約へ渡すだけの薄い層に限る。ゲーム名の分岐を共通コードへ持ち込まない。

## 2. スナップショット

### 2.1 コードで確認できる事実（2026-12-02、docich `e68b9c40` / soviet_now `9d12e2b8`）

| 項目 | コード上の状態 |
| --- | --- |
| docich main / soviet_now gitlink | `e68b9c40` / `9d12e2b89`（soviet_now origin HEAD と一致） |
| encoder | ADR 0007 段階 E 適用済み（2026-11-07）。段階 F（旧 `direct_stream` 撤去）・段階 G（OBS 撤去）も `soviet_now#1074` で撤去済み。`install_direct_stream_relay.sh` / `deploy/soren-rtmp/` は現行必須インフラの nginx-rtmp relay 正本として残置 |
| 第2段階 docich 側 | `src/docich/soren_corner_stats.py`（1,661 行）、`src/docich/soren_corner_text.py`（1,243 行）、`src/docich/broadcast_dashboard_cards.py`（416 行）、`src/docich/broadcast_event_overlay.py`（653 行）が存在 |
| 第2段階 soviet_now 側委譲 | `status_dashboard.py` は `lib/docich_corner_text_loader.py` 経由で validated package import した `docich.soren_corner_text` を優先読込（失敗時はローカル `render_docich_corner_stats` へ transitional fail-open）。`lib/overlay_dashboard_cards.py` は `DOCICH_ROOT/src/docich/broadcast_dashboard_cards.py` への fail-closed 委譲shimで、旧fallback実装は撤去済み（`soviet_now#1257`）。`lib/docich_broadcast_state_loader.mjs` は `DOCICH_ROOT/overlays/direct_broadcast_overlay_state.mjs` への契約検証つき fail-closed 委譲で、重複していたローカルbuilder本体は撤去済み（`soviet_now#1270`）。canonical側はNetHack行動ログfeedを `run-soren-live/nethack/action_log.txt` / `run-soren-live/current_game` から供給する（`docich#8718`）。direct overlay runtime implementationも、soviet_now `lib/direct_overlay.mjs` がcomplete versioned canonical implementationを優先するowner adapterで、standaloneでは `lib/direct_overlay_fallback.mjs` へfail-openする（`soviet_now#1274`） |
| 状態集計の所在 | `status_dashboard.py` の corner 統計は soviet_now `lib/docich_corner_stats.py` の fail-closed package-import shim 経由で canonical `docich.soren_corner_stats` が供給。shim は Soviet checkout root を `soren_root` へ注入する |
| `#826` prepass バイパス | 汎用化・既定 ON 済み（soviet_now `aec128f34`、鮮度上限 30 日化 `64fe311e1`）。`game_switch.json` の active adapter が `retroarch`/`cli` の外部ゲームコーナー中は prepass を skip |
| 台帳外の非ゲーム要素 | `deploy/podcast/`、`deploy/radio-archive/`、`deploy/title-day/`、`tools/podcast_*.{py,sh}`、`start_all.sh` の非ゲーム worker 群が残存（§3 参照） |

### 2.2 VM 実測が必要な項目（shared overlay service は 2026-12-05 01:13 JST 実測、その他は 2026-11-09 18:00 JST、再実測待ち）

「移行済み」は本番の実フレーム・state・PID のいずれかで確認できたものだけに使う（§9）。以下はコードからは判断できず、VM 実測の更新が必要。

| 項目 | 実測 | 現在の確認状況 |
| --- | --- | --- |
| encoder | `docich-stream.service` active、`DOCICH_STREAM_OWNER=docich`、backend ffmpeg | VM 再実測待ち |
| 表示テンプレート実描画 | `/home/ubuntu/docich/overlays/direct_broadcast_overlay.html` | VM 再実測待ち |
| 表示 state | `/__soren_overlay/broadcast/state` は docich の builder が応答 | VM 再実測待ち |
| direct overlay runtime implementation | soviet_now owner adapter経由でcanonical implementationを優先する構成はdeploy反映済み。deploy `52351058671` 後のfresh-process helper probeは `direct overlay implementation source: docich` を記録。`soviet_now#1278` / `docich#8766` / `docich#8767` 後の2026-12-28 20:01 runtime health monitor `52374413108` では、runtime processが記録したfixed evidenceとして `direct_overlay_runtime_source_docich=1` / age 183秒を確認 | deploy `52337405832` と post-deploy storage `52338100923` / corner health `52338100647` / stream visual probe `52338100881` success。deploy `52351058671` と post-deploy storage `52351572005` / corner health `52351572251` / stream visual probe `52351572080` success。runtime process自身がoverlay/stage install時に記録したevidenceでもcanonical選択を確認 |
| shared overlay service | 2026-12-05 01:13 JST 切替後、`docich-shared-overlay.service` が `active` / `enabled`（MainPID `3957649`、`resolved_unit=docich-shared-overlay.service`）。`/healthz` は `ready` / `browserReady` / `windowReady` / `layoutReady` / `overlayReady` すべて `true` | **移行済み**（旧実装は `soviet_now#991` で撤去済み） |
| 音声・ラジオ・コメント・BGM | `soren-runtime.service` 配下の soviet_now コード（音声・ラジオ・コメントは docich 版へ委譲） | 音声は PR 12（§6.2）、ラジオは PR 14（§6.3）、コメントは PR 16（§6.4）の委譲切替を 2026-12-19 に実測。BGM は PR 18（§6.5）の owner 切替を 2026-12-20 に実測 |
| 半熟の表示データ整形（本番経路） | `broadcast_dashboard_cards` と corner stats は canonical 委譲のみ。corner text renderer は direct `show_status` 系でも canonical 優先だが、transitional local fail-open が残る | `broadcast_dashboard_cards` は旧fallback撤去後の deploy `52201101399` と post-deploy stream visual probe `52201426005` success を確認。corner stats は旧実装撤去後の deploy `52204863551` と post-deploy stream visual probe `52205136808` success を確認。corner text正本有効化は deploy `52208910517` と post-deploy storage `52209224518` / corner health `52209224537` / stream visual probe `52209224614` success を確認。direct live pathの実使用観測は継続 |
| 現在のコーナー | `game_switch.json` phase=ready / hanjuku-hero / g1163 | VM 再実測待ち |

補足: 2026-11-09 は半熟の修正 PR が同時進行し、VM の HEAD と production checkout のブランチが短時間で動いた。作業ブランチは着手時と push 前に `origin/main` へ rebase する。

## 3. 部品別の状態

| 部品 | 現在 | 目標 | 分類 |
| --- | --- | --- | --- |
| 表示テンプレート（`overlays/direct_broadcast_overlay.html`） | docich 正典のみ。canonical behavioral contractは `docich#8721`、direct geometry/crop/OPS metrics・Soren monitor・Hanjuku gap minimap・fixed news strip・animation throttleのbrowser/static contractは `docich#8722` でcanonical側へ移設済み。soviet側template複製は `soviet_now#1271` で撤去し、旧repository templateを指すmissing overrideは `soviet_now#1272` でdocich正本へ退避する。最終gitlink `docich#8723`、deploy `52324856658` と post-deploy storage `52325543316` / corner health `52325543627` / stream visual probe `52325543523` success を確認 | 撤去済み。`lib/direct_overlay.mjs` 本体のruntime implementation移管は別設計 | **撤去済み**（template二重実装解消・deploy反映済み） |
| 表示 state builder（`lib/direct_broadcast_overlay.mjs`） | docich の builder が応答、soviet 側は legacy | soviet 側を削除 | 移行済み（第5段階で撤去） |
| dashboard cards（`broadcast_dashboard_cards.py`） | docich が正典。soviet_now `lib/overlay_dashboard_cards.py` は fail-closed 委譲shimで、旧fallback実装は撤去済み（`soviet_now#1257`、pin `20902e58f4`、docich#8653）。旧fallback撤去後の deploy `52201101399` と post-deploy stream visual probe `52201426005` success を確認 | 撤去済み | **移行済み** |
| corner stats/text（`soren_corner_stats.py` / `soren_corner_text.py`） | corner stats は docich が正典。soviet_now `lib/docich_corner_stats.py` は旧1,600行実装を撤去した package-import 委譲shimで、Soviet checkout root を `soren_root` へ注入する（`soviet_now#1258`、pin `b43191302`、docich#8656）。corner text も direct `show_status` 系で canonical `docich.soren_corner_text` を validated package import により優先利用する（`soviet_now#1259`、pin `67af25d68`、docich#8659）。deploy `52208910517` と post-deploy storage `52209224518` / corner health `52209224537` / stream visual probe `52209224614` success を確認。transitional local fail-open は残る。旧 `lib/overlay_docich_corner_bridge.py` は同じcanonical import/monkeypatchの重複となったため撤去済み（`soviet_now#1260`、pin `6708d7fa8`、docich#8661）。deploy `52211096759` と post-deploy storage `52211457723` / corner health `52211457710` / stream visual probe `52211457722` success を確認 | corner stats/textとも direct `show_status` live path を観測。corner text は production direct path観測後に local renderer を撤去 | corner statsは旧実装撤去済み・deploy反映済み。corner textはcanonical優先へ有効化済み・deploy反映済み。両方とも direct live path実測は継続、corner text local fallback撤去は未完了 |
| 小型overlay/AI leaf（`generate_improve_overlay.sh` / `corner_notice_state.py` / `model_output_guard.py` / `overlay_machine_rows.py`） | docich が正典。soviet_now 側は fail-closed 委譲shimへ置換済み（`soviet_now#1253` / `#1254` / `#1255` / `#1256`）。最終gitlink deployとpost-deploy storage/corner/stream visual monitorは成功 | 次回の実使用で個別live pathを観測 | 旧実装撤去済み・deploy反映済み（個別live path実測は継続） |
| 作業表示indicator（`codex_work_indicator.sh`） | docich が正典（`docich#8683`）。soviet_now `codex_work_indicator.sh` は fail-closed shell shimで、Soviet checkout root を `SOREN_ROOT` へ注入する（`soviet_now#1265`、pin `69ff7672`、docich#8684）。最終deploy `52239401544` と post-deploy storage `52239770177` / corner health `52239770156` / stream visual probe `52239770243` success を確認 | 次回の実使用でlive pathを観測 | 旧実装撤去済み・deploy反映済み（live path実測は継続） |
| legacy status overlay worker（`generate_status_overlay.sh`） | docich が正典（`docich#8686`）。soviet_now `generate_status_overlay.sh` は fail-closed shell shimで、Soviet checkout root を `SOREN_ROOT` へ注入する（`soviet_now#1266`、pin `f0ff381c`、docich#8687）。最終deploy `52242152519` と post-deploy storage `52242520642` / corner health `52242520672` / stream visual probe `52242520599` success を確認 | 次回の実使用でlive pathを観測 | 旧実装撤去済み・deploy反映済み（live path実測は継続） |
| ops status overlay worker（`generate_show_status_overlay.sh`） | docich が正典（`docich#8688`）。soviet_now `generate_show_status_overlay.sh` は fail-closed shell shimで、Soviet checkout root を `SOREN_ROOT` へ注入する（`soviet_now#1267`、pin `cd62c988`、docich#8692）。最終deploy `52244801419` と post-deploy storage `52245183993` / corner health `52245927366` / stream visual probe `52245184034` success を確認 | 次回の実使用でlive pathを観測 | 旧実装撤去済み・deploy反映済み（live path実測は継続） |
| 統合status overlay renderer/worker（`soren_overlay_render.py` / `generate_soren_overlay.sh` / `overlay_soren_render_entry.py`） | rendererはdocich が正典（`docich#8664`）。soviet_now `lib/soren_overlay_render.py` は fail-closed 委譲shimで、Soviet checkout root を `SOREN_ROOT` へ注入する（`soviet_now#1261`、pin `2ceda40c`、docich#8666）。worker/entrypointもdocich正本化し（`docich#8679`）、soviet_now `generate_soren_overlay.sh` は fail-closed shell shim、`lib/overlay_soren_render_entry.py` はPython delegation shim（`soviet_now#1264`、pin `16d3f6fb`、docich#8680）。最終deploy `52235883613` と post-deploy storage `52236296168` / corner health `52236296111` / stream visual probe `52236296169` success を確認 | 次回の実使用でlive pathを観測 | renderer/workerとも旧実装撤去済み・deploy反映済み（live path実測は継続） |
| event overlay renderer（`broadcast_event_overlay.py` / `generate_event_overlay.py`） | docich が正典。canonical `lib/overlay_notify.sh` のlegacy fallbackは撤去済み（`docich#8668`）。soviet_now `generate_event_overlay.py` は fail-closed 委譲shim（`soviet_now#1262`、pin `4eeb42b7`、docich#8669）。deploy `52220136555` と post-deploy storage `52220421466` / corner health `52220421449` / stream visual probe `52220421434` success を確認 | 次回の実使用でlive pathを観測 | 旧実装撤去済み・deploy反映済み（live path実測は継続） |
| direct broadcast state loader（`lib/docich_broadcast_state_loader.mjs`） | canonical legacy builder/loaderは撤去済み（`docich#8672`）。soviet_now runtimeはcanonical builderへfail-closed委譲（`soviet_now#1263`、pin `docich#8674`）。deploy `52224483016` と post-deploy storage `52224494947` / corner health `52224494889` / stream visual probe `52224494911` success を確認。NetHack行動ログfeedはcanonical側で正しいlive state pathから供給し、新規遠征だけfeedをresetする（`docich#8718`、deploy `52295151186` success）。dead化したsoviet legacy builderとbuilder固有testsは撤去済み（`soviet_now#1270`） | template/view testsはcanonicalへ移設済み。runtime implementationは下行のとおり委譲済み | runtime/legacy builder撤去済み・canonical deploy反映済み |
| direct overlay runtime implementation（`lib/direct_overlay.mjs`） | canonical implementationはdocich `overlays/direct_overlay.mjs`。runtime rootを明示env注入可能にし、implementation contract versionを固定（`docich#8730`、deploy `52333941674` success）。soviet_now `lib/direct_overlay.mjs` はcomplete versioned canonical implementationを優先するowner adapterで、従来実装は `lib/direct_overlay_fallback.mjs` としてstandalone fail-openに保持し、runtime rootはprocess-level override優先でSoviet checkoutへ注入する（`soviet_now#1274`）。最終gitlink `docich#8731`、deploy `52337405832` と post-deploy storage `52338100923` / corner health `52338100647` / stream visual probe `52338100881` success を確認。CDP未接続時にdeployを壊したrefresh helperの致命的終了は `soviet_now#1276` / `docich#8742` で固定 `cdp_unavailable` skipへ修正し、deploy `52351058671` のfresh-process helper probeで `direct overlay implementation source: docich` を確認（post-deploy storage `52351572005` / corner health `52351572251` / stream visual probe `52351572080` success）。runtime process自身はoverlay/stage install成功時にfixed source evidenceを記録し（`soviet_now#1278`、pin `5adf10a8cd`、gitlink `docich#8766`）、diagnosticsはそれをfixed enum/cap済みageだけでpublic projectionする（`docich#8767`）。deploy `52374048310` success後の2026-12-28 20:01 runtime health monitor `52374413108` で `direct_overlay_runtime_source_docich=1` / age 183秒を確認 | runtime process evidenceでもcanonical選択を確認済み。standalone fallback縮小/撤去は第5段階の設計 | implementation委譲・deploy反映済み・runtime process evidenceでもcanonical選択を確認（standalone fallback整理は継続） |
| shared overlay service（wrapper / Node runner / unit） | `docich-shared-overlay.service` が本番稼働 | `docich-shared-overlay.service` | **移行済み**（旧実装は `soviet_now#991` で撤去済み） |
| 音声 queue / fence（`outbound_queue.sh`、`runtime_audio_fence.py`、`outbound_queue_order.py`、`outbound_queue_state.py`） | docich が正典。soviet_now は `lib/outbound_queue.sh` と `lib/outbound_queue_state.py` の委譲入口だけを残し、委譲不能時は fail-closed。旧ローカル実装本体は撤去済み（`soviet_now#1140`、2026-12-24）。2026-12-24 に本番で docich 版の関数が読まれることを実測（撤去前。`docich#7849`）。キューの挙動テストは docich に集約（`docich#7851`） | 撤去済み | **移行済み** |
| TTS / say consumer（`say_enqueue.sh`、TTS スクリプト群、`closed_captions`、`audio_worker.sh`） | docich 側が正典（`scripts/audio/`・`lib/closed_captions.sh`。controller は `src/docich/captions.py` を使用）。soviet_now の `say_enqueue.sh`・TTS スクリプト群・`workers/audio_worker.sh` などは docich 版へ委譲（`soviet_now#1067`、pin `24eec5ac4`）。旧ローカル実装本体は撤去済みで、委譲不能時は fail-closed（`soviet_now#1077`、2026-12-20） | 撤去済み | 委譲済み・本番で docich 版 `say_enqueue.sh` / `voicevox_tts.sh` の実行を実測（2026-12-19。`audio_worker.sh` 本体の docich 版実行は推定。§6.2） |
| ラジオ（`radio_worker.sh`、`radio_engine.sh`、`radio_state.sh`） | docich 側へコード配置済み（`scripts/radio/`。`radio_worker.sh`、ラジオライブラリ 11 本、`fetch_radio_grounding.py`）。soviet_now 側の `workers/radio_worker.sh`・`broadcast/radio_*.sh`・`fetch_radio_grounding.py` は docich 版へ委譲する fail-closed ラッパー（`soviet_now#1069`、旧実装本体は `soviet_now#1077` で撤去済み） | docich の radio service | 委譲で切替（PR 14）・本番実測済み（2026-12-19、§6.3。未確認項目あり） |
| コメント（`comment.sh`、`comment_lib.sh`、chat/comment worker） | docich 側へコード移設済み（`scripts/comment/`。`chat_worker.sh`、`comment.sh`、`comment_lib.sh`、`comment_quality.sh`、`comment_runtime_policy.sh`、`comment_screen_context.sh`、`comment_semantic_quality.py`）。soviet_now 側の `workers/chat_worker.sh`・`broadcast/comment*.sh`・`lib/comment_semantic_quality.py` は docich 版へ委譲する fail-closed ラッパー（`soviet_now#1071`、旧実装本体は `soviet_now#1077` で撤去済み） | docich の comment service | 委譲で切替・本番実測済み（PR 16、`soviet_now#1071`、pin `c0f4f5816a`、`docich#7389` `2d3b5088c1`。2026-12-19、§6.4。semantic quality gate の留保あり） |
| BGM（`bgm_worker.sh`、`soren-bgm.service`） | `docich-bgm.service` が本番稼働。soviet_now の旧 worker/unit は撤去済み（`soviet_now#1075`） | `docich-bgm.service` | owner 切替済み・本番実測済み（2026-12-20、§6.5。旧実装撤去済み） |
| `#826` の prepass バイパス | soviet_now で外部ゲームコーナー汎用・既定 ON に一般化済み（`aec128f34` / `64fe311e1`） | 外部コーナー汎用の判定（既定 ON） | コード適用済み・本番実測待ち |
| encoder | docich（ADR 0007 段階 E 適用済み）。段階 F の旧 `direct_stream` implementation は `soviet_now#1074` で撤去済み | 撤去済み | **移行済み**（repository cleanup完了。現行relay正本は残置） |
| OBS 関連（`obs_*.sh`、backend `obs` 分岐、`obs.service` drop-in、`obs_capture_watchdog`） | `soviet_now#1074` で撤去済み | 撤去済み | **完了**（repository cleanup。§4 の 22） |
| podcast（`deploy/podcast/`、`tools/podcast_*.{py,sh}`、`tools/bluesky_post.py` のpodcast告知経路） | soviet_now。ただしコード上の現行生成経路はVMではなくMac launchdで（live launchd実測は未取得）、VM `deploy/podcast/podcast.timer` はVOICEVOX競合のためdisabledと明記されている。`podcast_daily.sh` は zsh・固定Node・`~/soren-radio-archive`・OrbStack VOICEVOX・doci venvを前提にし、音声生成→動画生成→YouTube公開→Bluesky告知を通し実行する。動画/公開は `doci` moduleとYouTube credential、告知はBluesky credentialへ依存する | docich の配信共通基盤だが、公開・動画生成をどこまでdocichへ入れ、何をdociへ残すかの境界と、生成ホストをMacに残すかVM/別基盤へ移すかの設計が先決。現行launchdは `games/soviet_now/tools/podcast_daily.sh` のexact pathを叩くため、単純なfile移動は本番日次 pipeline を壊す | 未着手・単純移管不可と評価（docich/doci境界・ホスト・credential保全のowner設計待ち） |
| radio-archive implementation（`tools/radio_archive_push.sh`） | docich 正本 `scripts/radio/radio_archive_push.sh`。soviet_now `tools/radio_archive_push.sh` は fail-closed delegation shim へ置換済み（`soviet_now#1268`、pin `fc75ffb60`、docich#8700）。canonical deploy `52252667707`、最終gitlink deploy `52253948157`、post-deploy storage `52254351844` / corner health `52254351712` / stream visual probe `52254351734` success を確認。`docich#8781` のfixed projectionを通じ、2026-12-28 post-deploy storage monitor `52391468188` の runtime summary で system scope timer active/enabled、state present / outcome_ok / age 9386秒を確認し、user scope timerはactive/enabledではなかった。旧ローカルimplementationは撤去済みなので、この成功stateはfail-closed shim経由のcanonical implementationが日次live pathで動いたproxy証拠とする。`deploy/radio-archive/` unitと `RADIO_ARCHIVE_*` runtime設定は runtime側に残る | systemd unit/timer移管の対象はservice+timer 2unitとruntime config参照に限定されるboundedな migrationだが、system scope unitを扱うため system manager/root権限と外部archive設定の保全設計が必要。user-scope timer hookだけでは完了できず、host-unit制御平面または個別owner-approved migrationまで延期する | implementation委譲済み・live path proxy実測済み（unit/config移管はboundedだがsystem scopeのため延期） |
| title-day implementation（`update_stream_title_day.sh` / `lib/stream_title_public.py` / `lib/stream_title_sync.py`） | docich 正本。soviet_now `update_stream_title_day.sh` は fail-closed delegation shim（`docich#8491`、`soviet_now#1228`、gitlink `docich#8492`、pin `8cde8ab864071ba00342c1fdde3d7c45aa26b2cc`）。`lib/stream_title_public.py` / `lib/stream_title_sync.py` もdocich委譲入口。canonical deploy `52035244816` success を確認。`deploy/title-day/` unitとtimerは `/home/ubuntu/soren/update_stream_title_day.sh` を指したままruntime側に残る。`docich#8775` のfixed projectionを通じ、2026-12-28 post-deploy storage monitor `52384940204` の runtime summary で system scope timer active/enabled、day log observed / outcome_updated / age 21466秒を確認し、fail-closed shim経由のcanonical implementationが日次live pathで動いたproxy証拠とした | systemd unit/timer移管は system manager/root権限を扱う固定migration設計が必要。user-scope timer hookだけでは完了できないため、host-unit制御平面または個別owner-approved migrationまで延期する | implementation委譲済み・live path proxy実測済み（unit/timer移管はsystem scopeのため延期） |
| 非ゲーム常駐 worker（`chat_worker` / `youtube_worker` / `kick_worker` / `audio_worker` / `radio_worker` / `prediction_worker` / `poll_worker` / `goal_worker` / `stream_noon_audit` / `youtube_broadcast_guard`） | `start_all.sh`（soviet_now）。`goal_worker` は docich 正本 `scripts/twitch/goal_worker.sh` / `lib/twitch_goal_monitor.py`、soviet側 `workers/goal_worker.sh` は fail-closed delegation shim（`docich#8785`、`soviet_now#1281`、pin `d936b91f45`、gitlink `docich#8788`）。`docich#8791` で reviewed restart対象へ追加し、2026-12-28 deploy `52399975330` で restart helper exit 0、post-deploy storage `52400523448` / corner health `52400523615` / stream visual probe `52400523512` success、runtime health `required_down=0` / `unregistered=0` を確認 | 他の非ゲームworkerをdocich側共通worker群へ段階移行（音声・ラジオ・コメント行と連動） | `goal_worker` implementation委譲・production restart済み（他workerは未着手） |
| ソ連ゲーム固有 worker（`soren_loop` / `improve_daemon` / `deadline_monitor` / `soviet_watchdog`） | `start_all.sh`（soviet_now） | soviet_now に保持 | 保持（移行対象外） |
| `xvfb.service` / `soren-rtmp-relay.service` | ホスト unit | 今回は触らない | 保留 |

## 4. PR 順序

各 PR は「docich 実装・配備 → soviet_now を docich 優先へ → pin 更新 → 本番切替 → 実測」の順。旧経路の削除は同じフェーズの本番実測後、別 PR で行う。

| ID | repo | 内容 | 依存 | 本番影響 |
| --- | --- | --- | --- | --- |
| 0 | docich | ADR 0006/0007 の状態を実測に更新し、本台帳を追加 | — | なし |
| 1 | soviet_now | `#826` を外部コーナー汎用・既定 ON へ。緊急停止スイッチだけ残す | — | 半熟コーナー中の prepass 停止（ラジオ内容が変わる）→ **適用済み**（`aec128f34` / `64fe311e1`） |
| 2 | docich | 半熟の表示データ整形を移設し、テストを移管 | — | なし → **コード実装済み**（`soren_corner_stats` / `soren_corner_text` / `broadcast_dashboard_cards` / `broadcast_event_overlay`）。本番実測待ち |
| 3 | soviet_now | status_dashboard が docich を import（失敗時のみローカル） | 2 | なし → **コード委譲済み**（text/cards/state builder の3経路。corner 統計はローカル `lib/docich_corner_stats.py` が継続供給）。本番実測待ち |
| 4 | soviet_now | 旧 stats / 半熟 renderer を削除 | 3 + 実測 | なし |
| 5 | docich | overlay HTML / state の契約テストを移管し、soviet CI を縮小 | 2 | なし |
| 6 | docich | `docich-shared-overlay.service` と runner を追加（配置のみ） | — | なし → **完了**（runner / unit は実装済み、VM への unit 配置も済み。切替と実測は 7） |
| 6b | docich | 運用ツールの owner 認識対応（`DOCICH_SHARED_OVERLAY_OWNER` 解決ヘルパー、reload / memory guard / twica enable / diagnostics / memory alert）と `bin/docich-shared-overlay-install` + `shared_overlay_install.py`（`--status` 読取専用・`--install` は unit 配置と daemon-reload のみ、enable/start 系は一切実行しない） | 6 | なし（既定 `soren` で挙動不変） |
| 7 | soviet_now | overlay service の所有者を docich へ切り替え | 6 | **実測済み**（2026-12-05 01:13 JST。`systemctl` 切替 2.749 秒、healthz down→全 ready 5.935 秒、X root 実フレーム欠け約 4.6〜5.2 秒。ロールバック不要） |
| 8 | soviet_now | 旧 overlay 実装を削除 | 7 + 実測 | **撤去済み**（`soviet_now#991`、2026-12-06 merge。wrapper `start_shared_overlay_service.sh`・Node runner `shared_overlay.mjs` / `lib/shared_overlay.mjs`・unit `deploy/soren-shared-overlay/`・専用テストを削除、3,247 行。参照残なしを grep で確認） |
| 9 | docich | queue / lock / fence / dedupe の契約と共通ライブラリを移設 | — | なし → **コード移設済み**（PR 10 で委譲済み） |
| 10 | soviet_now | queue / fence を docich 委譲 | 9 | 0 秒（次呼出から）→ **コード委譲済み**（`soviet_now#1066`、`205ad8cd9` へ pin 更新済み。本番実測済み 2026-12-24）。旧ローカル実装本体は撤去済み（`soviet_now#1140`） |
| 11 | docich | TTS / say consumer と audio worker を移設 | 9,10 | なし（配置と契約テストのみ）→ **コード移設済み**（`scripts/audio/`・`lib/closed_captions.sh`。controller は `src/docich/captions.py` 正典。PR 12 で委譲切替済み） |
| 12 | soviet_now | audio worker を切り替え、旧実装を削除 | 11 | 切替時に 2〜5 秒の無音 → **委譲で切替・本番実測済み**（`soviet_now#1067`、pin `24eec5ac4`。2026-12-19、§6.2）。旧ローカル実装本体は撤去済みで、エントリファイルは fail-closed な委譲ラッパーに縮退（`soviet_now#1077`、2026-12-20 merge） |
| 13 | docich | ラジオを移設 | 11 | なし（配置と契約テストのみ）→ **コード移設済み**（`scripts/radio/`。PR 14 で委譲切替済み） |
| 14 | soviet_now | ラジオを切り替え、旧実装を削除 | 13 | 再起動で数秒ラジオ停止 → **委譲で切替・本番実測済み**（`soviet_now#1069`、pin `ac18c04bc`。2026-12-19、§6.3）。旧ローカル実装本体は撤去済みで、エントリファイルは fail-closed な委譲ラッパーに縮退（`soviet_now#1077`、2026-12-20 merge） |
| 15 | docich | コメントを移設 | 11 | 返信が数秒遅れる → **コード移設済み**（`scripts/comment/`。PR 16 で委譲切替・本番実測済み） |
| 16 | soviet_now | コメントを切り替え、旧実装を削除 | 15 | worker 再起動の数秒コメント停止 → **委譲で切替・本番実測済み**（`soviet_now#1071`、pin `c0f4f5816a`、`docich#7389` `2d3b5088c1`。2026-12-19、§6.4）。旧ローカル実装本体は撤去済みで、エントリファイルは fail-closed な委譲ラッパーに縮退（`soviet_now#1077`、2026-12-20 merge） |
| 17 | docich | BGM を移設 | — | なし（配置準備のみ）→ **コード・unit・配置CLI追加済み**（PR 18 で切替済み） |
| 18 | soviet_now | BGM を切り替え、旧実装を削除 | 17 | 数秒無音 → **owner 切替・本番実測済み**（`soviet_now#1072`、pin `ae9047cc`、docich#7400/#7403。2026-12-20、§6.5）。旧実装（`bgm_worker.sh` / `wait_soren_bgm_pulse.sh` / `deploy/soren-bgm/`）は撤去済み（`soviet_now#1075`、2026-12-20 merge） |
| 19 | docich | status / event overlay の renderer を移設 | 3 | なし → status renderer/workerは **移設・deploy反映済み**（`soren_overlay_render.py`、`soviet_now#1261`、docich#8666；`generate_soren_overlay.sh` / `overlay_soren_render_entry.py`、`soviet_now#1264`、docich#8680）。event overlayも **移設・deploy反映済み**（`broadcast_event_overlay.py`、`soviet_now#1262`、docich#8669）。live path実測は継続 |
| 20 | 両方 | 第5段階: 残骸削除、`soren-runtime` の worker 縮小、ADR 更新、pin | all | なし |
| 21 | soviet_now | ADR 0007 段階 F: 旧 `direct_stream` 実装（`lib/direct_stream.py`、`direct_stream.sh`、関連テスト・参照）を撤去 | 段階 E の本番実測（2026-11-07 適用済み） | なし（互換アダプター撤去のみ）→ **撤去済み**（`soviet_now#1074`、2026-12-20 merge。`install_direct_stream_relay.sh` / `deploy/soren-rtmp/` は現行必須インフラの nginx-rtmp relay 正本のため残置） |
| 22 | soviet_now | ADR 0007 段階 G: OBS 関連（`obs_*.sh`、backend `obs` 分岐、`obs.service` drop-in、`obs_capture_watchdog`）を撤去 | 21 + OBS 未使用の再確認 | なし → **撤去済み**（`soviet_now#1074`、2026-12-20 merge。`obs_*.sh` / `obs_capture_watchdog` / `obs.service` drop-in は既に不存在、backend `obs` 分岐と既定値を撤去） |
| 23 | 両方 | radio archive push implementationをdocich正本へ移し、soviet側をfail-closed delegation shimへ置き換え | — | なし（timer次回実行から委譲） → **implementation委譲・live path proxy実測済み**（`docich#8699`、`soviet_now#1268`、pin `fc75ffb60`、gitlink `docich#8700`。canonical deploy `52252667707`、最終deploy `52253948157`、post-deploy storage/corner/stream visual success。`docich#8781` 後のstorage monitor `52391468188` で system timer active/enabled・state outcome_okを確認。unit/runtime configはsystem scopeのため延期） |
| 24 | 両方 | title day implementationをdocich正本へ移し、soviet側をfail-closed delegation shimへ置き換え | — | なし（timer次回実行から委譲） → **implementation委譲済み**（`docich#8491`、`soviet_now#1228`、gitlink `docich#8492`、pin `8cde8ab864071ba00342c1fdde3d7c45aa26b2cc`。canonical deploy `52035244816` success。unit/timerとlive path実測は別途） |
| 25 | 両方 | goal worker implementationをdocich正本へ移し、soviet側をfail-closed delegation shimへ置き換え、reviewed restart対象へ追加 | — | worker再起動の短いGoals監視空白 → **implementation委譲・production restart済み**（`docich#8785`、`soviet_now#1281`、pin `d936b91f45`、gitlink `docich#8788`、`docich#8791`。deploy `52399975330` で restart helper exit 0、post-deploy storage `52400523448` / corner health `52400523615` / stream visual probe `52400523512` success。runtime health `required_down=0` / `unregistered=0`） |

注記（PR 12）: `ops/vm_actions/speak_audio_worker.sh` と `ops/vm_actions/report_pr_merge_audio.sh` は現在 `$SOREN_ROOT/workers/audio_worker.sh` の存在および `/proc/<pid>/cmdline` の `workers/audio_worker.sh` を確認している。また `audio_worker.sh` が source する `$SOREN_ROOT/eloop_lib.sh` 経由の `broadcast/comment_lib.sh` は `./say_enqueue.sh` を呼んでいる。PR 12 で起動対象を `scripts/audio/audio_worker.sh` へ切り替える際は、これらと `comment_lib.sh` 側の `say_enqueue.sh` 呼び出し経路、関連テスト、再起動・diagnostics の起動パス/cmdline 判定も同時に更新する。PR 11 では変更しない。

注記（PR 14）: soviet_now の `broadcast/radio_*.sh` は、`eloop_lib.sh` の読み込み順（`radio_state` → `radio_engine` → … → `radio_celebration`）を保ったまま、docich の `scripts/radio/radio_*.sh` を source する委譲ラッパーにする。同名関数の上書きに順序依存があるため（`_is_valid_comment_talk`、`_docich_soren91_corner_active`、`_random_pick_news_block`、`radio_news_context.sh` による `_prepare_news_prompt_blocks` の包み直し）、ラッパー内で他のラジオ lib を読まない。docich 版は `_RADIO_DOCICH_ROOT` を `BASH_SOURCE` から求めるので、ラッパーは docich の実ファイルを直接 source する。`broadcast/scheduler.sh` は eval-sourced でコメント系に依存するため soviet_now に残す。soviet_now の `workers/radio_worker.sh` は docich の `scripts/radio/radio_worker.sh` へ委譲する。`ops/vm_actions/restart_radio_worker.sh` は `/proc/<pid>/cmdline` に `workers/radio_worker.sh` を要求するので、`soviet_now#1069` は `workers/audio_worker.sh` と同じく source して `exit $?` する形で cmdline を保った（判定は変更していない）。docich 側 `scripts/radio/` の変更は soren の projection に現れず `soren_radio_activation_scope.py` の再起動判定に乗らないため、docich 版 worker の `_runtime_source_signature`（docich の `scripts/radio/*.sh`・`lib/*.sh` を含む）が変更を検知して `eloop_lib.sh` を再読込する。worker 本体（`radio_worker.sh`）の変更はこの再読込では反映されず、再起動が要る。`ops/vm_actions/gateway.py` の A/B 分類では、`workers/radio_worker.sh` を docich#7355 で `AB_INDEPENDENT_EXACT_PATHS` に登録した（`broadcast/radio_*.sh` は `AB_INDEPENDENT_EVAL_SOURCED`、`fetch_radio_grounding.py` は `AB_INDEPENDENT_EXACT_PATHS` に登録済み。docich#7349 の教訓）。VM の installed gateway（`/usr/local/libexec/azumag-vm-ops/gateway.py`）へも 2026-12-19 に `install_vm_gateway.sh` で導入し、checkout と SHA-256 一致を確認した。残る隙間: `soren_radio_activation_scope.py` の `is_radio_runtime_path` は `broadcast/radio_*`・`broadcast/scheduler.sh`・`lib/outbound_queue.sh` だけを見るため、`workers/radio_worker.sh` だけを変える A/B 部分投影では push deploy が radio worker を自動再起動しない（`soviet_now#1069` は `broadcast/radio_*.sh` を同じコミットで変えたので対象になる）。その場合は `radio_worker_restart_epoch` を更新するか、手動で再起動する。PR 13 では soviet_now 側・systemd unit・`ops/vm_actions/*` を変更しない。

注記（PR 16）: PR 16 で soviet_now のコメント実行経路を docich へ切り替える前に、以下を確認する。

- 委譲対象と有効化順序: soren `eloop_lib.sh` は soren の `broadcast/comment*.sh` を source するため、PR 15 時点では docich `scripts/comment/` は実行経路に乗らない。docich コピーが使われるのは、PR 16 で soren 側 `broadcast/comment*.sh` と `workers/chat_worker.sh` を docich コピーへ委譲するラッパーにした後である。
- gateway の A/B 分類: `workers/chat_worker.sh` は docich#7378 で `AB_INDEPENDENT_EXACT_PATHS` へ登録された後、docich#7386（`b2e14cde71`）で保護対象明示方式（`AB_PROTECTED_*` 一本化）へ簡素化済み。`broadcast/comment*.sh` と `lib/chat_clip_queue.sh` は共変保持免除の `AB_INDEPENDENT_EVAL_SOURCED` に残る。`workers/chat_worker.sh` と `lib/comment_semantic_quality.py` は `AB_PROTECTED_*` に一致しないため先行投影可能。VM の installed gateway も 2026-12-19 に #7386 版へ更新し、checkout と SHA-256 一致を確認した。
- cmdline 消費者: 本番の chat worker cmdline は `/bin/bash /home/ubuntu/soren/workers/chat_worker.sh <channel>` を維持する必要がある。`ops/vm_actions/restart_chat_kick_workers.sh` の `*"workers/${name}.sh"*`、`ops/vm_actions/configure_comment_classifier_jev.py` の `WORKER_PATTERN`、soviet_now `start_all.sh` の `[/ ]workers/chat_worker[.]sh` が `workers/chat_worker.sh` を照合する。`comment.sh` の `_kill_comment_gen` も `"/workers/chat_worker.sh"` を保護判定に使う。
- 再 exec 方式: docich `scripts/comment/chat_worker.sh` は再 exec 先に `$0` を cd 前に絶対化した「起動エントリ」を使う。soviet_now 側 `workers/chat_worker.sh` は自分の位置から `SOREN_ROOT` を求めて export し、`audio_worker.sh` 方式（docich コピーを **exec ではなく source** して `exit $?`）のラッパーにして、`$0` を wrapper のまま保つ。docich 自身を `${BASH_SOURCE[0]}` で再 exec すると cmdline から `workers/chat_worker.sh` が消えて上記消費者が壊れる。`$SOREN_ROOT/workers/chat_worker.sh` 固定も単体実行時に誤遷移するため使わない。docich コピーは相対 `SOREN_ROOT` を cd 後に `$PWD` で絶対化し、再 exec へ渡す。
- `comment_semantic_quality` の挙動変化: 本番 soren には `lib/comment_semantic_quality.py` が存在せず（A/B の co-change 保持で未投影）、現行の `_comment_semantic_quality_accepts` は `[ -f "$helper" ] || return 0` で常に素通りしている。docich コピーは `scripts/comment/comment_semantic_quality.py` を指し、`COMMENT_SEMANTIC_QUALITY_ENABLED` の既定は soviet_now `core/config.sh:219` で 1 なので、PR 16 で切り替えた時点で本番で初めて semantic quality が有効になる。PR 16 ではこの挙動変化を前提に確認し、必要なら既存の `COMMENT_SEMANTIC_QUALITY_ENABLED=0` の退避手段も検討する。
- reload ゲートの遅延: `docich_reload_due`（docich `lib/poll_wait.sh`）は soren の `.env` / `eloop_lib.sh` / `core|lib|strategy|broadcast|infra/*.sh` の mtime と 300 秒の安全網だけを見る。docich `scripts/comment/` だけの変更は即時再読込されず、最大 300 秒で反映される。PR 15 では `poll_wait` を変更しない。
- 再起動スコープの隙間: `ops/vm_actions/soren_chat_activation_scope.py` は soren 側パスだけを見るため、docich 側だけの変更は chat worker の自動再起動に乗らない。PR 16 では soren 側ラッパーを変更するため再起動対象になるが、その後の docich 側のみの変更は reload ゲート（または手動再起動）に依存する。
- mode drift の教訓: 切替前に本番 soren の対象ファイルの mode と内容を pin と照合する。PR 14 では `fetch_radio_grounding.py` の mode 754 が pin の 644 と不一致だったため部分投影が drift で拒否された（内容は同一だった）。PR 16 でも `workers/chat_worker.sh` と `broadcast/comment*.sh` の mode を先に確認し、644/755 の不整合を直してから push deploy する。
- 依存ヘルパーとフォールバック境界: docich `scripts/comment/comment_lib.sh` は `runtime_audio_fence.py`・`bilingual_comment_tts.sh` を docich 側へ直接呼び、`BILINGUAL_TTS_HELPER` で docich `src/docich/comment/bilingual.py` を指定する。そのため soren 側ラッパーが持っていたローカル実装フォールバックは通らない。soren 側 `lib/comment_bilingual.py` の撤去・残置と矛盾しないことを PR 16 で確認する。
- また、PR 15 では `games/soviet_now`・systemd unit・`ops/vm_actions/*`・本番ファイルを変更しない。旧ローカル実装はフォールバックとして残置する。

21・22 は ADR 0006 の移行段階とは独立しており、encoder 切替の実測を前提に先行実施できる。段階 F/G の詳細は ADR 0007 §4 を正本とする。

## 5. 切替・中断・ロールバック

| フェーズ | 中断 | ロールバック |
| --- | --- | --- |
| 0〜5（表示データ） | なし。status は次 tick から反映 | 変更 PR を revert |
| 6〜8（overlay service） | 5〜15 秒、枠とサイドバーが欠ける。ゲーム窓・encoder は不変 | `soren-shared-overlay.service` を start、docich 側を stop |
| 9〜10（queue / fence） | なし | 変更 PR を revert |
| 11〜12（TTS / audio worker） | 2〜5 秒の無音。queue は保持 | soren 側 worker を再開 |
| 13〜16（ラジオ・コメント） | worker 再起動の数秒。映像は不変 | soren 側 worker を再開 |
| 17〜18（BGM） | 数秒無音 | `soren-bgm.service` を再開 |
| 19〜20 | なし | revert |
| 21〜22（direct_stream / OBS 撤去） | なし（撤去のみ） | revert |

encoder（`docich-stream.service`）と Xvfb（`:99`）、RTMP relay は今回の移行では再起動しない。再起動が必要になった時点で、別の承認と作業窓を取る。

## 6. 本番での確認

- 実フレーム: `DISPLAY=:99 import -window root` で取得し、左余白カード・四面・crop・ゲーム切替を目視する。
- shared overlay: `/healthz` の `ready` / `browserReady` / `windowReady` / `layoutReady` / `overlayReady` と、`/__soren_overlay/broadcast/state` の内容。
- 音声: queue item の enqueue→played、fence 失効の拒否、source 別 dedupe、worker 再起動後の復帰。
- プロセス: encoder・ゲーム・音声の PID と起動時刻が、切替前後で意図せず変わっていないこと。
- 状態: `game_switch.json` の phase / active identity と、status カードの文言。

### 6.1 shared overlay service 切替実測（2026-12-05 01:13:14 JST）

- デプロイ基準: docich `291d169b`（`games/soviet_now` gitlink bump PR #6172 適用済み）。切替はロールバック不要で成功した。
- 中断時間: `systemctl` 切替コマンドは 2.749 秒、`/healthz` の down→全 ready 復帰は 5.935 秒、X root 実フレームの欠け区間は約 4.6〜5.2 秒（0.4〜0.7 秒間隔撮影のサンプリング幅。想定 5〜15 秒以内）。
- 切替後: `docich-shared-overlay.service` は `active` / `enabled`（MainPID `3957649`、`resolved_unit=docich-shared-overlay.service`）。`/healthz` は `ready=true`, `browserReady=true`, `windowReady=true`, `layoutReady=true`, `overlayReady=true`。
- X11 `:99`: Shared overlay window は `0x1400004`（PID `3957755`）、ゲーム窓 `docich-present-g1502-4fed04bc` は `0x2000008`（PID `3692698`）のまま。
- 切替前後で PID 不変: encoder `docich-stream.service` (`3602539`)、Xvfb (`1095463`)、RTMP relay (`349239`)、`audio_worker` (`2368909`, `2369806`)、ゲーム関連 (`3692314`, `3692370`, `3692402`, `3692698`, `3697696`)。
- 残件: 旧 `soren-shared-overlay.service` は停止済みだが、VM 配置済み unit が旧版のままのため `disable` + `reset-failed` での無効化整理が follow-up。旧オーバーレイ実装のリポジトリ側削除（PR 8）は `soviet_now#991`（2026-12-06）で実施済み。

### 6.2 audio worker 切替実測（2026-12-19）

- 実測: 本番のラジオニュース生成中に `/home/ubuntu/docich/scripts/audio/say_enqueue.sh --render-only` と `/home/ubuntu/docich/scripts/audio/voicevox_tts.sh` のプロセスを観測した（docich 版の実行）。`audio_worker` を単独で TERM 再起動すると約 1 秒で supervisor が再起動し、停止・起動ログにエラーはなかった。テスト発話 1 件とラジオニュース 1 件（計 2 件）が最後まで再生された。encoder（`docich-stream`）・relay・overlay・`soren-runtime`・Xvfb の PID は前後で不変だった。本番 projection で音声系 16 ファイル中 15 ファイルが main と一致した（sha 照合）。
- 推定: `workers/audio_worker.sh` 自体が docich 版を実行していること（ラッパーの前提条件からの推定で、直接の観測ではない）。
- 未確認: 半熟実況時の `runtime_audio_fence`。`lib/outbound_queue_state.py` は `core/config.sh` との同時コミットにより A/B ゲート待ちで未投影。

### 6.3 ラジオ worker 切替実測（2026-12-19）

- 対象: `soviet_now#1069` / docich pin 更新 `#7363`。初回 deploy は、soren の `fetch_radio_grounding.py` が mode 754（内容は pin 前と同一）だったため部分投影が drift で拒否された。mode 644 に整合させて push deploy を再実行し成功した。
- worker 切替: `restart_radio_worker.sh` は 16:33:11 JST に exit 0 で終了し、`radio_worker` の PID は `3388647` → `2532824` となった。cmdline は `./workers/radio_worker.sh` を保持した。
- 動的読込の観測: inotify で 16:34:11 / 16:35:12 / 16:36:13 に、docich `scripts/radio/*.sh`（`radio_worker.sh` を含む）・docich `lib/*.sh` と両ディレクトリの open を 1 回あたり 17 件観測した。旧 worker の 80 秒観測では `scripts/radio` の open は 0 件だった。約 60 秒周期の一括 open は docich 版 worker の `_runtime_source_signature` 走査と整合する（推定。走査処理そのものは直接観測していない）。
- 初回生成・再生: 起動後初回のニュースセグメントは 16:35:10 に生成投入され、16:36:20 に生成完了、16:37:47 に再生開始、16:41:31 に再生完了した。起動後のラジオログのエラーは 0 件だった。
- PID 維持: encoder / relay / shared overlay / Xvfb / soren-runtime / audio / chat / kick / youtube の PID は不変だった。一方、deploy 標準 step で status overlay watcher（`generate_soren_overlay.sh watch`）が入れ替わった。
- 既存挙動: 旧プロセスの TERM 時に見られる `longjmp causes uninitialized stack frame` 終了は 2026-12-18 の再起動でも発生していた既存挙動で、今回の切替による退行とは確認されていない。
- 未確認: `fetch_radio_grounding.py` の委譲、theme / fact-check / corner / 速報の各経路、配信音声そのもの、TERM 時の docich 版停止挙動、長期安定性。旧ローカル実装はフォールバックとして温存している。

### 6.4 コメント worker 切替実測（2026-12-19）

- 対象: `soviet_now#1071` / pin `c0f4f5816a6024c86ece348281232495f68f4f20`、docich pin 更新 `#7389`（main `2d3b5088c1008194b3a931f1108d4d2c4a4256e2`）。installed gateway は `docich#7386`（`b2e14cde71`、保護対象明示方式）適用済みで、checkout / installed の SHA-256 一致を確認済みだった。
- deploy / gateway 実測: `vm-operations.yml` run `50497281705` は成功し、read-only status は `configured` / `last_deploy_reject:null` だった。観測中に無関係な `#7388`（direct descendant `167898597240a7812a442cf660a993a8118d9ccc`）も deploy されたが、`SOREN_ADVANCED_FILES` は 0、chat/kick の追加再起動はなく、最終 status も `configured` / `last_deploy_reject:null` / `pending_repairs:[]` だった。
- 投影ファイル実測: 対象 7 ファイル中 6 ファイルが pin と SHA-256/mode で一致した（`workers/chat_worker.sh` は 755、`broadcast/comment.sh` / `comment_lib.sh` / `comment_quality.sh` / `comment_runtime_policy.sh` / `comment_screen_context.sh` は 644）。`lib/comment_semantic_quality.py` は本番へ未投影だったが、docich canonical の `scripts/comment/comment_semantic_quality.py` は HEAD と一致して存在した。
- プロセス実測: deploy hook（`restart_chat_kick_workers.sh`）が `chat_worker` と `kick_worker` を再起動した。`chat_worker` は PID `136423` / child `136900`、cmdline `/bin/bash /home/ubuntu/soren/workers/chat_worker.sh dociai`、親は supervisor / `soren-runtime` PID `3258754` だった。`chat_worker` 環境には `DOCICH_ROOT=/home/ubuntu/docich` と `SOREN_ROOT=/home/ubuntu/soren` があった。encoder / relay / shared overlay / Xvfb / `soren-runtime` / `audio_worker` / `radio_worker` / `youtube_worker` の PID は切替前から不変だった。
- 実コメント応答の実測: 視聴者コメント 2 件（`stream_bug_report` 188 字、`chitchat` 130 字）が生成、queue 投入、音声再生完了まで進んだ。restart 後の `ai_stats` COMMENT rows は 2 回とも `attempt` → `ok rc=0` → `winner rc=0` → `chain_summary term=winner` で、fail=0 / invalid=0。`ai_stderr` には `[COMMENT] 分類器: docich` が記録された。
- 推定: `chat_worker` 環境の `DOCICH_ROOT` / `SOREN_ROOT` は worker wrapper の delegation branch だけが export するため、docich `scripts/comment/chat_worker.sh` 経由で起動した強い証拠と判断する。`lib/comment_semantic_quality.py` の未投影は、protected な `core/config.sh` / `lib/ai_generate*.sh` と同じ squash commit に入ったことによる A/B co-change hold と推定する。
- semantic quality gate の留保: 本番 `lib/ai_generate.sh` は A/B 保護で base 版のままで、validator に prompt file を渡さない。docich 側 semantic stage は prompt file が第 2 引数または `AI_VALIDATOR_PROMPT_FILE` で渡された時だけ実行されるため、現時点の live 生成経路では semantic quality gate は実質 inactive と判断する。offline replay では実生成 artifact 131 pair が 131/131 return code 0（`not_applicable` 102、`pass` 29、reject/timeout/error なし、最大 0.129 秒）だったが、これは live 有効化の証拠ではない。将来 A/B 解除で `lib/ai_generate.sh` が投影されるか、docich 側が prompt file を渡す修正をした時点で初めて live 有効化される可能性がある。
- 未確認: semantic quality gate 自体の live 挙動、長期安定性、closed-caption translation の `Connection refused`（deploy 前から継続している既存問題で、原因調査は未実施）。旧ローカル実装は委譲失敗時のフォールバックとして残置している。

### 6.5 BGM owner 切替実測（2026-12-20）

- 対象: `soviet_now#1072`（`wait_soren_bgm_pulse.sh` executable bit 修正）、pin `ae9047cc3b855992822131224d97e36885602b1a`、docich#7403（pin 更新）、docich#7400（`docich-bgm-run` / installer status / cutover runbook）。
- deploy 実測: #7403 は main `b42925f1092d9998c1d34c28d0c63e5ddfeb2e95`、run `50509644696` success で投影された。A/B gate 継続のため projection deferred だが、`SOREN_ADVANCED_FILES=2` で guard 修正を含む独立ファイルが先行投影された。#7400 の merge commit `d416b49750238f781d1ee535f9e8e9e3354b8358` 用 run `50510104852` は、並行 merge で main が `f835cc21210cf85e42d38d20b6ab8c7d90398725` へ進んだため `stale production deployment refused; current main has advanced` で fail-closed し、production を変更しなかった。最新 main `f835cc2121` の run `50510113164` は success で、#7400 の内容を含む HEAD が deploy された。
- 切替前ファイル実測: `/home/ubuntu/soren/wait_soren_bgm_pulse.sh` は mode 755、sha256 `3ea42d504c0cfe0a44f3d1ad8c73f1e4ae779bb5beeed686a65cf65d65e12867` で pin と一致した。`docich-bgm.service` の source/installed unit は sha256 `d46aa47a0a13a64a57c87e29e8a5a3590eb301b03e94c659358e12f47b64d74e` で一致し、runner/pulse guard も executable だった。
- legacy rollback 整備: 切替前の `/etc/systemd/system/soren-bgm.service` は旧版で、`PULSE_SERVER` / `ExecStartPre` / exit 75 扱いがなかった。バックアップ `/home/ubuntu/soren/tmp/systemd-unit-backups/soren-bgm.service.20261219T161756Z.bak` を残し、reviewed source を root:root 0644 で install して daemon-reload した。post-install は source/pin/installed が sha256 `0709a4e0a771897286e97ab1c5149d61faacdfbeb2c2c0bf24ac72b69db69b6b` で一致し、稼働中 legacy MainPID `884255` は変わらなかった。
- owner 切替実測: `docich-bgm.service` を enable し、`/home/ubuntu/soren/.env` に `DOCICH_BGM_OWNER=docich` を 1 件だけ追加した。編集はバックアップ `/home/ubuntu/soren/tmp/env-backups/.env.before-docich-bgm-owner-20261219T162121Z.bak`、mode 0600 維持、atomic replace、件数検証つきで行い、ファイル内容や他の値は出力していない。`bin/docich-bgm-install --status` は切替前に owner `docich` / resolved unit `docich-bgm.service` を返した。
- service 切替実測: `systemctl stop soren-bgm.service` → `systemctl start docich-bgm.service` は stop 118 ms / start 77 ms / total 195 ms だった。切替後 legacy は inactive/enabled、docich は active/enabled、MainPID `782603`、cmdline `/bin/bash /home/ubuntu/docich/bin/docich-bgm-run`、cgroup `/system.slice/docich-bgm.service` だった。
- 状態実測: `/home/ubuntu/soren/tmp/state/bgm_worker.json` は worker PID `782603`、`player_pid=0`、`state=blocked`、`reason=excluded_game` へ更新された。canonical game は `phase=ready` / `active.game=sorengame` で fallback BGM 対象外のため、player がいない idle 状態は正しい。切替前後とも fallback player は存在せず、Soren 本編側の ffplay PID `498112`（`node soviet_local.mjs` 配下、tmux scope）は継続した。この ffplay は stray fallback player ではなく native game 音楽と判断する。
- diagnostics 実測: read-only diagnostics は `corner_bgm.ownership=single_active`、`unit=docich-bgm.service`、`service=active`、`worker_present=true`、`player_present=false`、`reason=excluded_game`、`corner_bgm_split_brain=false` を返した。PulseAudio server PID `1088857` は `user@1001.service/session.slice/pulseaudio.service` にあり、docich/legacy BGM unit への cgroup entanglement は見ていない。diagnostics 全体は stale `audio_gaps` により warn だったが、BGM owner 切替に帰属する trigger ではない。
- rollback 経路: legacy unit は 2026-12-20 に `disabled` 化済みのため、戻す場合は owner を `soren` へ戻すか assignment を除去したうえで `systemctl enable --now soren-bgm.service`（enable も必要）とする。さらに `soviet_now#1075` でリポジトリ側の旧実装（`bgm_worker.sh` / `wait_soren_bgm_pulse.sh` / `deploy/soren-bgm/`）は撤去済みのため、unit 配置や worker スクリプトが必要な場合は git 履歴（#1075 merge 前の `ae9047cc` 系）からの復元が必要。切替後の unit byte match と guard executable は `bin/docich-bgm-install --status` で確認済み。実際の rollback 操作は実施していない。
- eligible コーナー実測（2026-12-20 01:28-01:30 JST 追記）: game switch が `sorengame` → `paper-view` へ完了（`phase=ready`、updated_at `2026-12-19T16:28:07Z`）すると、worker は `state=running` / `reason=eligible` へ遷移し、player PID `817245`（`ffplay -nodisp -loop 0 -volume 25 ... インターナショナル.ogg`、ppid は worker PID `782603`）を起動した。read-only diagnostics は `corner_bgm.state=running`、`player_present=true`、`identified_streams=1` / `owned_streams=1`、stream `corked=false` / `mute=false` / `on_target_sink=true` / volume 100、`player_exits=0`、`ownership=single_active`、`corner_bgm_split_brain=false` を返した。player は少なくとも 91 秒連続稼働し、legacy `soren-bgm.service` は inactive のままだった。切替途中の `phase=draining` では `reason=switch_not_ready` で player を起動しないことも実測した。再生中の確認は PulseAudio sink-input レベルであり、配信映像・音声を視聴者視点で聴取した確認は未実施。
- 未確認: 長期安定性、boot 後自動復帰、旧実装削除。現時点では `sorengame` 側音楽を止めない限り audible interruption が 0 秒だったとは断言しない（fallback player は切替前後とも存在しなかった）。

## 7. 未確認・リスク

- VM 再起動後の自動復帰、12:00 の正午監査、長時間配信の安定性は未確認。
- 複数 unit が systemd 上 "changed on disk"（daemon-reload 未実施）。unit を触る前に扱いを決める。
- 音声・ラジオ・コメントは合計 12,000 行超の shell。移設は挙動維持を優先し、Python への書き直しは別扱いにする。
- 同時進行の PR と衝突し得る。overlay HTML と state builder は特に、着手前に `origin/main` を再取得する。

## 8. 境界維持ルール

- ソ連ゲーム固有の実装（盤面・ルール・戦略・ゲーム入力/評価、`soren91/`）以外の新規実装は **docich に置く**。半熟英雄・NetHack など他ゲームの表示/制御、配信共通の overlay・音声・ラジオ・コメント・status renderer を `soviet_now` に追加しない。
- `soviet_now` に残っている非ゲーム要素（podcast、radio-archive、title-day、非ゲーム worker 群）は最終形では docich 側の共通基盤へ移す対象であり、**新規の同種実装を `soviet_now` に置く前例にしない**。移行計画が立つまでは既存資産の保守に限定する。
- 移行中の重複実装は `DOCICH_ROOT` 優先の動的読込＋ローカル fail-open に限定し、docich 未配備・単体 checkout でもゲームと配信が起動できることを維持する。ただし canonical 側が本番投影され、旧ローカル実装を撤去する最終段階では、soviet_now 側は公開path互換の fail-closed 委譲shimだけを残してよい。fail-closed shimはゲーム戦略本体へ新しい依存を導入せず、配信共通機能の二重実装を残さないための終了形とする。
- 境界の判断に迷う場合は docich 側に置き、`soviet_now` からは公開インターフェース経由で参照する。

## 9. 更新ルール

- 各 PR のマージ後、この台帳の「部品別の状態」と「PR 順序」を実測に合わせて更新する。
- 「移行済み」は、本番の実フレーム・state・PID のいずれかで確認できたものだけに使う。CI が緑、deploy が成功、だけでは移行済みとしない。
- 旧経路の削除は、同じ部品の docich 版が本番で動いている実測の後に行う。
