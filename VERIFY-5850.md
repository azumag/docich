# VERIFY-5850 — [半熟英雄] 築城可能なまま月一終了: ch5 12-6

- 対象: docich issue #5850 / 監査 `chikujou_available_at_end` (confidence: high)
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1614-boss-last-general-escape`
- 月: ch5 `12-6`（観測 182回 / 252.3秒 / first_tick 89601）
- 検証範囲: read-only。本ファイル以外の編集・commit・push・PR・`gh` なし。本番 decision log はローテーション済みのため、issue 本文と現行コードだけで検証した。
- 検証ベース: worktree `verify/5850`（ref `456faa6fc1f7346283dcb1e7f90a5187f119d13c`）、`BOT_VERSION = hanjuku-chart-v1615-boss-egg-audit`。
- handoff: `DOCICH_HANDOFF_PATH` の参照確認を含む shell 実行が拒否されたため、正本は未読扱い。GitHub の公開 issue/PR と worktree の現行コードを根拠にした。

## 結論: (a) 実欠陥

`chikujou_deferred_sortie` による一旦の譲渡自体は owner 承認済みの設計だが、現行実装では **1回目の譲渡で築城状態が終端の `skipped` に確定し、同月内に築城へ戻る経路がない**。そのため、`CHIKUJOU_DEFER_LIMIT = 2` まで譲った後は通常探索へ戻すという既存設計（PR #5735）が実運用経路では機能しない。未試行かつ staffed・affordable な候補が残ったまま `month_done` になった本件は誤検知ではなく、実欠陥である。

## ハッシュ再計算

`python3` の実行は2回とも承認拒否された。外部 hash API を使う確認も拒否されたため、本 VERIFY では SHA-256 の hex を独立再計算していない。検品ゲートが再計算できるよう、現行 main の chikujou 系 builder から読んだ式と入力値を残す。

### fingerprint

- コード: `src/docich/hanjuku/month_audit.py` の `_fingerprint(chapter, kind, signals)` は
  `raw = f"{chapter}|{kind}|{'+'.join(signals)}"` を UTF-8 で SHA-256 し、hex 先頭16文字を返す（L3900-3902）。
- chikujou builder は `_fingerprint(mem.get('chapter'), kind, [kind])` を使う（L2637-2639）。`kind = chikujou_available_at_end`、`chapter = 5`。
- 再計算入力（改行なし UTF-8）:
  `5|chikujou_available_at_end|chikujou_available_at_end`
- issue 記載値: `572803a048445bf3`
- こちらでは未計算。式と入力値の特定のみ確認済み。

### occurrence / incident_id

- chikujou builder は汎用 `_incident_id` ではなく、専用に
  `raw = f"{identity.get('runtime_id')}|{identity.get('generation')}|{kind}|{event.get('month')}|{mem.get('chapter')}"`
  を UTF-8 で SHA-256 し、hex 先頭20文字を `incident_id` にする（`month_audit.py` L2634-2636）。
- 再計算入力（改行なし UTF-8）:
  `g1373-b4c4126f|1373|chikujou_available_at_end|12-6|5`
- issue 記載値: `da20c6a0461d9fe5db6c`
- こちらでは未計算。式と入力値の特定のみ確認済み。

### month key

- `_month_key` は `(fingerprint, month, first_tick)`、marker は `key={fingerprint}/{month}/{first_tick}`（`month_audit.py` L3905-3929）。
- issue の値は fingerprint `572803a048445bf3`、month `12-6`、month_summary.first_tick `89601` なので、キー形式は `572803a048445bf3/12-6/89601` で一致する。ただし fingerprint 本体の SHA-256 再計算は上記のとおり未実施。

## 経路検証

### (a) `chikujou_deferred_sortie` は設計どおりの譲渡か、#5812 型の残存か

- 譲渡の発火そのものは設計どおり。`flows/month.py` L1524-1546 は、`active_sortie_launch_priority(mem)` が返す step があり、scroll 済みで、月内 deferral 数が上限未満なら、築城一覧探索を打ち切って B を返す。コメントも owner 2026-11-27 (#5696/#5702) の「出撃の開始から発射確認まで」優先を明示している。
- これは #5812 / PR #5836 の欠陥とは別層である。#5812 は `order_start` 前に月次床が譲った map frame を boss pursuit / housekeeping が奪う dispatch 優先順位の欠陥で、現行コードは `sortie_floor_dispatch` を現観測だけの scoped latch として扱う。本件の `chikujou_deferred_sortie` は dispatch 前 frame の奪合いではなく、`order_start` 後〜発射確認までの `sortie_launch_pending` を見る housekeeping 抑制である。
- launch latch 自体も、`strategy/orders.py` L1102-1198 で目的・probe・plan status・attempt/departure の in-flight 証拠を確認し、終端・確認済み・rollback では latch を落とす実装になっている。issue 本文だけからは latch が恒久に stuck した証拠はない。
- したがって本件を #5812 型の残存とみなす根拠はない。問題は「譲ったこと」ではなく、譲った後に築城へ戻れないことにある。

### (b) `chikujou_skip_after_deferred_sortie` から `month_done` までに築城へ戻る経路はあったか — ない

現行コードでは、1回目の deferral が築城を同月終端へ確定させる。

1. `_chikujou_scroll` の deferral は `sub['declined'] = True` と `sub['aborted'] = True` を立てて B を返す（`flows/month.py` L1534-1546）。
2. 月メニューへ戻ると `_finish_month_sub` が未払いの築城 sub を精算する。`verified` は無く、`sub['declined']` かつ残金不変の分岐でも、`more` は `sub.get('cost_declined')` と `not sub.get('aborted')` を要求する（L2248-2256）。deferral は cost decline ではなく、`aborted=True` なので `more` は必ず偽である。
3. 増築済みが空なら `shop['chikujou'] = 'skipped'` になる（L2256-2258）。本件は `upgrades: []` なので `skipped` で確定する。最後に `chikujou` 記録が「築城を見送った／結果と支払いを照合できないため追加の増築は行わない」となる（L2260-2270）。これは issue の 17:24:31Z の記録と一致する。
4. その後 `_month_extra` の末尾から `_month_chikujou` が呼ばれても、同関数は `shop.get('chikujou') != 'check'` なら即座に抜ける（L1235, L1616-1618）。`skipped` を `check` に戻す既存経路は recruit hold 解放時だけで、`chikujou_held` が必要である（L670-678）。本件は recruit/egg hold ではなく出撃 deferral なので該当しない。
5. `_note_chikujou_skip_unexplained` は月終了時に理由を記録するだけで、状態を戻さない（L855-927）。deferral を見て `chikujou_skip_after_deferred_sortie` を記録し（L899-910）、そのまま `month_done` に進む（L815-824）。

さらに `CHIKUJOU_DEFER_LIMIT = 2` は実運用経路では事実上機能しない。deferral が1回で sub を終端し `shop['chikujou']` を `skipped` にするため、同じ月に2回目の deferral へ到達できないからである。`tests/test_hanjuku_chikujou_scroll.py` L267-286 の上限テストは、各 deferral 後にテスト側で `sub['declined']` / `sub['aborted']` を手動リセットしているため、この終端化をカバーしていない。PR #5735 の説明は「上限超過後は築城を進める（『築城可能なまま月一終了』を防ぐ）」なので、現行実装はその意図と一致していない。

### (c) 未試行の候補6城は実際に築城可能だったか

監査の意味では少なくとも1城は築城可能で、6城とも候補として残っていた。実ゲーム内のレベル/見積りは未観測なので全6城の支払い成功までを証明するものではないが、現時点の反証もない。

- 資金: `_chikujou_affordable` は `gold >= reserve + CHIKUJOU_SPARE` で、spare は 1（`economy.py` L1477-1490）。本件は 4195 >= 80 + 1 で明確に真。コメント上、実際の築城費は最大20Gで、quote 画面でも reserve 割れを確認するため、少なくとも最初の候補の支払い不能は考えにくい。
- 在城: `_chikujou_candidates` は所有城のうち「garrison が空と確定している城」だけを外す（`economy.py` L1574-1585）。issue の世界状態では6候補すべてに将軍1名がいる。テラビルだけ空で候補から外れており、これは実装と一致する。
- レベル上限: tried 済み4城（アルマムーン/オトラント/カルーン/クロチェット）は実一覧でレベル5を読み、`chikujou_max_level_seen` により除外された。6候補についてはレベル5の観測も、増築不可の refusal も `chikujou_castle_unavailable` もない。issue の `maxed` / `unavailable` / `refused_castles` / `cost_declined` もその状態と一致する。
- #5803 の非連続走査: ch5 catalog は `アルマムーン, オトラント, クロチェット, カルーン, ジュメルズ, テラビル, ヒュペルボレア, ボッサール, アイアイエー, バスカビル, プトレマイス, ボス`（`hanjuku_chart.py` L471-473）。本件では全通常城を保有しており、表示一覧は catalog 順の連続集合になるはずで、#5803 の「所有状況で非連続窓になる」型は主因ではない。先頭4城を maxed と読んだ後、下へ1回 scroll しただけで deferral されたため、候補行へ到達する前に探索が止まった。PR #5829 の修正範囲ではこの早期終端はカバーされない。

### (d) 既存修正でカバー済みか

- #5806 / v1597: `chikujou_skip_after_deferred_sortie` の診断名を付けただけで、PR 本文も監査条件や築城再開は対象外と明示している。本件で issue に正しい診断名が出ているのはこの修正の効果だが、築城機会の喪失は防いでいない。
- #5835 / v1610: 将軍一覧 strict 読取の回復であり、築城 sub の終端化とは無関係。
- #5829 / #5803: 築城一覧の非連続窓の走査方向を直したが、本件は全通常城保有の ch5 で、走査方向欠陥へ到達する前に deferral で終わっている。カバーされない。
- #5836 / #5812: 月次床の譲渡 frame を dispatch へ優先する修正で、`order_start` 後の築城 deferral 終端化とは別問題。カバーされない。
- #5846 / PR #5852: camp recall の月末延期と boss_move 同月再試行の未整合であり、本件の築城終端化とは別系列。同じラン・章でも因果を寄せる根拠はない。
- #5844: launch-priority latch 自体が設計どおり働いた事例ではあるが、築城が1回の deferral で `skipped` 確定する実装を正当化するものではない。
- #5849 / #5847: ボス突入後 generic A / 判定不能の系列で、本件の築城経路とは無関係。

## 残りの未決点

- SHA-256 の fingerprint/occurrence は実行承認が得られず未計算。上記の式と入力値から検品ゲートで再計算が必要。
- 本番 decision log と frame はローテーション済みなので、6候補の実レベルや個別 quote は直接確認できない。ただし監査入力上は staffed・affordable・not maxed/not refused であり、ボットが quote 確認へ到達すらしなかったことが問題の核心である。
- owner が「発射確認へ時間を回すため、増築0件でも当月の築城を諦める」ことを許容するかは別の設計判断になりうる。ただし少なくとも現行の `CHIKUJOU_DEFER_LIMIT = 2` と PR #5735 の説明に照らすと、実装は意図した上限制御になっていない。
