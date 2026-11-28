# VERIFY-5856 — ch6 アルファルファ出撃失敗（carried_kit_empty）

## 結論

**(b) 設計どおり**。

検証対象の worktree は `verify/5856` だが、git ref を読む限り `b29177f11615b55add02209db70bd042e98e5b62` で `origin/main` と同一である（git 書き込み操作・`gh` は未使用）。この worktree の `BOT_VERSION` も issue と同じ `hanjuku-chart-v1616-fort-deferral-requeue` である。

本件の主経路は、owner 承認済みの「切り札一覧が読めない場合はいったん出撃確認へ進む」fallback が、同じく owner 方針の「実測で空の携行なら資源を守って出撃しない」empty-kit guard に到達したものである。`card_list_unreadable_depart` → `unreadable_card_loop_blocked` → `sortie_kit_empty_cancel` → `order_failed(carried_kit_empty)` の順序と同時刻性は、現行 main の実装順序どおりである。

#5831/#5834 の実欠陥だった「unreadable-card block が月跨ぎで自己ロックする」残存経路とは切り分ける。現行 main では block は月替わりまたは 900 tick で失効し、失効記録と再試行の経路がある。さらに本件では `unreadable_card_loop_blocked` が order_start より前ではなく、empty-kit cancel と同じ終端で発行されている。もしこの出撃に先立って active block があれば、card-carrying order は readiness 段階で止められ、そもそもこの order_start に進まない。したがって本件の直接原因は block の残存ではない。

#5850 の「築城 deferral が終端化する」型でもない。本件の `house_deferred_sortie` は家来・状態スキャンを発射確認へ譲る latch であり、築城一覧を `skipped` へ終端化する `chikujou_deferred_sortie` とは別経路である。カード選択・出撃確認の状態を変更しない。

## ハッシュ再計算

`python3` を含む shell 実行がこの環境で承認されなかった（拒否）ため、**ハッシュの再計算そのものは未実施**である。検品ゲートで再計算できるよう、現行 main の sortie 系 builder から読み取った式と入力値を残す。

### fingerprint

sortie_failed incident は `src/docich/hanjuku/month_audit.py` の `_build_sortie_incident` で、

```python
record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])
```

と計算する。`_fingerprint` は

```python
raw = f"{chapter}|{kind}|{'+'.join(signals)}"
sha256(raw.encode('utf-8')).hexdigest()[:16]
```

である。したがって本件の入力は次のとおり。

```text
raw = "6|sortie_failed|sortie_failed"
期待値 = "a38efe096f217e31"
```

他種別の signals を使う式ではなく、sortie_failed では `[event['kind']]` だけを渡す点に注意。

### occurrence / incident_id

issue marker の `occurrence` はコード上の `incident_id` に対応する。同じく `_build_sortie_incident` で、

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{event['reason_code']}|{event.get('step_local')}|"
       f"{event.get('general')}|{event.get('target')}|{int(float(now))}")
hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

である。issue JSON の `created_at` は `1795891550.2990491` で、builder は同じ `now` を `created_at` に入れるため `int(float(now))` は `1795891550` と読める。したがって入力は次のとおり。

```text
raw = "g1373-b4c4126f|1373|sortie_failed|sortie_order_failed|Maed199|アルファルファ|カバルッサ|1795891550"
期待値 = "d8c85ca1fbe4f49ee64b"
```

### month key

`_month_key` は `(fingerprint, month, month_summary.first_tick)` で、marker は `key=<fingerprint>/<month>/<first_tick>` である。issue の `fingerprint a38efe096f217e31`、`month 12-9`、`first_tick 92860` は、記載された key `a38efe096f217e31/12-9/92860` と構造上一致する。

## 経路の検証

### 1. card_list_unreadable_depart は owner 承認 fallback

`src/docich/hanjuku/flows/deploy.py` の card_select 経路では、一覧 `_measured_card_select` が読めず、通常出撃で `NORMAL_CARD_UNREADABLE_LIMIT`（3）へ達すると、owner 2026-11-10 の方針として一覧で取消せず出撃確認へ進む。コードコメントには「closing the list once reaches the departure confirmation, whose readable kit is the truth」とある。

このとき `card_skip_departure[step]` を increment し、`card_list_unreadable_depart` を記録する。初回は B 1回で一覧を閉じる。したがって issue の `card_list_unreadable_depart` 自体は #5844 と同じ fallback の適用である。

### 2. sortie_confirm で空携行が実測されると empty-kit guard が働く

sortie_confirm では先に `_empty_sortie_inventory`、次に `_sortie_inventory` を読む。`empty_receipt` が真なら `carried = []`、非空スロットが読めればその一覧、どちらも駄目なら `carried = None` である。

`_empty_kit_blocks_departure(want, carried)` は `bool(want) and carried == []` を要求する。つまり `carried_kit_empty` の取消は、少なくともコード上は「携行未確認」ではなく、**empty inventory receipt を読んだ場合だけ**に限定されている。`carried is None` の unreadable confirmation は別分岐で、通常出撃なら `sortie_confirm_blind_approve`、それでも読めなければ `出撃確認の携行札を読めない` による失敗であり、`carried_kit_empty` ではない。

`_empty_sortie_inventory` 自体は `きりふだは` / `ありません……` / `しゅつげきしますか` 等の固定文言セルを照合し、card 名が見えないことを確認する measured receipt である。城スプライトによる固定セル欠損を最大2セルだけ許容するが、読めたセルが期待文字と矛盾することは許さない。

