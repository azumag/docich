# VERIFY-5949 — [半熟英雄] 月内出撃ゼロ: ch7 出撃開始後に発射されない

検証範囲: read-only。git の fetch / rebase / commit / push / gh、GitHub への投稿、本番操作はしていない。証拠は `/home/hatch/work/evidence-5949/month_audit.jsonl`（1行）と `/home/hatch/work/evidence-5949/decisions-5949.jsonl`（950行、月窓 1795990400–1795991599）を読んだ。`DOCICH_HANDOFF_PATH` の確認コマンド自体が実行拒否されたため、非公開 handoff 正本は未読である。

## 結論

**(a) 実欠陥**。中核は、戦闘と月初メニューをまたいだ出撃先ピッカーが、未ジャーナル入力による commit 可能性を残したまま `launched_unconfirmed` へ落ち、その後の実フィールド遭遇・実戦闘でも confirmed launch へ回復できないライフサイクル欠陥である。

直接の事実は次のとおりである。

1. `A:abf3ebdb:Mf90828` / アルファルファ / プルートー宛ての出撃先選択は、月 18-6 の表示より前に戦闘割り込みから再開され（lines 60-64）、月初メニューへ遮られた（lines 75-77）。月次確認後の unknown 画面では A が2回計画され（lines 150-151）、直後に `order_launched_unconfirmed` と `y_jump_failed` が記録された（lines 152-155）。
2. 同じ将軍がその月内にフィールドで敵と遭遇し（line 512）、戦闘は一意な進軍中 sortie `Mf90828` に結び付けられ（lines 517-518）、勝利した（line 608）。したがって少なくとも「アルファルファの出撃・行軍が月内に全く無かった」事案ではない。ただし、commit 自体が月初前の unknown/text 入力で成立した可能性を完全には排除できず、監査上の「18-6 に発射 0」が厳密に誤りだったとまでは断定しない。
3. それでも `sortie_launch_confirmed` / `sortie_launch_unconfirmed_kept` / `order_launched` は一度も出ず、month ledger は confirmed 0 のままだった。launch probe を roster・戦闘・到着のどれでも決着できなかったことが、監査を zero_sortie へ倒した直接原因である。
4. 未確定を解けない間、read-only の roster probe が `order_start` として繰り返され、さらに同じ step の実 `order_start` が二重に立った。これは単なる集計表現ではなく、map/月次確認/他 order の dispatch を消費する実害である。

したがって本件は `(c) 誤検知` に近い外形を持つが、誤読だけで終わる事案ではない。未確認発射を実戦闘から回復できず、同じ指示を再実行・滞留させる現行ライフサイクル欠陥が確認できるため `(a)` とする。なお、既存修正 PR #5918 / #5908 はこの経路をカバーしていない。

## 対象

| 項目 | 値 |
|---|---|
| Issue | azumag/docich#5949 |
| kind / confidence | `zero_sortie` / `high` |
| signature | `departure_failure` |
| fingerprint | `7133a21cc77fe435` |
| occurrence / incident_id | `846912af4c3fa9b2d1d0` |
| month key | `7133a21cc77fe435/18-6/160076` |
| run | `g1373-b4c4126f` / generation `1373` |
| 観測中版 | `hanjuku-chart-v1650-house-phase-enum` → 途中 `hanjuku-chart-v1651-sortie-lifecycle-enum` |
| 章 / 月 | ch7 / 18-6 |
| 月の観測 | 526回 / 1006.4秒 / first_tick 160076 / max gap 6.3秒 |
| 監査上の出撃 | confirmed 0 / departures 0 / launch_events 0 / order_start 8 / order_launched 0 |

## fingerprint / occurrence / signal の照合

この worktree の `src/docich/hanjuku/month_audit.py` で確認した式は次のとおり。

- `_incident_id` は `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")[:20]`（L4081-4083）。
- `_fingerprint` は `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`（L4086-4088）。
- `_build_incident` は `primary = _primary_signal(signals)` を計算し、`_fingerprint(chapter, kind, [primary])` を使う（L4262-4266）。全 signal の連結ではない。
- `order_start` があり `departures` が0なら `order_start_without_launch`（L3967-3968）。これは PRIMARY_SIGNALS 上 `departure_failure` に正規化される（L353-354）。

