# VERIFY-5869 — [半熟英雄] キャンプ帰還未確認: ch6 アルマムーン

対象: docich#5869（2026-11-29 起票、OPEN）/ ラン `g1373-b4c4126f` / generation 1373 /
`hanjuku-chart-v1622-recall-dispatch-owner` / 月 `ch6 14-2`
判定対象: `camp_recall_unconfirmed` (confidence: high)、reason_code `camp_arrival_unconfirmed`
camp_event: 野営 `[138, 116]` / 帰還先 アルマムーン / target_cell `[128, 111]` /
stage `await_dispatch` / steps 6 / status `arrival_unconfirmed` / input_sent True /
input_receipt_confirmed True / picker_closed False / interrupted False / escape_move False
fingerprint `ea6dd8f4a62c57e8` / occurrence `dc3548f3ed82a766401e` /
key `ea6dd8f4a62c57e8/14-2/106415`

調査基盤: worktree `/home/hatch/work/docich-5869`、ユーザー指定どおり main `343e49d35`（v1622）の
read-only 読解。git 操作・gh 操作・本番 SSH・本番 decision log 参照は行っていない。
issue 本文の JSON・直前決定列と、worktree 内のコード/回帰テストを証拠とする。
`DOCICH_HANDOFF_PATH` の確認コマンドを含む shell 実行がこの環境では承認拒否されたため、
handoff 正本は未読扱いとする（AGENTS.md §1 のfallback規約どおり、通常のコード検証で進めた）。

---

## 結論

**(b) 設計どおり**。

本件は #5860 / PR #5868（v1622）が修正した「外部の出撃 picker・target Yジャンプ・launch
優先レーンの frame を帰還 dispatch 証明窓へ混入する」経路の再発ではない。
時系列・画面種別・コード契約は、**送信 receipt 済みの帰還ピッカーが戦闘 foreground に覆われ、
picker 閉鎖も到着も証明できないまま有界終端した scene-covered 経路**に一致する。
この経路では `arrival_unconfirmed` を記録し、目的地 roster read を予約するのが現行設計であり、
issue の内容（送信済みだが受理・到着を確認できない）は事実として正しい。誤検知ではないが、
プレイ操作上の新たな実欠陥とも判定しない。

#5868 のカバー範囲で防げる事例ではなかった理由:

- #5868 が入口ゲート化した外部所有者は `departure_request`、新鮮な `sortie_attempt`、
  foreign target Yジャンプ、`active_sortie_launch_priority` である
  （`src/docich/hanjuku/flows/recall.py` L2833-L2865）。
- #5860 の証拠は foreign `map_target` / `unknown` の混入だったが、#5869 の
  `recent_screens` は `unknown, map, map, map, map, map` で、終端画面は `map`。
  外部 picker identity を誤認した形ではない。
- 直前決定は `battle_result`（00:24:22Z、tick 106774）→ `sortie_outcome` →
  `post_month_battle_resume` → `camp_recall_unconfirmed`（00:24:27Z、月 last_tick 106777）。
  終端は戦闘終了から 3 tick 後なのに steps は 6 なので、証明窓の少なくとも前半は戦闘前に
  進んでいた。戦闘を挟んだことは時系列から確実で、#5868 の対象外である foreground scene
  coverage の問題である。

## 根拠となったコード契約

1. **戦闘/scene に覆われた送信済み帰還は `interrupted` ではなく `scene_covered` になる。**
   - `_mark_recall_interrupted` は、送信済みまたは同じ request trace の receipt がある場合、
     `recall_interrupted` を立てず `scene_covered=True` を保存する
     （`src/docich/hanjuku/flows/recall.py` L462-L485）。
   - battle 系画面・`mem['battle']` 中はこのマーカー処理へ入る
     （同 L1373-L1396）。
   - したがって issue の `interrupted: False` は「戦闘割り込みが無かった」ことを意味しない。
     receipt 済みの割り込みでは構造的に False になりうる。

2. **scene-covered では裸の map を picker 閉鎖とみなさない。**
   - scene-covered 後は `map` / `map_target` / `world_map` だけが証明窓を進める
     （同 L2910-L2915）。
   - `picker_closed=True` は `input_sent` かつ裸 `map` でも、`scene_covered` でない場合だけ
     立つ（同 L2963-L2966）。
   - accepted 判定も `input_sent and picker_closed and not interrupted and not scene_covered`
     を要求する（同 L3057-L3058）。
   - 結果として、scene-covered で picker_closed が証明できないまま 6 観測に達すると、
     input_sent 済みなので status は `arrival_unconfirmed` になる（同 L3080-L3083）し、
     `camp_recall_unconfirmed` が記録される（同 L3195-L3200）。

3. **この終端は回帰テストで明示的に固定されている。**
   - `tests/test_hanjuku_recall_scene_resume.py` L105-L120:
     scene-covered 後の 6 枚の map が `camp_recall_unconfirmed` /
     `arrival_unconfirmed` / `picker_closed=False` になり、`camp_recall_dispatched` や
     `camp_recall_goal_failed` にならず、目的地 roster read が予約されることを固定している。
   - 同 L141-L153: scene 後に receipt が投影された場合も同じく
     `camp_recall_unconfirmed` / `arrival_unconfirmed` で、goal failure にしない。
   - `tests/test_hanjuku_recall_month_scene.py` L99-L114:
     月初 scene coverage 後の field/picker 観測で同じ終端になることを固定している。

