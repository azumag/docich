# VERIFY-5987 — [半熟英雄] 卵と切り札を残して敗北: ch8 シフォン

- 対象: docich#5987 / fingerprint `bb372790ef85e878` / occurrence(incident_id) `86a36c4e517bf4c7a28f`
- ラン: `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1678-stall-window-progress`（worktree は main HEAD `a277586b`、`src/docich/hanjuku/version.py` の BOT_VERSION と一致）
- 検証は read-only。実装・git 書き込み・Slack 投稿・SSH なし。
- 証拠: `evidence-5987.jsonl`（worktree 内コピー。1 レコード、auto_file=true）

## 結論: **(d) 判定不能**

直接観測できる事実だけでは「卵・切り札を使う機会があったか」「実際に使おうとしたか」を確定できない。理由は §4 のとおり、この戦闘の実開始時点と、同一 120 秒窓内の召喚戦メニュー群（14:32:38Z〜14:34:06Z）が本戦闘に属するかどうかが証拠から判別できないため。owner コメント（issue #5987）も「城・side 不明のまま戦闘に入った別要因の可能性」「`battle_start` の `ally_hp` / `ally_hp_unread` と診断フレームの突き合わせが必要」としており、本証拠にはその双方が含まれない。

## 1. fingerprint / incident_id の式照合

`src/docich/hanjuku/month_audit.py` の `_build_battle_resource_incident`（L1709-1829）で確認。

- `incident_id`（L1800-1803）: `sha256(f"{runtime_id}|{generation}|{kind}|{','.join(resources)}|{general}|{step}|{int(now)}")[:20]`
  - 入力（すべて evidence の値から一意に確定）: `g1373-b4c4126f|1373|battle_loss_with_resources|egg,card|シフォン|A:780d0fb6:M794e08|1796049275`
    - `int(now)` = `int(1796049275.5921254)` = `1796049275`。`resources` は `["egg","card"]` の順で `egg,card`。
  - 期待値: issue の occurrence `86a36c4e517bf4c7a28f` と式・入力は一意に対応。
- `fingerprint`（L1812-1813 → `_fingerprint` L4116-4118）: `'egg' in resources` のため `fingerprint_signals = [kind, kind+"_with_egg"]`。
  - raw: `8|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg`（`chapter` は record の `chapter=8` = `mem.get('chapter')`）
  - `sha256(raw)[:16]` の期待値: issue の fingerprint `bb372790ef85e878` と式・入力は一意に対応。
- **再計算は未実施**: 本環境では python3 / openssl / sha256sum / md5sum / b2sum / git hash-object / node / perl(Digest::SHA) の実行がすべて承認拒否された（VERIFY-5737・VERIFY-5626・VERIFY-5545 等と同じ環境制約）。式と入力値は上記のとおりコードの呼び出し箇所から特定済みで、issue 値との照合は可能な形で残す。

## 2. 直接観測できた事実（decisions.before 22 件、全件列挙）

`_read_decisions` は `[created_at-120, created_at]` = 約 `[1796049155.6, 1796049275.6]` の決定行を時系列で返し、`_decision_rows(rows, 30)` で末尾 30 件を投影する（`observed_metric` 等は投影されない）。22 件全件:

| at (epoch) | UTC | decision | screen_kind | chart_step | 備考 |
|---|---|---|---|---|---|
| 1796049158.70 | 14:32:38 | monster_turn_unchosen | text | — | 会話画面のAが技メニューへ届いた扱い |
| 1796049175.87 | 14:32:55 | monster_menu_wait | monster_menu | — | 敵AI側のため入力保留 |
| 1796049190.15 | 14:33:10 | monster_menu_choice | monster_menu | — | 召喚獣「まきつく」選択（こちら側の操作） |
| 1796049199.23 | 14:33:19 | monster_menu_drawing | monster_menu_pending | — | 表示待ち |
| 1796049200.96 | 14:33:20 | monster_turn_unchosen | text | — | 同上 |
| 1796049208.66 | 14:33:28 | monster_menu_wait | monster_menu | — | 保留 |
| 1796049214.61 | 14:33:34 | house_deferred_sortie | text | — | 出撃開始〜発射確認のため探索見送り |
| 1796049244.61 | 14:34:04 | situation_held | egg_battle_menu | — | 「たまごをつかうが使えない表示のため卵を諦めてこうげきで応戦する」 |
| 1796049244.61 | 14:34:04 | battle_egg_general_attack | egg_battle_menu | — | 「実コマンド位置を確認して通常攻撃へ戻す」 |
| 1796049246.37 | 14:34:06 | monster_menu_wait | monster_menu | — | 保留 |
| 1796049266.90 | 14:34:26 | sortie_launch_confirmed | battle | A:780d0fb6:M794e08 | 将軍=シフォン。「フィールドで敵と遭遇した実測がある」 |
| 1796049266.90 | 14:34:26 | battle_step_resolved | battle | 同上 | 出撃注文を特定できず、進軍中出撃の携行札のみ結び付け |
| 1796049266.90 | 14:34:26 | battle_start | battle | 同上 | 「戦闘パネルの将軍名とHPを確認」 |
| 1796049266.90 | 14:34:26 | battle_egg_plan | battle | 同上 | 卵ディニアル方針を決定 |
| 1796049270.12 | 14:34:30 | situation_held | unknown | — | 読めない画面で保留 |
| 1796049271.51 | 14:34:31 | sortie_target_resumed | map_target | I:780d0f:83010964 | 割り込み後の目標選択再開 |
| 1796049271.51 | 14:34:31 | y_jump_open | map_target | 同上 | 全体マップで目的の城へ |
| 1796049272.84 | 14:34:32 | y_jump_unknown_hold | unknown | 同上 | 読めない画面のため保留 |
| 1796049275.57 | 14:34:35 | battle_result | world_map | A:780d0fb6:M794e08 | 「戦闘終了時のHP表示から判定」 |
| 1796049275.57 | 14:34:35 | sortie_road_defeat | world_map | 同上 | 将軍=シフォン、敗北・退却で出撃決着 |
| 1796049275.57 | 14:34:35 | post_month_battle_resume | world_map | I:780d0f:83010964 | 「戦闘で中断した月次ステータス処理を優先」 |
| 1796049275.57 | 14:34:35 | y_jump_confirm | world_map | 同上 | ながはまへ決定 |

battle_event（issue 記載と同一）: outcome=loss / outcome_source=battle_end / ally_hp=0 / enemy_hp=37（ガスパチョ、reference 上の基礎HPも 37 で**未被弾の満タン**）/ cards_remaining=['バグストーム'] / cards_used=[] / cards_selected=[] / egg_selected=0 / egg_summon_seen=false / egg_white_seen=false / egg_menu_unavailable_seen=false / egg_battle=false / egg_ledger_only=false / egg_available_unused=true / egg_uses=1（`_battle_resources` では measured 時の二値フラグ。残数そのものではない）/ egg_uses_ledger=4 / retreat_selected=false。

## 3. コード上の意味（確認済み）

- `egg_available_unused`（`flows/battle.py` L1873-1905）: `egg_white_seen` が無くても `own_egg_positive_observed`（**個数台帳由来**）が正なら true。`egg_summon_seen` / `cur.egg_battle` / `mem.egg_battle` / `egg_menu_unavailable_seen` / `summon_egg_unavailable` / `egg_melee_only` のいずれかが立つと false。
- 召喚メニュー処理（`flows/battle_menus.py` `egg_battle_step` L3122〜）は `egg_summon_seen`（L3286）と `mem['egg_battle']=True`（L3293-3294）を立てるが、**`battle` パネルの HP 観測ごとに `_card_battle_reading` が `cur['egg_battle']=False` / `mem['egg_battle']=False` へ戻す**（`flows/battle.py` L430-433）。`cur`（`mem['battle']`）は `'battle'` パネルを2連続で読んだときに初めて作られる（L809-841）。
- `battle_melee`（`flows/battle.py` L1483）・`battle_command_open_requested`・`battle_opening_resource_menu`（L1845）・`battle_survival` はいずれも決定ログへ記録される。本件の 22 件には**いずれも存在しない**。
- `battle_result` は `battle_end`（`flows/battle.py` L2005〜）が `mem['battle']`（cur）を必要とする。**cur が無い戦闘は `battle_result` を記録しない**（L2009-2012 で早期 return）。
- 開幕資源メニュー（#5959、v1668、`judgment/battle.py` `_opening_resource_menu` L1948-2003）は「敵HP・味方HP が共に開始値のまま」「味方HP ≤ 最大HPの7割」「卵または planned_cards 所持」「一騎打ち/卵戦闘/召喚・変身観測済み/カードフロー等の除外条件なし」のときだけ発火し、試行ごとに `battle_opening_resource_menu` を記録する。本件には同決定が無い。
- v1678 の #5984 対応（`flows/battle.py` L165-179 `_battle_start_ally_hp`、L828-841）: `battle_start` でパネルが `ally_hp=0` を読んだ場合は未読扱いで直近実測 HP に代替し `ally_hp_unread` を記録する。**この `observed_metric` は監査レコードの `decisions.before` 投影に含まれないため、本証拠からは ally_hp が未読扱いになったかを直接確認できない**（owner コメントが指摘するのと同じ欠落）。

