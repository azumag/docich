# VERIFY-5961 — [半熟英雄] 読めない画面でAを連打: ch7 boss_window

- 対象: docich#5961 / fingerprint `034197526b41dc2c` / occurrence(incident_id) `39d5fe21f25b7ff9ebcf` / key `034197526b41dc2c/19-3/165475`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1661-corridor-cardless-wave` / 月 ch7 19-3（first_tick 165475）
- 証拠: `/home/hatch/work/evidence-5961/month_audit-5961.jsonl`（本番 `hanjuku_month_audit.jsonl` からの監査レコード1件。読み取りのみ）
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。GitHub 操作・git 書き込みはせず、issue 本文（webfetch による閲覧）・証拠 JSONL・現行コードを根拠に検証した。

## 結論: **(d) 判定不能**

監査チェーン自体（検出・閾値・起票・signals・counts・fingerprint/incident_id の式）はコードと記録の双方で仕様どおりと確認できた。しかし「読めない画面」の**画面の種類は未特定のまま**であり、それを後から特定するための診断フレーム30枚（`hanjuku_month_audit_frames/39d5fe21f25b7ff9ebcf`）は本番 VM に残っていない（証拠ファイル内の記録どおりディレクトリ不在）。したがって、(a) 実欠陥（画面分類の失敗・判断不能による停滞など）とも (b) 設計どおり（真に読めない画面への既定A送り）とも (c) 誤検知とも、直接証拠では確定できない。オーナー指示（2026-11-30）に従い、推測で (a)/(b)/(c) へ寄せず (d) とする。

## レコード ↔ issue 本文の照合

issue 本文に埋め込まれた pretty JSON と証拠 JSONL（1行目、compact）を突き合わせた。一致を確認した項目:

| 項目 | 証拠 JSONL / issue JSON | 一致 |
|---|---|---|
| fingerprint | `034197526b41dc2c` | ✓ |
| incident_id | `39d5fe21f25b7ff9ebcf` | ✓ |
| kind / event / signature | `blind_a_streak` | ✓ |
| chapter / month | `7` / `"19-3"` | ✓ |
| battle_event | a_presses 20, streak_seconds 42.6, phase `boss_window`, last_phase `concert`, screen_kind `text`, step `boss_window`, at/created_at `1796002177.3525875`, resources/general/enemy 等すべて null/空 | ✓ |
| confidence / confidence_reasons | `high` / `[]` | ✓ |
| month_summary | observations 806, duration_s 1515.37…, max_gap_s 7.796…, first_tick 165475, last_tick 166280, started_clean true, closed_at=created_at | ✓ |
| signals | `["blind_a_streak","monthly_scan_hold"]` | ✓ |
| decisions.counts / total | 4種6件（battle_enemy_transform_observed 1, camp_recall_scene_covered 1, monster_menu_choice 2, situation_held 2）/ total 6 | ✓ |
| decisions.before | 6行。issue の「直前の決定」表は定常保留を省略した4行表示で、JSON の6行と整合 | ✓ |
| battles.decisions | 3 | ✓ |
| sorties | confirmed 1 / departures 0 / launch_events 0 / order_start 0 / order_launched 0 | ✓ |
| evidence.identity | runtime_id `g1373-b4c4126f`, generation 1373, bot_version `hanjuku-chart-v1661-corridor-cardless-wave` | ✓ |
| evidence.diag_frames | count 30, dir `hanjuku_month_audit_frames/39d5fe21f25b7ff9ebcf` | ✓ |

注: 証拠 JSONL の1行目は約9.2KBの1行で、読み取りツールの行長上限により先頭約2,000文字までしか直接確認できなかった。上記の照合は、可視部分の全フィールド一致＋ issue 埋め込み JSON（同一レコードの pretty 表現）との項目単位照合＋ grep による15箇所のキー文字列存在確認に基づく。行末側の未可視部分については、issue 本文の pretty JSON が同じ builder 出力であることと、可視フィールドの完全一致から同一レコードと判断した（完全なバイト一致の検証は未実施）。

## builder 経路の確認（generic 経路。blind_a_streak 専用 builder は存在しない）

