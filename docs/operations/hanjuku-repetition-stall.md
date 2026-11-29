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

## 実プレイ30分間の無進捗検知（docich#5884）

コーナーループが、実際にプレイしている時間だけを積算し、30分間（`PROGRESS_STALL_ALERT_SECONDS = 1800`）前進が無ければ自動で issue を起票する。観測・入力・brain の判断経路は変えない。

### 計測場所

`src/docich/hanjuku_progress_stall.py` の `tick()` を、`retro_corner.py` の `hanjuku_periodic.tick(...)` 直後に、`is_original(game)` のときだけ try/except で呼ぶ。`hanjuku_run.observe` はエージェントとコーナーの2プロセスが input_gate 内で共有し、brain は観測ごとのサブプロセスなので、どちらにも計測を置かない。

`hanjuku_bot.json` はコーナーが1回だけ有界読みし、進捗時計と既存の `bot_chart` 表示の両方へ渡す。この変更はコーナーワーカーの再起動で反映される（hot-load の対象外）。

### 進捗の定義

時計を0へ戻し、そのエピソードのラッチを解除するのは次のいずれかだけ。

1. `hanjuku_progress.policy_cleared(policy)` が保存済みの最大値を超えた。セーブのロードで章が戻った場合や、resume で章を引き継いだだけの場合は前進ではない。
2. 章ごとに「一度でも保持した城名」の集合へ新しい名前が加わった。失城→奪還や resume 後の再観測は前進ではない（`captured` は章スコープで resume 時に空になるため、件数比較は使わない）。本城（`hanjuku_chart.home_castle(chapter)`）は最初から自軍で、通常は `captured` に載らないが、失ってから奪還すると名前が追加される。そのため本城は常に保持済みの基準へ含め、奪還を前進にしない。
3. `hanjuku_chart.speedrun_enabled(chapter)` が真の章に限り、`hanjuku_chart.orders(chapter)` の step ID が初めて `launched` になった。既定では第4話だけが対象。

次は前進に含めない。本文の診断情報としてだけ載せる。

- month、gold、戦闘数、ボスHP、`summary()['chart_step']`、`orders_launched` の増減。
- チャートが廃止された章の step 変化。機械 step ID（`_mechanical_step`）は probe ごとに新しくなるため、これも前進にしない。
- 既定では `boss_victories` も前進に含めない。

加算は `run.playing is True` かつ `run.gameplay_seen is True` で、`terminal_reason` と `terminal_candidate` が無いときだけ。加算量は前回 tick からの wall 時刻差とし、15秒（`MAX_SAMPLE_GAP`）超または負なら加算せず起点を取り直す。一時停止など加算条件を外れた観測では起点を捨てる（`last_wall=None`）。復帰後の最初の観測は新しい区間の起点になるだけで、停止中・復帰までの時間は加算しない。`hanjuku_bot.json` が読めない（`AdapterError`）、`decision_trace` の identity が一致しない、`policy` が無い場合は、時計を進めずリセットもしない。

### 永続化とリセット条件

- 保存先は `state_dir/hanjuku_progress_stall.json`（`atomic_write_json`、有界読み、symlink 拒否）。runtime 配下では resume の新 generation を跨げないため state_dir に置く。
- 保存内容は game、runtime_id、generation、累積秒、最終 wall、クリア章の最大値、章ごとの城名・チャート step のベースライン、ラッチ、最後の前進、跨いだ generation の一覧。
- 新しい runtime を初めて見たとき、累積とベースラインを持ち越すのは「receipt が読めて `start_mode == 'resume'`、`new_game` が真でなく、receipt の `source_boundary` が dict で、その `runtime_id` / `generation` が保存状態の runtime / generation と一致し、現在の generation が保存済み generation より大きい」場合だけ。resume の取得元は明示 resume の `resume_from` や manual_forced_stop 後の rewind で保存状態の runtime と異なりうるため、取得元 runtime の一致を必須にする。それ以外は全てリセットする。具体的には `start_mode == 'fresh'`（明示的な新規ゲーム、suspended の非明示 resume、`manual_forced_stop`、境界なし）、receipt が無い・読めない、`new_game is True`、取得元 runtime / generation の不一致、generation が保存値以下、がリセット対象。`game_clear` は receipt に入りえないため判定に使わない。
- 新しい runtime を最初に見た tick では `last_wall` を `None` にして、旧 runtime との間の停止時間を実プレイとして加算しない（累積秒とベースライン自体は resume で持ち越す）。
- resume は `hanjuku_resume.prepare` / `claim` により必ず新しい generation の runtime になる。同じ runtime 内で generation を跨ぐことはない。

### 起票・ラッチ・cooldown