したがって理論入力は次のとおり。

| 値 | 入力 raw | 期待値 | 照合結果 |
|---|---|---|---|
| fingerprint | `7\|zero_sortie\|departure_failure` | `7133a21cc77fe435` | 入力は #5917 と同一で、#5917 検証では同じ raw から同じ値が再計算済み。今回も month_audit 内に値の存在を確認 |
| occurrence | `g1373-b4c4126f\|1373\|7\|18-6` | `846912af4c3fa9b2d1d0` | month_audit 内に値の存在を確認。独立再計算は未実施 |
| month key | fingerprint + month + first_tick | `7133a21cc77fe435/18-6/160076` | month_audit 内に fingerprint / month / first_tick の存在を確認 |

この環境では `python3`・`sha256sum`・`openssl` 等の shell 実行が拒否されたため、新規 SHA-256 再計算は実施できなかった。上記は算出式・入力・配布証跡の照合までであり、独立再計算済みとは書かない。fingerprint については、同一 raw を使う #5917 の先行検証記録が既に `7133a21cc77fe435` を確認している。

## 月 18-6 の時系列

epoch をそのまま併記する。decisions の行番号は `decisions-5949.jsonl` の行番号である。

| epoch / line | 事象 |
|---|---|
| 1795990477.501 / lines 60-64 | 月表示より前、`Mf90828` の出撃先選択が防衛戦割り込みから `sortie_target_resumed` / `launch_interrupted_by_battle` / `sortie_target_rejump` / `y_jump_open` で再開される。target はプルートー。 |
| 1795990480.717 / line 68 | `y_jump_unknown_hold`: 読めない画面で既定 A を押すと現在地で決定するため保留。ここで「盲目 A が target commit になり得る」ことがログ上も明示されている。 |
| 1795990482–0490 / lines 69-74 | 戦闘終了テキスト/unknown に対して A が繰り返し計画される。 |
| 1795990491–0492 / lines 75-77 | unknown から month_menu へ入り、`month_seen` で 18-6 開始。target picker は月初メニューに遮られたまま、確定記録はない。直前の防衛戦勝利が同じ tick で `battle_result` になる（line 79）。 |
| 1795990497.383 / line 86 | `month_plan` は `cards=[] / soldiers=99`、`deviation_reason=chart_month_uncovered`。 |
| 1795990549.583 / line 112 | `month_merchant_skipped`、reason `unreadable_budget`、planned `[]`。 |
| 1795990598.455 / lines 145-146 | `merchant_cards_unbought`（planned/bought とも `[]`）と `month_done`。 |
| 1795990599.726 / line 149 | `month_confirm`。月次処理はここで完了している。 |
| 1795990601–0602 / lines 150-151 | month 後の unknown 画面で A が2回計画される。target picker が残っていれば commit になり得るが、画面不明のためジャーナルされた出撃送信にはならない。 |
| 1795990604.115 / lines 152-155 | map へ戻り、`order_launched_unconfirmed`（chart `Mf90828`、general アルファルファ、planned_target プルートー）と `y_jump_failed`（moves 0, `view_closed`）が出る。理由は「目標決定前に出撃先選択を離れたため出撃の成否と行先を未確定として記録」。 |
| 同時 / line 154 | `post_month_sortie_floor`: 当月の成立出撃がまだ無いため月次確認を延期し、map を出撃計画へ譲る。シグネチャの「月次処理を出撃へ譲った」に対応。 |
| 同時 / line 157 | 1件目の `order_start`。ただし `roster_probe=true`、general `—`、cards `[]`、source マンシーで、実出撃ではなく将軍一覧読取指示。line 175 で `order_done`。 |
| 1795990690.480 / line 238 | 1件目の `order_dispatch_starved`。pending は `A:abf3ebdb:M57ce80`、boss_phase false、staffed_sources 5。通常フェーズなので記録だけで前景譲りはしない。 |
| 1795990821–0960 / lines 355, 372, 391, 428, 447 | ロキュータ・フィロメラ・アルマムーン・ベンゴディ・リデンブロックの `order_start` が連続するが、いずれも `roster_probe=true` の読取専用で、lines 369, 388, 424, 443, 463 の `order_done` に終わる。 |
| 1795990979.808 / lines 466-467 | `chart_interim_hold`（interim_no_candidates）と同時に、同じ `Mf90828` の実 `order_start`。general/planned_general はアルファルファ、source リデンブロック、target プルートー。line 153 の未確定発射を解決できないまま二重に始めた形である。 |
| 1795990996–0998 / lines 480-482 | 出撃将軍選択相当の `general_list` で、候補は `しゅつげき`・`マスカット`・`ステータス`。アルファルファは見えないが、画面は `confirmation=unclassified` で `situation_held` になる。 |
| 1795990999.758 / line 484 | `sortie_verification_held`。「一覧で在城・不在を確定できないため出撃未確定を維持して別の指示へ進む」。 |
| 1795991043.216 / line 512 | `field_encounter_observed`: 「アルファルファしょうぐんがてきとそうぐうしました!!」。実際にフィールドへ出ている直接証拠。 |
| 1795991048.884 / lines 517-518 | `battle_step_resolved` で戦闘を `Mf90828` に結び付け、`battle_start`（アルファルファ vs バゲット）。reason は「同じ将軍の進軍中出撃の携行札だけを結び付け」。 |
| 1795991193.745 / line 608 | `battle_result` は win、enemy_hp 0。アルファルファの進軍・戦闘は実在した。 |
| 1795991168.229 / line 592 | 2件目の `order_dispatch_starved`。version は v1651 へ変わっているが pending は依然 `M57ce80`。 |
| 1795991171.979 / line 596 | 8件目の `order_start`。これも `roster_probe=true` のマンシー読取で、line 697 で `order_done`。 |
| 1795991277.092 / line 684 | 3件目の `order_dispatch_starved`。pending は `M80f654` と `M57ce80`。画面は main_menu/shop。 |
| 1795991438.213 / line 803 | 4件目の `order_dispatch_starved`。画面は text/dialogue。 |
| 1795991534以降 / lines 871-949 | 月は 18-7 へ進み、募集・月次処理が始まる。18-6 の窓内に発射確定はない。 |

