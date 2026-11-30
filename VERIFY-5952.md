# VERIFY-5952 — ch7 18-8 月内出撃ゼロ

## 結論

**(a) 実欠陥**。`zero_sortie` 自体は事実どおりで、誤検知ではない。ただし issue の主シグネチャである「月次処理がマップを占有」は、今回の支配的な原因としては不正確である。月次処理は 22:47:55Z に完了確認まで進み、その 5 秒後には出撃先ピッカーへ戻っている。実際に月を壊したのは、**既に active だった出撃 `A:abf3ebdb:M3d1d9a`（ヘパイストス / アルマムーン → マンシー）が、出撃先ピッカーの目標確定へ進めないまま、戦闘割り込みと再開を月内いっぱい繰り返した**ことである。

これは #5904 / #5907 / #5917 の切り札在庫・census ループとは別の欠陥である。本件では、既存修正 PR #5915 が対象にした空の切り札選択画面が正しく `card_select_empty` として読まれ、約 2.5 秒後に `sortie_confirm` へ進んでいる。したがって既存修正でカバーされる範囲は通過済みで、残る目標選択・所有状態照合・active 出撃の解放という別段の liveness 欠陥が残っている。

## fingerprint / occurrence / key の照合

`src/docich/hanjuku/month_audit.py` の実コードでは、月次 incident の識別子は次の式である。

- `_incident_id`: `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")` の先頭 20 桁
- `_fingerprint`: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")` の先頭 16 桁。`_build_incident` では `signals=[primary]` を渡す
- `_month_key_marker`: `{fingerprint}/{month}/{first_tick}`

本件の入力は incident JSON と照合して次のとおりである。

- fingerprint 入力: `7|zero_sortie|monthly_scan`
  - `chapter=7`
  - `kind=zero_sortie`
  - `signature/primary=monthly_scan`（signals は `monthly_scan_after_done` / `monthly_scan_yield` / `battle_grind`）
- fingerprint 出力: `b32f10e63ab687cd`
- occurrence 入力: `g1373-b4c4126f|1373|7|18-8`
  - `runtime_id=g1373-b4c4126f`
  - `generation=1373`
  - `chapter=7`
  - `month=18-8`
- occurrence 出力: `7a63f81e0883c9372af5`
- key: `b32f10e63ab687cd/18-8/160999`
  - `month_summary.first_tick=160999` と一致

この環境では shell 実行（Python だけでなく read-only の `jq` / `ls` を含むコマンド）が拒否されたため、SHA-256 の暗号学的な再計算は未実施である。上記は、実コードの算出式・incident JSON の入力値・issue/audit の出力値の三段照合までであり、「ハッシュを再計算して一致した」意味ではない。検品ゲート側で再計算が必要な場合の入力は上記のとおり確定している。

## zero_sortie 判定の妥当性

`month_audit.py` の zero_sortie は、月を最初から観測し、当月の `month_sorties.launches`（confirmed）と decision log 上の departures がともに 0 のときに立つ。本件の incident は次を満たす。

- `started_clean=true` / `chapter_changed=false` / `irregular_month=false`
- 観測 465 回 / 1010.3 秒 / max gap 7.0 秒
- decisions coverage 0.98
- `confidence_reasons=[]` で `confidence=high`
- `confirmed=0` / `departures=0` / `launch_events=0` / `order_start=0` / `order_launched=0`

`order_start=0` は「出撃を試みなかった」意味ではない。`A:abf3ebdb:M3d1d9a` は月初以前から active / `launched_unconfirmed` 系の継続出撃として残っており、当月は新規 `order_start` を記録せずに、既存の出撃先ピッカー再開へ入ったためである。実際、当月内に将軍一覧・空の切り札選択・出撃確認まで進んでいる。

## 月内時系列

証拠は `/home/hatch/work/evidence-5952/decisions-5952.jsonl`（1795992400–1795993600 UTC、880 行）と issue #5952 本文に埋め込まれた incident JSONである。epoch `1795992400` は 2026-11-29 22:46:40Z。

### 月次処理は完了し、一度は出撃へ譲っている

- 22:46:40Z 前後: 18-8 の月次メニュー処理中。募集・兵士補充・商人処理へ進む。
- 22:47:16Z〜22:47:45Z: 築城一覧を 19 回スクロールするが、未試行候補 `マンシー` を確認できず `chikujou_held` / `castle_scan_exhausted`（これが #5951 の側面）。
- 22:47:48Z: `month_done`。
- 22:47:55Z: `month_confirm` と `post_month_status_armed`。
- 22:48:00Z: `sortie_target_resumed` が出て、出撃先ピッカーへ戻る。

したがって、少なくともこの時点以降は「月次処理がマップを占有し続けて出撃できない」時系列ではない。

### 初回の目標確定は戦闘前に既に失敗している

