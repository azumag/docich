# VERIFY-5879 — 帰還Yジャンプ失敗が再発: ch6 y_jump_failed:RECALL:view_closed

## 判定

**(a) 実欠陥**

現行 main（この worktree の `22131baf7`、bot version 名は `hanjuku-chart-v1622-recall-dispatch-owner`）には、RECALL の `y_route` が active な `mem['y_jump']` を保持したまま `map` 画面へ再入したとき、`_start_y_jump()` を再度呼んで Y を再送する経路がある。Y はトグルなので、view の open/fade 中の再送は view を閉じる。issue の証拠（`y_jump_failed:RECALL:view_closed`、`moves: 0`、3回再発）はこのコード経路と一致する。

本番 decision log / frame を直接読めないため、実際の各フレーム系列そのものは未観測だが、現行コード上は少なくとも同じ署名を作れる実欠陥が確認できる。設計どおり・誤検知とは判定しない。

## issue 記載値の確認

issue #5879 の sealed record から:

- kind: `y_jump_stall`
- signature: `y_jump_failed:RECALL:view_closed`
- created_at: `1795931971.692159`
- fault.count: `3`
- fingerprint: `3d36b9f423a7f5e5`
- incident_id: `3d36b9f423a7f5e5-1795931971-3`

`src/docich/hanjuku/fault_issue.py` の実装では、`note_decision_faults()` が `decision == 'y_jump_failed'` かつ `chart_step == 'RECALL'` の record から `y_jump_failed:RECALL:{resulting_event}` を作り、`kind=KIND_YJUMP_STALL` で `note_fault()` を呼ぶ。`note_fault()` では:

- `digest = sha1(f'{kind}:{signature}'.encode('utf-8')).hexdigest()[:16]`
- `incident_id = f'{digest}-{int(now)}-{count}'`

検算対象文字列は `y_jump_stall:y_jump_failed:RECALL:view_closed`。sha1 先頭16 hex は `3d36b9f423a7f5e5` で、issue の fingerprint と一致する。`int(created_at)` は `1795931971`、count は `3` なので occurrence/incident_id は `3d36b9f423a7f5e5-1795931971-3` となり、issue 記載値と一致する。

## 実欠陥の根拠

### 1. `_y_route_step()` は active jump 中でも再び `_start_y_jump()` に到達する

`src/docich/hanjuku/flows/recall.py` の `_y_route_step()` は、budget 確認と retry 判定を `if not mem.get('y_jump')` で囲んでいるが、末尾の開始判定は無条件で:

```python
if screen.kind in ('map', 'world_map'):
    return _start_y_jump(mem, {'step': 'RECALL'}, goal, 'target')
```

となっている。したがって `mem['y_jump']` が既に存在しても、`map` または `world_map` でこの関数へ再入すると Y を再送し、`y_jump` state も新しい 0-move attempt へ上書きする。

Y は toggle なので、これは「開いた view の操作」ではなく「view を閉じる入力」になりうる。`navigation.py` の `_note_failed_jump()` にも、0-move close 後に reopen すると toggle するだけという既存の教訓が残っている。

### 2. map-origin の RECALL Y route は実際に同じ `map` 画面へ再入しうる

camp recall は `dest` stage の `map` で goal が解決すると `stage='y_route'` へ遷移し、そのまま `_y_route_step()` で最初の Y を送る。orchestrator 側では、in-flight recall は `map` / `map_target` / `text` を `_recall_dialog_wanted()` で所有し、後段で `camp_recall_step()` が呼ばれる。`y_route` は `field_picker` の対象から外れているが、`_recall_owns_dialog()` 経由では `map` を引き続き recall が受け持つ。

そのため、最初の Y 入力後に次観測がまだ `map`（または fade 中に map と読める画面）なら、active jump を抱えたまま `_y_route_step()` へ再入し、上記の無条件 `_start_y_jump()` が2回目の Y を送る。観測間隔・入力適用タイミング次第で毎回は起きないため、3回が短時間連続ではなく 1609.9 秒に散ったこととも矛盾しない。

