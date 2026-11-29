# VERIFY-5934 — [半熟英雄] キャンプ帰還未確認: ch7 将軍不明

## 結論

**(a) 実欠陥（現在のコードに不具合がある）**。

ただし、実害は「将軍を喪失した」「出撃不能になった」ことではなく、**帰還Aの送信 receipt を一度は観測できていたはずなのに policy state へ保存せず、その後の場面転換・戦闘・出撃優先レーンで証明窓が閉じ、最終的に `input_receipt_confirmed: false` / `dispatch_unconfirmed` / 将軍不明の high-confidence issue へ落下した**という、receipt 証拠保持と終端分類の欠陥である。

従って、送信 receipt を見えないまま設計どおり fail-closed しただけの事例ではない。fail-closed へ落ちた直接の原因が機構側の証拠喪失と分類優先順位にあるため、運用上の「(b) 設計どおりで終わらせず fix issue を立てる」対象にも該当する。本件 #5934 をその不具合の証跡として扱い、別途 fix issue（または本 issue の検証コメントで修正要求）を継続するのが適切と判定する。

## 観測時版と現行 main の関係

- 観測時版: `hanjuku-chart-v1648-menu-and-egg-loss-review`
- この worktree の `src/docich/hanjuku/version.py` も同じ `BOT_VERSION = 'hanjuku-chart-v1648-menu-and-egg-loss-review'`。
- `.git/refs/heads/verify/5934` は `0449d133f05bcc1536dacade02ff4a1112f15f87`。
- `.git/refs/remotes/origin/main` も同じ `0449d133f05bcc1536dacade02ff4a1112f15f87`。

したがって、観測時版と現行 `origin/main` の HEAD は同一コミットであり、現行コードを読んでそのまま検証できる状態だった。なおローカルの `refs/heads/main` は古い packed ref を残しているが、fetch 禁止のため更新せず、`origin/main` の参照で判断した。

## handoff / 実行制約

- `DOCICH_HANDOFF_PATH` の値を確認しようとした shell 実行が拒否されたため、非公開正本 `handoff.md` は未読。GitHub の issue / PR と、この worktree の現行コード、提供された証跡を根拠に検証した。
- ローカル shell での Python 実行も拒否されたため、テスト・compileall・独立 SHA-256 再計算は実行していない。実装ファイルは変更していないため compileall 必須の変更はない。
- 以下のハッシュ照合は、実コードの算出式と、証跡に残る全入力・出力の照合まで。独立再計算だけは未実施である点を明示する。

## fingerprint / occurrence / key の照合

### fingerprint

`src/docich/hanjuku/month_audit.py` の `_fingerprint` は次式である。

```python
raw = f"{chapter}|{kind}|{'+'.join(signals)}"
hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
```

`_build_camp_incident` では

```python
record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])
```

なので、本件の入力は次の1行だけである。

```text
7|camp_recall_unconfirmed|camp_recall_unconfirmed
```

この入力に対応する値として、issue 本文と `month_audit.jsonl` 47行目はともに `fingerprint = 99a2735e59e4014e` を示している。算出式と入力構成に矛盾はない。

### occurrence / incident_id

`_build_camp_incident` の occurrence 相当の `incident_id` は次式である。

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{event['reason_code']}|{event.get('camp')}|"
       f"{event.get('general')}|{int(float(now))}")
hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

camp は Python リストを f-string 化するため、repr ではなく `str(list)` と同じ `[161, 152]`（カンマ後に空白）になる。将軍不明は `None`、時刻は `created_at = 1795984511.1607416` から `int(float(now)) = 1795984511` である。従って入力は次のとおり。

```text
g1373-b4c4126f|1373|camp_recall_unconfirmed|camp_dispatch_unconfirmed|[161, 152]|None|1795984511
```

この入力に対応する値として、issue 本文と `month_audit.jsonl` 47行目はともに `incident_id = 3874a64fd386304ce512` を示している。算出式と入力構成に矛盾はない。

### key

`key 99a2735e59e4014e/18-1/156473` は、`fingerprint`、月 `18-1`、月開始 tick `156473` の結合であり、`month_summary.first_tick = 156473` と一致する。`camp` が tuple ではなく list repr になる点、`general` が `None` になる点、`now` が整数化される点を確認した限り、ハッシュ不一致を示す証拠はない。

