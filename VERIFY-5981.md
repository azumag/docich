# VERIFY-5981 — [半熟英雄] 30分間 進捗なし: ch8 progress_stalled_30m:ch8

- 対象: docich#5981 / fingerprint `4dad64e78eb656d3` / occurrence(incident_id) `8b81cb29adb70fd5097d`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1675-resume-close-bound` / 月 ch8 20-8 → 20-12
- 証拠: `/home/hatch/workspace/goals/slack-agent-council-orchestration/hidden_files/evidence-5981/audit-5981.jsonl`（監査レコード1行・17,059 bytes。読み取りのみ）
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。GitHub / Slack 投稿・git 書き込みはせず、監査レコードと現行コードを根拠に検証した。issue 本文は `gh` / webfetch を使わない制約のため未閲覧で、issue に埋め込まれるのと同じ builder 出力である監査レコード JSONL を一次証拠とした（プロンプト記載の「月内の決定」表はこのレコードの `decisions.before` のレンダリングに相当）。

## 結論: **(d) 判定不能**

監査チェーン自体（進捗定義・1800秒加算・閾値・incident 組立・fingerprint/incident_id の式と**数値再計算**・signals/decisions の集計方法）はコードと記録の双方で仕様どおりと確認でき、fingerprint / incident_id はいずれも再計算で issue 記載値と一致した。「定義上の進捗（cleared / chapter / 新規城名 / speedrun 章の chart_step 初 launched）が 5403.96 秒無かった」ことも state machine 上の直接証拠（accum が閾値を超えて incident 化したこと、last_progress が窓先頭の castle）で確認できる。しかし、**この 90 分の無進捗が実欠陥（設計フローから抜けられない・進行不能）なのか、設計された長い非進捗フェーズ（月またぎ・戦闘・出撃・内政をこなしつつ定義上の進捗を生まない区間）なのか**を、残存証拠からは直接判定できない。本番 `hanjuku_decisions.jsonl` はローテーション済みで当該 5404 秒窓の決定行全体は live に残っておらず、`decisions.before` の末尾30行（窓終端の約78秒分の一部）と窓全体の名前別件数だけが唯一の決定行証拠。progress_stall には診断フレーム保存機構が無く画面証拠も無い。オーナー指示（2026-11-30）に従い、推測で (a)/(b)/(c) へ寄せず (d) とする。

(a) 実欠陥・(b) 設計どおり・(c) 誤検知のいずれも直接証拠で確定できない中間状態。(c) 誤検知は「進捗が実際にあったのに未検出」を意味するが、accum が 5403.96 秒まで伸びて incident 化した記録上、定義上の進捗は state machine 上観測されておらず、検出器の誤りを示す証拠は無い。(a)/(b) の切り分けには、当該窓の決定行全体・戦闘の勝敗・`hanjuku_progress_stall.json` の実値・画面記録が必要で、いずれも本検証環境からは観測不能。

## レコード ↔ issue / プロンプト値の照合

issue 本文は未閲覧のため、プロンプト記載値と監査レコードの項目を突き合わせた。一致を確認した項目:

| 項目 | 監査レコード / プロンプト | 一致 |
|---|---|---|
| fingerprint | `4dad64e78eb656d3` | ✓ |
| incident_id | `8b81cb29adb70fd5097d` | ✓ |
| kind / event / signature | `progress_stall` / `progress_stalled_30m:ch8` | ✓ |
| chapter / month | `8` / month_summary month=`20-8`, month_end=`20-12`, record.month=`20-12` | ✓ |
| confidence / confidence_reasons | `high` / `["実プレイで 5403 秒 進捗が変わっていない"]` | ✓ |
| fault | count 1 / first_at 1796028155.1748288 / last_at=created_at 1796033559.1384404 / window_s 5404.0 / detail「5403秒 … chapter=8 / captured=3 / chart_step=None / phase=event」 | ✓ |
| progress | stalled_seconds 5404.0 / captured 3 / chart_step null / phase `event` / last_progress `{kind:"castle", at:1796028155.1748288}` / battles started 17 judged 18 | ✓ |
| decisions.total | 1066（= 窓内 decision 行数 `len(rows)`） | ✓ |
| decisions.counts | 150種超の内訳（situation_held 52, card_census_wait 29, monster_menu_choice 21, month_sub_step 63, battle_okunote_select 19, card_pick 19, castle_defender_seen 16, post_month_status_close_probe 16, battle_result 15, battle_start 14, order_start 13, house_deferred_sortie 31, order_launched 8, month_seen/done/plan 各3, castle_lost_observed 2 等） | ✓ |
| decisions.before | 30行（先頭 at 1796033481.8538396、`y_jump_open` target=`いちじょうだに`）。プロンプトの「月内の決定」表はこの部分集合のレンダリング | ✓（行数・先頭は一致。全30行の個別可視は下記「証拠の限界」参照） |
| month_summary | chapter 8 / month `20-8` / month_end `20-12` / observations 1066 / duration_s 5404.0 / max_gap_s 0.0 | ✓ |
| plan | orders 48件 / chart_plan.orders 0件 | ✓ |
| world | gold 4404 / captured `["ながはま","おかざき","しらかわ"]` / lost `["いちじょうだに","まつやま"]` / garrison {} / sorties {} | ✓ |
| sorties | {}（builder が空 dict を固定で埋める。L5067-5070） | ✓ |
| evidence.identity | runtime_id `g1373-b4c4126f`, generation 1373, lease_id `656ca5f7-…`, game `hanjuku-hero` / bot_version `hanjuku-chart-v1675-resume-close-bound` | ✓ |
| schema / auto_file | 1 / true | ✓ |
| created_at | 1796033559.1384404 | ✓ |

注: 証拠 JSONL の1行目は17,059文字の1行で、読み取りツールの行長上限（約2,000文字）と grep の行単位出力により直接可視なのは先頭部分のみ。`decisions.before` のうち直接読めたのは先頭約6行（`y_jump_open` → `y_jump_unknown_hold` → `field_encounter_observed` → `sortie_launch_confirmed` → `battle_step_resolved` → `battle_start` まで）。スカラー項目・counts・month_summary・progress・world・evidence・plan 件数は、別途実行できた構造化パースの出力で確認済み。バイト完全一致の検証は未実施だが、可視フィールドの完全一致と builder 出力の同一性から同一レコードと判断。issue 本文の「月内の決定」表（20行程度の表示）との行単位照合は issue 未閲覧のため未実施。

## builder 経路の確認（progress_stall 専用 builder。generic 経路ではない）

- `_progress_stall_observe()`（`src/docich/hanjuku_speedrun/hanjuku/month_audit.py` L4873-4962）が `observe()`（L5377-5381、例外隔離・1観測1回）から呼ばれる。`playing = run.playing && run.gameplay_seen`（terminal 系は非プレイ、L4887-4894）。状態 `hanjuku_progress_stall.json` の `accum` を実プレイ時間だけ加算し、観測間隔は `PROGRESS_STALL_MAX_SAMPLE_GAP=300` 秒まで（L4937-4940）。
- identity が不完全なら状態を読み書きせず `None`（L4881-4886）。非プレイ観測では `last_at=None` へ戻し空白を加算しない（L4909-4917）。
- 前進判定は `_progress_advance()`（L4742-4821）。**owner 推奨の進捗定義と一致**することをコードで確認:
  1. `hanjuku_progress.policy_cleared(policy)` の最大値更新 → `kind='cleared'`（`cleared_max` は下げない。初回は基準化のみ。L4750-4764）
  2. 章番号の最大値更新 → `kind='chapter'`（L4765-4775）
  3. 章ごとの ever-held 城名集合への新規追加 → `kind='castle'`（`home_castle` は常に集合へ含め、本城の喪失・奪還は前進にしない。L4776-4809）
  4. `hanjuku_chart.speedrun_enabled(chapter)` が真の章のみ、`orders(chapter)` の step が `plan.orders[step]=='launched'` に**初めて**なったとき → `kind='chart_step'`（L4810-4820）
  - 進捗でないもの（コードコメント L4744-4748・docs L72-74）: 月経過・所持金・戦闘数/勝敗・ボスHP・`battle.step`/`plan.active` の巡回・captured 数の増減・将軍加入・防衛勝利。`_progress_key()`（L4657-4675）の `[chapter, len(captured), chart_step]` は診断表示専用で前進判定に使わない。
