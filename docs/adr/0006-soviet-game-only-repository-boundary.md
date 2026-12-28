# ADR: soviet_now をソ連ゲーム専用に縮小し、配信共通基盤を docich に移す

- 状態: **段階的移行を継続中**（2026-12-28 更新）。第1段階（表示テンプレート）は本番適用済み。第2段階は主要な表示データ整形・overlay renderer/workerがdocich正本へ移り、direct live pathの個別観測と残るfallback整理が継続中。第3段階の shared overlay service は本番移行済み（旧実装撤去も `soviet_now#991` で完了）。第4段階の音声・ラジオ・コメント・BGMはdocich委譲またはowner切替の本番実測済み。ADR 0007 段階 F/G（旧 `direct_stream` / OBS 残骸撤去）は `soviet_now#1074` で完了。`#826` prepass バイパスは外部ゲームコーナー汎用・既定 ON で適用済み。radio-archive / title-day はimplementation委譲済みで unit/runtime config が残り、podcast / 非ゲーム worker 群は未移行。**最終形は soviet_now をソ連ゲーム専用にし、他ゲームの表示・配信共通コード・旧互換経路を残さない完全分離**とする（台帳: `docs/operations/common-migration-ledger.md`）。
- 所有者: 共通配信・音声・オーバーレイ・ゲーム切替・半熟英雄などは **docich**。ソ連ゲームの盤面、ルール、戦略、ゲーム固有の入力と評価のみ **soviet_now**。
- 原則: データ・契約の変更は生存するゲームと共通FFmpeg／音声を止めず、互換経路と回帰テストを伴う。独立の運用系に二重の「正典」を残さない。

## 責務と移行対象（現行のコードに基づく）

| 所有先 | コンポーネント例 | 移行 |
| --- | --- | --- |
| soviet_now | `soviet_local.mjs` の Unity WebGL入出力、`strategy.py` / `strategy_runner.py`、`analyze_board.py`、`soren_loop.sh`、`soren91/`、ソ連ゲーム専用観測／戦略 | 保持。ただし混在する配信部分を切り出す |
| docich | `overlays/direct_broadcast_overlay.html`（配信レール、半熟英雄速報／チャート） | **本PRで正典コピーを追加**。次のSoren互換PRでdocich版を優先して参照 |
| docich | `lib/direct_overlay.mjs`、`lib/direct_broadcast_overlay.mjs`、`lib/shared_overlay.mjs`、`shared_overlay.mjs`、`generate_*_overlay.*`、`overlay_notify.sh` | ゲーム固有stateを入力契約に分離してから移管 |
| docich | encoder、shared overlay、配信用 `deploy/`、TwiCa/RTMPS、監視と復旧（旧 `lib/direct_stream.py` / `direct_stream.sh` / OBS integration は撤去済み） | 既存のdocich配信サービスへ統合済みで、encoder所有権は `docich-stream.service` へ切替済み。現行必須の nginx-rtmp relay は残置 |
| docich | `broadcast/`、`workers/radio_worker.sh`、`say_enqueue.sh`、VOICEVOX/TTS、コメント・YouTube/Twitch連携、汎用リレー／通知 | producer/consumerの契約・フェンス・queue・永続化先を照合し段階的移管 |
| docich | 半熟英雄、NetHack、その他ゲーム固有の配信表示／制御 | ソ連ゲームrepoには追加しない |
| docich | podcast（`deploy/podcast/`）、radio-archive、title-day、非ゲーム常駐 worker（chat/youtube/kick/audio/radio/prediction/poll/goal/stream_noon_audit 等） | ソ連ゲーム固有ではない配信共通要素。soviet_now に残存するが最終形では docich へ移管（台帳 §3・§8） |

## 移行の順序

1. **表示テンプレート**（本PR）: `docich/overlays/direct_broadcast_overlay.html` を追加し、`soviet_now` のHTMLと同一の既知良好版を採用。次のSoren側PRは `DOCICH_ROOT/overlays/direct_broadcast_overlay.html` を優先。明示パスは尊重し、docich未配備なら旧ファイルへfail-openする。
2. **表示データ／読み取り側**: `lib/direct_broadcast_overlay.mjs` の汎用state整形・半熟英雄表示をdocichへ。soviet_nowのgame adapterはゲーム固有の情報だけを配信契約へ提供する。Chromium合成／配置／state fencingを実フレームで検証。
3. **共有配信service**: FFmpeg、Xvfb、オーバーレイservice、外部ゲームのpresentation、TwiCa、OBS、監視をdocichに寄せる。service起動の所有権切替は冪等で、片系が動く状態で二重起動しない。
4. **音声・ラジオ・コメント**: worker、TTS、queue、radio、ニュース、コメント連携をdocichへ。queueロック、再生のruntime fence、ソース別dedupe、停電復旧を互換テストで守る。
5. **掃除と境界固定**: soviet_now側から不要になった共通コード／テスト／workflowを削除し、ソ連ゲーム固有の公開インターフェースだけを維持。docichのsubmoduleは引き続きソ連ゲームへの依存として使用。