`recall_y_jump_transition_step()` は `map_target` の fade だけを所有し、`map` origin の opening transition は十分にカバーされていない。既存テスト `test_camp_recall_does_not_reopen_an_active_y_jump_while_the_picker_fades` は `stage='dest'` + `map_target` をカバーするが、`stage='y_route'` + `map` + active jump の再入はカバーしていない。

### 3. issue の署名と観測値が一致する

issue の sealed record では、失敗 record は:

- `decision: y_jump_failed`
- `chart_step: RECALL`
- `resulting_event: view_closed`
- `observed_metric.moves: 0`
- target: `アブダレ`
- reason: `全体マップが決定前に閉じたためジャンプを中断として扱う`

active jump が見える前に toggle close されれば、cursor steering に入る前なので `moves` は 0 のままになる。`fault_issue` はこの同じ署名を1800秒窓で数える実装で、3回目に issue を作る。初回 `05:32:41Z`・最終 `05:59:31Z`・window `1609.9秒` もこのカウンタの窓内である。

### 4. residual 用の回復策は view_closed をカバーしていない

`tests/test_hanjuku_recall_y_jump_recovery.py` がカバーする #5788 は `residual` であり、`_note_recall_y_goal_failure()` と `y_jump_unreachable` による城切替である。今回の `view_closed` / `moves: 0` は城への到達不能とは別の opening/toggle 問題なので、#5788 の修正では防げない。

## #5868 / v1622 との関係

#5868（commit `343e49d35`、v1622）の主な変更は、帰還 dispatch proof window の所有者判定である。`dispatch_owner_signals()` に foreign target Y jump / launch priority を加え、await_dispatch の coverage を停止・ bounded preemption へ分類し、未証明 picker への B を止めた。

この差分は `_y_route_step()` の active jump 再送ガードを追加していない。`y_route` の map-origin opening race は v1622 より前から存在しうる構造で、#5868 が直接導入した退行とは判断できない。ただし、v1622 が RECALL 経路の所有権を厳密化した後のrunで再発したため、関連修正として確認したが、今回の `view_closed` / `moves: 0` を説明するのは dispatch owner ではなく、上記の Y toggle 再送信である。

## 修正方針案（実装はしない）

1. `_y_route_step()` の末尾で、active な `mem['y_jump']` があるときは `_start_y_jump()` を呼ばない。最小修正は:

   ```python
   if not mem.get('y_jump') and screen.kind in ('map', 'world_map'):
       return _start_y_jump(...)
   ```

   ただしこれだけでは stale jump の検出が recall-owned `map` フレームへ入らない可能性があるため、次も必要。

2. `stage='y_route'` かつ active jump の `map` / `map_target` では `_drop_stale_y_jump(screen, mem)` を呼び、open grace 中は無入力で待つ。grace 超過後は既存の `view_closed` / `y_jump_interrupted` 分類に従って jump state を落とし、その後の retry 判定へ進める。world_map は既存どおり `map_flow.world_map_step()` の `_y_jump_step()` に任せる。

3. 可能なら `recall_y_jump_transition_step()` を `map_target` だけでなく map-origin の opening transition にも一般化するか、同じ helper を `y_route` から使う。少なくとも active jump 中に Y を再送しない invariant を共通化する。

4. 回帰テストを追加する:
   - `stage='y_route'` + `map` で最初の `_y_route_step()` が `[pad('y')]` を返す。
   - active `mem['y_jump']` のまま次の `map` で再入しても Y を再送しない、`y_jumps['RECALL:target']` が 1 のまま、`moves` が reset されない。
   - open grace を超えた stale `map` / `map_target` では 0-move `view_closed` が一度だけ記録され、retry は既存 budget に従う。

5. 必要なら issue 側の証拠強化として、`y_jump_failed` の `_sample()` に `screen` を残すか、`foreground_interrupted` / opening path (`map` origin か `map_target` origin か) を observed_metric へ入れる。現行 issue では screen kind が落ちているため、0-move close が map fade / picker fade / foreign interruption のどれかを sealed record だけから確定しにくい。

## 証拠の不足

- 本番 `hanjuku_decisions.jsonl` / `hanjuku_events.jsonl` / frame はこの環境から読めない。したがって 3回それぞれの実画面系列は未確認。
- ローカル pytest は利用不可の指示のため未実行。上記はコード読解と issue sealed record の整合確認による。
