# VERIFY-5843 — [半熟英雄] キャンプ帰還未確認: ch5 将軍不明

対象: docich#5843（監査自動起票）。read-only 検証のみ。コード修正・commit・push・PR・issue コメントは行わない。

## 結論

**(b) 設計どおり**。

`input_receipt_confirmed=True` / `picker_closed=False` / `arrival_unconfirmed` は矛盾ではなく、現行の送信・受理・到着を分離する契約どおりの終端形である。receipt は帰還Aの物理送信が同じラン・判断ID・実画面で journal に残ったことだけを示し、ゲームが帰還を受理したことや将軍が到着したことは示さない。受理は `input_sent` に加えてピッカーが閉じて `map` へ戻り、かつ中断・場面覆いがないことを要求する。本件は送信後に `map` 復帰を確認できず、6観測の有界窓を使い切ったため、受理も到着も推測せず `camp_recall_unconfirmed` として保持した。誤検知ではない。

直前に防衛戦闘を挟んでいる点も現行設計の想定内である。送信 receipt がまだ state へ反映されていない間に場面・戦闘が前面を取れば `recall_interrupted` が残り、後から receipt が一致したときに `scene_covered` へ昇格する。送信済みが既に分かっていれば直接 `scene_covered` が立つ。いずれでも、後続の `map` をピッカー閉鎖と誤認しない。監査 projection は `scene_covered` を落とすため issue 本文から同フラグ自体は読めないが、本件の時系列（帰還要求 → 防衛戦闘 → world_map 上で receipt 確認 → 6観測終端）はこの保護経路と整合する。仮に scene coverage が無かったとしても、終端時の `recent_screens` は全て `world_map` であり受理を示す `map` 復帰がないため、未確認保持の結論は変わらない。

## 検証基盤と制約

- issue 本文は公開 GitHub ページ経由で確認した。依頼後段の明示制約に従い `gh` は使っていない。
- 本番ラン `g1373-b4c4126f` の decision log はローテーション済みとの前提どおり参照していない。issue 本文と現行 worktree のコードだけで検証した。
- `handoff.md` 正本は未読。参照可否を調べる shell 実行が拒否されたため、`DOCICH_HANDOFF_PATH` の有無自体も未確認である。
- `python3` の実行も拒否されたため、SHA-256 の実行再計算は **未実施**。計算式と入力値を下記へ残す。検品ゲート側で再計算可能である。
- 変更は本ファイル `VERIFY-5843.md` の追加のみ。git 書き込み操作は行っていない。

## ハッシュ式と入力値（実行再計算は未実施）

現行 `src/docich/hanjuku/month_audit.py` の camp 系 builder は、incident を次で作る。

- `raw = f"{runtime_id}|{generation}|{kind}|{reason_code}|{camp}|{general}|{int(float(now))}"`
- `incident_id = sha256(raw).hexdigest()[:20]`
- `fingerprint = sha256(f"{chapter}|{kind}|{'+'.join(signals)}").hexdigest()[:16]`
- camp incident の呼出は `_fingerprint(mem.get('chapter'), event['kind'], [event['kind']])`
- month key marker は `fingerprint/month/first_tick`

issue JSON の値を代入すると、入力は次のとおり。

- fingerprint 入力: `5|camp_recall_unconfirmed|camp_recall_unconfirmed`
  - 期待値: `a4a4d9f948a15001`
- occurrence/incident_id 入力: `g1373-b4c4126f|1373|camp_recall_unconfirmed|camp_arrival_unconfirmed|[88, 120]|None|1795882102`
  - `now` は issue JSON `created_at=1795882102.1304379` の整数部
  - 期待値: `39abcbc02b1bc5451ef8`
- month key: `a4a4d9f948a15001/12-2/86222`
  - `month_summary.first_tick=86222`

これらは式と入力の同定であり、SHA-256 出力の実行再計算ではない。

## コード上の確認

### 1. receipt・受理・到着の分離

`src/docich/hanjuku/flows/recall.py` の `_recall_dispatch_step` は、

- journal `_recall_inputs` と `request_trace` が一致し、必要な A 入力数を満たしたときだけ `input_sent=True` にし、`camp_recall_input_sent` を記録する。
- `input_sent` 後に `screen.kind == 'map'` を見たときだけ `picker_closed=True` にする。ただし `scene_covered` がある場合は立てない。
- 受理 `accepted` は `input_sent && picker_closed && !interrupted && !scene_covered`。
- `input_sent` だが受理条件を満たさない場合は `status='arrival_unconfirmed'`。
- 6観測または stale 上限で終端し、未受理なら `camp_recall_unconfirmed` を記録して `mem['uncertain']` を立てる。

したがって `input_receipt_confirmed=True` は「物理送信の receipt を確認した」だけで、「受理は確認済み」ではない。`picker_closed=False` は受理未確認を意味し、到着未確認以前の段階で正しく止まっている。

監査側の `month_audit.py` も、`resulting_event == 'arrival_unconfirmed'` を `camp_arrival_unconfirmed` へ決定的に写像し、`input_receipt_confirmed` / `picker_closed` を別項目として保存する。署名は正しい。

### 2. 本件の時系列との対応

issue JSON の抜粋:

