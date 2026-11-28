# VERIFY-5847 — [半熟英雄] 野営放置: ch5 リーキ (3ヶ月)

## 結論

**(d) 判定不能**

監査が `camp_abandoned` を発火したこと自体は現行契約どおりで、誤検知とも断定できない。一方、リーキがボス城候補に隣接した健全な siege camp であることは issue 本文と現行コードから確認できるため、home recall されないこと自体は設計どおりである。ただし、唯一の解消経路である月次 `boss_move` がリーキ個人に対して開始・送信・受理されたかは、issue 本文の投影と現行コードだけでは証明できない。同ランの #5846 で確定した `boss_move` / 月末延期の不整合は関連するが、その dome camp がリーキ本人の camp だったとは本文だけでは結べないため、本件を (a) 実欠陥と確定するには足りない。

## 検証範囲と制約

- 対象ラン: `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1613-general-loss-card-spend`
- 現行 worktree の版: `hanjuku-chart-v1614-boss-last-general-escape`（`src/docich/hanjuku/version.py`）
- 本番 decision log はローテーション済みのため、公開 issue 本文と現行 main のコードのみで検証した。
- read-only 検証。コード修正、git 書き込み、gh コマンド、PR 化は行っていない。
- `python3` の実行は承認却下されたため、ハッシュはローカル再計算していない。検品ゲートが再計算できるよう、現行コードから読んだ式と入力値を下記へ記録する。

## fingerprint / occurrence の式と入力値

現行 `src/docich/hanjuku/month_audit.py` の `camp_abandoned` builder から読んだ式:

1. fingerprint
   - `_fingerprint(chapter, kind, signals)` は `raw = f"{chapter}|{kind}|{'+'.join(signals)}"` を UTF-8 で sha256 し先頭16桁を返す。
   - `_build_camp_abandon_incident` は `_fingerprint(mem.get('chapter'), 'camp_abandoned', ['camp_abandoned'])` を呼ぶ。
   - 本件入力: chapter `5`、kind `camp_abandoned`、signals `['camp_abandoned']`
   - raw: `5|camp_abandoned|camp_abandoned`
   - issue の期待値: sha256 先頭16桁 `a93fb4a658a19697`

2. occurrence / incident_id
   - `_build_camp_abandon_incident` は `raw = f"{identity.get('runtime_id')}|{identity.get('generation')}|camp_abandoned|{stay.get('general')}|{stay.get('first_tick')}"` を UTF-8 で sha256 し先頭20桁を返す。
   - 本件入力: runtime_id `g1373-b4c4126f`、generation `1373`、general `リーキ`、first_tick `87070`
   - raw: `g1373-b4c4126f|1373|camp_abandoned|リーキ|87070`
   - issue の期待値: sha256 先頭20桁 `69f7334dfa11bba102da`

ローカル再計算は未実施（`python3` 実行承認却下）。issue の登録コメントには Hermes の予備計算として同じ raw で両方一致とあるが、本検証では独立再計算として扱っていない。

## camp_abandoned 判定と siege exemption

