# soren game (Unity WebGL)

`soren game` は docich の `soren` アダプタで扱う。本番のゲーム実行・戦略AI・改善・
音声・workerの起動は `soviet_now` が所有し、docich は game-only lifecycle の broker を
通して境界・停止・復帰を要求する。docich は `start_all.sh` をゲームの起動コマンドにしない。

本ページは要約。詳細は
[docs/games/sorengame.md](https://github.com/azumag/docich/blob/main/docs/games/sorengame.md)、
`docs/adr/0006-soviet-game-only-repository-boundary.md`、
`docs/adr/0007-direct-stream-single-owner-supervisor.md`、
`docs/operations/common-migration-ledger.md` を参照する。

## 設定と責務

`config/games/sorengame.toml` の要点:

```toml
[game]
name = "sorengame"
title = "soren game (Unity WebGL)"
adapter = "soren"
submodule = "games/soviet_now"

[soren]
root = "/home/ubuntu/soren"

[lifecycle]
require_round_boundary = true
boundary_timeout_s = 3600

[agent]
enabled = false

[jev_corner]
enabled = false
one_game = true
```

- `soren` アダプタは、Sorenの `games/soviet_now/lib/game_lifecycle.py` broker と
  `game_lifecycle_control.sh` を呼び、試合終了の境界・明示stop・資源解放・復帰の
  identityを照合する。`agent.enabled = false` は、ゲーム内の操作AIをdocichのagent
  windowで二重に動かさないためである。
- 本番のSorenは `soren-runtime.service` が所有し、`:99` のXvfb、`soren_null` の
  PulseAudio、ゲーム（Chrome/Unity/Playwright/CDP）、戦略・改善・音声・コメントなどの
  workerを動かす。配信エンコーダは `docich-stream.service`、共有オーバーレイは
  `docich-shared-overlay.service` が所有する。
- `start_all.sh` はdisplay・audio・stream・supervisorまで含むSoren全体の起動経路であり、
  docichのゲーム起動コマンドにしてはならない。docichから起動するのはgame-onlyの
  lifecycle経路だけである。
- `[jev_corner]` はJEV本編プレイヤー用の手動コーナー設定で、既定は無効。
  有効化しても実API・本番配信への接続をこの設定だけで行わない。
- `config/games/soren91.toml` の `soren91` は別ゲーム・別アダプタ（リモートレンダラー）で、
  コーナー `meriken` から使う。soren game とは混同しない。

## コーナーと背景実行

- soren game は共通ローテーションのコーナーカタログには載せず、Sorenの背景ゲームとして
  動き続ける。コーナー開始時は `soren` アダプタがSorenへ境界待ちと停止を要求し、
  コーナー終了後に復帰する。ゲームの停止・再起動を配信基盤の停止へ伝播させない。
- コーナー中もSorenのゲームをバックグラウンドで続ける「background play / yield」は
  `docs/adr/0009-sorengame-background-play.md` の提案段階であり、既定は現行どおり停止である。
  実装されていない機能として前提にしない。
- ゲーム切替・コーナー復帰のタイトル/カテゴリは、Soren側の `update_stream_game.sh` が
  `[twitch]` 定義（Soren Game）を使って更新する。詳細は [[配信基盤|Streaming]]。

## マルチリポジトリと共通部品

- `games/soviet_now` はgit submodule（`azumag/soviet_now`）で、本番で使う版はdocichの
  gitlinkが固定する。soviet_nowのmainを更新しただけでは本番は変わらず、docichの
  gitlink更新PRとowner-only VM gatewayの投影を通す（[[反映と監視|Deploy-and-Monitoring]]）。
- docich側は配信エンコーダ、共有オーバーレイ、BGM、TwiCa共通前景、コーナーローテーション、
  コメント分類器・視聴者記憶・プロンプト・翻訳・出力ガード・VOICEVOX合成・字幕・
  LLMディスパッチなどの共通部品を正本として持つ。soviet_now側はゲーム固有処理と、
  音声・ラジオ・コメント・改善workerの起動管理を担う。
- 未移行の互換経路と削除条件は `docs/operations/common-migration-ledger.md` に記録されている。
  モデルチェーンの現在値は [[AIモデルの使い分け|AI-Models]] と
  `docs/operations/model-chain-inventory.md` を参照する（本ページでは個別モデルを列挙しない）。

## 関連ページ

- [[アーキテクチャ|Architecture]] — 責務境界とプロセスモデル
- [[ゲームライフサイクル|Game-Lifecycle]] — Soren側の二相ハンドオーバー
- [[ゲーム切替機構|Game-Switch]] — docich側の切替トランザクション
- [[配信基盤|Streaming]] — 配信エンコーダとタイトル更新
- [[対応ゲーム|Games]] — ゲーム一覧
