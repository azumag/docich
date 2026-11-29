# VERIFY-5944 — [半熟英雄] 卵を残して敗北: ch7 ブリオッシュ

- 対象: azumag/docich#5944 / `battle_loss_with_resources` / confidence `high`
- fingerprint `e8b5ae1e37f69aad` / occurrence `fcf67df8e13d16f087bc` / key `e8b5ae1e37f69aad/18-2/157503`
- ラン `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1648-menu-and-egg-loss-review`
- ch7 月 18-2（観測487回 / 929.5秒）
- 監査上の戦闘: ブリオッシュ vs ミモザ / 城プルートー / side `attack` / loss / HP ally 0, enemy 66 / 卵残数1 / 切り札なし
- 検証範囲: read-only。この worktree 内のコードと `/home/hatch/work/evidence-5944/` の `month_audit.jsonl`・`decisions-5944.jsonl` の照合。本番 VM・診断フレーム・GitHub への接続、git 書き込み、コード変更はなし。
- `handoff.md`: shell 実行が拒否され `DOCICH_HANDOFF_PATH` の確認自体ができないため、正本は未読として扱う（AGENTS.md §1）。
- shell / Python 実行は拒否された。したがって sha256 の再計算は**未実施**で、算出式・入力・監査レコード内の出力値の静的照合まで行った。

## 結論: **(c) 誤検知 — 敗北したミモザ戦には卵を使う観測機会がなく、卵証拠は直前ヘルメス戦の実測と台帳値の流用である**

issue が指す敗北戦闘（ブリオッシュ vs ミモザ）では、最初に読めた戦闘パネルが既に **ally HP 0 / enemy HP 66 / ally soldiers 0 / enemy soldiers 6** だった。その後はマップへ戻り、`battle_menu`・`battle_survival`・`battle_egg_before_retreat`・`battle_command_open_requested`・卵選択のいずれもこの戦闘では記録されていない。したがって「ミモザ戦で使える卵を見送った」という判断機会は決定ログに存在しない。

卵の実測らしい証拠はあるが、帰属が違う。直前のフィールド遭遇戦（ブリオッシュ vs ヘルメス）では、通常メニュー由来の `egg_white_seen=True` が最終 `battle_result`（win）に残っている。しかしその戦闘は敵 HP 0 で勝っており、issue の敗北ではない。続く城プルートー戦では `egg_white_seen=False`、`egg_summon_seen=False`、`egg_selected=0`、`egg_menu_unavailable_seen=False` で、メニュー証拠は何もない。

`egg_available_unused=True` / `egg_ledger_only=False` の表面値だけで #5910 と区別することはできない。現行コードでは、召喚戦に入らず・白行も使用不能証拠もない場合、`_egg_available_unused` は `own_egg_positive_observed` を返す。これは戦闘パネルを読んだ時点で `_own_egg_positive` から立つ値であり、根拠は将軍ごとの卵回数台帳である。つまり本件の `egg_available_unused=True` は、ミモザ戦で白い卵行を実測した意味ではなく、**台帳正数をその戦闘で再評価した結果**にすぎない。`egg_ledger_only=False` は `egg_available_unused` を実測扱いする mechanical な結果であり、直接証拠の有無を示さない。

以上から、この occurrence が意味する「ミモザ戦で使用可能な卵を残して敗北した」は成立しない。誤検知として扱う。ただし、直前ヘルメス戦で卵使用が HP5 まで遅れ、メニュー開通前に戦闘が終わった点は別途の設計検討材料になりうる。それは本 occurrence のミモザ戦における卵不使用の実欠陥を直接証明するものではない。

---

## 1. fingerprint / occurrence / key の式照合

### fingerprint

現行 `src/docich/hanjuku/month_audit.py` L4086-L4088:

```python
def _fingerprint(chapter, kind, signals):
    raw = f"{chapter}|{kind}|{'+'.join(signals)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
```

battle resource incident では、卵を含むため L1789-L1797 が signals を

```python
['battle_loss_with_resources', 'battle_loss_with_resources_with_egg']
```

とする。したがって本件の raw は:

```text
7|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg
```

この入力から生成される先頭16hexが `e8b5ae1e37f69aad` であるはずの式であり、監査レコード内に `"fingerprint":"e8b5ae1e37f69aad"` が1件存在することを確認した。shell/Python 拒否のため sha256 の実再計算は未実施。

### occurrence（incident_id）