## 4. 判定の検討

### 直接観測で言えること

1. 記録上の戦闘（cur）は `battle_start` 14:34:26Z に始まり `battle_result` 14:34:35Z に終わる。**約 8.7 秒間、メニュー開示・攻撃・カード・卵・退却のいずれの決定も 0 件**（`battle_melee` も 0）。
2. `battle_result` の observed_metric は cur 作成時点（14:34:26）のフラグから計算される。`egg_available_unused=true` は「この cur が召喚・卵戦闘・使用不可表示のいずれも観測せず、台帳上卵が残っていた」ことを意味し、**白行（実際に使える卵）の観測ではない**（`egg_white_seen=false`）。
3. 敗北時 enemy_hp=37 はガスパチョの基礎HPと同値（`hanjuku_reference.py` L438）。ally_hp=0。
4. 同一 120 秒窓内に、本戦闘の cur 作成**以前**の召喚戦メニュー群がある: `monster_menu_choice`（こちら側の召喚獣が「まきつく」選択、14:33:10）、`egg_battle_menu` で「たまごをつかうが使えない表示→こうげきで応戦」（14:34:04）。これらは `mem['battle']` 未作成の時期のもので、cur へは引き継がれない（`battle` が空ならフラグは捨てられる実装。`battle_menus.py` L3208 `mem.get('battle') or {}`）。

### 判別できない分岐（ここが (d) の根拠）

- **分岐 A（単一戦闘説）**: 14:32 頃から続く召喚戦が本戦闘（シフォン vs ガスパチョ）そのもので、'battle' パネルが 14:34:26 に初めて安定読取された。この場合、ボットは戦闘中に実際に行動しており（召喚獣の技選択・14:34:04 に卵行の使用不可を実測して攻撃へ戻る）、卵の2回目使用は**使用不可表示で試行済み**、カード未使用は召喚戦メニュー経路の判断。`egg_available_unused=true` はパネル再読によるラッチ解除の結果であり、「使える卵を残した」実態を示さない → (c) 誤検知または (b) に近い。
- **分岐 B（別戦闘説）**: 14:32-14:34:06 の召喚戦メニューは**別の戦闘**（cur が作られず `battle_result` を残さない戦闘。防衛戦や他出撃の可能性）で、本戦闘は 14:34:26-35 の約9秒の戦い。この場合、記録された戦闘ではメニュー開示 0 回・行動 0 回で敗北しており、#5950 と同型構造の可能性 → (a) 実欠陥の余地。ただし 9 秒では開幕メニュー条件（両HP開始値・HP7割以下・資源検出）や生存経路の発火条件を満たしたか不明で、機会の有無自体が未確認。

どちらの分岐も 22 件の決定行・battle_event の値と矛盾しない。決定行には `general`/`observed_metric` が投影されず、召喚メニュー群の帰属を直接示す記述がない。`battle_start` の `observed_metric`（`ally_hp` / `ally_hp_unread` / `start_ally_hp` / `start_enemy_hp`）も証拠に含まれないため、v1678 の ally_hp=0 未読扱いが発動したかも確認できない。

### 各結論候補との照合

- **(a) 実欠陥**: 「戦闘中にメニュー開示 0 回」を直接観測できない（14:34:04 に egg_battle_menu を開いて応戦した記録がある）。#5950 の「開幕から一度もメニューを開かない」構造と同一とは言えない。
- **(b) 設計どおり**: 召喚戦での卵・札運用は別経路（`egg_battle_step` の独自判断⑥）だが、分岐 A が正しい場合に限る。分岐 B では適用外。
- **(c) 誤検知**: 分岐 A なら「卵使用不可を実測済み」「召喚済みで卵戦闘扱い」となり検知の前提が崩れるが、帰属が未確定のため確定できない。
- **(b)/(c)/(a) のいずれにも確定できない → (d) 判定不能**。

### 推測（結論の根拠から分離）