- `month_audit.py` の `CAMP_ABANDON_MONTHS` は `3`。`_track_camp_abandon` は watch 上の `months >= 3` で `_build_camp_abandon_incident` を発火する。したがって「3ヶ月」で発火すること自体は監査契約どおりである。
- `_camp_generals` は persistent status が `location == 'camp'`、`location_observed is not False`、HP > 0 の将軍を camp として集める。issue のリーキ行（HP 30/30、壊れ False、状態「キャンプしています」）はこの入力条件と矛盾しない。ただし最終観測 tick は `88028`、月 close の tick は `88710` であり、close 時点の物理位置を直接再観測したものではない。
- `post_month_status.py` の `BOSS_CAMP_EXEMPT_MONTHS` は `3`。`_tasks` は boss 城候補に camp し、broken でない将軍について `int(months.get(name) or 0) <= BOSS_CAMP_EXEMPT_MONTHS` の間、home recall を抑止する。`months == 3` はまだ exemption 内である。
- `城候補: ボス` の意味: roster/地図 marker が既存の城座標許容誤差内で boss castle に対応付けられたこと。ch5 では `hanjuku_chart.py` に `ボス` の実セルがあり、`chart.is_boss_castle('ボス')` は真である。`_boss_unlocked` は ch5 では無条件に true なので、本件は siege exemption / boss_move の適用対象になり得る。
- `_boss_move_ready` は HP と最大 HP が測定済みで `hp > max_hp // 2` を要求する。リーキは HP 30/30・broken False なので、issue の値どおりならこの条件を満たす。
- `_boss_move_goal` は ch5 では `ボス` を返せる。したがって現行設計では、リーキのような健全な boss-adjacent camper は home recall ではなく `{'kind': 'boss_move', 'name': 'リーキ', 'goal': 'ボス'}` の対象になり得る。`boss_camp_exempt` が 3 を超えていれば逆に home recall 対象になるが、issue 本文にはこの内部カウンタがない。
- 監査の `months` と policy の `boss_camp_exempt` は別カウンタである。後者は月ごとの idempotent count で、audit の `camp_watch_hint` から欠損を補う経路もある。issue の `months=3` だけから policy 側カウントが正確にいくつだったかは決められない。

## boss_move がリーキ個人に派遣されたか

**切り分け不能。** ただし、issue 内の `I:231787:21beac99` は boss_move の証拠ではないと切り分けられる。

根拠:

- `post_month_status.py` は `boss_move` job を始めるとき `flow.recall` に `general: name`、`boss_move: True`、`goal: job['goal']` を書く。`recall.py` の terminal verification はこの state を丸ごと引き継ぐため、生の `flow.recall_verification` には本来 `general` / `goal` / `boss_move` が残り得る。
- しかし `month_audit.py` の `_summarize_flow` は `recall` について `stage/steps/target/kind` だけ、その他の flow dict についても `stage/kind/status/result/attempts/reads/steps` だけを投影する。`general`、`goal`、`boss_move`、`input_sent`、tick は落ちる。
- issue の `flow.recall_verification` は `{stage: await_dispatch, status: dispatched, steps: 1}` だけであり、それがリーキの `boss_move` だったのか、別将軍の ordinary recall/boss_move だったのか、前月以前の residue だったのかを識別できない。`FLOW` region で `recall_verification` は procedure lifetime であり、月境界だけでは本人帰属の証拠にならない。
- `world.launched_orders['I:231787:21beac99']` は `general: リーキ, purpose: attack, source: カルーン, target: ボス` だが、同ラン #5843 では同じ step が ch5 12-2 の通常 interim boss attack として `sortie_retry_deferred` / `launched_unconfirmed` に現れている。これは camp menu の いどうによる月次 `boss_move` ではなく、城からの通常ボス攻撃指示である。#5847 の `world.sorties` にはこの step がなく、`launched_orders` の snapshot だけが残っているため、過去の出撃でボスへ向かったことは示唆できるが、camp から再移動したことは示せない。
- issue 直前の `y_jump_failed` / `sortie_target_rejump` / `y_jump_open` / `y_jump_unknown_hold` / `order_dispatch_starved` は active chart step `A:a4980e1c:M3d4639`（計画表ではアテナのボス攻撃）に紐づく通常出撃の記録であり、リーキ個人の camp いどうではない。
- 直前 120 秒の decision 表に `camp_recall_input_sent`、`post_month_recall_requeued`、`post_month_task_result` など boss_move の本人帰属を示す行はない。ただし 120 秒窓と月 close 1観測だけでは、それ以前の月内試行を否定できない。

## 直前の決定列の意味

