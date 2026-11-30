# VERIFY-5967 — docich#5967 read-only 検証記録

対象: 「[半熟英雄] 卵と切り札を残して敗北: ch8 カシュー」(OPEN)
ラン: g1373-b4c4126f / generation 1373 / hanjuku-chart-v1662-camp-receipt-loss
実施日: 2026-11-30 / read-only（実装・修正・投稿なし）

## 結論: (d) 判定不能

残証拠だけでは「実欠陥」か「設計どおり/検出限界」かを確定できない。理由は末尾の
「残証拠の限界」に記す。切り札側（フットバース）は #5165/#5158 で既知の
構造的検出限界（告知署名・卵落下署名が未校正）にそのまま該当し、卵側は
`egg_available_unused` / `egg_white_seen` の実測で「使える卵を残した」までは
言えるが、温存（`battle_egg_conserve`）等の設計経路を発火したかどうかを
判別する決定ログがローテート済みで残っていない。

## 1. fingerprint / occurrence（incident_id）の式と再計算

builder 呼び出し箇所: `_track_battle_resources` → `_build_battle_resource_incident`
（`src/docich/hanjuku_speedrun/hanjuku/month_audit.py` L1710-1830）。
`src/docich/hanjuku/month_audit.py` は同一ロジックの複写で、`_fingerprint` /
`_incident_id` の定義も一致（L4111-4118）。

### fingerprint

```python
def _fingerprint(chapter, kind, signals):
    raw = f"{chapter}|{kind}|{'+'.join(signals)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
```

本件は `resources` に `'egg'` を含むため（month_audit.py L1806-1812）、

- chapter = 8（`mem.get('chapter')`）
- kind = `battle_loss_with_resources`
- signals = `['battle_loss_with_resources', 'battle_loss_with_resources_with_egg']`

生値:

```
8|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg
```

期待値: `bb372790ef85e878`（issue 記載、16 hex = sha256[:16] と長さ一致）。

### occurrence（incident_id）

battle resource 系は `_incident_id` ではなく builder 内の inline 式
（month_audit.py L1801-1804）:

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

本件の生値（`now` は `created_at` と同一時刻なので `int(1796007517.2379851)`）:

```
{runtime_id}|1373|battle_loss_with_resources|egg,card|カシュー|A:046e819d:M77ee2a|1796007517
```

期待値: `061a3693bd26bd01fa13`（20 hex = sha256[:20] と長さ一致）。
`runtime_id` は監査レコードの `evidence.identity` に入るが、回収済み
`audit-5967.jsonl` の当該行は本検証環境のツール表示上限を超えており
末尾を直接読めなかったため、生値の完全な再構成は未実施。

### 再計算の実施状況（正直な記録）

本環境では shell 実行・外部 fetch が拒否され、sha256 ダイジェストの
再計算を実行できなかった。したがって「式と入力値がコードどおりであること」
「出力長（16/20 hex）が一致すること」までは検証済みだが、
**issue 記載の hex 値との一致そのものは未検証**である。
式は推測ではなく builder の実コードから確認した。

## 2. 監査チェーンの確認（audit-5967.jsonl 3行目 = 本件）

`decisions.before` の観測できた並びと、各 decision のコード上の意味:

| decision | コード上の意味 | 確認 |
|---|---|---|
| `situation_held` / `attack_observed` / `battle_start` / `castle_defender_seen` | 戦闘開始までの通常系列 | 妥当 |
| `battle_card_selected` | 切り札選択入力を予定。消費は未確定 | 妥当 |
| `battle_card_candidate` | 告知署名が未校正のため消費を確定せず画像収集（battle_menus.py L2424-2432、flow ごとに1回） | `confirmation: unclassified` を記録。issue の「告知未校正」と一致 |
| `battle_egg_drop_unconfirmed` | 卵落札選択後に敵HP低下を観測したが白兵ダメージと区別不可のため未確定（judgment/battle.py L1724-1760）。**消費確定には使わない**設計 | issue 記載どおり「卵落下署名未校正」 |
| `battle_card_unclassified` | 選択済みだが校正済み使用レシートなし → `cards_unclassified` へ追加、`card_consumption_complete=False`（judgment/battle.py L428-501） | 妥当 |
| `battle_card_effect_confirmed` | メニュー後の敵HP低下（`card_pending_confirm`）等で `cards_used` へ確定（flows/battle.py L734-749、battle_menus.py L2370-2403） | ミックミーが used 側へ移った経路と一致 |
| `battle_result` (loss) | `ally_hp=0, enemy_hp=40` → `battle_loss_with_resources` | 妥当 |

台帳値の整合:

- `cards_selected=[ミックミー,フットバース]` − `cards_used=[ミックミー]` →
  `cards_remaining=[フットバース]`（`_remaining_cards` の1対1消し込み、
  month_audit.py L1451-1461）。
- `cards_unclassified=[フットバース,ミックミー]` にミックミーが残るのは、
  `battle_card_effect_confirmed` が `cards_unclassified` から除去しない
  実装どおり（flows/battle.py L738-749）。重複計上ではなくコードどおりの状態。
- `cards_unconfirmed_egg_drop=[フットバース]` は `_egg_drop_cards` が
  `reference.CARDS[フットバース].egg_drop > 0` で付与（month_audit.py
  L1572-1586）。#5165 コメント「egg-drop カードは構造的に未確認」と一致。
