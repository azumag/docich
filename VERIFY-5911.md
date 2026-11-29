# VERIFY-5911 — [半熟英雄] 資金十分なのに月の切り札購入なし: ch7 17-4

- 対象: azumag/docich#5911 / fingerprint `eb835f9065cc8ab6` / occurrence `eb835f9065cc8ab6-1795972304-1`
- ラン: `g1373-b4c4126f` / generation 1373 / incident 記録側 `hanjuku-chart-v1631-merchant-cards-unbought-issue`
- 月: ch7 17-4 / 検出 2026-11-29 17:11:44Z / issue 作成 17:11:48Z
- 証跡: issue 本文の埋め込み JSON、現行 main `9af93f3ec` のコード、PR #5888/#5908/#5909/#5913/#5915/#5918、関連 issue #5903/#5904/#5907/#5914/#5917
- 検証範囲: read-only。実装修正・本番操作・VM 操作は行っていない。

## 結論: **(a) 実欠陥**

誤検知ではない。ch7 17-4 は `gold=9073`、必要予約を差し引いた merchant 予算も `spendable=8943` と十分だったのに、商人へ入らず `listed={}` / `lineup_state=unknown` / `bought=[]` / `planned=[]` のまま月を終えている。販売切り札が全て満タンだったことは証明できない。現行の owner 規則では、この場合に「本当は満タンだったが購入不要だった」とみなさず、**ラインナップ・在庫を読めていない状態自体を直すべき欠陥**として起票する。したがって issue の起票条件は妥当である。

さらに、単なる検知ルールの問題ではなく、発火時の実装には **商人計画が無言で空になり、空リストを「購入対象なし」と誤って確定する経路**がある。issue の値はその経路と一致する:

- `merchant_done=true` なのに `planned=[]` / `bought=[]` / `listed={}`。
- `bargain_skip_reason=null` で、監査詳細の `skip=no_card_purchase` は具体的な skip 理由ではなく fallback である。
- `gold_start=9073` / `gold_end=9015` で差分は 58G。兵士は 1G=1人であり、切り札購入 `bought=[]` なので、少なくともこの 58G は切り札代ではない。兵士補充 58人分と整合する（ただし public issue には receipt が無く、この数値だけでは receipt 終端を直接証明できない）。

コード上の欠陥は次の連鎖である。

1. `src/docich/hanjuku/strategy/economy.py` `_plan()` は月初 plan を作った後に `plan_bargains()` を呼ぶ。
2. 発火時の `src/docich/hanjuku/strategy/bargains.py` は `soldier_receipt` が `paid` 以外なら、`pending` だけでなく終端の `unverified` / `unconfirmed` / `attempt_limit` でも、理由を記録せず `return shop` していた。`month_sub` や予算未読でも無言で抜ける経路があった。
3. その結果 `items=[]` のまま `bargain_deferred` も `bargain_skip_reason` も付かない。
4. `src/docich/hanjuku/flows/month.py` は空 `items` を「購入対象が無い」と読み、`merchant_done=true` にして `month_merchant_skipped` を記録する。発火時のコードでは `month_sub` や receipt 終端の再評価をしてから閉じる経路が無かった。
5. 商人へ入らないので `shop['listed']` は空のままとなり、月末の `merchant_cards_unbought` には `lineup_state=unknown` が残る。

この連鎖は、issue の `skip=no_card_purchase` が「計画しない設計理由」ではなく、**理由を残せなかった異常終了**であったことを示す。public evidence に receipt / month_sub の行は無いため、17-4 で実際に点火した最初の early return を receipt 終端とだけには断定できない。ただし、どの early return でも「資金十分・満タン未証明・商人未観測・無言 close」という本件の状態は設計どおりではなく、実欠陥である。

## fingerprint / occurrence 照合

ハッシュ不一致はない。この kind は month_audit の通常 builder ではなく、`src/docich/hanjuku/fault_issue.py` `note_fault()` の専用 raw を使う。

### fingerprint

```python
hashlib.sha1(f'{kind}:{signature}'.encode('utf-8')).hexdigest()[:16]
```

本件では kind と signature が同じで、raw は:

```text
merchant_cards_unbought:merchant_cards_unbought
```

再計算結果は `eb835f9065cc8ab6` で、issue 本文と一致する。SHA-256 builder ではないため、SHA-256 との不一致をもって不整合とはいえない。

### occurrence / incident_id

同じ `note_fault()` で:

```python
incident_id = f'{digest}-{int(now)}-{count}'
```

本件は `digest=eb835f9065cc8ab6`、`created_at=1795972304.7685683`、初回検出なので `count=1`。したがって `eb835f9065cc8ab6-1795972304-1` は一致する。

