# VERIFY-5917 — [半熟英雄] 月内出撃ゼロ: ch7 出撃開始後に発射されない

## 結論

**(b) 既存修正でカバー済み**。

#5917 は誤検知ではない。発生時の v1632 では実欠陥だったが、その連鎖は #5907 と同じ根本原因、すなわち「切り札選択画面が『きりふだはありません……』という確定した空在庫画面を示していたのに、通常の4行在庫表として読めない扱いになり、在庫不明のまま同じ開幕札を要求して空携行出撃が取消される」ものだった。PR #5915（v1633、commit `3c7a54237abd2133dd6bdb9905ef46f15e90aa67`）はこの exact panel を在庫ゼロの構造読みとして扱う修正であり、本件をカバーする。現行コードに残った別要因の実欠陥とは判定しない。

## 対象

| 項目 | 値 |
|---|---|
| Issue | azumag/docich#5917 |
| kind / confidence | `zero_sortie` / `high` |
| signature | `departure_failure` |
| fingerprint | `7133a21cc77fe435` |
| occurrence / incident_id | `6c2074ff6c54554c6096` |
| month key | `7133a21cc77fe435/17-6/149994` |
| run | `g1373-b4c4126f` / generation `1373` |
| ラン時版 | `hanjuku-chart-v1632-merchant-unbought-issue-body` |
| 章 / 月 | ch7 / 17-6 |
| 月の観測 | 676回 / 1000.339817秒 / first_tick 149994 / last_tick 150669 / max gap 3.054秒 |
| 出撃 | confirmed 0 / departures 0 / launch_events 0 / order_start 1 / order_launched 0 |

証拠は `/home/hatch/work/evidence-5917/month_audit.jsonl`（対象 incident は37行目）と `/home/hatch/work/evidence-5917/decisions-5917.jsonl`（940行、17:43:20–18:00:01 UTC）。issue 本文の公開ページを確認した。公開ページ上の Activity はラベル付けだけで、追加の issue コメントは見えなかった。

## fingerprint / occurrence / signal の照合

この worktree の v1632 の監査実装では、ハッシュは専用 builder の入力式で作られる。

- `src/docich/hanjuku/month_audit.py:4043-4045`: `_incident_id` は `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")[:20]`。
- `src/docich/hanjuku/month_audit.py:4048-4050`: `_fingerprint` は `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`。
- `src/docich/hanjuku/month_audit.py:4224-4228`: `_build_incident` は `primary = _primary_signal(signals)` を求め、`_fingerprint(chapter, kind, [primary])` を呼ぶ。全 signal をそのまま連結する独自 raw ではない。
- `src/docich/hanjuku/month_audit.py:3929-3930`: `order_start` があり `departures` が0なら `order_start_without_launch` が立つ。
- `src/docich/hanjuku/month_audit.py:350-351`: `order_start_without_launch` は primary `departure_failure` に対応する。

したがって入力 raw は次のとおり。

| 値 | 入力 raw | 期待値 | 照合 |
|---|---|---|---|
| occurrence | `g1373-b4c4126f\|1373\|7\|17-6` | `6c2074ff6c54554c6096` | issue 本文と month_audit 37行目で一致 |
| fingerprint | `7\|zero_sortie\|departure_failure` | `7133a21cc77fe435` | issue 本文と month_audit 37行目で一致 |
| month key | fingerprint + month + first_tick | `7133a21cc77fe435/17-6/149994` | issue 指定値と一致 |

fingerprint の入力・出力対は #5907 と完全に同じで、`/home/hatch/work/evidence-5903-fix/VERIFY-5907.md` lines 36-44 では同じ raw から `7133a21cc77fe435` が再計算済みである。今回の環境では検証用 `python3` 実行が許可されなかったため、occurrence について新規の SHA-256 再計算を実行済みとは書かない。ただし、builder の呼び出しが `[primary]` であること、配布証跡 month_audit 37行目が issue 本文と同じ fingerprint / incident_id / first_tick を持つことは確認した。ハッシュ不一致を示す材料はない。

## 17-6 の時系列

決定ログの先頭は 17:43:20.570 UTC なので、以下の UTC 時刻は epoch と同じ差分で読める。