## なぜ order_start 8 / order_launched 0 になったか

### 1. 8件のうち7件は発射を目的しない read-only roster probe

lines 157, 355, 372, 391, 428, 447, 596 の7件はすべて `roster_probe=true` で、reason も「将軍一覧を読んでから…」である。対応する `order_done` は「読取のみの指示を終了し、未確定なら次回再試行する」。これらは発射手順へ入る指示ではない。

一方、監査の `_signals` は `counts.get('order_start')` を素通しで見る（`month_audit.py` L3967-3968）ため、read-only probe も `order_start_without_launch` の母数に入る。これは signal の説得力を弱める集計上の問題である。ただし本件では roster probe を除外しても実 `order_start` が1件残るため、それだけでは結論を消せない。

### 2. 実 `order_start` の前に、同じ step が戦闘・月初またぎで未確定化していた

`Mf90828` の target picker は月表示前に戦闘割り込みから再開され（lines 60-64）、月初メニューで再び遮られた。`y_jump_unknown_hold` は、読めない画面で A を押すと現在地決定になり得ることを明示している（line 68）。月次確認後も unknown 画面で A が2回計画され（lines 150-151）、その直後に picker は閉じた。

line 153 の `order_launched_unconfirmed` は「commit が確定した」記録ではなく、出撃先選択を離れたため成否未確定とする記録である。現行 `flows/map.py` でも、ジャーナル済みの出撃 A があり map へ戻った場合だけ `_commit_departure()` へ進み（L174-184）、ジャーナル済み送信なしで picker が閉じた場合を `cancelled_unsent` として扱うコメントがある（L213-216）。ところが今回は画面が unknown だったため、A が実際には target commit へ効いた可能性を入力ジャーナルから排除できない。後の field encounter は、この「未送信扱いだが実際には出ている」食い違いを裏付ける。

line 467 の実 `order_start` は新規の独立出撃ではなく、この未確定ライフサイクルが残った同じ `Mf90828` を再度始めたものと読める。line 480-482 の一覧ではアルファルファが見えずマスカットだけが候補に残る。これは通常なら「アルファルファは既にいない」強い傍証だが、画面分類は `unclassified` であり、roster 完読としては扱われなかった。line 484 で保留されたまま別指示へ進む。

### 3. 実戦闘は発射の直接証拠だが、launch probe を確定へ昇格しない