- `cards_unconfirmed_only=True`: 残り {フットバース:1} が未確認証拠
  （egg_drop + unclassified）の最大件数で完全に被覆される
  （`_remaining_cards_are_unconfirmed` L1464-1479）。
- 卵: `egg_uses_source='ledger'` のため `_battle_resources` の ledger 分岐を通り、
  `egg_available_unused=True`（実測）なので `ledger_only=False`、`egg=1`。
  `egg_uses=1`（監査の正規化値）、`egg_uses_ledger=4`（最終観測台帳値。
  #5542/#5551 で「戦闘時点の残数ではない」と明記済み）。`egg_selected=0`、
  `egg_summon_seen=False`、`egg_white_seen=True`、
  `egg_menu_unavailable_seen=False`、`egg_broken_known=False`、
  `egg_absent_known=False` — 全て battle_result の observed_metric 記録
  （flows/battle.py L2248-2284）と対応。
- confidence: `cards_unconfirmed_only=True` かつ `'egg' in resources` かつ
  `egg_proven`（`egg_available_unused` または `egg_white_seen`、両方 True）
  → `confidence='high'`、`confidence_reasons=['cards_unconfirmed_signature_card_only']`
  （month_audit.py L1743-1758）。レコードと完全一致。

1・2行目（ヘパイストス／ソーピニヨン、confidence medium /
`cards_unconfirmed_signature`）は `egg_available_unused`・`egg_white_seen`
ともに False で `egg_proven=False` → medium に落ちる経路であり、本件と別物。
混同なし。

## 3. #5165 との関係

本件のシグネチャ `cards_unconfirmed_signature_card_only` は、#5165/#5158 で
扱っている「告知署名・卵落下署名が未校正のため消費を確定できない」構造的
曖昧さと同一系統。具体的には:

- フットバースは卵落下札で、選択→敵HP低下（`battle_egg_drop_unconfirmed`）
  →告知未校正（`battle_card_unclassified`）まで観測されたが、消費を確定する
  校正済みレシートがない。使用済みでも未使用でも同じ証拠列になる。
- ミックミーは敵HP低下による `battle_card_effect_confirmed` で used 確定済み。
- したがって「切り札を残した」という主張のカード側は、残証拠からは
  実使用・実残存のどちらとも断定できない = 検出限界そのもの。

卵側はカード側と違い実測（白い「たまごをつかう」行をこの戦闘で観測、
`egg_selected=0`、召喚戦なし、メニュー使用不可の証拠なし）に基づく。
ただし「使える卵を見たのに使わなかった」ことが欠陥かどうかは、
`battle_egg_conserve`（白兵優位時の設計上の温存、battle_menus.py
L732-764）や、約53秒の戦闘時間内に卵メニューへ辿り着く前に終了した
可能性を排除できないと判断できない。

## 4. 残証拠の限界

- 本番 decisions ログはローテート済みで、当該戦闘の全決定行は残っていない。
  issue 本文の「直前の決定」表と audit 行の `decisions.before`（30件）のみが
  一次証拠。`decisions.before` の中盤（`castle_defender_seen` 以降〜
  `battle_card_selected` 以前）に卵関連 decision（`egg_choice_select` 等）や
  `battle_egg_conserve` があったかは、本検証で直接確認できなかった。
- `audit-5967.jsonl` 3行目は1行約16KBで、本環境のファイル表示上限により
  末尾（`month_summary`・`fingerprint`・`incident_id`・`evidence`）を
  直接読めなかった。上記の fingerprint/occurrence 検証は issue 記載値と
  コード式の照合に留まる。
- diag フレーム（`_preserve_diag_frames`）の有無・内容は未確認。
- 「初回観測で味方HP0」や「卵を1回使った」ことは、資源を使う機会の
  有無・使い切りの証拠にはしない（指示どおり）。

## 5. (a) 実欠陥だった場合の修正方向性（参考・未実施）

仮に卵未使用が欠陥と確定する場合の方向性:

- `egg_white_seen` 済みの戦闘で `egg_selected=0` のまま敗北した系列について、
  `battle_egg_conserve` の発火有無と温存条件（`_hold_melee_egg`、
  melee_balance 証拠）を decisions へ残し、温存と「未着手」を区別可能にする。
- 告知未校正カード（`cards_unclassified`）について、敵HP低下による
  `card_pending_confirm` がタイムアウト（12 tick）で破棄される経路
  （flows/battle.py L750-751）を、敗北時に unclassified 残存として
  監査へ確実に渡す（現状でも `cards_unclassified` に残るため機構はある）。
- フットバースの卵落下効果の校正済みレシート（実画面署名）を #5165 系の
  校正対象として扱い、`battle_egg_drop_unconfirmed` を確定へ昇格させる。

## 検証で使った一次資料

- `src/docich/hanjuku_speedrun/hanjuku/month_audit.py`（L1451-1559,
  L1611-1707, L1710-1830, L4111-4118）
- `src/docich/hanjuku_speedrun/hanjuku/judgment/battle.py`（L428-517,
  L1699-1760）
- `src/docich/hanjuku_speedrun/hanjuku/flows/battle.py`（L708-779,
  L1820-1869, L2235-2309）
- `src/docich/hanjuku_speedrun/hanjuku/flows/battle_menus.py`（L720-779,
  L2370-2433, L2436-2469）
- `hidden_files/evidence-5967/audit-5967.jsonl`（3行、3行目が本件）
- `src/docich/hanjuku/month_audit.py`（複写側、式の一致を確認）