したがって、本件の `order_failed(carried_kit_empty)` は「実測レシートなしで非携行を断定した」経路ではない。runtime 側では空パネルの構造レシートを前提に取消している。

### 3. unreadable_card_loop_blocked → sortie_kit_empty_cancel → order_failed の順序も実装どおり

empty-kit guard に入ると、直前に unreadable-list fallback を使った出撃では次の順で処理する。

1. `card_skip_departure` が残っていることを確認する。
2. `unreadable_card_block.mark(...)` で同じ出撃元の card-carrying wave を止める。
3. 全所持読み（card census）を予約する。
4. `unreadable_card_loop_blocked` を記録する。
5. `sortie_kit_empty_cancel` を記録する。
6. `_finish_order(..., 'failed', deviation_reason='carried_kit_empty')` で `order_failed` を記録する。

issue の3件が同じ時刻 `18:45:50Z` にこの順で並んでいるのは、この実装順序と一致する。`tests/test_hanjuku_unreadable_card_loop.py` も、unreadable-list fallback 後の empty cancel で block・census・`sortie_kit_empty_cancel`・`order_failed` が出ることを固定している。

### 4. 計画cards None / 在庫 None / 携行未確認は issue レンダリング上の欠落であって runtime 状態ではない

issue 上部の「在庫: None / 携行: 未確認 / 計画cards: None」は、本件の runtime 測定値を直接表していない。

理由は次のとおり。

- `_build_sortie_incident` が作る通常の `sortie_event` には `inventory` / `planned_cards` / `carried_observed` を入れない。
- 一方 `_issue_body` は `sortie_cards = record.get('sortie_event')` として、sortie_failed でも「切り札の携行未確認」節を描く。
- その結果、存在しない `inventory` / `planned_cards` / `carried_observed` が `None`・`未確認` と表示される。
- また `_summarize_plan` は chart order の `cards` フィールドをそもそも写さないため、issue JSON の chart_plan からも raw plan cards は復元できない。

よってこの表示は監査レポートの証拠欠落・表示上のミスリードではあるが、runtime が「在庫不明・計画不明・携行未確認のまま空携行と断定した」ことを意味しない。実際には empty-kit guard に入った時点で effective `want` が非空かつ `carried == []` だったことがコード上分かる。effective `want` の中身（raw plan cards だったか、owner 2026-11-24 の egg_drop 0 自動携行だったか）は issue だけでは特定できないが、どちらでも取消自体は現在の資源保護設計に沿う。

## v1611 修正の適用状況と #5831/#5834 との切り分け

現行 main の `src/docich/hanjuku/strategy/unreadable_card_block.py` には v1611 系の修正が入っている。

- block は「失敗を測った月の間だけ効く」と docstring に明記されている。
- `BLOCK_TICKS = 900` がある。
- `_expired_window` は月表示が変われば失効、月が進まなくても `tick - last >= 900` で失効とする。
- `replan._off_chart` は `unreadable_card_block.expire(mem)` を呼び、解除を `unreadable_card_block_expired` として記録する。
- `orders._ready` と replan 側は active block がある card-carrying order を開始しない。
- `tests/test_hanjuku_unreadable_card_loop.py` は月替わり解除と 900 tick 解除を固定している。

本件では `unreadable_card_loop_blocked` が order_start の後、empty-kit cancel と同時に作られている。#5831/#5834 の残存自己ロックなら、block が先に存在して出撃候補を止める必要があるが、その状態ではこの card-carrying order は readiness で弾かれ order_start に進まない。したがって #5831/#5834 の未修正経路とは判断できない。

issue コメントの再発行には同月 `order_start 2` とあり、compact comment の出撃行は `failed / sortie_order_failed / —` である。ただしこの行が示すのは outcome・reason_code・general表示だけで、deviation reason が `carried_kit_empty` かは分からない。order_start 総数だけでも、block 適用外の cardless order、読取専用 probe、block 作成前後の別 order、または失効後再試行のどれかを区別できない。ローテーション済みログがないため、この追記だけから v1611 の解除欠陥や block bypass とは断定しない。少なくとも初回 incident 自体の因果は fallback + empty-kit guard で説明できる。

## house_deferred_sortie との因果

`house_deferred_sortie` は order_start 時に `arm_sortie_launch_priority` が立てる latch を見て、house flow が家来・状態探索を始めないだけである。`active_sortie_launch_priority` は order が failed など terminal になれば latch を外す。カード一覧の読取、携行選択、出撃確認の empty receipt には介入しない。

#5850 の実欠陥は `flows/month.py` の `chikujou_deferred_sortie` が築城サブ取引を `declined/aborted` にし、その後 `shop['chikujou'] = 'skipped'` で終端化する話である。本件の記録には `chikujou_deferred_sortie` ではなく `house_deferred_sortie` があり、両者は別の flow・別の状態である。したがって #5850 と同じ「deferral が終端化する」型の別経路とは判断しない。

## 残件・未決事項

- shell / `python3` 実行が拒否されたため、fingerprint・incident_id の SHA-256 再計算は未実施。式と入力値は上記のとおり。
- 本番 decision log はローテーション済みのため、effective `want` の具体名（raw plan cards か自動携行か）、同月2件目の order_start の属性、および再発コメント側の incident 詳細は復元できない。
- issue 本文の「切り札の携行未確認」節は sortie_failed に無関係なフィールド欠落を表示している。ゲーム行動の結論には影響しないが、監査レポートの誤読を招く表示改善余地として残る。
