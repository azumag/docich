# VERIFY-5983 — docich#5983 read-only 検証記録

対象: 「[半熟英雄] 卵を残して敗北: ch8 カシュー」(OPEN)
判定: `battle_loss_with_resources`（confidence: high、
fingerprint `bb372790ef85e878` / occurrence `d8f45bdf8b9dd8ab578b` /
key `bb372790ef85e878/21-3/184146`）
ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1676-agent-hot-reload`
月: ch8 21-3（観測 829回 / 1562.2秒 / max gap 8.3秒）
戦闘: カシュー vs グレナデン / 城 ひめじ / side attack / HP ally 0 / enemy 81
卵残数 1 / 切り札 選択[] 使用[] 残り[] / pending None
卵の証拠: 台帳のみ True (egg_ledger_only) / 台帳値 4 (egg_uses_ledger) /
選択 0 (egg_selected) / この戦闘の召喚 False (egg_summon_seen)
実施日: 2026-11-30 / read-only（実装・修正・投稿なし）
検証版: 本 checkout の `version.py` = `hanjuku-chart-v1676-agent-hot-reload`
で、issue 記載の観測版と一致。読んだコードは当該ランが実行した版そのもの。

## 結論: **(d) 判定不能**

「卵を使わずに敗北した」ことは実測で確認できる（`egg_selected=0`、
`egg_summon_seen=False`）。しかし issue の主張「使える卵を残して敗北」の
核心――この戦闘時点で使える卵が実在したか、使う機会と理由があったか――は、
本検証環境で参照できる証拠からは**どちらにも確定できない**。

- 「卵が残っていた」の根拠は `egg_uses` 台帳の最終観測値 4 のみで、
  監査自身が `egg_ledger_only=True`（台帳のみの証拠）と標識している。
  台帳値は戦闘時点の残数ではない（#5542/#5551 の明示的設計、
  flows/battle.py:2253-2258）。
- 「使える卵があった」実測（`egg_white_seen` / `egg_available_unused`）も、
  「卵が使えない」実測（`egg_menu_unavailable_seen` / `egg_broken_known` /
  `egg_absent_known`）も、issue が投影する証拠欄には無い。
  `egg_ledger_only=True` が成立するには `unavailable_proven=False` が必要で、
  整合する最も単純な読みは「この戦闘で卵行を確定的に測る通常メニューが
  一度もパースされなかった」ことである（§3）。ただしこれはコードからの
  演繹であり、決定ログ未確認のため断定はしない。
- 使用機会の有無（`battle_survival` / `battle_command_open_requested` /
  `battle_opening_resource_menu` / `battle_survival_unavailable` /
  `battle_egg_conserve` 等）は `decisions.before`（30件）にのみ残るが、
  本検証環境には監査レコード `hidden_files/evidence-5983/audit-5983.jsonl`
  が存在せず（§5）、実際の決定列を確認できなかった。

先行検証 #5967（同 signature・同ラン g1373・同将軍カシュー、(d) 判定不能）
とは証拠の形が異なる: #5967 は `egg_available_unused=True`・
`egg_white_seen=True` の**実測で「使える卵を見たのに使わなかった」**まで
言えた上で、温存設計経路の発火有無が観測不能だった。本件は卵の実測が
台帳値だけでより弱く、卵の可用性自体が未測定。結論の流用はせず、
(d) の根拠は「実欠陥とも誤検知とも確定できる証拠が無い」ことに置く。

---

## 1. fingerprint / incident_id の式照合

builder: `_track_battle_resources` → `_build_battle_resource_incident`
（`src/docich/hanjuku_speedrun/hanjuku/month_audit.py` L1833-1830 近辺、
実体は L1710-1830）。複写側 `src/docich/hanjuku/month_audit.py`
（L1800-1813, L4111-4118）と式は一致。

### fingerprint — **再計算済み・issue 記載値と一致**

```python
def _fingerprint(chapter, kind, signals):
    raw = f"{chapter}|{kind}|{'+'.join(signals)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