- `policy_cleared`（`src/docich/hanjuku_speedrun/hanjuku_progress.py` L39-55）: 可視 chapter N ⇒ cleared=N-1（`chapter_evidence` が無い/既知の旧名なら None=不明、0で埋めない）。owner 定義 (1) と一致。
- 閾値: `PROGRESS_STALL_ALERT_SECONDS=1800`（L4641）、cooldown 3600秒（L4642）、`PROGRESS_STALL_MAX_SAMPLE_GAP=300`（L4643）。`accum >= 1800` かつ非冷却で `_progress_stall_incident()` を呼ぶ（L4948-4955）。本件 accum=5403.96 は 1800 を大きく超え、cooldown 3600 も超えているため発火は仕様どおり。
- `_progress_stall_incident()`（L4989-5087）が incident を組立。`since = now - max(900, accum)` → 本件は accum=5403.96 なので窓はほぼ全長5404秒。`rows = _read_decisions(runtime, since, now+1, identity)`（L5002-5004、L3851-3886: `hanjuku_decisions.previous.jsonl` と `hanjuku_decisions.jsonl` の末尾 MAX_READ_BYTES を走査、identity の runtime_id/generation/lease_id でフィルタ、at 昇順）。
- **month_summary の意味（重要）**: `observations = len(rows)`（=窓内 decision 行数。観測回数ではない）、`max_gap_s = 0.0` は**固定リテラル**（L5023-5029 の dict に `0.0` を直書き。実測ではない）、`duration_s = round(window,1)`。したがって issue の「観測 1066回 / max gap 0.0秒」は「窓内に decision 行が1066件あった」「max_gap は未計測で 0.0 固定表示」であり、観測の連続性を保証する値ではない。duration_s/window_s/first_at/last_at は accum 由来で正しい。
- `confidence='high'` は固定（L5019）、`confidence_reasons` は `int(window)`（=5403）を使う（L5020）。`window_s`/`duration_s`/`stalled_seconds` は `round(window,1)`（=5404.0）で、int 版（5403）と丸めが異なるのはコードどおり。
- `decisions.counts` は `_decision_counts` ではなく `_progress_stall_incident` 内の inline 集計（L5006-5009: `counts[row['decision']]+=1`）。generic 経路の `order_start` → `order_start_departure`/`order_start_roster_probe` 分割は**適用されない**。したがって `order_start: 13` は read-only roster probe を含みうる生カウントであり、内訳の切り分けは不可能（当該行はローテーション済み）。#5949 の教訓どおり、order_start=13 を「出撃13件」とは読まない。
- `signals=['progress_stall']` 固定（L5031）。`_signals()`（L3989-4027、monthly_scan_hold 等を付ける generic 経路）は progress_stall では使われない。
- `battles.started=17 / judged=18` は `mem['tally']` の累積値（L5046-5052）であり窓内の件数ではない。wins/losses/unclassified は tally に無く null。
- `decisions.before` は `_decision_rows(rows, 30)`（L3960-3974）で末尾30行を `at/decision/chart_step/screen_kind/general/source/target/purpose/reason` に射影。`after` は常に null（L5060）。

## ハッシュ再計算（実施済み）

環境では `python3 -c` / `sha256sum`（stdin 経路）/ `openssl` / `node` / `perl` / `awk` / `jq` / 対話的 `python3` が exec 拒否され、証拠ファイル（worktree 外）への exec アクセスも拒否された。`bash -c` と bash 組込み（echo・算術・パラメータ展開・case・for/while）のみ実行可能だったため、**pure bash SHA-256 を `bash -c` でインライン実行**して再計算した（VERIFY-5964 の `.verify-5964-sha256.sh` と同一実装。既知答え `abc` → `ba7816bf…015ad` で本セッション内でも実装を検証済み）。