## 停止窓内で bot が何をしていたか

決定ログ `decisions-5934.jsonl` と issue 本文から、時系列は次のとおり。

1. **証跡の開始前（tick 156442 まで）**  
   野営 `[161, 152]` に対する帰還手順が既に `await_dispatch` に入っていた。帰還先ピッカーの目標は `target_cell [147, 125]`。この時点では `steps = 0` で、proof window の観測はまだ進んでいない。

2. **tick 156442: 月初場面がピッカーを覆う**  
   終端の `scene_covered: true` / `scene_covered_tick: 156442` が残る。`orchestrator._recall_after_scene` は、`await_dispatch` の帰還では場面転換後も request/receipt を保持し、後の bare map を picker 受理と誤認しない設計である。

3. **tick 156473: ch7 18-1 開始**  
   `month_menu` で月次処理へ入る。募集・卵回復等の計画を進める。

4. **tick 156487 以降: `camp_recall_scene_covered`**  
   決定ログには「送信済み帰還のピッカーが月初場面に覆われたため、再送も受理も推測せず未確認のまま場面を進める」が記録される。この間の action plan は text / month menu / concert 系で、bot は主に A で場面と月次処理を進めていた。帰還 proof window は意図的に消費しない。

5. **tick 156603: `post_month_status_armed`**  
   月次ステータス処理が武装する。`reopen` 対象には多くの将軍が残り、`unknown_location` は `キッシュ / ヘスティア / セルリアク`。この時点では、今回の camp の将軍を特定できる個別ステータス読みは完了していない。

6. **tick 156614: `castle_jump_confirm`**  
   `アルマムーン` の城メニューを開き、出撃元照合へ進む。

7. **foreign-owner coverage は月開始前から続いていた**  
   終端の `coverage_blocked_ticks: 602` は `_note_dispatch_owner_block` の実装上、最初に foreign owner を記録した tick から終端 tick 156783 までの経過である。逆算すると開始は tick 156181 付近で、月開始 156473 より約292 tick前、かつ証跡決定ログの開始前である。`_clear_dispatch_owner_block` は foreign owner の無い recall 所有画面でしか走らないため、これは「602 tickすべてが出撃画面だった」という意味ではないが、その間に coverage を解消できる recall 所有画面が無かったことを示す。おそらく月またぎで進行中だったココットのハシオクラム行軍・到着が `launch_priority` の主体である。

8. **tick 156621 以降: ココットのハシオクラム攻撃**  
   `attack_observed`（ココット）、`battle_start`（対ブラマンジェ）の後、月次処理は戦闘で中断される。以後は battle / battle_menu / text / monster_menu が長く続く。`battle_retreat_banned`、救済メニュー、召喚獣メニュー等を処理している。

9. **tick 156706: 1人目撃破だが次の守備将軍**  
   ココットがブラマンジェに勝利するが、`attack_defender_successor` によりブレッツェルとの戦闘へ移行する。`post_month_battle_resume` が出て、出撃計画より月次ステータス復帰を優先する方針は記録される。

10. **tick 156783: ブレッツェル撃破・ハシオクラム奪取**  
    `battle_result` は `captured:ハシオクラム`。`post_month_battle_resume` が再度出る。同じ tick で `camp_recall_unconfirmed` が終端化する。

11. **終端時の状態**  
    `coverage_blocked_ticks: 602`、`owner_signals: ["launch_priority"]`、`scene_covered: true`、`interrupted: true`、`input_sent: false`、`input_receipt_confirmed: false`、`steps: 0`、`resends: 0`、`unsent_proven: false`。つまり proof window は一度も通常カウントされず、foreign-owner coverage の elapsed-time 上限へ達して終端化した。

## receipt を確認できなかった直接原因

直接原因は単純な「Aが送信されなかった」ではない。コードと状態の組み合わせから、次の証拠喪失が読み取れる。

### 1. `scene_covered` は receipt ありの経路でしか成立しない

`flows/recall.py::_mark_recall_interrupted` は、`await_dispatch` / `await_dispatch_stale` のとき、