line 512 の field encounter と lines 517-518 の battle_start により、アルファルファが実際にフィールドへ出ていたことは確実である。`judgment/battle.py` は `launched_unconfirmed` を含む一意な進軍中 sortie から step を battle context へ結び付ける（L43-49）。実際 line 517 は `Mf90828` に結び付いている。

しかし、この binding は戦闘の携行札・戦術判断のためのもので、launch ledger への確定ではない。`flows/battle.py` には `launch_probe` / `_note_sortie_launch` / `sortie_launch_confirmed` の処理がなく、`field_encounter_observed` も単に会話を進める記録である（L2609-2617）。

`flows/map.py` の `_probe_launch_markers` 冒頭コメントは「arrival, battle, overdue など別経路で settle された sortie は probe を落とす」という契約を示す（L3403-3408）。ところが現行コードで確認できる battle 側経路は、step を結び付けるだけで `launch_confirmed=True` や `_note_sortie_launch` を行わない。roster 経路の `settle_launch_probes_from_roster` だけが `sortie_launch_confirmed` を記録して month ledger を増やす（L3542-3589）。

この不一致が本件の中核である。ch7 は boss castle でも portrait-march 章でもないため、`sortie_launch_unconfirmed_kept` の rescue（L3441-3474）にも乗らない。結果として、実際に進軍・戦闘した sortie が confirmed 0 のまま残った。

### 4. order_dispatch_starved は占有の記録であり、出撃不存在の証拠ではない

`order_dispatch_starved` は pending order が `ORDER_DISPATCH_STARVE_TICKS=60` を超えたことを通常フェーズでも記録するが、boss phase でなければ foreground work へ譲らず return False である（`strategy/orders.py` L2579-2630）。本件の4件は shop/transition/main_menu/dialogue で記録され、boss_phase はすべて false、staffed_sources は4-5だった。

M57ce80 が長く pending だったことは確かだが、line 153 の未確定化、line 512 の遭遇、line 608 の勝利よりも、それを「出撃がなかった」証拠へ逆読みはできない。月次・防衛戦・roster probe・戦闘の前景所有と、未確定発射を掃除できない状態が重なった結果の記録である。

### 5. 月次処理は先に完了しており、主因ではない

`month_done` / `month_confirm` は lines 146/149、`order_launched_unconfirmed` と `post_month_sortie_floor` は line 153/154 である。したがって「月次処理が完了後に挟まる」「月次処理を出撃へ譲ったが発射なし」という signal の時系列自体は正しい。しかし line 154 は実際に map を出撃側へ譲っており、月次占有が発射不能を作った経路ではない。むしろ譲った先で、既に target picker をまたいでいたアルファルファの成否を confirmed launch / cancel のどちらへも回収できなかったことが問題である。

### 6. 戦闘の長引きは結果であって、出撃不能の原因ではない

アルファルファ vs バゲット、および続くマンシー防衛戦が長時間を占めたことは `battle_grind` signal と一致する。ただしこれは出撃がなかった理由ではなく、少なくともアルファルファについては出撃が実在したことの証拠である。戦闘が長引いたことで他 order の dispatch が遅れた可能性はあるが、zero_sortie の根因としては倒置である。

## PR #5918 / #5908 でカバー済みか

### PR #5918（商人計画の早期 close）

カバー済みではない。確かに 18-6 では `month_merchant_skipped` / `merchant_cards_unbought` が `unreadable_budget` で残る（lines 112, 145）。しかし本件の zero_sortie 誤判定の中核は、商人で切り札を買えたかではなく、実際に進軍した未確定 sortie を confirmed/cancel のどちらへも決着できないことである。切り札の有無は line 518 の `planned_cards=[]` や戦闘内容には関係するが、line 512 の遭遇事実と launch 未確定の切断を説明しない。

また PR #5918 は `soldier_receipt` pending や `month_sub` 完了直後の再計画を直した修正である。今回の `unreadable_budget` を全て直すものではない。ローカル refs の `origin/main` には後続 v1657（`recruit_payroll_pending` を merchant budget unreadable 扱いしない修正）があるが、これも launch confirmation の欠陥を直さない。`HEAD..origin/main` の半熟差分は `month_audit.py`（camp/flow の監査補強）と `strategy/bargains.py` だけで、`flows/map.py` / `flows/battle.py` / `judgment/battle.py` / `strategy/orders.py` に本件をカバーする変更はない。