- `_track_blind_a()`（`src/docich/hanjuku/month_audit.py` L2146-2231）が streak を追跡し、閾値到達時に event を組み立てて `_build_battle_resource_incident()`（L1709-1829、generic builder）へ渡す。`blind_a_streak` 専用の builder は無い。
- phase の扱い: `after['screen_kind']` が `unknown`/`text` かつ `state['boss_entry_eggs']` が有効なら、実 phase に関わらず `phase='boss_window'` として数える（L2161-2163）。`last_phase` には override 前の実 phase が入る。本件は `last_phase='concert'`、すなわち**観測時点の実 phase は `concert`**（`BLIND_A_SAFE_PHASES` 所属、L72-74）だったが、boss 窓 override により `boss_window` として計上された。これは g1373 ブカティーニ対策として文書化された意図的仕様（L78-84、`docs/operations/hanjuku-month-audit.md` L221-226）。
- 閾値: `BLIND_A_BOSS_THRESHOLD=20`（L84）。`streak['n'] < threshold` で return するため n=20 で filed。本件 `a_presses=20` は閾値ちょうどで整合。
- 「Aは止めない」: unknown/text 画面では入力を変えず検出と診断のみ行うと明記（docs L227-228）。A連打自体は設計どおりのフォールバック。
- reviewed decision による streak リセット（L2176-2180, `BLIND_A_REVIEWED_DECISIONS` L2129-2138）: `situation_held` / `camp_recall_scene_covered` は reviewed 集合に含まれないため streak を切らない。`monster_menu_choice` は含まれるが、それらの決定行は streak 期間より前（at 1796002089/1796002112、streak は約1796002135以降）であり、reset 条件には該当しない。

## ハッシュ再計算

### builder から読んだ式（推測ではなくコード確認済み）

