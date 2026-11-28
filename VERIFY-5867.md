# VERIFY-5867 — [半熟英雄] 卵を残して敗北: ch6 セミヨン

- 対象: azumag/docich#5867 / `battle_loss_with_resources` / confidence `high`
- fingerprint `cc4bdb93abdefdfe` / occurrence(incident_id) `5956a2bb89c39885b15c` / key `cc4bdb93abdefdfe/13-8/101412`
- ラン `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1620-boss-entry-seed-review` / 月 ch6 13-8
- issue 本文は公開 GitHub ページを `gh` なしで確認した。埋め込み JSON に `created_at: 1795904532.0363986`、identity、`battle_event.step: null`、`egg_ledger_only: true` があった。
- 本番 decision log は依頼どおりローテーション済みとして探していない。検証は issue 本文と現行 main のコードのみ。
- `python3` の実行は承認却下されたため、sha256 の独立再計算は**未実施**。式と入力値を §1 に残す。`gh`・git 書き込み操作は実行していない。
- `DOCICH_HANDOFF_PATH` の確認も承認却下されたため、handoff 正本は未読。

## 結論: **(d) 判定不能**

中央の論点である「セミヨンが、使える卵を実際に残したのに、使う機会・判断があったのに使わず敗北したか」は、issue 単体では確定できない。

理由は次の2点である。

1. issue の卵残数は実測の戦闘時残数ではなく、`egg_uses_source: 'ledger'` の最終観測台帳値である。現行監査は owner 2026-11-26 option B により、卵戦へ入らなかった場合に限りこの台帳正数を「卵を使わなかった」証拠として起票するが、`egg_ledger_only: true` は「使える白い卵行を実測した」意味ではない。実測の可用卵 (`egg_available_unused` / `battle_egg_white_available` / `own_egg_positive_observed`) は issue の証拠に無い。
2. 防衛戦の `battle_start`（22:21:55Z）から `castle_lost_observed` / `battle_result`（22:22:12Z）までの、issue に見える決定列には、`battle_defense_egg_rescue`、`battle_survival`、`battle_command_open_requested`、`battle_survival_select`、`battle_survival_unavailable`、`battle_egg_white_available` が無い。したがって「メニューを開いたが卵行が無かった」証拠も、「開いたのに卵を選ばなかった」証拠も無い。決定内訳にある `battle_survival`・`battle_command_open_requested` 等は直前120秒の集計で、先行するリースリング戦を含むため、この防衛戦へ帰属させられない。

現行コードでは、防御側でも卵は使う設計であり、劣勢の実測パネルがあれば救済メニューを開く経路がある（§2）。そのため、もし最初に安定読取できた戦闘パネルが非終端の劣勢パネルだったなら、`battle_survival` 系が出ない点は実欠陥候補になる。一方、防御戦の乱戦が進行し、最初に安定読取できたパネルがすでに ally HP 0 の終端パネルだった場合は、`battle_step` が HP 0 で入力判断へ進まず、卵使用機会は観測されない。issue には `battle_start` 時の開始 HP / 観測パネル推移が無く、この2つを区別できない。以上から (a) 実欠陥とも (c) 誤検知とも断定せず、**(d) 判定不能**とする。

なお、切り札が空だった点と退却しなかった点は設計と整合する（§3）。したがって判定不能なのは「卵の使用機会があったか」だけである。

## 1. fingerprint / occurrence の式照合（独立再計算は未実施）

### fingerprint

現行 main `src/docich/hanjuku/month_audit.py` の `_fingerprint` は:

```python
def _fingerprint(chapter, kind, signals):
    raw = f"{chapter}|{kind}|{'+'.join(signals)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
```

battle-resource incident では `_build_battle_resource_incident` が:

```python
record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])
```

とする。issue JSON の `chapter` は数値 `6` であり、raw は:

```text
6|battle_loss_with_resources|battle_loss_with_resources
```