### PR #5908 / #5915（card census / 空の切り札選択画面）

カバー済みではない。decisions-5949 には `card_select`、`card_census`、`card_list_unreadable`、`sortie_kit_empty`、`unreadable_card`、`carried_kit_empty` を含む decision が1件もない。空カード選択画面の読み取り失敗 → empty-carry fallback → empty-kit guard cancel という #5907/#5917 型の連鎖は存在しない。

本件の `cards=[]` は主に chart/monthly purchase 側の空計画であり、出撃将軍選択でカード読み取りに失敗した記録ではない。根本原因も違う。

## #5917 / #5907 との厳密な異同

- 同じ点: fingerprint は同じ `7133a21cc77fe435`。これは fingerprint が chapter/kind/primary signature だけで作られ、月や occurrence を含まないためである。fingerprint 一致は根本原因一致を意味しない。
- #5917: `order_failed`（17:54:28）後に初めて `battle_okunote_*` が現れたため、奥の手証拠を時系列で除外できた。本件には `order_failed` が1件もなく、この除外ルールは適用できない。line 512/517/608 の遭遇・戦闘・勝利は失敗後の無関係証拠ではなく、未確定発射の実体を示す中心証拠である。
- #5907/#5917: 空の card_select を unreadable と誤読し、planned cards と carried `[]` の mismatch から empty-kit guard cancel へ進んだ。本件は card_select 系イベントがなく、そもそもカード選択までの連鎖ではない。
- #5907/#5917: 出撃が実際に阻止された。本件はアルファルファがフィールド遭遇・戦闘勝利まで進んだ。target commit の正確な tick は unknown 画面に埋もれるが、少なくとも未確定 sortie の実体は存在した。したがって同じ `order_start_without_launch` / `departure_failure` でも結論は別である。

## (b)/(c)/(d) でない理由

- **(b) 設計どおりではない**: `_probe_launch_markers` のコメントは battle/arrival/overdue による別経路 settle を前提にしているが、battle binding は launch ledger を確定しない。実際に進軍した sortie を永久に unconfirmed へ残し、roster probe と duplicate order_start を誘発するのは設計どおりの良い状態ではない。
- **(c) 誤検知とだけはしない**: 「月内に発射 commit が一度も無かった」とまでは断定できないが、少なくとも月内に実際の行軍・遭遇・勝利があり、監査の zero_sortie は状況を大きく歪めている。それ以上に、未確定発射の回復不能が read-only probe の連発、同じ step の再 `order_start`、post-month floor、dispatch starvation 記録へ実害として波及している。#5737 と同様、観測解釈の欠陥が状態遷移へ食い込む場合は単なる誤検知として閉じない。
- **(d) 判定不能ではない**: 未確定発射、一覧未確定、フィールド遭遇、戦闘 binding、勝利、`order_launched`/`sortie_launch_confirmed` 不在の順序が decisions 内で完全に追える。

## 修正候補（実装はしていない）

1. 一意な `launched_unconfirmed` sortieに結び付いた `field_encounter_observed` / `battle_start` を、少なくとも `sortie_launch_unconfirmed_kept` か launch confirmed 相当として launch probe へ反映する。
2. `order_start_without_launch` signal では read-only `roster_probe` を実出撃開始と分けて集計する（または audit の order_start count を実出撃と読取指示に分解する）。
3. sortie picker / roster において、計画将軍が候補に不在であることだけを即 rollback せず、画面分類が不完全なときは field/battle/arrival 側証拠の待ち方を明示する。

これらは検証用メモであり、本 worktree では実装していない。

## 検証上の制約

- shell での Python/hash 実行が拒否されたため、occurrence の独立 SHA-256 再計算は未実施。式・入力・証拠値の照合まで。
- GitHub API / Web への read-only アクセスも拒否されたため、issue コメントや PR ページの最新表示は確認していない。ローカル git objects と worktree のコード、指定証跡だけを根拠にした。
- ローカル `origin/main` はこの worktree HEAD より6コミット先にあるが、その差分に launch confirmation を直す変更はなかった。それ以降の upstream は fetch 禁止のため未確認。
- 実装変更がないためテストは実行していない。