- `state['input_sent']` が既に true、または
- `_journal(mem)['_recall_inputs']` が同じ `request_trace` を持ち、必要数の A を記録している

場合にだけ `state['scene_covered'] = True` を残す。receipt が無ければ `flow['recall_interrupted']` を残すだけで、`scene_covered` は立たない。

本件は終端で `input_sent: false` だが、再送も新規 request もなく (`resends: 0`, `steps: 0`)、`scene_covered` が残っている。`_request_recall` や resend は `scene_covered` を消すため、これは **場面転換時点では `_mark_recall_interrupted` が matching receipt を見ていた**と読める唯一の自然な経路である。

### 2. しかし `_mark_recall_interrupted` は receipt を `input_sent` へ保存しない

同関数は receipt を検出しても `scene_covered` を立てるだけで、`state['input_sent'] = True` や `input_receipt_confirmed` へ確定させない。`input_sent` を永続化するのは `_recall_dispatch_step` 側である。

本件では、その後すぐ月初場面・月次処理・戦闘・出撃優先レーンが前景を取り、`_recall_dispatch_step` が receipt を消費する所有画面を得られなかった。

### 3. sender journal は末尾64KiBしか見ない

`brains/hanjuku/bot.py::_journal_pad_inputs` は `hanjuku_inputs_sent` / `hanjuku_events` の末尾 65536 bytes だけを読む。月次処理と連戦で大量の input/event が流れたため、月末の `_recall_dispatch_step` 実行時には、月初前の帰還Aは bounded tail から外れていた可能性が高い。実際、終端では `unsent_proven: false` であり、「後続入力はあるがこのAだけ無い」という未送信証明すら取れていない。これは journal 照合不能・証跡消失と一致する。

### 4. 出撃優先レーンの preemption 終端が `interrupted` によって潰される

`flows/recall.py::_recall_dispatch_step` は、foreign owner がある間は proof window を止め、600 tick で `coverage_preempt_timeout` にする設計である。テスト `tests/test_hanjuku_recall_preempt_sortie_gate.py` も `launch_priority` による `dispatch_preempted` を期待している。

しかし終端部では、

```python
preempted = bool(not interrupted and (preempt_signals or state.get('coverage_preempt_timeout')))
```

となっている。本件では戦闘・場面転換由来の `recall_interrupted` が残っていたため、`owner_signals = ['launch_priority']` かつ `coverage_blocked_ticks = 602` でも `preempted` が false になり、`dispatch_preempted` ではなく `dispatch_unconfirmed` に分類された。

この優先順位は #5860 の意図（foreign owner に覆われた証明窓を refusal/unconfirmed として扱わない）とずれている。少なくとも、coverage timeout が確定した時点では foreign-owner preemption を `interrupted` より優先して分類すべきである。

## 将軍は誰か、実害はあったか

### 将軍の特定

決定ログ・月監査の範囲では特定できない。

- 今回の通常 camp recall は `state['general']` を持たず、終端でも `general: null`。
- 月次ステータス処理は `post_month_status_armed` の後、ココットのハシオクラム戦で中断され、camp にいた将軍の個別ステータスを読み切った記録がない。
- `unknown_location` にあった `キッシュ / ヘスティア / セルリアク` は行軍・戦闘履歴上の未確認者であり、今回の camp `[161, 152]` と結び付ける直接証拠はない。
- `post_month_battle_resume` に出るココットはハシオクラム攻撃側の将軍であり、camp 帰還対象という証拠ではない。

したがって issue タイトルの「将軍不明」自体は証跡どおりであり、決定ログからも補えない。これは観測不足というより、通常 recall session が将軍名を保持しない設計と、月次ステータス中断の組み合わせによる。

### 実害

将軍喪失・出撃不能の実害は確認できなかった。

- 月監査 `world.lost` は空。
- `world.sortie_history` ではココットが tick 156706 にハシオクラムへ勝利した記録がある。
- `world.garrison` では終端時に `ハシオクラム: ["ココット"]` が在城扱いになっている。
- 既存の在城将軍（カシス、ビシソワーズ、ランプータン、デュオニソス、ブリオッシュ、アルファルファ）も残っている。
- 出撃中として残るのはデュオニソス `arrived` とアテナ `overdue` で、今回の camp `[161, 152]` / 帰還 `[147, 125]` と結び付く直接証拠はない。