この sha256 の先頭16hexが issue の `cc4bdb93abdefdfe` と一致するかは、`python3` 承認却下のため**独立再計算していない**。式・桁数・入力は現行 main と整合する。

### occurrence / incident_id

現行 main `_build_battle_resource_incident` の計算式は:

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
```

issue JSON から再構成できる入力は:

- `runtime_id`: `g1373-b4c4126f`
- `generation`: `1373`
- `kind`: `battle_loss_with_resources`
- `resources`: `['egg']` → join 後 `egg`
- `general`: `セミヨン`
- `step`: `null`（Python f-string では文字列 `None`）
- `now`: `created_at = 1795904532.0363986` → `int(float(now)) = 1795904532`

したがって raw は:

```text
g1373-b4c4126f|1373|battle_loss_with_resources|egg|セミヨン|None|1795904532
```

この sha256 の先頭20hexが issue の `5956a2bb89c39885b15c` と一致するかも、`python3` 承認却下のため**独立再計算していない**。式・入力値は issue JSON と現行 main から一意に再構成できる。

key `cc4bdb93abdefdfe/13-8/101412` は `_month_key_marker` の形式 `fingerprint/month/first_tick` と一致する。`first_tick=101412` は issue JSON の `month_summary.first_tick` にある。

## 2. 卵使用の判定経路（防衛戦）

現行 main の意図は、防衛戦でも卵を使うことである。

- `tests/test_hanjuku_defense_egg_rescue.py` は docich#5177 / owner 2026-11-23 として、「資源を残して負けるより使い切る。防衛戦には退却行が無いが、将軍自身の卵は使えるため、危険時に救済メニューを開く」と明示する。
- `flows/battle.py` `_hero_retreat_open` は `side == 'defense'` を特別扱いし、退却行へは行かず、`_egg_before_retreat` が成立すれば `battle_defense_egg_rescue` を記録して survival menu を開く。
- それとは別に、通常の `battle_step` でも `_survival_needed` が真なら `_survival_state` を作り、`battle_survival` を記録して menu open を試みる。`_survival_needed` には、現在 HP が敵 HP の 70%以下という条件（`hp * 10 <= enemy_hp * BEHIND_EGG_RATIO_TENTHS`）や critical HP 条件がある。
- menu 内の実選択は `_survival_menu` が行う。`たまごをつかう` が白い行として labels に見え、卵0でなく、試行上限内なら卵を選ぶ。labels に無ければ選択しない。台帳正数は menu を開くきっかけにはなりうるが、白い卵行の実測ではない。

この事件の対戦は静的データ上、セミヨン max HP 36 / combat 5、マンゴスチン max HP 85 / combat 12 であり、もし開始時に 36 vs 85 の非終端パネルを読めていれば `_survival_needed` の 70%条件を満たす可能性が高い。しかし issue には `battle_start` 時の HP が無く、最初の安定読取が終端パネルだった可能性を排除できない。HP 0 のパネルでは `battle_step` は戦闘終了として戻り、survival 判断へ進まない。

また、防衛戦の決定期間に見える行には world map 確認 `sortie_launch_unverified` / `world_map_units` があり、戦闘中継続パネルがどの程度観測されていたかも issue だけでは分からない。観測が終端だけだったのか、非終端パネルを読んだのに救済判断へ進まなかったのかは判定不能である。

## 3. 防衛戦での退却・切り札の設計

### 退却

- 防衛戦には `たいきゃく` 行が無い。`flows/battle.py` の防御側分岐も「Defense has no retreat」と明記し、危険HPでは未確認切り札を待たず実救済メニューを確認する。
- さらに現行 main では owner 2026-11-23 の方針により退却は一律禁止で、`_hero_retreat_menu` は `battle_retreat_banned` を記録して戦い切る。
- したがって、issue の `退却選択: False` は設計と矛盾しない。出撃側の「退却前に卵と切り札を使い切る」方針は、防衛戦では「退却しない代わりに卵を優先確認する」形へ変換されている。切り札については次項のとおり防衛戦ではそもそも使用不能である。

### 切り札

- 現行 main `judgment/battle.py` `_card_usable_here` は owner 2026-11-26 として「自城（防御戦）では切り札を使えない」と明示し、`side == 'defense'` では False を返す。
- `tests/test_hanjuku_defense_cards_unusable.py` も同じ方針を固定している。
- issue の切り札 選択 `[]` / 使用 `[]` / 残り `[]` / pending `None` は、防御側では切り札を使用対象にしない設計と整合する。少なくともこの空配列だけでは「切り札を残した」意味ではなく、incident も `resources` を `['egg']` だけにしている。

### 奥の手

防衛戦で卵も切り札も使えず敵召喚に対応できない場合、現行設計では bounded に `おくのて` を使う経路がある。ただし本 issue の防衛戦後半には `battle_okunote_*` の決定が見えず、敵召喚があった証拠もないため、この経路の是非は本件の結論に影響しない。

## 4. `castle_lost_observed` と `battle_result` の関係

`flows/battle.py` `battle_end` では、まず最終 HP から outcome を決め、defense loss なら城の所有・在城帳簿を更新して `castle_lost_observed` を記録し、その後に `battle_result` を記録する。実装順は:

1. ally/enemy HP から outcome=`loss` を判定
2. `side == 'defense'` かつ城が分かる loss なら、captured/lost/garrison を更新し `castle_lost_observed` を記録
3. 最後に `battle_result` を記録

したがって、22:22:12Z に `castle_lost_observed` → `battle_result` → `post_month_battle_resume` が同時刻で並ぶのは、同じ battle_end 処理内の派生記録であり、castle lost が独立に先に起きて後から敗北が起きたことを意味しない。因果としては「守備戦敗北の判定に伴う失城帳簿更新」である。

## 5. 監査の confidence についての注意

現行テスト `test_a_ledger_egg_count_counts_only_when_no_egg_battle_was_entered` は、owner 2026-11-26 option B として、台帳正数かつ卵戦未突入なら `egg_ledger_only` を立てて起票することを明示的に固定している。つまり本件の起票自体は現行監査の意図どおりである。

ただし同じコメントが示すとおり、台帳値は実残数ではない。`egg_ledger_only: true` のまま confidence `high` になる現行実装は、「使える卵の実測」がない限り、実欠陥と誤検知/観測限界を分けられない。今回は実メニュー・白い卵行・開始HPのいずれも無いため、検証結論は (c) ではなく (d) とした。監査の confidence を medium に落とすべきかどうかは別途の設計判断であり、本 read-only 検証では変更しない。

## 6. 最終判定の内訳

| 論点 | 判定 |
|---|---|
| fingerprint / occurrence の式 | 現行 main の式と入力を特定。sha256 独立再計算は python3 承認却下で未実施 |
| 卵を使わなかったか | 卵戦に入らなかったことは ledger-only の起票根拠になるが、実残数・使用可能性は未証明 |
| 卵使用の機会・判断があったか | issue からは判定不能。防衛戦中の survival/menu/egg 決定が見えず、開始HPもない |
| 防衛戦で退却しないこと | 設計どおり。防衛戦に退却行はなく、現行は退却一律禁止 |
| 防衛戦で切り札を使わないこと | 設計どおり。owner 2026-11-26 により防御戦では切り札を使えない |
| `castle_lost_observed` と `battle_result` | 同一 battle_end 内の派生記録。同時刻・隣接は正常 |
| 総合 | **(d) 判定不能** |

## 検証範囲

- 変更はこの `VERIFY-5867.md` のみ。コード修正なし。
- `gh` コマンド、git の fetch/rebase/push/commit、PR 作成は実行していない。
- テストは read-only 検証かつ python3 承認却下のため未実行。