| 時刻 UTC | 証拠行 | 事象 |
|---|---|---|
| 17:43:20 | decisions line 1 | 17-6 の観測開始。全行の `bot_version` は v1632。 |
| 17:50:46 | line 460 | `post_month_sequence_finished`。月次の個別確認は通常攻略へ制御を返している。 |
| 17:50:48 | line 462 | `card_census_start`、reason `unreadable_card_loop`。 |
| 17:51:49–17:51:50 | lines 504, 506 | `card_census_abort` が2件。`pages=[]` / `reason=observation_limit` で全所持読みは完走せず、台帳を変えず中止。 |
| 17:51:50 | line 507 | `card_census_disabled`、同じ章で2回連続中止のため章内では試さない。 |
| 17:51:54 | line 511 | `card_census_rearmed`。未観測の優先札が残るため同じ月に一度だけ再武装。ただし、この後の完走記録はない。 |
| 17:52:02–17:53:26 | lines 521, 608 | ガスパチョ対デーメーテールの防衛戦。`order_start` の直後ほぼ同じ観測で勝利終了し、出撃フロー自体は map へ戻って進む。 |
| 17:52:47 | line 568 | `unreadable_card_block_expired`。routes は `attack / アルマムーン / レオナール`。 |
| 17:53:25 | line 605 | 月内唯一の `order_start`。chart `A:06ffa374:M4dbd70`、general カシス、source アルマムーン、target ベンゴディ、purpose attack、cards `['イッテツーン','イッテツーン']`。 |
| 17:53:53 | line 634 | `card_select` の `situation_held`。candidates に `きりふだセレクト` x=136/y=31、`きりふだは` x=168/y=55、`ありません……` x=168/y=71。`hand=null`。 |
| 17:53:55 | line 637 | `card_list_unreadable_depart` attempt 1 / readings 6。空在庫表示を読み取り不能として、計画札なしで確認へ進む fallback。 |
| 17:53:56以降 | lines 639, 657–669 | `sortie_confirm` でも `きりふだは` / `ありません……` が読め、`carried_cards_read=[]`。一方 expected はイッテツーン2枚なので `kit_mismatch:0/2` で保留。 |
| 17:53:57 | line 641 | 一度目の `sortie_hold_abandoned`、hold_count 13。出撃画面を分類できないまま保留上限で取消し。 |
| 17:54:18–17:54:21 | lines 653–656 | 同じ chart step が再度 card_select / sortie_confirm へ入り、同じ空画面と `carried=[]` の不一致へ戻る。 |
| 17:54:28 | lines 672–674 | `unreadable_card_loop_blocked` → `sortie_kit_empty_cancel` → `order_failed`。planned はイッテツーン2枚、carried は `[]`、deviation_reason は `carried_kit_empty`。 |
| 17:54:33 | line 678 | `chart_interim_hold` / `interim_no_candidates`。奪還・攻撃・移動のいずれも作れず、次の出撃候補がない。 |
| 17:55:08 | line 702 | リーキ対アルテミスのフィロメラ防衛戦開始。 |
| 17:55:32以降 | lines 711以降 | 初めて `battle_okunote_*` が出る。order_failed から約44秒後。 |
| 17:57:35 | lines 841–843 | フィロメラ防衛敗北、`castle_lost_observed`、battle_result loss。 |
| 17:57:38 | line 850 | 再び `chart_interim_hold` / `interim_no_candidates`。この後も order_start はない。 |

## 直接原因の切り分け

直接の非発射連鎖は、奥の手ではなく空の切り札選択画面である。

1. v1632 の `src/docich/hanjuku/os_layer/readers.py:1118-1196` の `_measured_card_select` は、ヘッダが `きりふだセレクト` 加えて `あと0こ` などの個数表示を持ち、55/71/87/103行目にカード名と数量がある通常4行在庫表だけを構造読みする。少なくとも1行のカード行が必要で、hand も必要である。
2. 17-6 の実画面はそれではなく、右ペインに `きりふだは` / `ありません……` だけを出す空在庫画面だった。line 634 の座標は PR #5915 が受領条件にした exact layout と一致する。
3. v1632 にはこの空画面専用の reader がないため、`_measured_card_select` は `None` を返し、`src/docich/hanjuku/flows/deploy.py:3388-3443`（runtime copy では `src/docich/hanjuku_speedrun/hanjuku/flows/deploy.py:3378-3421`）の unreadable fallback に入る。これが line 637 の `card_list_unreadable_depart`。
4. 出撃確認側では空携行パネル自体は読めて `carried=[]` になるが、計画上の want はまだイッテツーン2枚のままである。`src/docich/hanjuku/flows/deploy.py:3578-3585` で `carried` / `want` を比較し、3601行以降で mismatch として保留する。
5. 保留上限後、`src/docich/hanjuku/flows/deploy.py:3643-3673` の empty-kit guard が発火する。unreadable fallback 経由なので `unreadable_card_loop_blocked`、続いて `sortie_kit_empty_cancel`、`order_failed` になる。これは lines 672–674 と一致する。
6. empty-kit guard 単体は資源保護の fail-closed 動作だが、ここでは画面が実際には「在庫ゼロ」を確定表示していた。それを在庫不明へ倒したことが upstream の欠陥である。

