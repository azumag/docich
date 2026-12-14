# 半熟英雄: 画面・実入力の反復ループによる停滞終了

## 目的

2026-10-14のオーナー依頼: 単一画面の停滞だけでなく、複数の画面や操作を巡回するループも検知し、既存の停滞時と同じくセーブして一旦終了し、再起動に備える。

月初メニューなどの個別の根本原因修正を置き換えず、再発時の安全網とする。戦略・兵士補充・卵回復の規則には触れない。

## 判定

- フルRGB画像のSHA-256、認識phase、直前の観測以降に実際に送信された入力の順序を組にする。予定した入力だけでは証拠にしない。ボタン保持時間だけの違いは進行とはみなさない。
- 連続する同じ組は1段階に圧縮する。画面に滞在する観測回数が多少違っても周期を追跡する。
- 2〜24段階の同じ並びが少なくとも4周し、その連続した周期区間が既存の`STALL_SECONDS`（300秒）以上続いた場合、次の周回完了時に停滞を確定する。
- 同じボタンだけ、同じphaseだけ、入力のないアニメーション、短い反復だけでは周期停滞にしない。従来の静止画面・入力途絶の判定は別に維持する。
- 15秒を超える観測欠落、一時停止、時計の巻戻り、確認された戦闘の開始・終了では履歴をリセットする。新しい画面や入力順序が周期に一致しなければ候補を破棄する。
- 履歴は最大96段階。runtime/generation/leaseは既存`hanjuku_run.load()`の照合に従い、別世代へ引き継がない。新しい実行では新たに判定する。

これは完全一致する画面・入力列の検出であり、画像が毎回異なるアニメーションや24段階を超えるループ、見た目が似ているだけの意味的なループまで検出できるとは扱わない。フル画像を使うため、画面上のHP・資金・台詞等の変化を無視して同一状態へ丸めない。ROM実画面での検出率と誤検知率は別途実測が必要。

## 既存の保存・終了契約

終了理由は互換性のため`screen_stalled`を使用し、`terminal_evidence = repeated_screen_input_cycle`で単一画面の停滞と区別する。新しい強制終了経路や再起動ループは作らない。

`hanjuku_run.terminal()`は保存前・cleanup前に周期証拠を再検証する。その後は既存のRetroArch停滞終了経路により、対象世代のチェックポイントを保存・検証してから終了する。保存失敗・欠損・変更時に正常終了扱いや未保存の強制停止へ進めない。配信エンコーダ、共通音声、他ゲームの制御は変更しない。

この変更は「セーブして停止し、既存の再開処理へ渡せる状態にする」まで。停止直後に同じ状態を無限に自動再起動する機構は追加しない。

## 観測項目と互換性

`hanjuku_run.json`に次を追加する。

- `repetition`: 上限付き周期履歴と候補。周期・周回数・開始時刻・最後の周回完了時刻を含む。
- `repetition_input`: 実入力をまとめる一時的なハッシュ。次の観測で消費して空に戻す。
- `repetition_evidence`: 確定した周期長、周回数、継続秒数、周期のハッシュ。未確定時はnull。
- `frame_unchanged_since` / `frame_unchanged_seconds`: 従来の2画像以内の点滅を含む、文字どおりの画面停滞時計。

既存の`unchanged_since` / `unchanged_seconds`は通常時には従来の画面停滞時計を維持する。周期停滞で終了するフレームだけ、検証済みの反復区間の開始時刻・実際の継続秒数を記録する。固定値300を捏造するものではない。静止時間と周期時間を区別する表示・調査では`terminal_evidence`と`frame_unchanged_seconds`を見る。

終端の`hanjuku_events.jsonl`にも周期の要約と実際の画面停滞時間を記録し、既存同様、終了状態を書き込む前にログをfsyncして終了画像を保存する。

## テスト

```sh
python3 -m pytest -q tests/test_hanjuku_repetition.py tests/test_hanjuku_repetition_run.py tests/test_hanjuku_repetition_checkpoint.py tests/test_hanjuku_stall_checkpoint.py tests/test_hanjuku_script.py
```

新規テストは、周期検知・継続時間・4周条件・滞在回数の違い・進展・入力記録なし・観測欠落・pause・時計巻戻り・履歴上限・不正証拠・別lease・旧静止判定・保存成功/失敗・保存の冪等性・cleanup後のセーブ保持を対象にする。既存CIの`tests/`全探索で実行する。