`_build_battle_resource_incident`（`month_audit.py` L1784-L1787）:

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

監査レコードと決定ログから再構成した入力:

```text
g1373-b4c4126f|1373|battle_loss_with_resources|egg|ブリオッシュ|I:7cc181:b4d0f22e|1795986607
```

根拠:

- `"runtime_id":"g1373-b4c4126f"` が監査レコード内に1件
- `"generation":1373` が1件
- `kind` / `resources` は `battle_loss_with_resources` / `['egg']`
- `general` は `record.get('general') or record.get('ally')` の経路で `ブリオッシュ`
- `step` は `chart_step` の `I:7cc181:b4d0f22e` で、監査レコード内にも `"step":"I:7cc181:b4d0f22e"` がある
- `created_at` は `1795986607.70389` で、builder は `int(float(now))` を使うので `1795986607`

出力値 `"incident_id":"fcf67df8e13d16f087bc"` が監査レコード内に1件存在することを確認した。sha256 の実再計算は未実施。

### month key

`_month_key` / `_month_key_marker`（`month_audit.py` L4091-L4115）は `fingerprint/month/first_tick` を使う。監査レコードには `"month":"18-2"` と `"first_tick":157503` が存在し、提示された key `e8b5ae1e37f69aad/18-2/157503` と一致する。`"month":"18-2"` の match が2件なのは、月本体と `month_summary` 内の重複投影と読める。

## 2. 決定ログの時系列

時刻は `1795986607.12086 = 2026-11-29 21:10:07.120 UTC` を基準に、決定ログの epoch 差分から対応付けた。

| 時刻 UTC | line / decision | 事実 |
|---|---|---|
| 21:08:36.524 | L758-L761 `battle_start` vs ヘルメス | **第1戦闘開始**。ブリオッシュ HP60 / ヘルメス HP63、兵士数は両方 null。チャート札 `バグストーム` を計画 |
| 21:08:39.876 | L763-L764 `battle_retreat_banned` | 「退却は一律禁止し、切り札・卵を使い切った後もそのまま戦い切る」。以後の退却不可は設計どおり |
| 21:08:43-21:08:59 | L766-L791 card selected / candidate / retry / unclassified | バグストーム選択。実使用告知は読めず、消費未確認のまま扱う |
| 21:09:14.965 | L792-L795 `battle_card_effect_confirmed` / `battle_melee` | メニューが閉じた後の敵HP低下（63→32）でカード使用を確定。ally HP30 / enemy HP32 で白兵へ |
| 21:09:16-21:09:21 | L796-L801 `battle_melee` | ally 30→25→15、enemy 32→26→14。卵激突判定なし |
| 21:09:24.085 | L802-L805 `battle_survival` / `battle_egg_before_retreat` / `battle_command_open_requested` | ally HP5 / enemy HP2。卵台帳1・未試行のため「退却より先に実メニューの召喚可否を確認」し、救済メニューを開く B を計画 |
| 21:09:27-21:09:30 | L806-L808 | 画面は `battle` のまま。メニュー表示は未確認 |
| 21:09:31.877 | L809-L810 `battle_command_open_wait` | screen_kind `text` / phase `dialogue`、ally HP1 / enemy HP0。「戦闘メニューの表示を短く再観測し、未確認の再BやAを送らない」。labels なし |
| 21:09:41.919 | L816-L817 `battle_result` vs ヘルメス | **第1戦闘は win**。ally HP1 / enemy HP0。`egg_white_seen=True`、`egg_available_unused=True`、`egg_summon_seen=False`、`egg_selected=0`。卵白行の実測はこの第1戦闘のメニューへ帰属する |
| 21:09:57.059 | L821-L823 `battle_start` vs ミモザ / `castle_defender_seen` | **第2戦闘（issue 対象）開始の最初の完全観測が既に ally HP0 / enemy HP66**、ally soldiers 0 / enemy soldiers 6。城プルートー、side は後の result で attack |
| 21:10:01.365 | L824 | screen_kind `map_target`。第2戦闘中の `battle_menu` / 救済決定はない |
| 21:10:07.120 | L825-L829 `battle_result` vs ミモザ | loss、ally HP0 / enemy HP66。`egg_uses=1`、`egg_uses_source='ledger'`、`egg_available_unused=True`、`egg_white_seen=False`、`egg_summon_seen=False`、`egg_selected=0` |

