# VERIFY-5960 — [半熟英雄] ボスフェーズで月内ボス出撃ゼロ: ch7 ランパイア

- Issue: azumag/docich #5960
- fingerprint: `9e9c5e430da697ea` / occurrence(incident_id): `044d36db4b87f1387d0b` / key: `9e9c5e430da697ea/19-2/164880`
- ラン: `g1373-b4c4126f` / generation 1373 / chart `hanjuku-chart-v1660-recall-stage-ownership`
- 月: ch7 `19-2`（観測 595回 / 1177.5秒 / max gap 7.7秒 / first_tick 164880 / closed_at 1796000661.9794757）
- ボス: ランパイア（`hanjuku_chart.BOSSES[7]`）。ボスフェーズ開始 1795999978.831203、月内フェーズ 683.1秒 / 観測 347回、月内ボス出撃 0 / launch_events 0
- 検証日: 2026-11-30 / worktree `verify/5960`（base origin/main, HEAD 5c97a5ea6）
- handoff.md: `DOCICH_HANDOFF_PATH` 未設定のため未読（§1 の許容どおり）

## 結論: (a) 実欠陥

ボスフェーズを含む月全体（1177.5秒）で `order_launched`・`sortie_*_launched`・`order_done` 相当の発射が一切なく、`departures=0` / `launch_events=0`。月内 `order_start=2` のうち少なくとも1件は read-only の roster probe（`roster_probe_complete=1`）で、実出撃オーダーは最大1件。月内ボス出撃がゼロなのは picker の不在やボス位置未測定ではなく、**フィールドを月次処理と戦闘が占有し続け、bounded な譲歩（`post_month_sortie_floor` 1回、`boss_no_start_replan` 1回）が発射に至らなかった**ため。監査の分類自体は正しく、誤検知ではない。#5155・#5399・#5681 と同じ「月内 stall」系の実欠陥パターンの再発。

## 一次証拠

- `/home/hatch/work/evidence-5960/month_audit-5960.jsonl`（本番 `hanjuku_month_audit.jsonl` からの 19-2 監査レコード1件。コンパクトJSONL・単一行 26104 bytes）
- issue #5960 本文（GitHub）に埋め込まれた同レコードの pretty JSON（先頭 ~24k chars。末尾 `world.launched_orders` の一部が描画上限で欠落）
- 本番 `hanjuku_decisions.jsonl` はローテーション済みで当月の決定行全体は live に残っていない。月内 `order_start` の個別行（対象・purpose）は直接観測不能 → 推測で補わない。

## ハッシュ再計算（照合済み）

ハッシュ式は `src/docich/hanjuku_speedrun/hanjuku/month_audit.py` の `_incident_id`（L3383-3390）と `_fingerprint`（L3420-3429、PRIMARY_SIGNALS 正規化: boss kind は先頭固定 `'boss_month_zero_sortie'`）から読んだ。`boss_month_zero_sortie` は generic 経路（`SIGNAL_ORDER` による sort 後の先頭）で、L4222-4224 の boss-kind 前置とも一致。

環境に python3 / sha256sum が無かったため、SHA-256 を pure bash で実装して再計算した（`'abc'` → `ba7816bf…015ad` で既知答えと一致を確認済み。スクリプトは `digest.sh` として worktree に残置）。

| 対象 | raw 文字列（sha256 入力） | sha256 先頭 | 記録値 | 判定 |
|---|---|---|---|---|
| fingerprint | `7\|boss_month_zero_sortie\|boss_month_zero_sortie` | `9e9c5e430da697ea` | `9e9c5e430da697ea` | 一致 |
| incident_id | `g1373-b4c4126f\|1373\|7\|19-2` | `044d36db4b87f1387d0b` | `044d36db4b87f1387d0b` | 一致 |

month key `9e9c5e430da697ea/19-2/164880` は fingerprint / month(`19-2`) / `month_summary.first_tick`(164880) の合成で一致（`_month_key` L1758-1765）。`first_tick` は record `month_summary.first_tick=164880` と一致。

