# VERIFY-5860 — キャンプ帰還未確認: ch6 アルマムーン

## 結論

**(a) 実欠陥**。

ただし、実欠陥は「帰還Aの送信 receipt があるのに受理・到着を断定せず、未確認として保持する」こと自体ではない。`input_receipt_confirmed=True` かつ `picker_closed=False` のとき、帰還Aを重複送信せず bounded に未確認へ落とし、目的地の将軍一覧を後で読む経路は現行設計どおりである。

実欠陥は、`await_dispatch` が観測した `map_target` が**本当に自分の帰還ピッカーか**を証明しないまま、カバルッサ出撃用の target Yジャンプ直後の `map_target` / `unknown` を帰還 dispatch 確認窓へカウントし、終端で `B` を返し得ることである。本件の時系列は `y_jump_open`（カバルッサ）→ `y_jump_confirm`（カバルッサ）→ `y_jump_target_settle_hold` → 4秒後に `camp_recall_unconfirmed` であり、終端時の画面は `map_target`、直近画面は `map_target / map_target / unknown / unknown / map_target / map_target` だった。本番ログはローテーション済みで物理ピッカーの最終所有者を直接再生できないが、少なくとも現行コードにはこの混線を防ぐ所有者証明がなく、issue の記録はその欠陥パターンに一致する。

したがって三分類では、これは「設計どおりの bounded な未確認保持」ではなく、**出撃 target Yジャンプと camp recall dispatch 確認の所有者境界の欠陥**と判定する。`きかん` へ戻らない owner 方針そのものは維持されており、本件はその方針違反ではない。

## 1. fingerprint / occurrence の再計算

`python3` の実行は複数回承認却下されたため、ハッシュ値そのものは**未計算**である。検品ゲートで再計算できるよう、現行 main の式と入力値を残す。

### fingerprint

`src/docich/hanjuku/month_audit.py` の camp incident builder は次を使う。

- `_build_camp_incident`: `record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])`
- `_fingerprint`: `raw = f"{chapter}|{kind}|{'+'.join(signals)}"`、`hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]`

本件の入力:

```text
chapter = 6
kind = camp_recall_unconfirmed
signals = ["camp_recall_unconfirmed"]
raw = "6|camp_recall_unconfirmed|camp_recall_unconfirmed"
expected = "ea6dd8f4a62c57e8"
```

### occurrence / incident_id

camp builder の occurrence 相当 `incident_id` は次である。

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{event['reason_code']}|{event.get('camp')}|"
       f"{event.get('general')}|{int(float(now))}")
hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

issue JSON の `created_at` は `1795898389.1728363` なので `int(float(now))` は `1795898389`。Python の f-string では `camp=[20, 195]`、`general=None` は次の文字列になる。

```text
runtime_id = "g1373-b4c4126f"
generation = 1373
kind = "camp_recall_unconfirmed"
reason_code = "camp_arrival_unconfirmed"
camp = [20, 195]
general = None
now = 1795898389
raw = "g1373-b4c4126f|1373|camp_recall_unconfirmed|camp_arrival_unconfirmed|[20, 195]|None|1795898389"
expected incident_id = "f789a1ca3a482f6799e2"
```

issue の key `ea6dd8f4a62c57e8/13-3/97097` は、値の構成上 `fingerprint / month / first_tick` に対応する。ハッシュ部の一致は未計算のままである。

## 2. 現行 main の dispatch / arrival 確認経路

現行 main の `src/docich/hanjuku/flows/recall.py` では、帰還Aは `_request_recall` で `await_dispatch` へ入り、「予約」であって送信・受理・到着の証明ではない。`_recall_dispatch_step` は同じ request trace を持つ sender journal の `_recall_inputs` を見て `input_sent` を立てる。したがって issue の `input_receipt_confirmed=True` の意味は、**ゲームが受理したことではなく、同じ run / 判断 / frame に紐づく帰還Aが入力送信系へ渡った receipt を確認したこと**である。

受理の判定は別である。`input_sent` 後に裸の `map` が観測されると `picker_closed=True` になり、中断や場面覆いがなければ `accepted` / `dispatched` になる。逆に `picker_closed=False` のまま6観測に達すると、入力送信済みでも `status='arrival_unconfirmed'` で `camp_recall_unconfirmed` を記録する。本件の `stage=await_dispatch / steps=6 / status=arrival_unconfirmed / input_receipt_confirmed=True / picker_closed=False` はこの分岐と一致する。

設計上の bounded 性は次のとおりである。

- 送信 receipt が無い場合だけ、6観測で `await_dispatch_stale` へ降格し、stale 側でも `DISPATCH_STALE_STEP_LIMIT=12` / `DISPATCH_STALE_TICK_LIMIT=400` / `DISPATCH_RESEND_MAX=1` で止まる。
- 未送信が sender journal から積極的に証明できた場合だけ、開いているピッカーの同一性を確認してAを一度だけ補送する。
- 本件のように送信 receipt がある場合は重複Aを送らない。
- `status='arrival_unconfirmed'` で送信済みなら、`roster_read_due[goal] = tick + RECALL_READ_DELAY`（180 tick）を登録する。`strategy/replan.py` は章共通で read-only roster probe を計画し、`routes.py` は TTL 900 tick を超えた古い due を落とす。

この部分だけを見れば「未確認として保持」は設計どおりである。しかし、この設計が正当なのは `await_dispatch` 中の `map_target` が帰還ピッカー自身だと分かる場合に限られる。

## 3. 本件で問題になる所有者境界

`recall.py` の終端は、`status` を決めた後、画面が `world_map` / `map_target` / menu 系なら `[pad('b')]` を返す。自分の帰還ピッカーなら掃除として正しいが、出撃側の target picker なら出撃選択をキャンセルし得る。