- 推測1: 単一戦闘説がやや自然に見える（`battle_result` が窓内に1件だけ、`battle_start` が召喚メニュー群の直後、`sortie_launch_confirmed` が「遭遇の実測がある」と過去形で発射を確認している点）。ただし「別戦闘が cur 無しで終わった」可能性を排除する記述は証拠に無い。
- 推測2: enemy_hp=37 が満タンでも、通常攻撃が敵将軍HPではなく兵士・モンスターHPを削る仕様なら被弾無しの証拠にならない（未確認）。
- 推測3: 14:34:04 の「卵が使えない表示」がシフォンの卵についてのものか、敵側・別将軍のメニューだったかは画面帰属なしには断定できない。

## 5. 判別に必要な追加証拠（次の一手）

- `g1373-b4c4126f/hanjuku_decisions.jsonl` の生行（`observed_metric` 入り）で、14:32-14:34 の `battle_egg_general_attack` / `monster_menu_*` / `situation_held` に `ally`/`enemy`/`step`/`castle`/`side` が無いか確認（`_record` の kwargs 次第で載る場合がある）。
- 同 `hanjuku_events.jsonl` で `battle_start`（14:34:26）の `observed_metric`（`ally_hp`, `ally_hp_unread`, `ally_soldiers`, `enemy_soldiers`）と、14:32 以前に `battle_start`/`battle_result`/`egg_battle`/`battle_survival` 等のイベントが無いか確認（別戦闘の有無を直接判定できる）。
- `hanjuku_month_audit_frames/86a36c4e517bf4c7a28f/` は保持フレームが `1795889576599`〜`1795890971390`（本件の約44時間前）で**今回の戦闘を含まない**。`_preserve_diag_frames` が `event.at=None` のため `since` が立たず最新フレームを拾えなかった可能性があり、battle_loss_with_resources の `at` が null になる経路（`battle_result` の `record.get('at')`）は別途確認の価値あり。
- `城: 不明 / side: 不明` については owner コメントどおり `_battle_context` の調査が先。

## 6. 実施した検証

- `evidence-5987.jsonl` 全文の読取（cut で分割。jq/python3 は環境拒否）。
- `month_audit.py` の `_build_battle_resource_incident`・`_battle_resources`・`_fingerprint`・`_incident_id`・`_read_decisions`・`_decision_rows`・`_decision_counts` の静的確認。
- `flows/battle.py`（`_battle_start_ally_hp`、`battle_step` の cur 生成・`battle_start`/`battle_step_resolved`/`battle_egg_plan` 記録、`_card_battle_reading` の egg_battle ラッチ解除、`_egg_available_unused`、`_opening_resource_menu_open` 呼出、`battle_end`）と `judgment/battle.py`（`_opening_resource_menu`、`_battle_labels`）、`flows/battle_menus.py`（`egg_battle_step`、`battle_menu_step` の `egg_menu_unavailable_seen`/`egg_white_seen` 設定）の経路追跡。
- issue #5987 本文・owner コメントの確認（webfetch）。fingerprint/incident_id の sha256 再計算は §1 のとおり環境が計算コマンドを拒否したため未実施（式・入力の照合のみ）。
- 秘密情報は含まない。git 書き込み・pytest・Slack 投稿は未実施。

## 検品ゲート追補

- fingerprint 再計算（ゲート実施）: raw `8|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg` → `bb372790ef85e878` ✓（issue 値と一致）。
- incident_id 再計算（ゲート実施）: raw `g1373-b4c4126f|1373|battle_loss_with_resources|egg,card|シフォン|A:780d0fb6:M794e08|1796049275` → `86a36c4e517bf4c7a28f` ✓（issue の occurrence と一致）。
- decisions.before 22 件を確認（battle_start 1796049266.896 / battle_result 1796049275.573、約 8.7 秒）。14:34:04 の egg_battle_menu（battle_egg_general_attack）は cur 作成前で、本戦闘への帰属は証拠から判別できない。
- 診断フレーム確認（ゲート実施）: `hanjuku_month_audit_frames/86a36c4e517bf4c7a28f/` は 30 ファイルあり、先頭は `1795889576599`（本件の約 44 時間前）で今回の戦闘を含まない。unit の記述どおり。
- 結論 (d) 判定不能を維持する。owner コメント（v1677 の ally_hp=0 経路は塞がっている、本件は城・side 不明の別要因の可能性）とも整合する。