## 現状の実測

コードで確認できる事実（2026-12-02、docich `e68b9c40` / soviet_now `9d12e2b8`）:

- 第2段階の委譲経路がコード上存在する: `status_dashboard.py` → `lib/docich_corner_text_loader.py`、`lib/overlay_dashboard_cards.py`、`lib/docich_broadcast_state_loader.mjs` が `DOCICH_ROOT` 優先で docich モジュールを動的読込（失敗時はローカル実装へ fail-open）。docich 側の正典は `src/docich/soren_corner_stats.py` / `soren_corner_text.py` / `broadcast_dashboard_cards.py` / `broadcast_event_overlay.py`。
- `#826` prepass バイパスは外部ゲームコーナー汎用・既定 ON（soviet_now `aec128f34` / `64fe311e1`）。
- soviet_now には非ゲーム要素（`deploy/podcast/`、`deploy/radio-archive/`、`deploy/title-day/`、非ゲーム worker 群）が残存し、最終形では docich へ移す対象として台帳に記録した。
- ADR 0007 段階 F（旧 `direct_stream` 撤去）・段階 G（OBS 撤去）は `soviet_now#1074` で撤去済み（2026-12-20）。`install_direct_stream_relay.sh` / `deploy/soren-rtmp/` は現行必須インフラの nginx-rtmp relay 正本として残置。

VM 実測（shared overlay service は 2026-12-05 01:13 JST 実測、その他は最終実測 2026-11-09 18:00 JST、再実測待ち）:

- 表示テンプレート: 実描画は `/home/ubuntu/docich/overlays/direct_broadcast_overlay.html`。soviet_now 側のコピーはフォールバック。
- 表示 state: shared overlay の `/__soren_overlay/broadcast/state` は docich の builder が応答する（`nextCorner` を含む）。
- encoder: `docich-stream.service` が唯一の所有者（ADR 0007 段階 E 適用済み）。
- shared overlay service: **本番移行済み**（デプロイ基準 docich `291d169b`、gitlink bump PR #6172 適用済み）。2026-12-05 01:13:14 JST の切替はロールバック不要で成功した。
  - 中断時間: `systemctl` 切替 2.749 秒、`/healthz` down→全 ready 5.935 秒、X root 実フレーム欠け約 4.6〜5.2 秒。
  - 切替後: `docich-shared-overlay.service` は `active` / `enabled`（MainPID `3957649`、`resolved_unit=docich-shared-overlay.service`）。`/healthz` は `ready` / `browserReady` / `windowReady` / `layoutReady` / `overlayReady` がすべて `true`。
  - X11 `:99`: Shared overlay window `0x1400004`（PID `3957755`）、ゲーム窓 `docich-present-g1502-4fed04bc` は `0x2000008`（PID `3692698`）のまま。
  - PID 不変: encoder `docich-stream.service` (`3602539`)、Xvfb (`1095463`)、RTMP relay (`349239`)、`audio_worker` (`2368909`, `2369806`)、ゲーム関連 (`3692314`, `3692370`, `3692402`, `3692698`, `3697696`)。
  - 残件: 旧 unit の `disable` + `reset-failed` 整理は follow-up。旧実装のリポジトリ側撤去（PR 8）は `soviet_now#991`（2026-12-06）で完了済み。
- 音声・ラジオ・コメント: docich委譲への切替を本番実測済み。BGM: `docich-bgm.service` owner切替を本番実測済み。細かい留保と長期観測は台帳 §6 を正本とする。
- 半熟の表示データ整形: 本番で docich 版が実際に使われているかは VM 実測待ち（コード上は委譲経路あり）。

## 暫定互換と完了条件

- 表示の実行経路はまだ `soviet_now/lib/direct_overlay.mjs` にある。**本PRのHTML追加のみでは本番表示は切り替わらない**。
- 同期順は docich（HTML配備）→ soviet_now（docich優先のresolver）→ docich（submodule更新）。既存 `SOREN_DIRECT_BROADCAST_OVERLAY_HTML_FILE` が明示されている場合は優先されるため、配備時に確認する。
- 本番切替前後に、Soren表示・半熟英雄の左余白・四面readiness・画面crop・ゲーム切替・VM現物SHAを照合。encoder、ゲーム、音声のPIDを保持。VMデプロイ・再起動はこのPRに含めない。
- 旧パスの撤去はdocich版の実配信確認後に別PRで行う。旧ファイルを一括削除するとソ連ゲーム自身の起動・テスト・リカバリーが壊れるため禁止。
- **最終完了**: soviet_nowがソ連ゲーム固有の実装のみを保持し、共通コードの正典、CI、配布・実行serviceをdocichが所有する。移行期間は限定的に重複を許容し、期限なく二重保守しない。他ゲームの表示（半熟・NetHack 等）、配信共通の overlay service・音声・ラジオ・コメント・BGM、status 表示の renderer は soviet_now に残さない。旧互換経路は docich 版の本番実測後に削除する。