実装時のローカル検証: 周期検知の単体42件は成功。観測・JSON保存・終端再検証を含む12件は周辺依存を代替したローカルハーネスで成功。合計54件。このハーネスの成功を実アダプターや実ROMでの成功とは扱わない。実アダプターを使う新規3件、既存停滞関連、全体CIは正規リポジトリ環境で別途確認する。

## 30分間 進捗なし Issue（owner 依頼 2026-11-29 / #5884、#5885 追補）

画面が変わらない停滞（screen_stalled_60s）とは別に、**進捗が前へ進まない**状態を監視する。

### 前進の定義（#5885 追補）

タイマーを 0 に戻すのは、次の実際の前進を観測したときだけ。

- **クリア章数**: `hanjuku_progress.policy_cleared(policy)` が整数になった最初の観測は
  `cleared_max` の基準化だけを行い、前進にしない（読めない間は 0 で埋めない）。
  以後 `cleared_max` を超えたときだけ前進する。セーブロード等で章が巻き戻っても `cleared_max` は下げない。
- **章**: `chapter_max`（これまで見た最大章）を持ち、最初の観測は基準化だけ行う。以後、より大きい章を
  初めて見たら `kind='chapter'` で前進する（`chapter_evidence` が無い章でも章の前進を取りこぼさない）。
  cleared の増加と同時に起きた場合は `cleared` を優先する。
- **城**: 章ごとに「一度でも保持した城名」の集合を持つ。新しい名前が加わったときだけ前進する。
  `hanjuku_chart.home_castle(chapter)` は常に集合へ含めるため、本城を失って奪還しても前進にならない。
  章を初めて見たときは、その時点の `captured` を基準にし前進にしない。集合は 96 件まで。
- **チャート**: `hanjuku_chart.speedrun_enabled(chapter)` が真の章だけ、`hanjuku_chart.orders(chapter)`
  の step ID が `mem['plan']['orders'][step] == 'launched'` に初めてなったとき（`chart_step`）。
  集合は 96 件まで。既に記録済みの step の launched/pending 往復や、チャート外の機械 step ID は前進にしない。

前進とみなさないもの: 月の経過、所持金、戦闘数・勝敗、ボス HP、`battle.step` / `plan.active` の変化
（`chart_step` の巡回）、`orders_launched` の増減、機械 step ID の変化、城を失って取り返しただけの
`len(captured)` の増加。これらは内政ループや同じ城への特攻敗北ループを検知するために意図的に除外する。

既存の状態キー `[chapter, len(captured), chart_step]` は incident の診断表示
（`progress.captured` / `progress.chart_step`）にだけ残し、前進判定には使わない。
incident の `progress.last_progress` には最後に前進した種別
（`cleared` / `chapter` / `castle` / `chart_step`）と時刻を残す。

### 加算と一時停止

- **実プレイ時間のみ**加算する（playing かつ gameplay_seen）。タイトル・停止中・他コーナーは数えない。
- 本番の実プレイ状態は bot 状態（`after`）ではなく corner の run 状態（`meta['hanjuku']`）にある。
  `brains/hanjuku/bot.py` は `month_audit.observe(..., run=meta.get('hanjuku'))` として渡し、
  `_progress_stall_observe` は run が dict ならその `playing` / `gameplay_seen` / `phase` を使う。
  `terminal_reason` または `terminal_candidate` が真の run は非プレイ扱い。run が無い呼び出しだけ、
  後方互換で bot 状態の同キーへフォールバックする。incident の `phase` も run を優先する。
- 無進捗監視は `month_audit.observe` の「章・月が読める」必須チェックより前に、他の tracker とは別に
  例外を隔離して1回だけ呼ぶ。前進の判定に月は使わないので、チェックポイント再開直後など月が読めない観測でも
  時計を進め・resume 引き継ぎを行う（月が読めるまで止まらない）。
- 起票の起動は1記録につき1回。`record_incident` の `on_sealed`（bot が `spawn_issue_filer` を渡す）がある場合は
  そのコールバックに任せ、監視本体は直接起動しない。コールバックが無い呼び出しだけ直接 `spawn_issue_filer` を呼ぶ。
  二重に起動すると、既存 Issue の確認と投稿が直列化されず重複投稿になりうる。
- identity が不完全（`runtime_id` が str でない、または `generation` が int でない）な観測では、
  状態を読まず・書かず・resume 引き継ぎもせず `None` を返す。次の観測でやり直せる。
