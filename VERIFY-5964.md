# VERIFY-5964 — [半熟英雄] 30分間 進捗なし: ch8 progress_stalled_30m:ch8

- 対象: docich#5964 / fingerprint `4dad64e78eb656d3` / occurrence(incident_id) `ffd65ef635f03e812514`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1661-corridor-cardless-wave` / 月 ch8 19-3 → 19-4
- 証拠: `/home/hatch/work/evidence-5964/month_audit-5964.jsonl`（本番 `hanjuku_month_audit.jsonl` からの監査レコード1件＋付随する grep 結果行。読み取りのみ）
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。GitHub 操作・git 書き込み・Slack 投稿はせず、issue 本文（webfetch 閲覧）・証拠 JSONL・現行コードを根拠に検証した。

## 結論: **(d) 判定不能**

監査チェーン自体（進捗定義・1800秒加算・閾値・incident 組立・fingerprint/incident_id の式と**数値再計算**・signals/decisions の集計方法）はコードと記録の双方で仕様どおりと確認できた。しかし「30分間進捗が無かった」ことが**実欠陥（ボットが設計フローから抜けられない・進行不能）なのか、設計された長い非進捗フェーズ（章またぎ後の名簿スキャン＋戦闘・出撃）なのか**を、残存証拠からは直接判定できない。本番 `hanjuku_decisions.jsonl` はローテーション済みで当該1800秒窓の決定行全体は live に残っておらず、`decisions.before` の末尾30行（約143秒分）と窓全体の名前別件数だけが唯一の決定行証拠。progress_stall には blind_a_streak のような診断フレーム保存機構が無く、画面証拠も無い。オーナー指示（2026-11-30）に従い、推測で (a)/(b)/(c) へ寄せず (d) とする。

なお、検出器が「仕様どおりに発火した」こと自体は直接確認済みであり、(c) 誤検知（進捗が実際にあったのに未検出）でも (a) 実欠陥の確定でもない中間状態。

## レコード ↔ issue 本文の照合

issue 本文に埋め込まれた pretty JSON（content.txt L238-814）と証拠 JSONL（1行目、compact、全長12,868文字）を突き合わせた。一致を確認した項目:

| 項目 | 証拠 JSONL / issue JSON | 一致 |
|---|---|---|
| fingerprint | `4dad64e78eb656d3` | ✓ |
| incident_id | `ffd65ef635f03e812514` | ✓ |
| kind / event / signature | `progress_stall` / `progress_stalled_30m:ch8` | ✓ |
| chapter / month | `8` / `"19-4"`（month_summary は month=`19-3`, month_end=`19-4`） | ✓ |
| confidence / confidence_reasons | `high` / `["実プレイで 1800 秒 進捗が変わっていない"]` | ✓ |
| fault | count 1 / first_at 1796002952.9218545 / last_at=created_at 1796004753.127219 / window_s 1800.2 / detail 一致 | ✓ |
| progress | stalled_seconds 1800.2 / captured 0 / chart_step null / phase `shop` / last_progress `{kind:"cleared", at:1796002952.9218545}` / battles started 1025 judged 1023 | ✓ |
| decisions.total / coverage / after | 454 / null / null | ✓ |
| decisions.counts | 120種超の内訳（house_egg_seen 43, post_month_roster_marker_unverified 11, post_month_status_close_probe 12, order_start 6, order_launched 5, month_done 1, month_seen 1 等）。issue「決定内訳」表の先頭20種と一致 | ✓ |
| decisions.before | 30行（at 1796004608.69〜1796004751.73、全て screen_kind `text`、post_month_*/house_egg_seen 系）。issue 埋め込み JSON と行単位で一致 | ✓ |
| plan.orders / chart_plan | `A:046e819d:M2fdf35` launched, `M5f4f03` launched_unconfirmed, `M77ee2a` launched, `M9a4978` launched + chart_plan.orders 2件 | ✓ |
| world | gold 4795 / captured [] / lost [] / garrison {} / sorties {} | ✓ |
| evidence.identity | runtime_id `g1373-b4c4126f`, generation 1373, lease_id `656ca5f7-…`, game `hanjuku-hero` / bot_version `hanjuku-chart-v1661-corridor-cardless-wave` | ✓ |
| schema / auto_file | 1 / true | ✓ |
| month_summary | chapter 8 / month `19-3` / month_end `19-4` / observations 454 / duration_s 1800.2 / max_gap_s 0.0 | ✓ |