4. **到着確認の欠落そのものは、別経路で回復する設計である。**
   - input_sent 済みで `arrival_unconfirmed` / `dispatch_preempted` の場合、目的地の
     `roster_read_due` を `RECALL_READ_DELAY` 後へ予約する
     （`src/docich/hanjuku/flows/recall.py` L3201-L3209）。
   - scene-covered では `(camp, castle)` 拒否として扱わず、goal failure 計上の条件から
     除外される（同 L3222-L3244）。issue 本文の決定内訳にも `camp_recall_goal_failed` はなく、
     この非毒盛り設計と整合する。ただし incident JSON が `scene_covered` を写さないため、
     これは直接証拠ではなく強い整合証拠に留める。

## #5868 修正との差分

PR #5868 / DSH 設計判断の3点は次だった。

1. 終端 B は自分の picker と証明できた場合だけ送る。
2. foreign field owner の frame は router/head の二段で証明窓へ入れない。
3. 送信 receipt 済みでも外部所有・identity 不一致・coverage timeout は `dispatch_preempted`
   に分類し、goal failure にしない。

現行コードは確かにその形になっている（`recall.py` L2895-L2915、L3046-L3083、L3123-L3132）。
しかし本件は、foreign picker を終端証拠にしたのではなく、**戦闘がピッカーを覆い、
受理/非受理の判別材料そのものが失われた**ケースである。scene-covered では誤って
`picker_closed` / `dispatched` にしないことが安全側であり、その後の有界 unconfirmed は
#5868 が変更した分類ではない。

したがって「v1622 で防げたはずの再発」ではなく、「v1622 が意図的に残した scene-covered
不確実性の起票」である。

## fingerprint / incident id / month key

shell 実行が承認拒否されたため、本環境では SHA-256 の再計算を実行できなかった。
`python3` の one-liner による計算も拒否された。したがって「一致」とは書かず、
検品ゲートでの再計算に委ねる。コード上の計算式と入力値は次のとおり。

### fingerprint

生成式（`src/docich/hanjuku/month_audit.py` L3951-L3953）:

```text
sha256(f"{chapter}|{kind}|{'+'.join(signals)}").hexdigest()[:16]
```

`_build_camp_incident` では `[event['kind']]` を渡す（同 L1202）ため、本件の入力は:

```text
6|camp_recall_unconfirmed|camp_recall_unconfirmed
```

期待値: `ea6dd8f4a62c57e8`

### occurrence / incident_id

生成式（同 L1197-L1200）:

```text
sha256(f"{runtime_id}|{generation}|{kind}|{reason_code}|{camp}|{general}|{int(created_at)}").hexdigest()[:20]
```

本件の入力は次の文字列表現になるはず。

```text
g1373-b4c4126f|1373|camp_recall_unconfirmed|camp_arrival_unconfirmed|[138, 116]|None|1795911867
```

期待値: `dc3548f3ed82a766401e`

### month key

生成式（同 L3956-L3980）:

```text
{fingerprint}/{month}/{first_tick}
```

入力値からの組立て:

```text
ea6dd8f4a62c57e8/14-2/106415
```

issue 提示の key と文字列として一致する（ハッシュ本体の再計算は未実施）。

## 修正案

プレイ操作修正は不要と判定する。PR は作成しない。

ただし、今回の検証で分かった観測上の制約はある。`recall.py` の terminal metric と
`recall_verification` には `scene_covered` / `scene_covered_tick` / `owner_signals` 等があるが、
`month_audit._camp_event` が写す項目（`src/docich/hanjuku/month_audit.py` L1083-L1120）には
`scene_covered`、`scene_covered_tick`、`owner_signals`、`identity_mismatch` が無い。
このため issue 単体では `interrupted=False` を「割り込みなし」と誤読しやすい。
実修正を行う場合でも、動作変更ではなく監査 incident へこれらの既存 terminal metric を
bounded に転記する観測改善に留めるのが適切である。これは本件を実欠陥と判定する根拠ではなく、
次回検証を容易にする任意改善である。

## 未確認事項

- 本番 decision log / frames は直接読めないため、戦闘前の 5 観測がすべてどの物理画面だったか、
  `scene_covered` が永続 state 上で実際に True だったかは直接確認できない。ただし、
  3 tick 後に steps=6 で終端した時系列、画面種別、goal failure 非計上、回帰テストの契約が
  すべて scene-covered 設計と一致する。
- hash の数値再計算は shell 承認拒否のため検品ゲートへ委ねる。
- テストは read-only 検証かつ shell 実行不可のため未実行。既存テストは読解のみで引用した。
- Slack 完了報告: `slack-remote` MCP の tools/list が失敗し、`slack_search_channels` および
  `#agent-council` 指定の `slack_send_message` も承認拒否されたため、本レーンからは投稿できない。
  下記の代理投稿文を検品ゲート経由でスレッド ts `1795912181.925729` へ投稿してほしい。

## Slack #agent-council 完了報告ドラフト（thread ts 1795912181.925729）

```text
<@U0CCCH69XMW> docich#5869 read-only 検証が完了しました。結論: (b) 設計どおり。

v1622 / PR #5868 が直した foreign sortie picker・target Yジャンプ・launch priority 混入経路の再発ではなく、送信 receipt 済みピッカーが戦闘 foreground に覆われた scene-covered 経路と判定しました。interrupted=False は receipt 済み scene coverage では構造的に立たないため矛盾ではありません。picker_closed=False のまま arrival_unconfirmed となり、目的地 roster read が予約されるのは既存回帰テストで固定された契約です。

VERIFY ファイル: /home/hatch/work/docich-5869/VERIFY-5869.md

hash は shell/python 実行が承認拒否されたため再計算せず、計算式と入力値を VERIFY に明記して検品ゲートでの再計算に委ねています。
```