一方、orchestrator の sortie 優先 gate `_sortie_owns_the_field` は `sortie_attempt` の `confirmation_tick` または `tick` だけを見て、300 tick で効力を失う。`sortie_attempt` 自体は `deploy.py` の `sortie_confirm` 時点で作られるため、通常の最初の target 選択はこの gate に入る。しかし、戦闘や中断を挟んで target 選択が再開された場合でも、後から始まった target Yジャンプや `mem['y_jump']` の存在はこの gate の時計を更新しない。別系統の `active_sortie_launch_priority` は、active plan step・target-selection attempt・departure reservation・launch probe を根拠に「出撃の開始から発射確認まで」を判定し、house / chikujou の探索を止める。つまり出撃優先の判定が house 系と recall 系で一致していない。

本件では 20:39:23 に `house_deferred_sortie`（「出撃の開始から発射確認までのため、家来・状態の探索を見送る」）が出て、20:39:26〜20:39:45 には chart step `A:fbf98fb6:M82dfd8` のカバルッサ target Yジャンプが進行した。少なくとも house 側はこの出撃を生きた launch として扱っていた。それでも 20:39:49 に camp recall の `await_dispatch` が `map_target` で終端した以上、recall 側の yield gate がこの生きた target 選択を所有者として扱えていないか、所有判定を迂回したかのいずれかである。実際、orchestrator のコメントも `y_jump_open/confirm` と camp recall が交互に走った過去事例を挙げて所有者衝突を認識している。

さらに、`await_dispatch` 側は `input_sent=True` だと `_dispatch_owner_foreign` の preempt 判定へ入らず、`map_target` / `unknown` を自分の確認窓として `steps` と `recent_screens` に積み上げる。画面種別だけでは、送信後も閉じなかった帰還ピッカー、閉じた直後に出撃側が開いた別ピッカー、出撃側に再利用されている同じ物理ピッカーを区別できない。本件の直近画面が `map_target` と `unknown` だけで裸の `map` を欠くのは、まさにこの識別不能な状態である。

特に本件では、直前の `y_jump_open` / `y_jump_confirm` が chart step `A:fbf98fb6:M82dfd8`・対象カバルッサであり、RECALL 用 jump を示す `step='RECALL'` や `camp_recall_y_route` ではない。したがって、これは設計された「camp recall のいどう→Y(RECALL)」経路の正常な直後イベントではなく、**通常出撃の target Yジャンプと既存/残留した camp recall の await_dispatch が時間上接続したパターン**である。4秒後に `camp_recall_unconfirmed` が `map_target` で終端し、その終端アクションがBを返し得る現行実装は、出撃 picker を帰還ピッカーと誤認して閉じる危険をそのまま持つ。

この意味で、`input_receipt_confirmed=True` / `picker_closed=False` / `screen=不明` は次を示すにとどまる。

- `input_receipt_confirmed=True`: 入力送信 receipt はある。
- `picker_closed=False`: 裸の `map` によるピッカー閉鎖証明は得られていない。
- `screen=不明`: incident 化時点では信頼できる単一画面分類が camp event に残っていない。実際の判定材料は `last_screen_kind` / `recent_screens` で、そこには出撃 picker と区別できない `map_target` が並ぶ。

## 4. 既存修正との関係

issue 指示で挙げられた3件を公開 GitHub と現行コードで確認した。

- #5803 / PR #5829 v1607 は `chikujou_available_at_end`、築城一覧の非連続スクロール修正である。camp 帰還 dispatch 確認ではなく、本件経路をカバーしない。現行 main には `_chikujou_scan_direction` の修正コメントと回帰テストが存在する。
- #5799 / PR #5824 v1605 は `battle_retreat_with_resources`、退却 open と選択済み切り札 flow の順序修正である。camp 帰還 dispatch 確認ではなく、本件経路をカバーしない。現行 main には battle.py の #5799 コメントと回帰テストが存在する。
- #5846 / PR #5852 v1616 は camp 系だが、月末猶予による砦しゅつげき延期を同月 requeue しない修正である。現行 main の `post_month_status.py` には `recall_deferral` marker の consume がある。本件はドーム/砦/月末延期ではなく、`await_dispatch` で送信 receipt 済みの通常 camp recall なので適用外である。

したがって、本件はこれらの修正でカバー済みの残存ではない。関連する既存設計としては、#4978（picker close を受理と見なす）、#5127（送信済み未受理でも目的地 roster read）、#5665（未送信証明の stale/resend）が入っているが、いずれも「送信済みで foreign sortie picker が混入する」所有者問題を解いていない。

## 5. 変更しない判断と残件

この検証ではコードを変更していない。修正案の候補としては、少なくとも `await_dispatch` 終端で `map_target` の所有者を証明できない場合は foreign sortie picker へBを送らないこと、target Yジャンプ進行中または出撃 picker の所有が残る間は recall の dispatch 観測を coverage 外として扱うこと、必要なら request trace と picker identity（goal / target_cell / marker）が一致しない画面を preempted/ambiguous として扱うことが考えられる。ただし実装・テストはこの VERIFY の範囲外である。

未決の点:

- 本番 decision log はローテーション済みなので、20:39:49 の物理 `map_target` が帰還ピッカーだったか出撃 picker だったかを frame 単位で再生できない。ただし、現行コードがこれを区別できないことはコードレベルで確定している。
- fingerprint / incident_id の SHA-256 再計算は python3 実行の承認却下により未実施。上記の式と入力値から検品ゲートが再計算する必要がある。
- handoff 正本の参照確認も shell 実行却下のため未実施。今回の判断は公開 issue と worktree 内の現行コードだけに基づく。