```

`resources` に `'egg'` が含まれるため（L1806-1811）、
`fingerprint_signals = ['battle_loss_with_resources',
'battle_loss_with_resources_with_egg']`。生値:

```
8|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg
```

`openssl dgst -sha256` で再計算した結果:

```
bb372790ef85e8788bb7eb9c44b83a03130e47f6d44dec04c75a9f7b28ee2d97
```

先頭16hex = `bb372790ef85e878` — **issue 記載値と完全一致**。
これは chapter=8（整数の `str(8)`）、kind、`'egg' in resources` の
3点を同時に裏付ける（切り札 resource が無いこととも整合:
選択/使用/残り/pending が全て空 → `resources=['egg']` のみ）。

### occurrence（incident_id）— 式は確認、再計算は不能

battle resource 系は `_incident_id` ではなく builder 内の inline 式
（L1801-1804）:

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

本件で確定/推定できる入力:

| 要素 | 値 | 根拠 |
|---|---|---|
| runtime_id | `g1373-b4c4126f`（推定） | ラン名が `RUNTIME_ID_PATTERN`（`^g([1-9][0-9]*)-([a-f0-9]{6,32})$`、naming.py:10）に合致し generation()=1373 と整合。identity.runtime_id がラン名と同一とは断定できない（監査レコードの `evidence.identity` 未取得） |
| generation | 1373 | issue 記載 |
| kind | `battle_loss_with_resources` | issue 記載 |
| resources | `egg` | 切り札3項目+pending が全て空 → `resources=['egg']`、join は `'egg'` |
| general | `カシュー` | issue 記載 |
| step | **不明** | `battle_result` の `chart_step`/`metric.step`。#5967 では `A:046e819d:M77ee2a` 形式。issue だけでは再構成不能 |
| now | **不明** | seal 時刻 `created_at` の `int(float(now))`。監査レコード未取得 |

20hex の出力長は `sha256(...)[:20]` と一致するが、`step` と `now` が
不明なため **再計算は実施できなかった**（推測で「一致」とは書かない）。
なお月次 dedup キー `key=bb372790ef85e878/21-3/184146` は
`_month_key_marker`（L4138-4146）の `key={fingerprint}/{month}/{first_tick}`
であり、month=`21-3`・first_tick=`184146`（tick カウンタ、時刻ではない）
と読むのがコードどおり。

## 2. 監査チェーンの確認

### decisions.before のコード上の意味

`_build_battle_resource_incident`（L1783-1789）:

- `decisions.total` = `_read_decisions(runtime, now-120, now, identity)` の
  行数。読むのは `hanjuku_decisions.previous.jsonl` と
  `hanjuku_decisions.jsonl` の末尾 `MAX_READ_BYTES` で、
  `event=='decision'`・`at ∈ [now-120, now]`・identity
  （runtime_id/generation/lease_id）一致の行のみ（L3851-3886）。
- `decisions.counts` = 窓内の全 decision 名の Counter（`_decision_counts`）。
- `decisions.before` = 窓内の**末尾30行**を
  `{at, decision, chart_step, screen_kind, general, source, target,
  purpose, reason}` に射影（`_decision_rows` L3960-3974）。
  `battle_result` 行が窓内にあれば末尾側に含まれる。
- `battles.decisions` = 窓内の `battle_*` 系 + `monster_menu_choice` の行数。

### confidence high の根拠

`_build_battle_resource_incident` L1743-1758: 既定 `'high'`。
`cards_unconfirmed_only` が真のときだけ medium 降格を検討するが、
`_remaining_cards_are_unconfirmed`（L1464-1479）は remaining が空なら
即 False（L1473-1474）。本件は切り札残りが空（`cards_remaining=[]`、
`card_pending=None`、`cards_left_unused` 相当の残存も無し）なので
`cards_unconfirmed_only=False` → **confidence='high' はコードどおり**。
ただしこの high は「卵資源が実測で残っていた」ことを意味しない:
egg が `egg_ledger_only` の台帳由来でも、カード未確認署名限界との
重なりが無ければ high のまま残る設計（#5542/F2 の medium 降格は
`cards_unconfirmed_only` との重なり時のみ）。

### 卵・切り札の使用機会を示す decision（コード上の意味）

| decision | 記録箇所 | 意味 |
|---|---|---|
| `battle_survival` | judgment/battle.py:2157 | `_survival_state` 初回。HP・兵士・戦闘力で不利/危険と判定され救済メニュー確認へ進んだ印。reason に判定根拠（`_unarmed_clash_risk`/`_unarmed_wall_risk`/`_summon_class_enemy`/`_combat_behind`/HP低下）を記録 |
| `battle_command_open_requested` | os_layer/commands.py:425 | 通常戦闘で救済メニューを開く B を**計画**した記録。送信・表示成功は未確認と明記 |
| `battle_opening_resource_menu` | flows/battle.py:1792 | #5959（owner 2026-11-30）: 開幕 HP≤最大7割・卵または切り札所持・無ダメージの完全パネルで、敵へダメージを与える前に実メニューで使用可否を確認する窓（`OPENING_RESOURCE_MENU_LIMIT=2` 回まで） |
| `battle_survival_select` | flows/battle_menus.py:883 | 救済メニューで卵/切り札等を選択した記録 |
| `battle_survival_unavailable` | flows/battle_menus.py:856 | 開いてパースできたメニューに使用可能な卵行が無かった記録（#5536 で「実メニューの卵行死亡の測定」として機能） |
| `battle_egg_conserve` | flows/battle_menus.py:745,760 | `_hold_melee_egg` により白兵優位と判断し卵を温存した記録（設計経路） |
| `battle_egg_white_available` | flows/battle_menus.py:1422 | 白い `たまごをつかう` 行を実測（`egg_white_seen` の元） |
| `egg_choice_select` | flows/battle_menus.py:2524,2540 | 召喚獣三択/スロットの選択（この戦闘では `egg_summon_seen=False` なので該当しないはず） |
| `battle_menu_close` / `battle_one_hit_menu_close` / `battle_menu_rescue_exhausted` 等 | flows/battle_menus.py 各所 | メニュー開閉・救済予算の消化 |

**本件の `decisions.before`（30件）の実際の並びは監査レコード不在のため
確認できなかった。** 上記は「どの decision があれば何が言えるか」の
コード上の対応表であり、実際にそれらが記録されたかは未確認。

### `egg_ledger_only=True` から演繹できること（コード照合）

`_battle_resources` L1488-1512 の ledger 分岐で
`ledger_only=True` になる条件を全て満たす必要がある:

1. `egg_uses_source == 'ledger'` — battle_result は常に `'ledger'`
   を刻む（flows/battle.py:2258）。
2. `unavailable_proven == False`。すなわち
   `egg_white_seen is True` か、
   `egg_menu_unavailable_seen`/`egg_broken_known`/`egg_absent_known` が
   全て False のどちらか。
3. `measured == False`（`egg_available_unused is not True`）。
4. `egg(=台帳値) > 0`（4 > 0 ✓）、`egg_selected == 0` ✓、
   `metric.egg_battle is not True`。

ここで `_egg_available_unused`（flows/battle.py:1820-1852）を追うと:
`egg_selected==0`・`egg_melee_only` 不可（`egg_melee_only` は召喚メニュー経路
:3264-3270 でのみ立ち、同時に `egg_summon_seen=True` になるため
`egg_summon_seen=False` と両立しない）・召喚系フラグ全て False
（`egg_battle` metric = `egg_summon_seen or cur.egg_battle or mem.egg_battle`
で、`ledger_only` 成立にはこれが not True 必須）を踏まえると、
`egg_white_seen=True` なら `egg_available_unused=True` → `measured=True`
→ `ledger_only=False` となり矛盾。**よって `egg_white_seen=False` が演繹できる。**

さらに `egg_available_unused` の最終行は
`own_egg_positive_observed`（= `_own_egg_positive`、台帳 uses>0 で真になりうる）
を返すが、これは `battle_menu_step`（screen.kind=='battle_menu'）内でのみ
更新される（flows/battle_menus.py:1460-1461）。`measured=False` が成立する
には、通常メニューが一度もパースされなかった（`own_egg_positive_observed`
未設定）か、パース時点で `_own_egg_positive` が偽（`egg_recheck` 中・
`egg_memory` の broken/present=False）だったかのどちらか。

一方 `unavailable_proven=False` と `egg_white_seen=False` の組合せは、
「通常メニューがパースされたが卵行の可否を確定できなかった」場合にも
起こりうる（scroll 所有の5項目リスト・stale actor・描画中ボックス等で
`_normal_menu_proves_egg_unavailable` が False を返す経路、
battle_menus.py:2448-2469）。したがって断定はできないが、**「卵行を
確定的に測った記録が無い」ことは `egg_ledger_only=True` の構成上ほぼ確実**
であり、「使える卵を見た」実測も「卵が使えない」実測も無い、が正確な
読み取りである。

## 3. owner 検証ルール（2026-11-30）との照合

- **「初回観測が味方 HP0」は「戦闘が HP0 で始まった」証拠にしない**:
  本検証は battle_result の `ally_hp=0` を敗北結果として扱うのみで、
  開始 HP の主張には使っていない。`start_ally_hp` の実値は未確認。
- **卵を1回使っただけでは「使い切った」と言わない**: 本件は卵未使用
  （`egg_selected=0`・召喚なし）なので該当しない。台帳 `egg_uses` が
  使用で減らない点は確認済み（書き込みは出撃画面・家・野営・回復の
  実測値のみ: prompts.py:923-937, house.py:840, camp_recheck.py:562,
  egg_recovery.py:74,328。選択・消費・破損による減算経路は無く、
  `_egg_quantities_unknown` は一括無効化のみ judgment/battle.py:3533-3545）。
- **結論は直接観測できた事実だけ**: 「卵未使用（実測）」「台帳値4
  （最終観測値・stale ありうる）」「卵行の確定的測定なし（演繹）」
  「切り札資源なし」までが直接言える範囲。「実欠陥」「誤検知」
  「設計どおり」のいずれにも必要な追加事実（実メニューの卵行状態、
  メニュー開放の試行と結果、温存経路の発火）が欠ける → **(d)**。
- **退却前に卵と切り札を使い切る方針**: 本件は敗北（loss）で退却選択は
  無関係。切り札は空。卵について「使い切るべきだったか」は機会の
  有無次第で未確定。

## 4. 状況証拠（結論ではなく仮説の材料として記録）

参照テーブルの静的値（`hanjuku_reference.py` GENERAL_STATS /
`hanjuku_egg_reference.py` GENERAL_HP・GENERAL_EGGS）:

- カシュー: HP 39 / 戦闘 1 / エッグ種 'イビル' / 思考 3、
  `GENERAL_EGGS=(True, 3)`（卵所持）。
- グレナデン: HP 81 / 戦闘 7 / エッグ '－'（卵なし）。
- battle_result の `enemy_hp=81` はグレナデンの HP 値と一致する。
  これが「現在HP=最大HP（=こちらのダメージ0）」を意味するなら戦闘は
  ごく短かった可能性があるが、パネルHPと char HP の同一性・
  測定時点は未確認であり、推測の域を出ない。

`_survival_needed`（judgment/battle.py:1813-1867）は、開始HPが敵開始HPを
下回り切り札予定が無い `behind_start`、または `_combat_behind` で
true になりうる。カシュー(39/1) vs グレナデン(81/7) の静的値だけなら
「救済メニューを開く設計上のトリガはあった可能性が高い」と言えるが、
`cur` の live 値（兵士数・戦闘値・start HP）が揃ったか、実際に
`battle_survival`/`battle_command_open_requested` が記録されたかは
`decisions.before` 未確認のため断定しない。`_opening_resource_menu`
（#5959）は開始 HP≤最大7割が条件で、満タン開始(39)なら不発。

## 5. 残証拠の限界

- **監査レコード不在**: 依頼文は `hidden_files/evidence-5983/audit-5983.jsonl`
  が「検証環境」に1行で回収済みとしているが、本 worktree
  （/home/hatch/work/docich-5983）配下および `/home/hatch/work/` 直下の
  `evidence-*` 群に `evidence-5983` / `audit-5983.jsonl` は存在しない
  （`find_file_by_name`・直接 read で確認）。`hidden_files/` ディレクトリ
  自体がこの checkout に無い。したがって `decisions.before`（30件）・
  `decisions.counts`・`battle_event` の全フラグ（`egg_white_seen`,
  `egg_available_unused`, `egg_menu_unavailable_seen`, `egg_broken_known`,
  `egg_absent_known`, `egg_battle`, `cards_left_unused`,
  `card_consumption_complete` 等）・`month_summary`・`evidence.diag_frames`
  の有無は**一切未確認**。issue が投影する4つの卵証拠欄と
  fingerprint/incident_id/key のみが一次情報。
- **環境制約**: `python3`・`sha256sum`・`gh`・git 書き込み系は拒否。
  `openssl dgst -sha256` は実行可で fingerprint の再計算に使用した。
  issue #5983 本文・VM の `hanjuku_decisions.jsonl` / フレーム画像は未取得。
- **incident_id 再計算不能**: `step`・`now` が監査レコード由来のため
  （§1）。
- 「卵を残した」の台帳根拠は g1373 の `mem['egg_uses']` が
  最終的に1将軍分しか保持しなかった既知の不安定さ（VERIFY-5967 §1、
  month_audit.py:1864-1866 コメント）と同じ構造であり、4 が
  カシューの当該時点の実残数とは限らない。

## 6. 判定を確定するために必要な残証拠

1. `audit-5983.jsonl` の当該行（`decisions.before` 30件、
   `battle_event` 全フラグ、`month_summary`、`evidence.diag_frames`）。
   特に `battle_survival` / `battle_command_open_requested` /
   `battle_opening_resource_menu` / `battle_survival_unavailable` /
   `battle_egg_conserve` / `battle_egg_white_available` /
   `battle_menu_close` の有無と順序。
2. 当該戦闘の `hanjuku_decisions.jsonl` 全行と直前180秒の diag フレーム
   （`_preserve_diag_frames` が `battle_loss_with_resources` に対し
   記録されるはず、month_audit.py:1817-1829）。
3. `battle_result` の `start_ally_hp`/`start_enemy_hp`・兵士数・
   `_melee_balance` 値（救済トリガが実際に成立したかの判定材料）。

## 検証で使った一次資料

- `src/docich/hanjuku_speedrun/hanjuku/month_audit.py`
  （L1440-1480, L1482-1569, L1611-1707, L1710-1830, L1833-1858,
  L3675-, L3851-3974, L3989-4118, L6150-6210, L6420-6483）
- `src/docich/hanjuku/month_audit.py`（複写側、式の一致を確認）
- `src/docich/hanjuku_speedrun/hanjuku/flows/battle.py`
  （L1820-1852, L1875-2004, L2235-2334）
- `src/docich/hanjuku_speedrun/hanjuku/flows/battle_menus.py`
  （L1330-1489, L2436-2555, L3240-3299）
- `src/docich/hanjuku_speedrun/hanjuku/judgment/battle.py`
  （L1813-2012, L2100-2219, L2560-2639, L3512-3653）
- `src/docich/hanjuku_speedrun/hanjuku/os_layer/commands.py`（L419-447）
- `src/docich/hanjuku_speedrun/hanjuku/flows/prompts.py`（L905-937）
- `src/docich/hanjuku_speedrun/hanjuku_reference.py`（L340-352, L423-509）
- `src/docich/hanjuku_speedrun/hanjuku_egg_reference.py`（L39-119, L174-249, L317-394）
- `src/docich/hanjuku_speedrun/hanjuku_egg_stock.py`、`src/docich/naming.py`
- `/home/hatch/work/docich-5967/VERIFY-5967.md`（先行検証・同 signature）
- `VERIFY-5536.md`（同 signature・stale 台帳系の先行結論 (c) の根拠構造）

---

## 検品ゲート追補（Muse、2026-11-30 21:3x JST）

unit は監査レコードへ到達できず `decisions.before` と occurrence の再計算を未実施としたが、検品ゲートが監査レコード（`/home/hatch/workspace/goals/slack-agent-council-orchestration/hidden_files/evidence-5983/audit-5983.jsonl`、1行）を直接確認し、以下を補完した。結論 (d) は変わらない。

### occurrence — 再計算済み・issue 記載値と一致

- raw: `g1373-b4c4126f|1373|battle_loss_with_resources|egg|カシュー|A:780d0fb6:M794e08|1796038841`
  （`step` は battle_event.step、`now` は `int(created_at)`。runtime_id/generation は `evidence.identity` から確認）
- sha256 先頭20hex = `d8f45bdf8b9dd8ab578b` — issue 記載値と完全一致。
- fingerprint もゲートで再計算し `bb372790ef85e878` と一致を確認済み（unit の再計算と同一）。

### decisions.before（30件）— ゲートで全行確認

- 当該戦闘（カシュー）の行は `attack_observed`（1796038813.49）→ `battle_start`（1796038827.88）→ `situation_held`（1796038832.89、読めない画面）→ `battle_result`（1796038840.80）の4行のみ。`battle_start` から結果まで約13秒、敵 HP は満タン（81）のまま。
- この戦闘ではメニュー開放の試行（`battle_command_open_requested` / `battle_survival` / `battle_opening_resource_menu` / `battle_survival_select` 等）が**一切記録されていない**。counts の `battle_survival:1` / `battle_command_open_requested:1` / `battle_survival_select:1` / `battle_egg_before_retreat:1` は before-30 の窓先頭（1796038779.63）より前の行で、別の交戦（先の battle_result 1796038783.06 を含む）のものであり、当該戦闘のものではない。
- なお `battle_event` の全フラグも確認済み：`egg_white_seen=False`、`egg_available_unused=False`、`egg_menu_unavailable_seen=False`、`egg_broken_known=False`、`egg_absent_known=False`、`egg_ledger_only=True`、`egg_uses_ledger=4`、`egg_uses=1`、`cards_selected=[]` / `cards_used=[]` / `cards_remaining=[]`。

### (d) が維持される理由

- 当該戦闘でメニュー試行がゼロだったことは直接証拠で確認できたが、卵の「使える」こと自体が未測定（台帳のみ・`egg_white_seen=False`）のため、(a) 実欠陥の要件（使える卵があった＋使う機会があった＋使わなかった）のうち「使える卵があった」が立たない。#5950 の (a) は出撃前に卵 uses=1・broken=false を実測していた事例であり、台帳のみの本件へは転用できない。推測で (a) へ寄せず (d) を維持する。
- unit の §5「監査レコード不在」は、依頼文の証拠パスが相対表記（`hidden_files/evidence-5983/...`）で絶対パスでなかったため unit が worktree 内を探したことによる。証拠自体は回収済みで、ゲートが上記のとおり確認した。