- `_fingerprint()`（L4116-4118）: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`
- `_build_battle_resource_incident()`（L1805-1813）: `resources` に `egg` が無いため `fingerprint_signals=[event['kind']]` のみ。**record の `signals` フィールド（`monthly_scan_hold` を含む）は fingerprint の入力ではない**点に注意。fingerprint の raw は `7|blind_a_streak|blind_a_streak`。
- incident_id（L1800-1803）: `sha256(f"{runtime_id}|{generation}|{kind}|{','.join(resources)}|{general}|{step}|{int(now)}")[:20]`。本件の構成値: `g1373-b4c4126f|1373|blind_a_streak||None|boss_window|1796002177`（`general=None`→`"None"`、`resources=[]`→空、`int(1796002177.3525875)=1796002177`）。

### 再計算の試行と結果: **未実施（実行拒否）**

本環境では `python3` / `sha256sum` / `openssl` / `node` / `perl` / `awk` / `printf` / `bash script` / 対話 bash のいずれも exec が拒否された。`echo`・`ls`・`cat`・`head`・`wc` 等の読み取り系のみ実行可能で、関数定義・`.` source・複数文も拒否されたため、pure bash SHA-256（`sha256()` を実装した `.verify-5961-sha256.sh` を worktree に残置。既知答え `abc`→`ba7816bf…` 検証用）も実行できなかった。VERIFY-5737 と同じ環境制約。

| 対象 | builder 式からの raw 入力 | 期待値（issue/record） | 再計算 |
|---|---|---|---|
| fingerprint | `7\|blind_a_streak\|blind_a_streak` | `034197526b41dc2c` | 未実施（実行拒否） |
| incident_id | `g1373-b4c4126f\|1373\|blind_a_streak\|\|None\|boss_window\|1796002177` | `39d5fe21f25b7ff9ebcf` | 未実施（実行拒否） |

式と入力値は上記のとおり特定済みであり、外部環境での照合が可能。fingerprint/incident_id が issue・証拠・コードの3者で文字列一致していること自体は直接観測済み。

## counts / signals / decisions.before の内訳照合（#5949 の教訓）

- `order_start=0` / `order_launched=0` は `_read_decisions(now-120, now)` の直近120秒窓の decision 行カウント（`_decision_counts`）。read-only roster probe が混入しうる `order_start` は**そもそも0件**であり、probe 混入の切り分けは不要。
- `sorties.confirmed=1` は `context.month_sorties.launches`（当月の累積 launch 数）であり、窓内の order ではない。world.launched_orders には A:8193d1b5 のボス攻撃4件（アテナ/バーミセリ/キール/ラビオリ）と move/retake が見えるが、これらは context の累積情報。
- `battles.decisions=3` = counts の `battle_*` + `monster_menu_choice` の合計（battle_enemy_transform_observed 1 + monster_menu_choice 2）でコード（L1718-1719）と一致。
- `signals=["blind_a_streak","monthly_scan_hold"]`: `monthly_scan_hold` は `_signals()`（L4005-4010）で `flow.post_month_status` が存在し `month_done` が無い場合に付く。本件 flow.post_month_status は `stage=wait_recall, phase_reads=152` であり整合。`camp_recall_scene_covered` は camp カウント1（<10）で `camp_recall_loop` にはならず、`situation_held` 2件は unread 閾値30未満で `unread_hold` にもならない。残りの signals 候補（no_orders 等）は orders dict が非空かつ pending 混在のため不成立。signals の構成はコードと完全一致。
- `decisions.before` 6行の内容: monster_menu_choice×2（ランパイアへの実効ダメージ比較で「ウイング」選択）、battle_enemy_transform_observed×1（敵の卵変身で開幕卵温存判断を無効化）、situation_held×2（screen_kind `unknown`、読めない画面で保留）、camp_recall_scene_covered×1（screen_kind `text`、送信済み帰還ピッカーが月初場面に覆われ未確認のまま場面を進行）。streak 直前の画面が一貫して unreadable/text 系であったことと整合。

## 観測不能事項（推測で補わない）

- **画面の種類**: 診断フレーム30枚は本番 VM に残っていない（証拠ファイル記載の `ls` エラーとタスク指示の双方で不在確認済み）。フレームが無いため画面を特定できず、画面分類の失敗（実欠陥）か真に読めない画面（設計どおり）かを区別する直接証拠が無い。
- **卵判断のその後**: `boss_entry_eggs` 窓（`BOSS_ENTRY_EGG_WINDOW_SECONDS=600`、L67）は active だったが、卵使用決定がその後出たか、600秒 timeout で `boss_entry_eggs_unused` として別途起票されたかは不明。本番 `hanjuku_decisions.jsonl` はローテーション済みで当月の決定行全体は live に残らず、decisions.before の6行が唯一の決定行証拠。
- **streak 期間中の実 phase の内訳**: `last_phase='concert'` は起票時点の実 phase のみを示す。streak 42.6秒間の各観測の実 phase は boss_window override により記録に残っていない（ブカティーニ型の phase flicker があったかは不明）。
- **A連打の実害**: month_summary は closed_at=created_at で月は正常終了扱い、max_gap_s 7.8秒で観測は連続。A連打が進行を遅らせたか・失われた機会があったかは観測不能。
- **ハッシュの数値再計算**: 上記のとおり実行環境の制約で未実施。

## 参照コード

- `src/docich/hanjuku/month_audit.py`
  - `_track_blind_a` L2146-2231（streak 追跡・boss_window override・event 組立・cooldown `BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS=900` L62）
  - `BLIND_A_SAFE_PHASES` L72-74 / `BLIND_A_BOSS_WINDOW`・`BLIND_A_BOSS_THRESHOLD=20` L83-84 / `BLIND_A_GAP_SECONDS=30` L85 / `BLIND_A_REVIEWED_DECISIONS` L2129-2138
  - `_build_battle_resource_incident` L1709-1829（generic builder。incident_id raw L1800-1803、fingerprint_signals L1805-1813、decisions/battles/sorties 組立 L1769-1788、diag frame 保存呼出 L1816-1828）
  - `_track_boss_entry_eggs` L1943-2028 / `_boss_entry_eggs` L1860-1882 / `BOSS_ENTRY_EGG_WINDOW_SECONDS=600` L67
  - `_fingerprint` L4116-4118 / `_incident_id` L4111-4113 / `_signals` L3988-4027
  - `docs/operations/hanjuku-month-audit.md` L203-239（blind_a_streak の仕様、「Aは止めない」、診断フレーム）
- 検証用スクリプト: `.verify-5961-sha256.sh`（pure bash SHA-256 実装。実行は環境に拒否されたため未検証のまま残置）

## 経緯・残件

- issue #5961 は auto-generated（auto_file: true）で、監査の検出契約どおり起票された。診断フレームが VM ランタイムのローテーション等で失われたため、起票の本来目的（画面種類の事後特定）が果たせない状態。
- 判定不能の解消には、同型（boss_window + text/unknown + A連打）の再発時に診断フレームが残っていること、または画面分類器の当該画面に対する直接観測が必要。フレーム保存先 `hanjuku_month_audit_frames/<incident_id>` の保持期間・ローテーション方針の確認は follow-up 候補（本検証の範囲外）。
- Slack 投稿・git 操作・handoff 更新は行っていない（handoff 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読・未更新）。