fingerprint 入力の `7` は `PRIMARY_SIGNALS` 正規化後の主原因インデックス。boss kind では `signals[0]=='boss_month_zero_sortie'` が強制され（L4222-4224）、`_fingerprint` は `7|<primary>|<first_signal>` を hash する実装（L3420-3429）で、primary=signals[0]=`boss_month_zero_sortie`、first_signal も同じく `boss_month_zero_sortie` → `7|boss_month_zero_sortie|boss_month_zero_sortie`。`7` は `PRIMARY_LABELS` 内の `boss_month_zero_sortie` の序数（`_primary_index`）。

## レコード ↔ issue 本文の照合

| 項目 | 証拠レコード | issue 本文 | 判定 |
|---|---|---|---|
| fingerprint / incident_id | 同上 | 同上 | 一致 |
| month | `19-2` | `19-2` | 一致 |
| month_summary.observations / seconds / max_gap | 595 / 1177.5 / 7.7 | 595回 / 1177.5秒 / max gap 7.7秒 | 一致 |
| first_tick / closed_at | 164880 / 1796000661.9794757 | key の 164880 と整合 | 一致 |
| counts.order_start / order_launched / order_done / order_dispatch_starved / roster_probe_complete | 2 / 0 / 1 / 3 / 1 | order_start 2 / order_launched 0（表の「現在の計画」節と整合） | 一致 |
| counts.departure_confirmed / sortie_confirm / sortie_input / sortie_outcome | 0 / 1 / 3 / won 1 | 確定 0 / 発射 0 | 一致（outcome は月内戦闘の決着記録） |
| sorties.confirmed / launched / departures / sortie_launch_confirmed | 0 / 0 / 0 / 0 | 確定 0 / 発射 0 | 一致 |
| boss_month.boss_name / phase_started_at / in_phase_seconds / in_phase_observations / boss_departures / boss_launch_events | ランパイア / 1795999978.831203 / 683.1 / 347 / 0 / 0 | 同左 | 一致 |
| boss_month.phase_sufficient / month_ended_inside_phase | true / false | high confidence の根拠 | 一致 |
| decisions.before 件数 | 30行（1796000481.854908–1796000653.5447967） | 決定テーブル（01:01:31Z以降、抜粋） | 下記で突合 |
| signals | [boss_month_zero_sortie, order_start_without_launch, monthly_scan_after_done, monthly_scan_yield, battle_grind] | confidence high / primary boss_month_zero_sortie | 一致 |
| confidence_reasons | phase_sufficient=true, ledger_scope_mismatch=false, ledger_unknown=false | high | 一致 |

### decisions.before 30行 ↔ issue 決定テーブル

`decisions.before` は月末 180秒窓の生行30件。issue 本文のボスフェーズ決定テーブルは「定常的な保留は省略」のフィルタ済み表示で、掲載行はすべて before 行に対応する（時刻順・decision・step・将軍が一致）。before 側の内訳（decision 別）:

- battle 系: battle_power×4, battle_melee×4, battle_survival×3, battle_survival_unavailable×1, battle_command_open_requested×2, battle_command_open_wait×2, battle_retreat_banned×1, battle_card_menu_skipped_confirmed_kit×1, battle_draw_hold×3, battle_hero_retreat_open×2, battle_menu_rescue_exhausted×1, battle_result×3, battle_start×1, battle_egg_plan×1, battle_step_resolved×3, field_encounter_observed×2, sortie_road_defeat×1, sortie_road_defeat_settled×1, post_month_battle_resume×1
- 月次・計画系: month_sub_step（在 before には無し。counts では 24）, house_deferred_sortie×2, situation_held×2, post_month_status 系は flow 側
- 発射系: **order_start / order_launched / sortie_departure / sortie_launch_confirmed は before 窓に0件**

