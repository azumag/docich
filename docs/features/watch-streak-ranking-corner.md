# 連続視聴ランキングコーナー — Twitch視聴記録のランキング

- Status: 実装済み（2026-12-23 オーナー依頼）。5分のごく短い枠で、前後の
  インターバルも5分（`duration_class = "very_short"`、`very_short_gap_minutes = 5`）。
- 関連実装:
  - `src/docich/watch_streak_leaderboard.py`（視聴記録の解析・台帳・ランキング）
  - `src/docich/watch_streak_view.py`（読み取り専用 960×540 view）
  - `src/docich/watch_streak_corner.py`（GameSwitch slot 上の有界な表示 lifecycle）
  - `src/docich/adapters/watch_streak_program.py`（`watch-streak-view` program adapter）
  - `scripts/comment/comment.sh` / `comment_runtime_policy.sh` / `chat_worker.sh`（チャット取り込み時の記録フック）
  - `src/docich/corner_catalog.py` / `corner_rotation.py` / `corner_adapters.py`（rotation 登録）
  - `config/docich.soren-live.toml`（production catalog 行と5分ギャップ）

## 1. 何を作るか

Twitchの視聴記録（watch-streak）で通知される連続視聴回数を記録し、
連続視聴回数の多い視聴者をランキングとして配信の1コーナーに表示する。

- コーナーID: `watch-streak`
- 表示名: 連続視聴ランキング
- 画面: `watch-streak-view`（標準のゲームビューポート `(0,90,960,540)`。
  ステータス枠・通知枠は覆わない）
- 表示時間: 5分（`duration_minutes = 5`）
- 終了後ギャップ: 5分（`very_short_gap_minutes = 5`）
- 読み上げ: あり（`audio_enabled = true`）。コーナー開始時に1回、上位3名を読み上げる
- 自動ローテーション対象（`enabled = true`、`manual_only` なし）。WebUIからの
  手動予約・停止も既存の共通キュー経路で行える。

## 2. データ源と記録

### 2.1 チャットコメントの視聴記録行

`games/soviet_now/twitch_chat_daemon.sh` は Twitch IRC の `USERNOTICE`
（`msg-param-category=watch-streak`）を次の形で `raw.log` へ流す。

```
[視聴記録] <display-name>: <N>連続視聴を達成しました
```

この行は通常のPRIVMSGと同じく `twitch_chat.sh fetch` でサニタイズされ、
`tmp/twitch_comments.txt`（pending由来のプレーンバッチ）へ出る。
docich側の `scripts/comment/comment.sh` の `_record_watch_streak_from_comments`
が、Twitchの fetch 直後（`generate_comment_response`、`_comment_debounce_fetch`、
および生成中の `chat_worker.sh` 直接fetch）にこのファイルを
`docich.watch_streak_leaderboard record-lines` へ渡す。

- 数値の無い `[視聴記録] <name>: 連続視聴記録を達成しました` は記録しない
  （推測で数値を作らない）。
- 本文の表示名は NFKC・制御文字除去・空白正規化・80文字上限で保存する。
  キーは表示名の casefold 正規化で、同じ視聴者の表記ゆれを1件にまとめる。
- 新しい観測値はその視聴者の最新値として上書きする（連続視聴が途切れた後の
  低い値も正当なリセットとして扱う）。同じバッチの再処理は冪等。
- 記録に失敗してもコメント応答・配信は止めない（fail-open）。

### 2.2 台帳

`<state_dir>/watch_streak_leaderboard.json`（`schema = 1`）。

```json
{"schema":1,"viewers":{"nimdavirus":{"name":"nimdavirus","streak":50,"updated_at":0}}}
```

- 書き込みは `locks/watch-streak-leaderboard.json.lock` の排他lockの下で
  read-modify-write し、0600の一時ファイル + `os.replace` で原子的に置換する。
- 壊れた台帳・シンボリックリンク・上限超過（256 KiB、2000名）は fail-closed。
  壊れた台帳を上書きしない。
- 表示・診断に使うのは公開表示名と連続視聴回数のみ。トークン等は扱わない。

### 2.3 初期値

2026-12-23 オーナー指定の初期値として `nimdavirus` さん = 50連続視聴 を
`INITIAL_ENTRIES` に持つ。台帳にその視聴者の記録がまだ無いときだけマージし、
実際の観測値が記録された後は上書きしない。

## 2.4 読み上げ

コーナー開始時に1回、`watch_streak_narration.py` が共有音声キュー
（`soren_output.enqueue_audio_text`、context `watch-streak:ranking`）へ
次の1発話を投入する。

- 定型: 「連続視聴ランキングの発表です。第1位、同志○○、NN連続視聴。…Twitchの視聴記録から集計しています。」
- 上位3名まで。表示名は24文字上限、発話全体は300文字上限。
- 記録が空のときは「まだ記録された視聴者がいません。」と読む。
- 読み上げの成否はbest-effortで、失敗してもコーナーは止めない。
- ランキング画面が同じ内容を表示するため、eventOverlayへの重複カードは出さない。
- 読み上げ完了を理由にコーナーを早期終了せず、5分の表示枠を維持する。

## 3. ランキング表示

- 並び順: 連続視聴回数 降順 → 正規化表示名 昇順（決定的）。
- 表示: 上位10件（`DEFAULT_LIMIT`）。順位 / 表示名 / 連続視聴回数。
- ビューは loopback の `/api/watch-streak` を2秒ごとに読み、HTMLは
  `<html lang="ja" translate="no">` と notranslate メタを宣言する。
- 台帳が壊れている・読めないときは view API が 503 `ok:false` を返し、
  adapter の preflight は切り替えを開始せずに失敗する（検証不能な画面を出さない）。

## 4. コーナー lifecycle

`WatchStreakCornerManager` は既存の 予想王/同志カード と同じ GameSwitch
slot lifecycle を使う。表示中は台帳を書き換えず、duration 上限（5分）または
明示stopで元の画面へ復帰する。再起動時は durable state から開始・復帰を再開し、
operator が別画面へ移した場合は上書き復帰せず `interrupted`
（`operator-moved-during-watch-streak`）として記録する。

## 5. 検証

- `tests/test_watch_streak_leaderboard.py`: 解析・初期値・ランキング・冪等性・
  壊れた台帳の fail-closed。
- `tests/test_watch_streak_view.py`: HTML/API・境界・preflight・標準ビューポート。
- `tests/test_watch_streak_narration.py`: 読み上げ文面・上限・音声opt-in・失敗時。
- `tests/test_watch_streak_corner.py`: catalog検証・5分lifecycle・読み上げ1回・停止・復帰。
- `tests/test_watch_streak_recording.py`: チャットfetchフックの記録。
- `tests/test_broadcast_view_standard.py`: 翻訳UI抑止標準への登録。