注: 証拠 JSONL の1行目は12,868文字の1行で、読み取りツールの行長上限（約2,000文字）により直接可視なのは先頭部分のみ。末尾側は issue 埋め込み JSON（同一レコードの pretty 表現）との項目照合＋ grep による個別キー存在確認（fingerprint・incident_id・last_progress/cleared・started/judged・gold・month_end・total=454・counts 3種・first/last_at の計21パターン全て存在）で裏付けた。バイト完全一致の検証は未実施だが、可視フィールドの完全一致と builder 出力の同一性から同一レコードと判断。

また、issue 本文の「### 月内の決定」Markdown 表は20行（02:11:26Z〜02:12:31Z）の表示で、JSON の `decisions.before` 30行（02:10:08Z〜02:12:31Z、epoch換算）の末尾20行に相当する部分集合と見える（表は別レンダリングであり JSON が正本）。

## builder 経路の確認（progress_stall 専用 builder。generic 経路ではない）

- `_progress_stall_observe()`（`src/docich/hanjuku/month_audit.py` L4872-4961）が各観測で呼ばれ（`observe()` L5376-5377、例外隔離・1観測1回）、状態 `hanjuku_progress_stall.json` の `accum` を実プレイ時間だけ加算する。`playing = run.playing && run.gameplay_seen`（terminal 系は非プレイ）。観測間隔は `PROGRESS_STALL_MAX_SAMPLE_GAP=300` 秒まで。
- 前進判定は `_progress_advance()`（L4741-4820）。**owner 推奨の進捗定義と完全一致**することをコードで確認:
  1. `hanjuku_progress.policy_cleared(policy)` の最大値更新 → `kind='cleared'`（`cleared_max` は下げない。初回は基準化のみ）
  2. 章番号の最大値更新 → `kind='chapter'`
  3. 章ごとの ever-held 城名集合への新規追加 → `kind='castle'`（`home_castle` は常に集合へ含め、本城の喪失・奪還は前進にしない）
  4. `hanjuku_chart.speedrun_enabled(chapter)` が真の章のみ、`orders(chapter)` の step が `plan.orders[step]=='launched'` に**初めて**なったとき → `kind='chart_step'`
  - 進捗でないもの（コードコメント L4744-4747・docs L72-74）: 月経過・所持金・戦闘数/勝敗・ボスHP・`battle.step`/`plan.active` の巡回・captured 数の増減。`_progress_key()`（L4656-4674）の `[chapter, len(captured), chart_step]` は診断表示専用で前進判定に使わない。
- `policy_cleared`（`src/docich/hanjuku_progress.py` L38-54）: 可視 chapter N ⇒ cleared=N-1（chapter_evidence が無い/既知の旧名なら None=不明、0で埋めない）。owner 定義 (1) と一致。
- 閾値: `PROGRESS_STALL_ALERT_SECONDS=1800`（L4640）、cooldown 3600秒（L4641）。`accum >= 1800` かつ非冷却で `_progress_stall_incident()` を呼ぶ（L4947-4955）。
- `_progress_stall_incident()`（L4988-5086）が incident を組立。`since = now - max(900, accum)` → 本件は accum=1800.2 なので窓はほぼ全長1800秒。`rows = _read_decisions(runtime, since, now+1, identity)`（L5002、L3850-3885: `hanjuku_decisions.previous.jsonl` と `hanjuku_decisions.jsonl` の末尾 MAX_READ_BYTES を走査、identity の runtime_id/generation/lease_id でフィルタ）。
- `month_summary.observations = len(rows)`、`max_gap_s = 0.0` は**固定値**（L5026-5028）。つまり issue の「観測454回」は観測回数ではなく**窓内の decision 行数**、「max gap 0.0秒」は実測ではなくプレースホルダ。duration_s/window_s/first_at/last_at は accum 由来で正しい。