## version 表記の切り分け

issue JSON には2種類の version が見える。

- `evidence.bot_version`: `hanjuku-chart-v1631-merchant-cards-unbought-issue`
- `evidence.identity.bot_version`: `hanjuku-chart-v1575-ch9-cliff-camp-recall`

これは実ランが v1575 のままだったことを意味しない。`merchant_cards_unbought` decision とその fault kind は v1631 で導入されたものなので、v1575 のコードだけではこの decision record を作れない。`brains/hanjuku/bot.py` は観測ごとに現在の `BOT_VERSION` を読み、`fault_issue.note_decision_faults(..., bot_version=BOT_VERSION)` へ渡す。一方 `identity` は run メタ情報・既存 state 側のスナップショットを引き回すため、hotload 後も古い起動時表記を残し得る。したがって判断に使うべき実効 version は v1631 側であり、identity の v1575 は stale metadata として扱う。

## PR #5913 の判定規則との照合

PR #5913（issue 本文へ判定規則を明示）は本件発火後にマージされた。したがって本件本文には判定規則の行が無いが、ルール自体は v1631 の `_note_merchant_cards_unbought()` に既にあった。

その規則は:

- gold が `RICH_MERCHANT_GOLD` 以上
- 対象予算が正
- 実測で全販売切り札が満タンと証明できる場合だけ suppress
- lineup unknown / stock unknown は起票を阻害しない

本件は gold 9073、spendable 8943、lineup unknown であり、suppress 条件を満たさない。したがって PR #5913 で明示された規則に照らしても起票は妥当である。

## 関連修正との関係

- PR #5888: 未知在庫でも小口購入・全所持読み予約・チャート予約を行う修正。未知在庫そのものへの対策だが、今回のように `plan_bargains()` が理由を残さず早期 return し、空リストを close する経路は塞いでいない。
- PR #5908: ch7 で恒久化していた `card_census_disabled` を月1回再武装する修正。マージは本件発火直後（17:12Z 前後）で、17-4 には間に合っていない。在庫不明の背景ではあるが、商人 close の無言化を直すものではない。
- PR #5909: `merchant_cards_unbought` を初回検出で issue 化した修正。本件の検知器そのもの。検知は owner 規則どおり。
- PR #5913: issue 本文へ判定規則を明示しただけで、ゲーム内購入動作は変更していない。
- PR #5915: 空の切り札選択画面を在庫ゼロの構造読みにする修正。出撃確定画面の card_select 回復には関係するが、月次商人を開く前に空リスト close する本件経路は直接には解消しない。
- PR #5918: `soldier_receipt` pending / 終端状態と `month_sub` 解消後に商人計画を再評価し、無言で閉じないようにする修正。本検証時点で open。本件の直接的な修正方向と一致する。

## 修正方針（実装はしない）

本件は read-only 検証なので実装しない。修正は次の方針が必要である。既に open の PR #5918 がこの方針に沿っているため、重複実装ではなくそちらのレビュー・マージでカバーするのが適当である。

1. `soldier_receipt.status == 'pending'` を「購入対象なし」ではなく deferred 状態として記録し、商人を close しない。
2. receipt が `unverified` / `unconfirmed` / `attempt_limit` などの終端になり、兵士補充フローが終了した場合は、永久に `plan_bargains()` を止めず、その時点の所持金で再計画する。
3. `month_sub` が残る frame で空 `items` を close せず、sub 完了後の同月内に `plan_bargains()` を再評価する。
4. `finish_pending`・予算未読など early return には必ず具体的な `bargain_skip_reason` を付ける。意図的な skip と異常な無言停止を区別できるようにする。
5. regression test として、資金十分・未満タン証明の月で、(a) receipt pending が解けた後に商人が開く、(b) terminal receipt で閉じない、(c) month_sub 完了後に再計画する、(d) それでも購入しない場合に具体理由が残る、を固定する。

## 残る未確定事項

- public issue には `hanjuku_decisions.jsonl` の月内全行が無く、runtime artifact も owner-only のため、17-4 で最初に `plan_bargains()` を止めた early return が receipt 終端・month_sub・予算未読のどれだったかは公開証跡だけでは確定できない。
- ただしこの未確定性は結論を (d) へ落とすものではない。どの early return でも、資金十分かつ満タン未証明の月に商人へ入らず、理由を残さず `merchant_done=true` へ進んだこと自体が実装欠陥だからである。
- 在庫が本当に 0 だったか、満タンだったか、単に読めていないだけかは、census 成功後の台帳が必要。これは #5908/#5915 系の観測回復で別途確認する。本件の「商人を開かず未知のまま閉じた」欠陥とは分けて扱う。