- 非プレイの観測では、状態ファイルに `last_at` が残っていれば `last_at=None` へ書き戻す。
  復帰後の最初の観測は起点を取るだけで、停止中・他コーナーの空白は加算しない。
- 1 観測あたりの加算は最大 300 秒（`PROGRESS_STALL_MAX_SAMPLE_GAP`）。それ以上空いた観測は実プレイとみなさない。
- 守備戦の観測時間は加算しない。`battle.side == 'defense'`、または戦闘中の城が現章の
  `castle_ownership` で `own`（所有観測が無い場合は `captured` 所属）と分かる戦闘は、敵の攻勢に
  占有されている時間であり、次の攻撃や移動を進められない外部要因として扱う。守備勝利は前進にしない
  まま残し、側面が未分類の路上戦闘や攻撃戦は従来どおり加算して、戦闘が続くだけで監視が無効化される
  ことを防ぐ。いずれの戦闘中も起票自体は戦闘結果まで待つ従来の境界を維持する。
- 30 分（`PROGRESS_STALL_ALERT_SECONDS = 1800`）で `_progress_stall_incident` を作り、既存の
  `month_audit.record_incident` / `spawn_issue_filer` 経路で Issue を作る。
- 署名は `progress_stalled_30m:ch{chapter}`。監視側の再発行 cooldown は 3600 秒
  （`PROGRESS_STALL_COOLDOWN_SECONDS`）で、起票パイプラインの
  `COMMENT_COOLDOWN_BY_KIND['progress_stall']` も 3600 秒。`PROGRESS_STALL_*` の上限値と cooldown は変えない。
- 画面停滞の検知（screen_stalled_60s）と本件は別軸であり、両方を残す。

### 状態と resume 引き継ぎ

- 状態は runtime 配下の `hanjuku_progress_stall.json`。読み込みは 64 KiB 上限の通常ファイルだけで、
  symlink は無視（空状態扱い）、破損時は空状態から再開する。
- 状態は runtime ごとに分かれる（resume は必ず新しい generation の runtime になる）ため、そのままでは
  ランを跨げない。自 runtime に状態ファイルが無い最初の観測で `runtime/hanjuku_resume.json` の receipt を
  読み、次をすべて満たすときだけ取得元 runtime の状態を引き継ぐ。
  - `start_mode == 'resume'` かつ `new_game` が真でない
  - receipt に `runtime_id` があれば現在の runtime ディレクトリ名と一致し、
    `status` があれば `claimed` か `verified`
  - `source_boundary` が dict で、`runtime_id` が命名規則
    （`^g[1-9][0-9]*-[a-f0-9]{6,32}$`）に一致し、`generation` が int。
    `runtime_id` の `g<N>` の N は `generation` と一致する
  - `source_boundary.generation` が現在の identity の generation より小さく、
    `source_boundary.runtime_id` が現在の runtime と異なる
  - 取得元ディレクトリ `runtime.parent / <runtime_id>` 自体が symlink でなく、
    その `hanjuku_progress_stall.json` が通常ファイルで読める
    （無い・symlink・読めない場合は新規）
- 引き継ぐのは `accum` / `cleared_max` / `chapters` / `reported_at` / `last_progress` / `key`。
  `last_at` は必ず None にして起点を取り直す（runtime 間の空白は加算しない）。
  引き継いだ旨は `carried_from`（取得元 runtime_id）として状態に残す。
- 引き継ぎ直後に非プレイ観測が来た場合も `accum` は保持し、`last_at=None` の書き戻しは 1 回だけで、
  続く非プレイ観測では重複して書き込まない。
- fresh 起動（`start_mode` が resume でない、receipt 無し、`new_game`、取得元 generation が自分以上、
  取得元 runtime_id が自分と同じ）は引き継がない（新規ゲーム）。同一 runtime 内でプロセスが入れ替わっても
  状態ファイルは残るが、resume を跨ぐ累積は上記の receipt 条件に依存する。

### 未確認事項

- 実 ROM での検出率・誤検知率は未計測。城名集合・章クリア・チャート step の発火が実プレイのどの程度を
  捉えるかは別途実測が必要。
- fresh 起動でバッテリーセーブが残るかは未確認。fresh 起動は引き継がない前提で実装しており、実際に
  セーブが残る環境では「新規ゲームなのに前回の進行が残っている」ように見える可能性がある。