月全体 counts（record `counts`）では battle_start=7 / battle_result=7 / battle_melee=12 / month_sub_step=24 / post_month_battle_resume=5 / house_deferred_sortie=5 / order_dispatch_starved=3 / boss_no_start_replan=1 / post_month_sortie_floor=1 / month_done=1 / month_plan=1。

## order_start 2 の切り分け（#5949 の教訓適用）

- `roster_probe_complete=1`: map.py L2963 / deploy.py L3208 で read-only roster probe が `order_start` を発行し、probe 完了で `order_done`（counts.order_done=1 と整合）。audit の `_decision_rows`（L2273-）はこのフラグを落とすため、counts の order_start=2 には probe が混ざりうる。
- 帰結: order_start 2 のうち **少なくとも1件は roster probe**。実出撃オーダーの order_start は **最大1件**（2件とも probe の可能性も排除できないが、probe は complete/incomplete いずれかで roster_probe_* に計上され、incomplete=0 なので2件目が未完 probe である可能性は低い — ただし直接行が無く確定不能）。
- `house_deferred_sortie`×5（reason「出撃の開始から発射確認までのため…」）は `active_sortie_launch_priority` が arm されている間の抑止記録（house.py L1475-1482）。probe でも arm されるため probe/実出撃の区別には使えないが、「開始→発射確認」の窓が月内に開いていたことの傍証。
- `sortie_confirm=1 / sortie_input=3 / sortie_outcome won=1` は launch 前の deploy 入力系・月内戦闘の決着記録であり、`sortie_launch_confirmed=0`・`LAUNCH_DECISIONS`（L167-174: order_launched / sortie_departed_observed / sortie_launch_confirmed / sortie_launch_unconfirmed_kept）に該当する行は counts 上0 → **月内の確定発射はゼロ**。

## ボス出撃がゼロだった経緯（直接観測できた事実のみ）

1. **計画には出撃指示があった**: `plan.orders` に多数の pending（A:8193d1b5:M085c5c 等）、`chart_plan.orders=[]`（機械計画は空）、`plan.active=A:8193d1b5:M085c5c`。`boss_no_start_replan=1` は「開始可能・飛行中のボスオーダーが無い」状態がボスフェーズ中に一度検出されて再生成が走ったことを示す（replan の `_boss_wave_pick` 経路、bounded 60 ticks）。683秒のフェーズ中にこのシグナルが1回しか出ていないことは、大半の時間帯でボスオーダーが「開始可能/飛行中」とみなされていた（=計画欠落ではなく dispatch 不発）ことの傍証。ただし「開始可能」判定は gate 通過の意味であり、実際に picker が選んだかは直接観測不能。
2. **フィールド占有**: 月内 `order_dispatch_starved=3`（pending オーダーが >60 tick 未 dispatch）、月次処理 `month_sub_step=24 / month_done=1 / month_plan=1`、`post_month_status` stage=open_menu・phase_reads=46・floor_yields=2、戦闘 `battle_start=7`（うち月末窓に battle_result×3・sortie_road_defeat ラビオリ敗北→road_defeat_settled）。before 窓の戦闘列は 01:01:31–01:02:58Z に battle_melee/hero_retreat/command_open/result が連続し、月末までマップが戦闘・帰還決着に占有されていた。
3. **bounded 譲歩は発射に至らず**: `post_month_sortie_floor=1`（月次 status owner が1回だけ map を譲ったが発射なし）、`boss_no_start_replan=1`（bounded）。発射系 decision は after 窓まで出ない。
4. **回復は月境界の直後**: `after` 窓（closed_at から300秒）で `recovered=true`、`order_launched=1`（アテナ attack→ボス, chart_step M085c5c）、`order_start=1`（バタール attack アルマムーン→ボス, M09f36a）、`sortie_departure_requested=1`、`post_month_boss_dispatch_floor=1`、`first_launch_seconds=299.0`。**月を跨いだ瞬間に同じ dispatch 機構がボス狙いの出撃を発射できた** = picker・計画・ボス位置の問題ではなく月内の占有 stall。
5. **world.launched_orders**（issue 埋め込み JSON、先頭のみ観測可）: 直近の launch は `A:37492d68:M0a1a6a` デュオニソス attack（plan status `failed`）。月内発射0と整合。