## ハッシュ再計算（実施済み）

環境では python3/sha256sum/openssl/node/perl/awk/printf・関数定義・source・`bash <file>` が全て exec 拒否。`bash -c`/対話的 bash 組込み（echo・算術・パラメータ展開・case・for/while）のみ実行可能だったため、**pure bash SHA-256 をインラインで実装**して再計算した（`.verify-5964-sha256.sh` に実際に動いた形を残置）。既知答え `abc` → `ba7816bf…015ad` で実装を検証済み。

### builder から読んだ式（コード確認済み、汎用 `_incident_id`/`_fingerprint` ではなく専用 inline 式）

- `incident_id`（L5080-5082）: `sha256(f"{runtime_id}|{generation}|progress_stall|{chapter}|{int(now)}")[:20]`。本件: `g1373-b4c4126f|1373|progress_stall|8|1796004753`（`now=created_at=1796004753.127219` → int 切捨て）。**month を含まない**点が generic `_incident_id`（L4111-4113、month 入り）と異なる。
- `fingerprint`（L5084 → `_fingerprint` L4116-4118）: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`。本件 signals は `['progress_stall']` 固定（L5030）→ raw `8|progress_stall|progress_stall`。

### 再計算結果

| 対象 | raw 入力 | 期待値（issue/record） | 再計算値 | 判定 |
|---|---|---|---|---|
| incident_id | `g1373-b4c4126f\|1373\|progress_stall\|8\|1796004753` | `ffd65ef635f03e812514` | `ffd65ef635f03e812514989be919e6c67711c6fd52d57b71c6b9ae06a0378156` の先頭20 | ✓ 一致 |
| fingerprint | `8\|progress_stall\|progress_stall` | `4dad64e78eb656d3` | `4dad64e78eb656d376868c5087794d71735db5fe48b7969453be60e4ba4e5f82` の先頭16 | ✓ 一致 |

## counts / signals / decisions.before の内訳照合（#5949 の教訓）

- **`counts` は `_decision_counts` ではなく `_progress_stall_incident` 内の inline 集計**（L5005-5008: `counts[row['decision']]+=1`）。generic 経路の `order_start` → `order_start_departure`/`order_start_roster_probe` 分割は**適用されない**。したがって `order_start: 6` は read-only roster probe を含みうる生カウントであり、内訳の切り分けは不可能（当該行はローテーション済み）。#5949 の教訓どおり、order_start=6 を「出撃6件」とは読まない。
- `decisions.total=454` = 窓内 decision 行数（`len(rows)`）。issue 冒頭の「出撃: 確定 None / 発射 None / order_start None / order_launched None」は `sorties`/`plan` 系フィールドの表示であり、counts とは別系統。`sorties`/`world.sorties`/`world.garrison` は builder が**空 dict を固定で埋める**（L5067-5070）ため、この incident では出撃情報を持たない。
- `signals=['progress_stall']` 固定（L5030）。`_signals()`（L3988-4027、monthly_scan_hold 等を付ける generic 経路）は progress_stall では使われない。
- `battles.started=1025 / judged=1023` は `mem['tally']` の累積値（L5046-5052）であり窓内の件数ではない。wins/losses/unclassified は tally に無く null。
- `decisions.before` 30行の内容: `post_month_roster_marker_unverified`×11 + `house_egg_seen`×? + `post_month_status_close_probe`×12 のサイクル（セルリアク→ヘラ→ピスタチオ→セミヨン→パプリカ→コリアンダー→アポロン→ピオーネ→デーメーテール→ロックフォール…と将軍名が前へ進んでいる）。`house_egg_seen` は house フローの将軍ステータス確認（卵状態の観測）、`post_month_status_close_probe` はステータス画面を閉じた後の一覧復帰観測、`post_month_roster_marker_unverified` は一覧の三角マークから城を確定できず個別状態確認へ委ねるフォールバック（`flows/post_month_status.py` L2141-2160, L1925-1935）。**全て設計された月次名簿スキャンの構成要素**であり、同一将軍での空転ではなく列挙が前進している。

## 進捗定義の照合と1800秒窓の活動

- `progress` セクション: `last_progress={kind:'cleared', at:1796002952.9218545}` = 窓の先頭（first_at と同一）。つまり**窓開始時点で cleared 増加（policy_cleared の上昇）が観測され accum がリセットされ、そこから1800.2秒間 `_progress_advance` が None を返し続けた**ことが accum=1800.2 到達の直接的根拠。章またぎ（19-3→19-4）の直後に cleared が1段進んだ直後の無進捗区間。
- 窓内 counts（1800秒全体）には `month_done:1 / month_seen:1 / month_confirm:1 / month_plan:1 / month_sub_*`（月またぎ処理）、`battle_start:9 / battle_result:9 / battle_card_* / monster_menu_*`（戦闘）、`order_launched:5 / sortie_* / house_deferred_sortie:10`（出撃関連）、`recruit_* / buy:1 / card_*`（内政）など多様な設計フローの決定が含まれる。**カウント上は活動的**だが、進捗4種（cleared/chapter/castle/chart_step）のいずれにも該当する状態遷移は state machine 上発生しなかった（さもなければ accum はリセットされていた）。captured=0・chapter=8・chart_step=None が窓を通じて不変であったことと整合。
- `phase='shop'`（run の phase、`_progress_stall_observe` L4890）は起票時点のフェーズ。before 30行は全て screen_kind `text`。

## 観測不能事項（推測で補わない）

- **1800秒窓の決定行全体**: 本番 `hanjuku_decisions.jsonl` はローテーション済みで、live に残るのは `decisions.before` の末尾30行（約143秒）のみ。窓の残り約1650秒に何が起きたか（名簿スキャンが完走したか・ループしたか、戦闘の勝敗、出撃の成否）は counts の名前別件数以上には分からない。
- **画面の実状態**: progress_stall には診断フレーム機構が無く（`_progress_stall_incident` は frames を `hanjuku_frames/` の汎用参照に留める）、スクリーンショット等の直接証拠は無い。
- **`hanjuku_progress_stall.json` の中身**: cleared_max/chapters（ever-held 城名集合）/orders の実値は runtime 上の状態ファイルにあり本検証環境からは読めない。captured=0 が「城を1つも保持していない」のか指標の意味するところかは mem の仕様次第で、直接確認していない。
- **同一夜の再発2件**: issue コメントに ch8 19-7（phase=field, incident `23719abb56079b7d3867`）と ch8 19-11（phase=event, captured=1, chart_step=`A:90b7e747:M24b2fe`, incident `9a483252a64ab66de497`）の再発がある。19-11 は captured=1・chart_step 有りでも1800秒無進捗だったことを示すが、各レコードの詳細は本証拠ファイルに無く未検証。
- **実プレイ継続の実態**: playing/gameplay_seen が真で accum が伸びたことは確認できるが、ゲーム画面が実際に進行可能な状態だったか（例えば戦闘不能・操作不能な状態でフローだけが回っていたか）は観測不能。

## 判定理由（(d) の根拠）

- (a) 実欠陥: 見えている活動は全て設計フロー（post_month_status 名簿スキャン・house_egg_seen・close_probe、戦闘・出撃・内政の通常決定）であり、同一対象での空転ループや異常終了の直接証拠は無い。一方で「設計フローが30分間進捗を生まなかった」ことが問題かどうかは、ゲーム側の進行可能性が観測不能なため断定できない。
- (b) 設計どおり: 検出器の発火自体は設計どおりだが、それは「監視が正しく働いた」ことの確認であり、「30分無進捗という事象が仕様上許容される通常プレイだった」ことの直接証拠にはならない（同夜に ch8 で3回再発しており、章固有の長い非進捗区間なのか系統的な停滞なのかは不明）。
- (c) 誤検知: 進捗4種のいずれも state machine 上観測されず accum=1800 に達した記録であり、検出器の誤りを示す証拠は無い。
- よって直接証拠で確定できるのは「監査・起票パイプラインは完全に仕様どおり動作し、定義上の進捗が1800秒無かった」という事実まで。事象の性質（実欠陥か設計内か）は残存証拠では判定不能 → **(d)**。

## 参照コード

- `src/docich/hanjuku/month_audit.py`
  - `observe()` L5355-5380（`_progress_stall_observe` の呼出・例外隔離）
  - `_progress_key` L4656-4674 / `_progress_state_path` L4677 / `_read_progress_record` L4681
  - `_progress_cleared` L4709-4715 / `_progress_speedrun` L4718-4722 / `_progress_launched_steps` L4725-4738
  - `_progress_advance` L4741-4820（進捗4種の定義）
  - `_carry_progress_state` L4823-4869（resume 引き継ぎ）
  - `_progress_stall_observe` L4872-4961（accum 加算・閾値・cooldown・起票）
  - `_stall_plan_orders` L4964-4985 / `_progress_stall_incident` L4988-5086（incident 組立・incident_id L5080-5082・fingerprint L5084）
  - `PROGRESS_STALL_*` 定数 L4640-4650 / `_PROGRESS_CARRY_KEYS` L4651-4653
  - `_read_decisions` L3850-3885 / `_decision_rows` L3959-3973 / `_fingerprint` L4116-4118 / `record_incident` L4630-4637 / `spawn_issue_filer` L5093-
  - `src/docich/hanjuku_speedrun/hanjuku/month_audit.py` にも同名コードあり（行番号が約1行ずれた同一実装。L5081-5085 の式は同一）
- `src/docich/hanjuku_progress.py` L38-54（`policy_cleared`）
- `src/docich/hanjuku/flows/post_month_status.py` L560-620（arm/scan 起動）, L1850-1890（sortie_floor 延期）, L1897-1935（close_probe）, L2080-2166（roster walk・marker_unverified→status 確認）
- `src/docich/hanjuku/fault_issue.py`（brain_error/y_jump_stall 系。progress_stall は `note_fault` 経路ではなく audit が直接 `record_incident`+`spawn_issue_filer`）
- `docs/operations/hanjuku-repetition-stall.md` L51-130（進捗定義・加算・状態の仕様。owner 2026-11-29 #5884/#5885 追補）
- 検証用スクリプト: `.verify-5964-sha256.sh`（pure bash SHA-256。exec 環境の制約で `bash <file>`/source 不可のため、同一コードをインライン実行して検証）

## 経緯・残件

- issue #5964 は auto-generated（auto_file: true）で、監査の検出契約どおり起票された。同夜に同署名で2件の再発コメントあり（19-7 phase=field / 19-11 phase=event, captured=1, chart_step あり）。ch8 で複数回「定義上の進捗なし1800秒」が起きている点は、章のペース・進捗定義の粒度・または実停滞のいずれとも取れるが、本検証の証拠では区別できない。
- 判定不能の解消には、同型再発時の `hanjuku_progress_stall.json`（cleared_max/chapters/orders の実値）、当該1800秒窓をカバーする `hanjuku_decisions.jsonl` のローテーション前退避、または画面記録が必要。`month_summary.observations` が decision 行数・`max_gap_s` が固定0.0である点は、進捗監査の証拠品質として follow-up 候補になりうる（本検証の範囲外）。
- Slack 投稿・git 操作・handoff 更新は行っていない（handoff 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読・未更新）。