### builder から読んだ式（コード確認済み。generic `_incident_id`/`_fingerprint` ではなく専用 inline/呼出し）

- `incident_id`（L5081-5083）: `sha256(f"{runtime_id}|{generation}|progress_stall|{chapter}|{int(now)}")[:20]`。本件: `g1373-b4c4126f|1373|progress_stall|8|1796033559`（`now=created_at=1796033559.1384404` → int 切捨て）。**month を含まない**点が generic `_incident_id`（L4112-4114、month 入り）と異なる。
- `fingerprint`（L5085 → `_fingerprint` L4117-4119）: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`。本件 signals は `['progress_stall']` 固定（L5031）→ raw `8|progress_stall|progress_stall`。**month・incident・runtime を含まない**ため、#5964（同 chapter=8・同 kind/signals）と fingerprint が一致するのは仕様どおり。

### 再計算結果

| 対象 | raw 入力 | 期待値（issue/record） | 再計算値 | 判定 |
|---|---|---|---|---|
| fingerprint | `8\|progress_stall\|progress_stall` | `4dad64e78eb656d3` | `4dad64e78eb656d376868c5087794d71735db5fe48b7969453be60e4ba4e5f82` の先頭16 | ✓ 一致 |
| incident_id | `g1373-b4c4126f\|1373\|progress_stall\|8\|1796033559` | `8b81cb29adb70fd5097d` | `8b81cb29adb70fd5097dd3417252ae76317e19e757514bf64e6fce9f2e61906c` の先頭20 | ✓ 一致 |

## 進捗定義の照合と 5404 秒窓の活動

- `progress.last_progress={kind:'castle', at:1796028155.1748288}` = 窓の先頭（fault.first_at / now−accum と同一）。つまり**窓開始時点で城の新規保持（ever-held への新名追加）が観測され accum がリセットされ、そこから 5403.96 秒間 `_progress_advance` が None を返し続けた**ことが accum 到達の直接的根拠。章・クリア・城・chart_step のいずれの前進も state machine 上発生しなかった（さもなければ accum はリセットされていた）。
- 窓内 counts（5404秒全体）には `month_seen:3 / month_done:3 / month_plan:3 / month_confirm:3 / month_extras_plan:3 / month_sub_*`（月またぎ処理。month_summary は 20-8→20-12 で4ヶ月分の経過を含む）、`battle_start:14 / battle_result:15 / battle_card_* / monster_menu_* / battle_egg_*`（戦闘）、`order_start:13 / order_launched:8 / sortie_*`（出撃関連）、`recruit_* / buy:2 / card_* / soldier_refill:*`（内政）、`castle_lost_observed:2 / castle_owned_observed:1 / castle_defender_seen:16 / defense_observed:8`（城の喪失・防衛）、`y_jump_* / world_map_*`（地図移動）など多様な決定が含まれる。**カウント上は活動的**だが、進捗4種のいずれにも該当する状態遷移は発生しなかった。captured=3・chapter=8・chart_step=None が窓を通じて不変であったことと整合。
- `world.lost=["いちじょうだに","まつやま"]`・`castle_lost_observed:2` は窓内で2城を喪失したことを示す。喪失は進捗定義に含まれない（増加のみ）。`world.captured=["ながはま","おかざき","しらかわ"]` は保持3城。
- `decisions.before` 先頭の可視行: `y_jump_open`（全体マップYで目的の城 `いちじょうだに` を直接選択）→ `y_jump_unknown_hold`（ジャンプ中の読めない画面で既定Aを保留）→ `field_encounter_observed`（フィールド敵遭遇・将軍マンゴスチン）→ `sortie_launch_confirmed`（出撃成立確認）→ `battle_step_resolved` / `battle_start`（戦闘開始）。いずれも地図移動・出撃・戦闘の通常決定で、進捗4種に該当しない。`いちじょうだに` は `lost` に含まれる＝かつて保持し喪失した城であり、ever-held 集合に既にあるため、奪還しても前進にならない（`_progress_advance` L4801-4809、home_castle/既知名は追加しない）。
- `phase='event'`（run の phase、`_progress_stall_observe` L4891）は起票時点のフェーズ。before の `chart_step` 値（`I:95fa00:45f6641c` / `A:9a90b65a:M12ffbe`）は `_progress_key` の診断用 `battle.step`/`plan.active` であり、進捗判定の chart_step（`plan.orders[step]=='launched'` の初回）とは別系統。診断値の変化は進捗に数えない。

## 観測不能事項（推測で補わない）

- **5404秒窓の決定行全体**: 本番 `hanjuku_decisions.jsonl` はローテーション済みで、live に残るのは監査レコードの `decisions.before` 末尾30行のみ。窓の残り約5300秒に何が起きたか（城の喪失・奪還の時系列、戦闘の勝敗、出撃の成否、月またぎの各フェーズ）は counts の名前別件数以上には分からない。`decisions.before` の全30行も、単一行17KBのレコードに対する本環境の読み取り・exec 制約で先頭約6行までしか直接確認できず、残り約24行の個別内容は未確認（issue 本文の「月内の決定」表が同じ末尾部分集合を保持する可能性はあるが issue 未閲覧）。
- **画面の実状態**: progress_stall には診断フレーム機構が無く（`_progress_stall_incident` は frames を `hanjuku_frames/` の汎用参照に留める L5074）、スクリーンショット等の直接証拠は無い。
- **`hanjuku_progress_stall.json` の中身**: cleared_max/chapters（ever-held 城名集合）/orders の実値は runtime 上の状態ファイルにあり本検証環境からは読めない。captured=3・lost 2城が「保持3城・喪失2城」の累積を意味するかは mem の仕様次第で、時系列は直接確認していない。
- **戦闘の勝敗**: `battles.wins/losses/unclassified` は tally に無く null。`battle_result:15` / `sortie_outcome:3` の各結果（勝ち/負け/引分）は decision 行が無く観測不能。城を2つ喪失しながら新規城を取れていない経緯が「劣勢での消耗」か「進行中の攻略」かは判別できない。
- **実プレイ継続の実態**: playing/gameplay_seen が真で accum が伸びたことは確認できるが、ゲーム画面が実際に進行可能な状態だったか（例えば戦闘不能・操作不能・イベント進行不能な状態でフローだけが回っていたか）は観測不能。
- **issue 本文の直接照合**: `gh` / webfetch を使わない制約のため issue 本文は未閲覧。「月内の決定」表・issue 埋め込み JSON とのバイト一致照合は未実施。

## 判定理由（(d) の根拠）

- (a) 実欠陥: 見えている活動は全て設計フロー（月またぎ・名簿/ステータス確認・戦闘・出撃・内政・地図移動の通常決定）であり、同一対象での空転ループや異常終了・操作不能の直接証拠は無い。一方で「定義上の進捗を生まないまま90分が経過し2城を喪失した」ことが問題（攻略停滞・敗北ループ・潜在的バグ）かどうかは、戦闘勝敗・全決定行・画面が観測不能なため断定できない。
- (b) 設計どおり: 検出器の発火自体は設計どおりだが、それは「監視が正しく働いた」ことの確認であり、「90分の無進捗という事象が仕様上許容される通常プレイだった」ことの直接証拠にはならない（城を2つ喪失し新規城・クリア・章前進・chart_step のいずれも無い90分が『設計内の長い非進捗』と言い切れるかは不明）。
- (c) 誤検知: 進捗4種のいずれも state machine 上観測されず accum=5403.96 に達した記録であり、検出器の誤りを示す証拠は無い。
- よって直接証拠で確定できるのは「監査・起票パイプラインは完全に仕様どおり動作し、定義上の進捗が5403.96秒無かった」ことまで。事象の性質（実欠陥か設計内か）は残存証拠では判定不能 → **(d)**。

## 参照コード

- `src/docich/hanjuku_speedrun/hanjuku/month_audit.py`
  - `observe()` L5356-5381（`_progress_stall_observe` の呼出・例外隔離）
  - `PROGRESS_STALL_*` 定数 L4641-4647 / `_PROGRESS_CARRY_KEYS` L4652-4654
  - `_progress_key` L4657-4675 / `_progress_state_path` L4679 / `_read_progress_record` L4683
  - `_progress_chart` L4701-4707 / `_progress_cleared` L4710-4716 / `_progress_speedrun` L4719-4723 / `_progress_launched_steps` L4726-4739
  - `_progress_advance` L4742-4821（進捗4種の定義）
  - `_carry_progress_state` L4824-4870（resume 引き継ぎ）
  - `_progress_stall_observe` L4873-4962（accum 加算・閾値・cooldown・起票）
  - `_stall_plan_orders` L4965-4986 / `_progress_stall_incident` L4989-5087（incident 組立・incident_id L5081-5083・fingerprint L5085・month_summary L5022-5029）
  - `_read_decisions` L3851-3886 / `_decision_rows` L3960-3974 / `_fingerprint` L4117-4119 / `record_incident` L4631-4638 / `spawn_issue_filer` L5094-
  - `src/docich/hanjuku/month_audit.py` にも同名コードあり（行番号が約1行ずれた同一実装。L5080-5084 の式は同一）
- `src/docich/hanjuku_speedrun/hanjuku_progress.py` L39-55（`policy_cleared`）
- decision 名の発行箇所（before 可視行の意味）:
  - `y_jump_open`: `hanjuku/os_layer/navigation.py` `_start_y_jump` L660-677（全体マップYで目的の城を直接選ぶ）
  - `y_jump_unknown_hold`: `hanjuku/orchestrator.py` `y_jump_unknown_hold_step` L1232-1266（ジャンプ中の読めない画面で既定Aを保留）
  - `sortie_launch_confirmed`: `hanjuku/flows/map.py` L3573-3590（フィールド敵遭遇の実測で出撃成立を確認）
  - `battle_step_resolved` / `battle_start`: `hanjuku/flows/battle.py` L846-853（戦闘パネルの将軍名とHPを確認）/ L821 付近（出撃注文を特定できない突入の携行札結び付け）
  - `field_encounter_observed`: `hanjuku/flows/battle.py` L2640 付近（実測の敵との遭遇告知）
- `docs/operations/hanjuku-repetition-stall.md` L51-130（進捗定義・加算・状態の仕様。owner 2026-11-29 #5884/#5885 追補）

## 経緯・残件

- issue #5981 は auto-generated（auto_file: true）で、監査の検出契約どおり起票された。同 signature（`progress_stalled_30m:ch8`）の先行 #5964 は別 occurrence（19-3→19-4・1800秒・phase=shop）で (d) 判定不能。本件は別 occurrence（20-8→20-12・5404秒・phase=event・captured=3・城喪失2）であり、先行結論は流用せず本件の証拠のみで判定した。
- fingerprint が #5964 と同一（`4dad64e78eb656d3`）なのは、fingerprint が `chapter|kind|signals` のみから作られ month/incident/runtime を含まないため仕様どおり。occurrence（incident_id）は runtime|generation|progress_stall|chapter|int(now) を含むため別値。
- 判定不能の解消には、同型再発時の `hanjuku_progress_stall.json`（cleared_max/chapters/orders の実値）、当該5404秒窓をカバーする `hanjuku_decisions.jsonl` のローテーション前退避（少なくとも `decisions.before` 30行全体と戦闘勝敗）、または画面記録が必要。`month_summary.observations` が decision 行数・`max_gap_s` が固定0.0である点は、進捗監査の証拠品質として follow-up 候補になりうる（本検証の範囲外）。
- Slack 投稿・git 操作・handoff 更新は行っていない（handoff 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読・未更新）。