- 22:48:00Z: `sortie_target_resumed`、対象はマンシー。
- 22:48:23Z: 1 回目の `y_jump_confirm` は world cursor `[105.5,132.5]` に決定。
- 22:48:26Z: `align_failed` / `target_not_under_marker`。marker `[140,112]` に対し、読み取れた屋根は `kind=enemy` / target `[144,127]`。一方、bot の内部の所有状態ではマンシーは自軍扱いで、確認に必要な `want` は `own` だった。
- 22:48:26Z〜22:49:02Z: 同じ Y 座標へのジャンプを attempt 2〜6 まで繰り返すが、同じ所有色不一致で確定できない。
- 22:49:03Z: 最初の `launch_interrupted_by_battle` / `order_launched_unconfirmed`。ここで防衛戦が割り込む。

最初の戦闘割り込みまで約 63 秒あったが、その間に 6 回の Y jump budget を使うほど目標確定が滞っていた。後続の戦闘だけを原因とする説明では足りない。

### 戦闘割り込みと再開が月内を占有する

- 22:49:09Z〜22:53:00Z: 1 回目の防衛戦（カシス対ジェラート、勝利）。
- 22:52:55Z: ゲーム側が出撃先マーカーを戻し、`sortie_target_resumed` / `launch_interrupted_by_battle(resumed)`。
- 22:53:04Z: 再度 `align_failed` / `target_not_under_marker`（同じ marker/roof 不一致）。
- 22:53:06Z: `order_pending` / `resumed_picker_target_unverified`。同月の再開枠で再試行。
- 22:53:07Z: 調整チャートが適用され、アポロンほかによるハシオクラム奪還の出撃候補ができる。同時に `post_month_sortie_floor` で月次確認は出撃へマップを譲る。
- 22:53:07Z〜22:53:18Z: 出撃元アルマムーンへの castle jump。
- 22:53:21Z: ヘパイストスを将軍一覧で確認。
- 22:53:26Z: `card_select_empty`。「きりふだはありません」を構造読みし、空携行のまま進む。
- 22:53:28Z: `sortie_confirm`。
- 22:53:32Z: 再駆動で出撃先ピッカーが再オープン（`launch_interrupted_by_battle` / resumed / used=1）。
- 22:54:20Z: 2 回目の防衛割り込みで `order_launched_unconfirmed`。
- 22:54:26Z〜22:55:57Z: 2 回目の防衛戦（マスカット対バーミセリ、勝利）。
- 22:55:51Z: ピッカーがゲーム側で復帰。
- 22:56:21Z: さらに防衛が始まり、22:56:34Z〜22:57:34Z に戦闘。
- 22:57:50Z: 3 回目の `launch_interrupted_by_battle` / `order_launched_unconfirmed`。
- 22:58:18Z〜23:00:23Z: 卵戦・召喚待ち・戦闘終了まで続く。
- 23:00:18Z: ピッカー復帰と `sortie_target_rejump`。
- 23:00:28Z: 目標確定前に離れたまま、再度 `order_launched_unconfirmed`。
- 23:00:53Z: 18-8 終了。

`launch_interrupted_by_battle` 7 件の内訳は、割り込み 3 件と、ゲーム側復帰/再駆動の resumed 4 件である。`order_launched_unconfirmed` は 4 件ある。戦闘が長引いたことは事実だが、戦闘だけでなく、戦闘前から所有色不一致による目標未確定があった。

### 翌月には別出撃が通る

18-9 の月次処理後、22:53Z に作られたハシオクラム奪還オーダーが進む。

- 23:02:47Z: `order_start`（アポロン / ベンゴディ → ハシオクラム、purpose `retake`）。
- 23:03:05Z: ここでも `card_select_empty` が正しく読まれる。
- 23:03:07Z: `sortie_confirm`。
- 23:03:32Z: Y jump でハシオクラムを確認。
- 23:03:37Z: `sortie_departure_requested`。
- 23:03:39Z: `order_launched`。

after window は `recovered=true` / `first_launch_seconds=165.4` で、これは「発射不能が恒久的なシステム全停止ではない」ことは示す。しかし、別対象・別月で戦闘割り込みの無い出撃が通っただけであり、18-8 のマンシー目標確定ループが修正済みであることは示さない。

## 月次処理シグネチャの評価

`monthly_scan_after_done` と `monthly_scan_yield` は audit 上の事実として立っている。`month_done` 後に `month_sub` / `post_month_status` 系が残り、`post_month_sortie_floor` も 1 回出たためである。しかし行動系列を見ると、月次処理は出撃を長期間塞いだ主因ではない。

- 月次メニューは 22:47:55Z に確認完了。
- 22:48:00Z に出撃先ピッカーへ戻っている。
- `post_month_sortie_floor` は 22:53:07Z に「開始可能な指示があるため月次確認を延期して出撃へ譲る」判断であり、設計どおりの yield である。
- `post_month_battle_resume` は各戦闘後に記録されるが、現行 `post_month_status.py` には `map_target` を出撃ピッカーの所有者へ返す明示的な guard があり、少なくともコード上はピッカーを月次確認が直接掴む構成ではない。