- `camp_recall_requested`（1795882039.423）: 帰還入力を予定。
- 防衛戦闘: `defense_observed`（2064.070）→ `battle_start` / `battle_power` / `battle_melee` → `battle_result`（2091.414）。
- `camp_recall_input_sent`（2094.614、screen `world_map`）: 送信 receipt を確認。受理と到着は未確認。
- `order_dispatch_starved`（2100.611、screen `world_map`）。
- `camp_recall_unconfirmed`（2102.102、screen `world_map`）。
- `recent_screens`: 6件とも `world_map`。

`_mark_recall_interrupted` は、receipt 未反映なら `recall_interrupted`、receipt 済みなら `scene_covered` を残す。`_recall_dispatch_step` は、先に立った `recall_interrupted` が要求 tick 以降なら、後から receipt が一致した時点で `scene_covered` に昇格する。このため、戦闘または別場面がピッカーを覆った後の `map` を受理と誤認しない。

`order_dispatch_starved` はボス注文の dispatch 枯渇に対する独立した前景調整であり、本件では送信確認後に1回出ているだけである。#5808 でも同じ決定があったが、検証結論は (b) だった。単独では帰還未確認の誤分類を示さない。

### 3. `target_cell`・野営・帰還先不明の対応

`target_cell` は野営の世界座標ではない。帰還先ピッカー上で確定した marker/roof の画面上のセルであり、経路に応じて `_request_recall(..., target_cell=...)` へ渡される。一方 `camp` は画面上に検出した野営のセルである。`camp_world` は屋根アンカー等で世界座標へ変換できたときだけ入る。

したがって本件の

- 野営 `[88, 120]`
- `target_cell [147, 125]`
- `camp_world None`
- 帰還先 `None`（不明）

から、`target_cell` がどの城か、野営が世界座標でどこか、#5817 の野営と同じかを推定することはできない。両セルが異なること自体は異常ではなく、役割が違う。帰還先不明は goal が文字列として束縛されなかったことを示し、宛先 roster read の有効な予約も期待できない。これは事後特定性を弱める観測性の残件だが、受理不能を fail-closed に報告した本件の分類を変えるものではない。

なお通常の非砦帰還では、終端 metric の `general` は構造的に `None` になる（砦経路だけ将軍名を持つ）。したがって「将軍不明」も、この種の匿名野営帰還では異常値ではない。

## #5815 / #5816 / #5817 との切り分け

同じラン `g1373-b4c4126f` ではあるが、同一事象とは読めない。

- #5815: ch4 `8-10`、camp_abandoned、将軍 ピオーネ、城候補 四季王城(北西)、初回 tick 56823 / 最終観測 58224。
- #5816: ch4 `8-10`、camp_abandoned、将軍 タピオカ、城候補 ビクトリア、初回 tick 56866 / 最終観測 58251。
- #5817: ch4 `8-10`、camp_recall_unconfirmed、野営 `[124,160]`、帰還先 四季王城(南西)、`target_cell [124,124]`、created_at `1795840817.1388452`。
- 本件 #5843: ch5 `12-2`、camp_recall_unconfirmed、野営 `[88,120]`、帰還先不明、`target_cell [147,125]`、created_at `1795882102.1304379`。

章・月・時刻・野営セル・宛先情報がいずれも異なる。ピオーネ／タピオカは named camp abandonment であり、本件の anonymous な未確認帰還と将軍を結びつける証拠はない。#5817 とも野営セルと宛先が異なり、本件の帰還将軍が「四季王城(南西)への帰還の将軍」であるとは読めない。現時点では **同ラン内の別事象** と切り分けるのが妥当である。

## #5783 / #5808 / #5817 との異同

過去の検証コメントで確認した扱い:

- #5783: (b) 設計どおり。receipt は送信だけを示し、受理・到着を示さない。戦闘に覆われた後の `map` を受理と誤認しない。
- #5808: (b) 設計どおり。ch12 ボス宛て・`order_dispatch_starved` の違いは終端分類を変えない。
- #5817: (b) 設計どおり。月初場面に覆われた送信済み帰還を `scene_covered` で保持し、有界窓で未確認終端。

本件との主な相違:

- ch5 `12-2` で、宛先が不明。
- `recent_screens` が全て `world_map`。
- 防衛戦闘が receipt 確認より前に挟まる。
- `target_cell` が `[147,125]` で、野営 `[88,120]` と一致しない。

これらは事後の宛先特定性と画面経路の違いであり、終端の意味（送信 receipt はあるが受理・到着を確認できない）を変えない。`target_cell` と野営セルの不一致は座標の意味が違うため異常ではない。`order_dispatch_starved` も #5808 と同様に独立した前景調整の記録である。よって過去3件と同じく **(b) 設計どおり** と判定する。

## 残件・未決の点

- 監査 projection が `scene_covered` / `scene_covered_tick` を落とすため、issue 本文だけでは戦闘覆いが実際にフラグ化されたかを直接確認できない。観測性改善の余地はあるが、本件の分類には影響しない。
- 帰還先 goal が不明なため、宛先 roster read で後から到着を確認する経路は本件には実効しにくい。これも観測性・回復性の残件であり、送信後に受理を確認できなかった事実の報告としては正しい。
- 本番ログが残っていないため、ゲームが実際には帰還を受理していたか、A がピッカー以外へ効いたか、将軍が後に到着したかは判定不能。ただし issue は到着や受理を主張するものではなく、確認できなかったことを記録するものなので、この不確実性は (b) の結論と矛盾しない。
- fingerprint / occurrence の SHA-256 実行再計算は、python3 実行拒否のため未実施。上記の式と入力値から検品ゲートで再計算されたい。