重要なのは、提示された `battle_survival → battle_egg_before_retreat → battle_command_open_requested/wait` の流れが **issue のミモザ戦ではなく、その前のヘルメス戦**に属することである。ミモザ戦の前には勝利済みの `battle_result`（win）が1件挟まっている。

## 3. 救済メニューに卵行があったか

### ミモザ戦

分からないどころか、メニューを開いた記録自体がない。ミモザ戦では次がすべて観測されない。

- `battle_menu` screen_kind
- `battle_survival`
- `battle_egg_before_retreat`
- `battle_command_open_requested` / `battle_command_open_wait`
- 卵行を含む labels
- `battle_survival_select` / 卵選択

また最初の完全パネルが既に ally HP0 なので、少なくとも bot の観測系では「HP>0 のうちに B を開く」入力機会が一度も現れていない。実ゲーム内に瞬間的な未観測窓があった可能性までは否定できないが、issue の証拠からは使用機会を構成できない。

### ヘルメス戦

第1戦闘の `battle_result` が `egg_white_seen=True` を持つので、どこかの通常戦闘メニューで白い `たまごをつかう` 行を parser が拾ったことは確実である。`battle_menus.py` L1427-L1435 は `_white_egg_available(screen)` が真なら `cur['egg_white_seen']=True` にし、L2458-L2467 は kind `battle_menu`・disabled でない・text に `たまごをつかう` を含むことを条件にする。

ただし決定ログには、この白行を直接示す labels の行が残っていない。診断フレームは本番 VM 上で直接読めないため、画像による labels 照合は未実施である。それでも `egg_white_seen=True` は少なくとも第1戦闘の使用可能性を示す機械証拠であり、これは #5910 との重要な違いである。反対に、このフラグが第2戦闘（ミモザ戦）では False であることも確実である。

### 卵を使えたのに使わなかったのか

- **ヘルメス戦では**: 使える卵行を少なくとも一度実測していた可能性が高く、HP5で使用確認へ進んだが、メニュー開通を確認する前に enemy HP0 で勝った。卵選択は0で、使用されなかった。ここには「使用確認が間に合わなかった」事実はあるが、この戦闘は敗北ではない。
- **ミモザ戦では**: 使える行があったか、選択可能な観測機会があったかの証拠がない。最初の観測で既に敗北状態であり、「使えたのに使わなかった」とは判定できない。寧ろ bot 観測上は使えなかった（機会が現れなかった）と読むべきである。

## 4. `egg_available_unused=True` / `egg_ledger_only=False` の正体

`flows/battle.py` L1794-L1826 の `_egg_available_unused` は、要点だけ抜き出すと次の順で判定する。

1. `egg_selected>0` なら white row がある場合だけ true
2. `egg_white_seen` があれば true
3. 使用不能証拠があれば false
4. 召喚戦に入っていれば false
5. それ以外なら `own_egg_positive_observed` を返す

ミモザ戦は 2・3・4 に該当しないため、最後の `own_egg_positive_observed` が効く。`own_egg_positive_observed` は `flows/battle.py` L912-L913 で戦闘パネル読込時に `_own_egg_positive(mem, cur)` から立つ。これは画面の白行ではなく、将軍ごとの卵回数台帳（ここではブリオッシュ=1）を根拠にする正数判定である。

その結果、`battle_result` metric（`flows/battle.py` L2222-L2254）は:

- `egg_uses`: 台帳値 1
- `egg_uses_source`: `ledger`
- `egg_available_unused`: true
- `egg_white_seen`: false
- `egg_summon_seen`: false
- `egg_selected`: 0

となる。監査側 `_battle_resources`（`month_audit.py` L1469-L1499）は `egg_available_unused=True` を measured として扱うため、`egg_ledger_only` は False になり、`egg` resource が残る。テスト `tests/test_hanjuku_egg_loss_detection.py` L357-L381 も、パネル読込で台帳由来の `own_egg_positive_observed` が立ち、白行なしでも `egg_available_unused=True` / `egg_ledger_only=False` になることを明示的に固定している。

したがって、本件の `egg_ledger_only=False` は「この戦闘で卵行を見た」意味ではない。ミモザ戦については台帳値の流用と評価するのが正確である。

## 5. 退却禁止との関係

`battle_retreat_banned` は `battle_menus.py` L720-L730 の現行方針で、退却を一律禁止し、切り札・卵を使い切った後も戦い切る。したがって本件で退却しなかったこと自体は設計どおりであり、「退却前に卵を使う」義務が退却禁止で消えるわけでもない。