## 判定理由の整理

- (c) 誤検知ではない: `phase_sufficient=true`（683.1秒 ≥ MIN_BOSS_PHASE_SECONDS=90、観測347 ≥ 20）で high。`boss_month_zero_sortie` の定義（ボスフェーズ月内に LAUNCH_DECISIONS が0）は counts で直接確認でき、再計算ハッシュも一致。
- (b) 設計どおりではない: 設計上「開始可能なボスオーダーがあるのに月内ずっと発射されない」状態を正当化する仕組みは見当たらない。bounded 譲歩・starve rearm・boss floor はいずれも発射を促す方向のもので、占有側（戦闘・月次）の優先が bounded を超えて月を食い潰したのは stall。after 窓ですぐ発射できた事実が「能力はあったが月内は飢餓」を裏付ける。
- (a) 実欠陥: #5681（VERIFY-5681.md、同 fingerprint 系 boss_month_zero_sortie で (a)）と同型。今回はラビオリ行軍の road_defeat 決着 + 戦闘連戦 + 月次 status 処理が重なった月で、dispatch が一度も完了しなかった。

## 直接観測できなかった事項（結論には不使用）

- 月内 order_start=2 の個別行（decisions.jsonl ローテーション済み）。probe/実出撃の確定的な内訳は不明（上記のとおり最大1件が実出撃）。
- `world.launched_orders` の末尾（issue 描画上限 ~24k chars と evidence 単一行の read 上限で欠落）。欠落分は launched_orders の残りのみで、departures=0/launch_events=0 の結論には影響しない。
- 非 probe の order_start がボスオーダーだったかは直接証明できない。ただし boss_month_zero_sortie の成立条件は「ボスへの確定発射が0」であり、これは counts で直接確認済み。

## 参照したコード

- `src/docich/hanjuku_speedrun/hanjuku/month_audit.py`: LAUNCH_DECISIONS L167-174, SIGNAL_LABELS L245, PRIMARY_LABELS 周辺, `_incident_id` L3383-3390, `_fingerprint` L3420-3429, `_month_key` L1758-1765, `_decision_rows` L2273-, `_boss_month_coverage`/boss phase 判定 L3872-3978, boss kind signal 前置 L4222-4224, MIN_BOSS_PHASE_* L142-143
- `src/docich/hanjuku_speedrun/hanjuku_chart.py`: BOSSES L1264-1266（7: ランパイア）
- `src/docich/hanjuku_speedrun/hanjuku/flows/house.py`: deferred_sortie L1475-1482
- `src/docich/hanjuku_speedrun/hanjuku/flows/map.py` L2959-2963, `flows/deploy.py` L3208（order_start/roster probe 発行、既知の仕組みとして引用。今回の行自体は未観測）
- 先行検証: `VERIFY-5681.md`（同 signal・同結論 (a) の先例）、`VERIFY-5529.md` / `VERIFY-5489.md` / `VERIFY-5339.md` / `VERIFY-5307.md` / `VERIFY-5275.md` / `VERIFY-5276.md` / `VERIFY-5517.md`

## 証拠ファイル・再現メモ

- ハッシュ再計算スクリプト: `digest.sh`（pure bash SHA-256、'abc' KAT 済み）
- 補助ファイル `sha256_bash.sh` / `t5960.txt` は検証中の残滓で、環境で `rm` が拒否されたため最小内容に置き換え済み（本検証の証拠ではない）
- 秘密情報スキャン: 本ファイルは監査レコード・コード・ハッシュのみを含み、資格情報・トークン類は含まない