一方、帰還Aそのものは送信されていた可能性が高いが、場面に覆われた picker が受理されたか、閉じられただけかは証跡だけでは分からない。将軍が帰還済みか野営に残っているかは未確定である。少なくとも「喪失した」「出撃不能になった」と断定できる記録はない。

実害として確実に言えるのは、**receipt を一度観測できていたはずなのに永続化せず、到着確認用の roster read へ進めず、将軍不明のまま high-confidence issue を生成した**ことである。

## PR #5933 / PR #5927 との関係

### PR #5933（OPEN, v1649）

PR #5933「recallとcamp_recheckの状態所有権を分離 (v1649)」は、`flow['recall']` に混載していた野営再確認セッションを `flow['camp_recheck']` へ分け、stage/status の語彙を Enum 化する refactoring である。diff 上も `brains/hanjuku/bot.py` の receipt 経路は stage 判定を Enum 述語へ置き換えているだけで、次の本件メカニズムは変えていない。

- `_mark_recall_interrupted` で receipt を見ても `input_sent` へ確定保存しないこと
- sender journal 末尾64KiB依存で古い receipt を参照できなくなること
- `interrupted` が foreign-owner `coverage_preempt_timeout` より優先され、`dispatch_preempted` でなく `dispatch_unconfirmed` になること

従って PR #5933 で本件はカバーされない。PR #5933 は状態所有権の整理としては関連領域だが、本件は別個の実欠陥である。

### PR #5927（OPEN・CONFLICTING, v1648）

PR #5927「第9話機械行軍の補給停滞と札運用の修正」は chapter 9 corridor の補給・札運用の修正であり、本件の chapter 7 camp recall receipt / scene coverage / launch_priority preemption とは直接関係しない。

また観測ランの `hanjuku-chart-v1648-menu-and-egg-loss-review` は PR #5923 のマージコミット `0449d133f` にある現行 main の version と一致する。PR #5927 側も v1648 を名乗るが、OPEN・CONFLICTING であり、今回の runtime version の由来ではない。因果関係は認められない。

## 設計どおり部分と実欠陥部分の切り分け

設計どおりの部分:

- 月初場面に覆われた picker を「受理」と推測しないこと。
- receipt が無いときに再送しない fail-closed 方針。
- foreign owner（出撃優先レーン）が前景の間、recall proof window を消費しないこと。
- foreign owner が600 tickを超えたら bounded terminal にすること。

実欠陥の部分:

1. `_mark_recall_interrupted` が matching receipt を検出した時点で `input_sent` / receipt confirmed を state へ保存しないため、後で `_recall_dispatch_step` が走るまで receipt 証拠が揮発する。
2. journal 照合が末尾64KiBなのは bounded read として妥当だが、その限界を補うだけの positive receipt を durable state に残していない。
3. coverage timeout による preemption 分類が `interrupted` によって抑止され、`owner_signals=['launch_priority']` / `coverage_blocked_ticks=602` でも `dispatch_unconfirmed` として high-confidence issue 化する。
4. 通常 recall session が将軍名を保持せず、月次ステータス中断時には対象将軍を後追いできない。

## 修正方針（実装は未実施）

少なくとも次を固定すべきである。

1. **receipt positive evidence の即時保存**  
   `_mark_recall_interrupted` で `receipt_sent` を確認した場合、`scene_covered` と同時に `state['input_sent'] = True`（必要なら `input_receipt_confirmed` 相当の明示フラグ）を保存する。汚れ対象 status invalidation や `camp_recall_input_sent` 決定の重複を避けるため、記録済みフラグを分ける。

2. **coverage timeout を preemption として優先**  
   `coverage_preempt_timeout` または live `owner_signals` がある終端では、既存の `recall_interrupted` があっても `dispatch_preempted`（少なくとも `camp_recall_preempted`）へ分類する。battle interruption と foreign-owner coverage が同時に存在する場合のテストを追加する。

3. **scene-covered receipt の regresson test**  
   「receipt が journal にある → text/concert/battle が覆う → 月次・sortie owner が600 tick占有 → coverage terminal」という本件形をテスト化し、`input_receipt_confirmed` が落ちないこと、`dispatch_unconfirmed` の high-confidence incident にならないことを確認する。