したがって `zero_sortie` 検出は正しいが、`monthly_scan` という primary ラベルは表層的で、真の障害点を十分に表していない。これは検出そのものの誤検知（c）ではなく、原因分類の粒度不足を伴う実欠陥（a）である。

## 所有状態と目標検証の矛盾

マンシーについて、bot の内部状態と画面証拠が矛盾したままだった。

- 築城候補・`captured` ではマンシーは自軍扱い。
- 目標ピッカー上の屋根読みは `kind=enemy`。
- `target_not_under_marker` は `want=own` だったため、enemy 屋根を目標確認の証拠に使えない。
- after window の全体マップでは `world_map_owners` がマンシーを `enemy` と読み、`castle_lost_observed` / `lost:マンシー` が記録される。

この証拠だけでは、マンシーが正確にいつ敵へ落ちたか、またはピッカー上の屋根色読みが一時的に誤っていたかは確定できない。それでも、**内部の所有状態と画面の色証拠が矛盾したまま、所有状態を再検証せず、目標を確定せず、出撃を failed/exhausted として閉じもせず、同じ active 出撃が月の残りを占有した**ことは実ログどおりである。どちら側が真でも、矛盾を解消できないまま無期限に占有するのは liveness 欠陥である。

現行コードには、行軍中の attack/retake の目標が自軍化した場合に `sortie_target_owned_settled` で閉じる処理はある。しかし本件の形（`launched_unconfirmed` / 目標ピッカー再開中で、まだ発射が確定していない active order）が同じ経路で解放された記録はない。`order_start` が 0 なのに出撃試行が月を占有するのは、この継続 active order が新しいハシオクラム奪還オーダーより先に残り続けたためである。

## #5951 との関係

#5951（`chikujou_available_at_end`）と本件は同じ月 18-8 / 同じ `first_tick=160999` の別側面であり、重複ではない。

- #5951 は月初メニュー内の築城一覧スキャンが、未試行候補マンシーを表示確認できないまま `month_done` に進んだ問題である。観測範囲は 229.7 秒で、月次処理の内側に閉じる。
- 本件は月全体 1010.3 秒で敵向け出撃が 0 だった問題である。
- 築城スキャンは 22:47:45Z 頃に bounded に終了し、22:47:55Z の月次確認後、22:48:00Z には出撃先ピッカーへ戻っている。したがって #5951 は初期の数十秒を消費したが、22:48 以降の出撃不能を直接説明しない。
- 両者にマンシーが登場するのは注目点だが、#5951 の一覧未表示と、#5952 の目標ピッカー所有色不一致が同じ実装欠陥であることは、この証拠だけでは確定できない。

## #5917 / #5907 / #5904 との異同

厳密には fingerprint は同じではない。

- #5917 / #5907: fingerprint `7133a21cc77fe435`（`7|zero_sortie|departure_failure`）
- #5904: fingerprint `51dbe0477db9e05f`（`7|zero_sortie|plan_starved`）
- 本件: fingerprint `b32f10e63ab687cd`（`7|zero_sortie|monthly_scan`）

先行事例との関係は次のとおりである。

- #5904 / #5907: 切り札選択画面の未読・全所持 census の恒久ロックにより、計画札を携行できず出撃取消しが続いた実欠陥。PR #5908 / #5915 で回復経路と空在庫の構造読みが入った。
- #5917: その同根欠陥の別月で、検証では「既存修正でカバー済み」。17-6 の空の切り札画面が #5915 の reader 条件と一致した。
- 本件: `card_select_empty` が 18-8 と 18-9 の両方で正しく記録され、`sortie_confirm` へ進んでいる。#5915 の修正経路は稼働している。問題はその後の目標ピッカーであり、#5904/#5907/#5917 の修正ではカバーされない。

## 判定不能のまま残す点

- `A:abf3ebdb:M3d1d9a` の `purpose` は抽出済み decision log に `order_start` が無く、直接読み取れなかった。attack/retake の stale order か、正当な move/補強系かは確定しない。ただし、どちらであっても、目標確定不能な active order が後続の敵向け出撃を月いっぱい遅らせた事実は変わらない。
- マンシーが実際にいつ敵へ落ちたかは確定しない。ピッカー屋根の `enemy` 読みと、後の全体マップ `enemy` は一致するが、喪失時刻は特定できない。
- 月次監査の primary signal をどう直すべきかは今回の検証範囲外。少なくとも本件では `monthly_scan` より、目標未確定の継続出撃 / 戦闘割り込み / 所有状態矛盾を表す追加 signal が必要に見える。

## 検証範囲と未実施

- read-only のコード・issue・証拠照合のみ。本番状態には触れていない。
- git の fetch / commit / push / `gh` は実行していない。
- shell 実行が拒否されたため、ローカル Python によるハッシュ再計算、JSONL の機械集計、pytest は未実行である。JSONL の集計は grep/read による手動照合で行った。
- handoff 正本は、環境変数参照を shell で確認できず未読。今回は GitHub issue と worktree の現行コード、提供された証拠を根拠にした。