ただしこの方針は、ミモザ戦に卵使用機会があったことを証明しない。第1戦闘では HP5 の critical 状態で `_egg_before_retreat`（`judgment/battle.py` L2785-L2810）が発火し、bot は実メニュー確認へ進んだ。これは方針に沿った救済試行である。メニューが開く前に第1戦闘が終わり、続く第2戦闘では入力可能な非ゼロHP観測がなかった、というのが証拠の形である。

## 6. #5910 との異同

同じ fingerprint なのは当然である。fingerprint は章・kind・卵ありの signal だけから作られ、将軍・城・戦闘経路を含まない。したがって同値でも同じ root cause とは限らない。

| 観点 | #5910 | #5944 |
|---|---|---|
| 表面の `egg_ledger_only` | True | False |
| 台帳正数 | あり | あり（1） |
| 当該敗北戦闘の白行証拠 | なし | なし（`egg_white_seen=False`） |
| 当該敗北戦闘の召喚証拠 | なし | なし（`egg_summon_seen=False`） |
| 通常メニューによる使用不能の反証 | あり（#5910 再現テストでは labels 済みメニューに白行なし） | なし（そもそもミモザ戦でメニュー未観測） |
| 直前戦闘の白行証拠 | 本件の論点ではない | **あり（ヘルメス戦 `egg_white_seen=True`）** |
| 本検証での問題 | 台帳正数を実残数と読み違えた誤検知 | 直前戦闘の実測と台帳を、無機会の連戦敗北へ流用した誤検知 |

#5910 と完全に同じではない。本件では直前ヘルメス戦の白行実測があり、卵が実在し使用不能とも証明されていない。この点では #5910 より「卵が残っていた」蓋然性は高い。

それでも、issue の対象であるミモザ戦に限れば、直接証拠は台帳由来で、白行・召喚・メニュー labels はない。さらに最初の観測が ally HP0 で、使用判断の機会がない。したがって #5910 と同じく high confidence の実欠陥としては成立せず、(c) とする。違いは「卵行が使えない実測があった誤検知」ではなく、「卵が実在した可能性は高いが、対象戦闘では使う機会を観測できない誤検知」である。

## 7. 他の分類を取らない理由

- **(a) 実欠陥ではない**: ミモザ戦に卵使用の判断機会があった証拠がなく、bot が白い卵行を見ながら選択しなかった事実もない。ヘルメス戦の遅い救済開始は別途検討できるが、この occurrence の対象戦闘での実欠陥としては証明できない。
- **(b) 設計どおりではない**: 退却禁止や critical 時の救済試行自体は設計どおりでも、「この敗北戦闘で卵を残した」ことを high confidence の直接証拠として扱う監査結果は、連戦即死の実態と合っていない。ゲーム動作が全て正しいと確認できたわけでもない。
- **(d) 判定不能ではない**: 第1戦闘と第2戦闘の境界、第2戦闘の初期 HP、メニュー非出現は決定ログで明確に分かる。画像未確認でも、対象戦闘への証拠流用は判定できる。

## 8. 検知改善の示唆（実装しない）

本検証は read-only でありコード変更しないが、同型を防ぐ観点では次が候補になる。

1. 連戦で `battle_start` の最初の完全観測が既に ally HP0 の場合は、資源使用機会なしとして `battle_loss_with_resources` を抑制または降格する。
2. `egg_available_unused` を監査へ出すとき、white row 実測・non-summon battle の台帳再評価・使用不能反証なしを分けて記録する。現在の `egg_ledger_only=False` は人が読むと直接実測に見える。
3. `battle_result` に「この戦闘で非ゼロ HP の完全パネルを読んだか」「コマンドメニューを開けたか」を残し、issue 本文だけで機会の有無を判定できるようにする。

## 検証メモ

- 実施: `month_audit.py` / `flows/battle.py` / `flows/battle_menus.py` / `judgment/battle.py` / `tests/test_hanjuku_egg_loss_detection.py` の静的照合、`month_audit.jsonl` の key 確認、`decisions-5944.jsonl` L748-L835 の時系列再構築。
- 未実施: sha256 の実行再計算、診断フレーム画像の確認、pytest、GitHub issue 本文の再取得、本番 VM 参照。理由は shell/Python 拒否と、診断フレームが unit から直接読めないため。
- このファイルの作成以外にリポジトリ変更なし。コミット・push・PR・issue コメントは後段の検品ゲートに委ねる。
