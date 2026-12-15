# 半熟英雄: クリア（めでたし）検出の実画面検証とフォールバック (2026-12-16)

## 実測したこと

- 実 ROM を新規ゲームで起動し、上限付き（数十秒）で全フレームを実パーサ
  （`hanjuku_screen.parse`）で読んだ。「めでたし」が読めたのはエンディングではなく、
  名前入力前のオープニングだった。だいじんが「めでたし めでたしと……」と言い、
  phase は `concert` になる。フィクスチャは `tests/fixtures/hanjuku/new-game-opening-medetashi.png`。
- このため、従来の検出（文字があればクリアの印、一度付いたら消えない）では、
  新規ゲームのたびに印が付いた。その run が後でゲームオーバーになると、クリアとして終了していた。
  ローカル試走で 11-27 と 11-28 に「clear」と出たのはこのオープニングの読み取りで、
  エンディングで読めたことの証拠にはならない。
- 本番 VM では、クリアの印が付いた run も、クリアで終わった run も、まだ一つもない。
  本物のエンディング画面の読み取りは**未実測**。

## 変更 (v2028)

1. **検出の条件を絞った**: 「めでたし」を読んでも、次の 2 つを両方満たすときだけクリアの印を付ける。
   - この run でゲームプレイを観測済み
   - bot の記憶が第12話

   満たさない読み取りは `clear_text_ignored` に理由付きで残す。理由は
   `before_gameplay` か `not_final_chapter`。
2. **証拠を残す**: 印を付けたときは `clear_ending_evidence` に、そのときの phase、章、
   文字、frame hash を残す。画像も `hanjuku_frames/clear-ending.png` に保存する。
   最初の本番クリアで、どの画面で読めたかをここで確認する。
3. **自動フォールバック**: 印が付いた後、エンディング側の画面で入力停滞か画面停滞になったら、
   停滞ではなくクリアとして終える。エンディング側の画面は title、transition、event、dialogue、
   concert、title_or_intro、plain、unknown。
   - `terminal_evidence` は `stall_after_clear_ending` になり、`clear_stall_reason` に元の停滞の種類が入る。
   - `terminal()` は、元の停滞の証拠と、エンディング側の画面であることを検証し直す。
   - マップ、メニュー、戦闘、店で止まった場合は、従来どおり停滞として扱う。
4. **手動フォールバック**: 自動判定が読み逃したら、オペレーターが次のコマンドで同じ感想を読み上げキューへ入れる。

   ```
   docich --config config/docich.soren-live.toml hanjuku-announce-clear --runtime <RUNTIME_ID> --dry-run  # 本文の確認だけ
   docich --config config/docich.soren-live.toml hanjuku-announce-clear --runtime <RUNTIME_ID>            # 読み上げキューへ
   ```

   - 終了判定（`hanjuku_run.json`）には触れない。
   - 配信キーは run ごとの専用キーなので、ゲームオーバーの振り返りを送信済みでも重ならない。
   - 2 回実行しても、2 回目は送信先で重複として捨てられる。
   - 実行した記録は `hanjuku_events.jsonl` に `clear_announced_by_operator` として残る。

## 残っている未確認点

- 本物のエンディングで「めでたし」が今のフォントのまま読めるか。最初のクリアで
  `clear_ending_evidence` と `clear-ending.png` を見て確かめる。
- `boss_defeated` は第12話の最終戦では一度も記録されていない（ローカル試走の 3 件とも無し、
  本番にも無し）。このため、ボス撃破を条件にしたフォールバックは作っていない。
- 速攻（speedrun）側の複製 `hanjuku_speedrun/hanjuku_run.py` にも同じ検出が残っている。
  ここは再生成まで凍結中のため、Issue で追う。