奥の手経路は時系列で除外できる。`order_failed` は 17:54:28、初めての `battle_okunote_*` は 17:55:32で、約44秒後である。奥の手を使ったリーキの防衛戦は、出撃失敗後の `chart_interim_hold` のさらに後に始まっている。したがって issue 本文の表に `battle_okunote_*` が多いのは、失敗後の時間が防衛戦に費やされたためで、17-6 の出撃ゼロを起こした連鎖そのものではない。`battle_grind` signal は副次情報にすぎない。

## #5907 との同一根因性

#5907 の検証 (`/home/hatch/work/evidence-5903-fix/VERIFY-5907.md`) が整理した連鎖は次だった。

- card_select unreadable fallback
- 計画札あり・carried 空による empty-kit cancel
- `unreadable_card_loop_blocked`
- card census による台帳回復が abort / disable で戻らない
- 同じ開幕札を要求し続ける

17-6 も同じ順序を生ログで直接示す。特に line 634 は「読めない画面」ではなく、空在庫であることを示す確定表示だった。census も `start` 後に `pages=[]` / `observation_limit` の abort レコードを出して完走せず、同じ章の連続 abort として disable 後に一度 rearm されただけである。これは #5907 と同じ回復不能ループの一断面であり、別の okunote 欠陥ではない。

## PR #5915 で修正済みか

修正済みと判定する。根拠は次のとおり。

1. PR #5915 は 2026-11-29T17:59:56Z（2026-11-30 02:59:56 JST）に main へマージされ、post-merge `ci-required` は SUCCESS と表示されている。本件の出撃失敗は 17:54:28Z で、修正マージ前の v1632 によるものである。
2. PR diff で `src/docich/hanjuku/os_layer/readers.py` に `_empty_card_select` が追加された。受領条件は `screen.kind == 'card_select'`、`hand is None`、`きりふだセレクト` at x=136/y=31、`きりふだは` at x=168/y=55、`ありません……` at x=168/y=71、その他の右ペイン文字なし、カード名なしである。
3. 17-6 の line 634 はこれらの条件と一致する。タイトル・本文の x/y が同じで、`hand=null`、右ペインに数量や通常カード行がない。
4. PR diff で `src/docich/hanjuku/flows/deploy.py` に `_empty_card_select_step` が追加された。この step は `observe_full_card_inventory(mem, [])` で全所持を0に確定し、`card_census_booking.clear(mem)` で census 予約を満たし、同じ出撃元の unreadable-card block を解除し、選べない計画札だけを `card_drop` へ移して `[pad('b')]` で携行確認へ進む。
5. `card_drop` は既存の `_deploy_cards`（この worktree の `src/docich/hanjuku/strategy/kit.py:72-80`）で計画携行から1枚ずつ除かれる。本件では picked がなく planned がイッテツーン2枚だけなので、修正後は confirm 時点の want が空になる。
6. confirm では実測 carried も空なので `got == want` となり、`src/docich/hanjuku/flows/deploy.py:3696-3722` の通常承認経路へ進める。したがって line 672–674 の `unreadable_card_loop_blocked` / `sortie_kit_empty_cancel` / `order_failed` は発生しない。
7. PR #5915 には、空在庫読みで全所持0化して空携行出撃を承認するテスト、未選択コピーだけを外すテスト、ずれた画面やカーソル付き画面を拒否するテストが追加されている。post-merge CI も SUCCESS である。

この修正は census abort そのものを直すものではないが、本件の連鎖では census 完走を待たず、出撃時の空選択画面そのものを完全な在庫証拠として使う。したがって 17-6 の failure mode はカバーされる。

## (a)/(c)/(d) でない理由

- **(a) 実欠陥（現在も未修正）ではない**: 発生時は実欠陥だが、同じ exact panel を対象にした PR #5915 が既に main へマージ済みで、ログの画面条件と受領条件が一致する。別の未修正原因とは判定しない。
- **(c) 誤検知ではない**: 17-6 は confirmed/departures/launch_events がすべて0で、order_start が発射へ到達しなかった事実がある。翌5分も departures 0 / recovered false である。
- **(d) 判定不能ではない**: 17-6 本体の decisions が残っており、空画面の座標、planned/carried、取消し、 census abort、奥の手の開始時刻がすべて確認できる。

## 残件・注意

- この worktree は検証用に修正前の v1632 を保持しており、`src/docich/hanjuku/version.py` と runtime copy の `src/docich/hanjuku_speedrun/hanjuku/version.py` はともに `hanjuku-chart-v1632-merchant-unbought-issue-body` である。ここに `_empty_card_select` が無いことは、現行 main の未修正を意味しない。
- 17-6 後半のフィロメラ防衛戦と奥の手選択には個別の観察点がありうるが、本 issue の出撃ゼロ連鎖の原因ではない。奥の手の成否・自傷リスクを別途検証するなら別 issue / 別証跡で扱うべきである。
- 今回は検証のみで実装を変更していない。コード変更がないためローカルの compile/test は実行対象外と判断した（この環境では python3 実行自体も許可されなかった）。