- 実プレイ累積1800秒で `fault_issue.note_fault(kind='progress_stall', signature='progress_stall:ch{N}', threshold=1, progress=...)` を呼ぶ。`KIND_PROGRESS_STALL` は `fault_issue.py` に定義する。
- エピソードごとに1回だけ起票するラッチを持ち、累積秒は保持する。同じエピソードが続く場合は実プレイ6時間（`PROGRESS_STALL_REPEAT_SECONDS`）ごとに再通知し、同じ fingerprint なので既存 issue へのコメントになる。
- `note_fault` の cooldown は、前進で再武装した後の新エピソードでは「このエピソードが始まってからの経過時間」=`max(0, now - episode_started_at)` を渡す。`episode_started_at` は `last_progress.at`（前進で再武装した時刻）、無ければ `now - 累積秒` から逆算する。前のエピソードの `hanjuku_faults.json` の `reported_at` はこの時刻より前なので無視され、同じエピソードの起票が `_save` 失敗などでラッチ永続化前に再試行されても note_fault 側で抑止される。同一エピソード内の6時間ごとの再通知は常に `21600` を渡す。ラッチの管理はこのモジュールを主とする。
- `note_fault` の結果が `reported` / `recorded` のときだけ「報告済み」としてラッチし、次回を累積+6時間にする。`counted` / `fault_write_failed` / 例外のときは報告済みにせず、累積+300秒（`PROGRESS_STALL_RETRY_SECONDS`）後に再試行する。
- `COMMENT_COOLDOWN_BY_KIND['progress_stall'] = 21600`。`file_issue` はコメントが無いと cooldown を見ないため、主な二重起票の防御は上記のラッチと、GitHub 側の既存 issue へのコメント cooldown とする。
- GitHub 側のコメント cooldown は最新コメントからの壁時計6時間で判定され、signature は章単位のため fingerprint が同じになる。Issue 作成 → 2つ目のエピソードでコメント → 3つ目がそのコメントから6時間以内、の場合は `status='cooldown'` で投稿されず、progress 側は報告済みとしてラッチする。この制約は既知であり、6時間以内の3つ目のエピソードは GitHub 上に追加コメントされない。
- 「報告済み」は `note_fault` が `reported`（detached な gh filer の起動成功）または `recorded`（incident のローカル記録）を返したことを指し、GitHub への投稿成功までは確認しない。これは既存の起票パイプライン（`brain_error` / `y_jump_stall` / `screen_stalled` など全 kind 共通）の性質で、filer の結果は `hanjuku_month_audit_issue.log` に残る。起動後に gh が一時エラーで失敗した場合、このモジュールは再試行しない（incident はローカルの incident ログに残る）。月次監査の `watch` が常駐していれば sealed incident を再提出できるが、本番での常駐は未確認。投稿結果を非同期に返して再試行する機構は共通パイプラインの変更になるため、本件の範囲外（別 Issue）。
- 本文には累積秒、最後の前進の種類と時刻、chapter / month / captured / chart_step / orders_launched / phase、wins / losses / unclassified、跨いだ generation、証拠（`hanjuku_decisions.jsonl`、`hanjuku_events.jsonl`、`hanjuku_frames/`）を残す。

### 未確認事項

- `hanjuku_bot.json` の有界読みが `AdapterError` になる時間帯（brain の書き込み競合など）の実測頻度。読めない間は `last_wall` を更新しないため、次の tick までに15秒以内で読めるようになると、読めなかった間も加算されうる。
- 新しい runtime の最初の tick が bot 不読で早期 return した場合、`last_wall=None` は保存されず旧 runtime の値が残る。通常は再起動に15秒超かかるため次の成功 tick では加算されないが、15秒以内に読めるようになった場合は再起動時間を加算しうる。
- `chapter_evidence` の反映が遅れた場合、クリア章の増加を検出できず、実際には前進していても累積が続きうる。
- resume の `start_mode='fresh'`（suspended 後）でバッテリーセーブが新しい generation に残るか。残る場合、クリア章や城名のベースラインが実プレイとみなされないかは実機で未確認。
- 第4話以外の章で `DOCICH_HANJUKU_SPEEDRUN_CHART=1` を設定した場合の step 前進の扱い（既定では第4話のみ）。
- 実ROM上での30分無進捗の検出率・誤検知率。

### テスト

```sh
PYTHONPATH=src python3 -m pytest -q tests/test_hanjuku_progress_stall.py \
  tests/test_hanjuku_stall_alert_60s.py tests/test_hanjuku_stall_checkpoint.py \
  tests/test_hanjuku_semantic_stall.py tests/test_hanjuku_fault_issue.py \
  tests/test_retro_corner.py tests/test_hanjuku_month_audit.py
```

新規テストは、時計が進まない条件、前進でない事象、前進である事象、30分で1回だけの起票、6時間後の再通知、resume generation の引き継ぎと fresh / receipt 無し / new_game / generation 後退でのリセット、前進後の再武装、起票失敗時に報告済みにしないこと、`note_fault` をモックしない統合（`DOCICH_DISABLE_ISSUE_FILER=1` + `file_issue(..., dry_run=True)`）を対象にする。