- `post_month_battle_resume` は、戦闘で中断された月次 status 処理を出撃計画より優先して元の stage へ戻す現行設計の記録である。ポセイドンの戦闘後に月次処理へ戻ったことを示すが、リーキの task に到達したことは示さない。
- `house_deferred_sortie` は、active sortie launch priority の間、家来・状態探索を発射確認へ譲る owner 承認済みの設計である。これ自体は欠陥ではないが、月次・回復処理に残った時間を削る要因にはなり得る。
- `order_dispatch_starved` は boss phase で startable 指示が `order_start` に届かない間、前景ワークを一度譲って出撃ブロックを優先する仕組みである。#5844 の検証では、同種の y_jump unknown hold / 月境界中断は fail-closed の設計どおりと結論付けられている。本件でも通常出撃の説明にはなるが、リーキの `boss_move` 成否を直接示さない。

## 過去・同ラン判定との異同

- #5815 ピオーネ（ch4、3ヶ月、(d)）: 最も近い同型。健全な boss-site camp がちょうど3ヶ月で、home recall しないのは設計どおりだが、boss_move の本人帰属が projection 欠落で証明できず (d)。#5847 は ch5 の単一 `ボス` であり、同ラン #5843/#5844/#5846 の文脈がある点だけが異なる。
- #5816 タピオカ（ch4、3ヶ月、(d)）: 城候補ビクトリアは boss site ではなく ordinary recall 型なので、本件とは設計 family が違う。
- #5792 ヴィーナス（ch3、6ヶ月、(d)）: boss exemption が成立しない ordinary recall 型で、しかも `camp_status_seen` の古い episode を引きずる過大計数余地があった。本件は `城候補: ボス` なので同じ扱いにはできないが、「現在 camp」と「同一 camp が連続」は分ける必要がある点は共通する。
- #5789 グレイ（ch10、3ヶ月、(a)・修正済み）: 旧コードでは `wait_recall` の同月再試行が `kind == 'recall'` に限られ、`boss_move` が戦闘割り込み後に再試行されない実欠陥だった。現行 main では条件が `job.get('kind') in ('recall', 'boss_move')` へ広がっており、この旧欠陥そのものは直っている。本件へそのまま適用できない。
- #5843（同ラン、(b)）: `I:231787:21beac99` がリーキの通常 interim boss attack だったことを裏付ける。camp recall unconfirmed は送信・受理・到着を分ける契約どおりだった。本件の `boss_move` 帰属には使えない。
- #5844（同ラン、(b)）: boss phase の `order_start` 後に launch へ届かなかった系列は、startability と月境界・unknown hold の fail-closed 設計で説明された。本件の直前決定列はこれと似るが、camp 解消経路の証拠ではない。
- #5846（同ラン、(a)）: `boss_move` の同月再試行が deliberate な month-end deferral を打ち消し得る実欠陥。現行 main でも ordinary recall にだけ `_month_end_soon` gate があり、`boss_move` には直接適用されていない。関連するが、#5846 の dome camp `[139,119]` がリーキの camp だったこと、それが #5847 の3ヶ月継続を caused したことは、issue 本文だけでは証明できない。

## 結論の理由付け

- (c) 誤検知ではない: camp status が実際に記録され、`months >= 3` で発火する契約に合致する。
- (b) 設計どおりとも確定できない: boss-adjacent exemption と `boss_move` への分類は設計どおりでも、その `boss_move` が実際に行われ、受理されたことを示せない。
- (a) 実欠陥とも確定できない: `boss_move` 未実行・中断・誤再試行のどれがリーキに起きたかを本人帰属で示す証拠がない。#5846 の実欠陥は強い関連情報だが、同一 camp / 同一 flow と結べない。
- したがって **(d) 判定不能**。

## 未決の点

1. 12-4 / 12-5 の月次処理でリーキの `boss_move` job が queue・開始・送信・受理のどこまで進んだか。
2. issue の `flow.recall_verification.status = dispatched` が誰のどの recall/boss_move の終端だったか。
3. #5846 の dome camp `[139,119]` とリーキの boss-adjacent camp が同一か。
4. 月 close 時点でリーキが物理的にまだ camp だったのか、dispatch 後の dirty/stale row を監査が camp として数えたのか。
5. policy 内部の `boss_camp_exempt['リーキ']` がちょうどいくつだったか（監査 `months=3` と同一とは限らない）。