4. **通常 recall の対象将軍ヒント保持**  
   camp menu や直前の status/camp_status_seen から将軍が分かる場合は recall session に `general` / `general_candidates` を保持し、post_month 中断時でも issue が「将軍不明」にならないようにする。確定できない場合は unknown のままにし、推測で埋めない。

5. **fix issue の継続**  
   本件は fail-closed そのものより、fail-closed に落ちる前後で証拠を失う機構が問題なので、上記1-3を対象とする fix issue（または本 issue の検証スレッドで修正要求化）が必要である。

## 参照した主なコード・証跡

- `src/docich/hanjuku/month_audit.py`
  - `_fingerprint`: sha256 先頭16 hex
  - `_build_camp_incident`: `incident_id` 入力、confidence、signals
  - `_camp_event`: `reason_code`、`input_receipt_confirmed`、camp/target の bounded copy
- `src/docich/hanjuku/flows/recall.py`
  - `_mark_recall_interrupted`: receipt ありなら `scene_covered`、なしなら `recall_interrupted`
  - `_request_recall`: 新規 request で `input_sent` / `scene_covered` 等をクリア
  - `_recall_dispatch_step`: receipt照合、stale化、coverage timeout、terminal status 分類
- `src/docich/hanjuku/orchestrator.py`
  - `_recall_after_scene`: await_dispatch を scene-cut 後も保持
  - `_recall_dialog_wanted` / recall routing: foreign owner coverage の扱い
- `brains/hanjuku/bot.py`
  - `persist`: `request_trace` の stamp
  - `_journal_pad_inputs`: `hanjuku_inputs_sent` / `hanjuku_events` の末尾64KiB照合
  - `recall_input_receipts`: `_recall_inputs` receipt の生成
- `tests/test_hanjuku_recall_preempt_sortie_gate.py`
  - foreign owner coverage を `dispatch_preempted` にする #5860 の期待
- `/home/hatch/work/evidence-5934/decisions-5934.jsonl`
  - 月次処理、camp scene coverage、ココット戦、終端の `camp_recall_unconfirmed`
- `/home/hatch/work/evidence-5934/month_audit.jsonl`
  - 47行目が本件レコード（`camp [161,152]`, `target_cell [147,125]`, `scene_covered` / coverage 等）
- GitHub issue #5934 本文、PR #5933 / #5927 / #5923 の公開ページ

## 未確認事項

- shell実行拒否のため SHA-256 の独立再計算は未実施。算出式と入力・出力の照合では矛盾を見つけていない。
- 帰還対象将軍が誰だったか、実際に帰還したか野営に残ったかは、提供証跡の範囲では判定不能。
- 実害（喪失・出撃不能）は確認できなかったが、到着そのものの有無までは証明できない。

## ゲート追記（メイン Muse、2026-11-30 06:2x JST）

- ハッシュをゲートで独立再計算し一致：fingerprint `99a2735e59e4014e`（raw `7|camp_recall_unconfirmed|camp_recall_unconfirmed`）、incident_id `3874a64fd386304ce512`（raw `g1373-b4c4126f|1373|camp_recall_unconfirmed|camp_dispatch_unconfirmed|[161, 152]|None|1795984511`）。unit は shell 拒否のため再計算未実施だったが、ゲートで補完した。
- コード確認（verify/5934、0449d133f）：`flows/recall.py::_mark_recall_interrupted` は receipt 検出時に `scene_covered` のみ立て `input_sent` を保存しないこと、`_recall_dispatch_step` の `preempted = bool(not interrupted and ...)` が `interrupted` 残存時に `dispatch_preempted` を潰すこと、`brains/hanjuku/bot.py::_journal_pad_inputs` の 64KiB tail（65536 bytes）を確認。
- PR #5933 の差分を fetch して確認：recall.py・bot.py の機構行に変更なし（Enum 化のみ）。本件をカバーしない。
- 結論 (a) 実欠陥で確定。結論コメント https://github.com/azumag/docich/issues/5934#issuecomment-7262891354 を投稿。修正は fix issue #5946 へ切り分けた。
