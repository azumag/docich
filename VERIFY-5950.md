# VERIFY-5950 — [半熟英雄] 卵を残して敗北: ch7 ナストリーニ

## 結論

**(c) 誤検知**。

対象のベーグル戦（城ハシオクラム）では、bot の最初の完全な戦闘パネル観測が既に **ally HP0 / enemy HP91** であり、その戦闘に帰属する battle menu、battle survival、卵選択、召喚の観測はない。したがって「使える卵が残っていたのに使わず敗北した」という high confidence の実欠陥は、この occurrence では成立しない。

さらに、issue の直前決定 trail に含まれる卵関連行は対象のベーグル戦ではなく、その直前のシャルドネ戦に属する。シャルドネ戦では `egg_white_seen=True` / `egg_selected=1` / `egg_summon_seen=True` が記録され、ナストリーニの卵使用・召喚戦へ進んだ直接証拠がある。ベーグル戦の卵証拠 `egg_uses=1` は、その後も減算されない将軍別台帳の正数を新しい戦闘へ持ち越したものであり、対象戦での実測ではない。

## 検証範囲と制約

- 対象: azumag/docich issue #5950、occurrence `3d51565353548d00e9fa`、fingerprint `e8b5ae1e37f69aad`、key `e8b5ae1e37f69aad/18-7/160602`。
- 証拠: `/home/hatch/work/evidence-5950/month_audit.jsonl`、`/home/hatch/work/evidence-5950/decisions-5950.jsonl`。
- git の書き込み操作、GitHub 操作、本番操作は実施していない。変更はこのファイルだけ。
- shell 実行はこの環境で拒否されたため、SHA-256 のローカル再計算は未実施。以下は実コードの算出式と入力・出力の静的照合まで。`DOCICH_HANDOFF_PATH` の明示参照も無く、handoff 正本は未読として扱う。
- 作業中バナー・音声は production/配信環境へ触れるため、この read-only 検証では未実施。

## fingerprint / occurrence / key の算出式照合

実コードは `src/docich/hanjuku/month_audit.py` にある。

### fingerprint

`_build_battle_resource_incident` は卵を含む battle resource event について、

```python
fingerprint_signals = [event['kind'], f"{event['kind']}_with_egg"]
record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], fingerprint_signals)
```

とし、`_fingerprint` は

```python
raw = f"{chapter}|{kind}|{'+'.join(signals)}"
sha256(raw).hexdigest()[:16]
```

である。

本件の入力は静的に次の通り。

```text
chapter = 7
kind = battle_loss_with_resources
signals = battle_loss_with_resources + battle_loss_with_resources_with_egg
raw = 7|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg
```

この raw は #5944 のゲートで独立再計算済みの文字列と同一で、そこでは `e8b5ae1e37f69aad` と確認されている。本件でも同じ fingerprint が記録されており、算出式と入力は一致する。ただしこの検証環境では shell 実行が拒否されたため、自分での再ハッシュは未実施である。

fingerprint が #5910/#5944/#5950 で同じなのは当然で、式には chapter, kind, egg signal だけが入り、将軍・城・月・step・戦闘経路は入らない。

### occurrence / incident_id

`_build_battle_resource_incident` は

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
incident_id = sha256(raw).hexdigest()[:20]
```

である。

証拠レコードから静的に読める本件の入力は次の通り。

```text
runtime_id = g1373-b4c4126f
generation = 1373
kind = battle_loss_with_resources
resources = egg
general = ナストリーニ
step = A:abf3ebdb:M47a064
created_at = 1795991996.1330633
int(created_at) = 1795991996
raw = g1373-b4c4126f|1373|battle_loss_with_resources|egg|ナストリーニ|A:abf3ebdb:M47a064|1795991996
```

期待される occurrence は `3d51565353548d00e9fa`。入力は算出式へ一致するが、shell 実行拒否のためこの raw からの SHA-256 再計算は未実施である。

### issue key

`_month_key` は `(fingerprint, month, first_tick)`、`_month_key_marker` は

```text
<!-- hanjuku-month-audit key={fingerprint}/{month}/{first_tick} -->
```

である。decision log の月初は step `160602`、月は `18-7` で、指定 key `e8b5ae1e37f69aad/18-7/160602` と構造が一致する。

## 決定ログから再構築した時系列

### 1. 出撃前: ナストリーニは卵1個を持っていた

- 1795991715 頃の切り札選択画面では、ナストリーニ HP66/66、`たまご いっぱつエッグ 1` が候補テキストとして読めている（decisions line 239）。
- 1795991726-1749 の出撃確認でも同じく `たまご いっぱつエッグ 1` が読め、携行札としてバグストームが見える（lines 247, 249, 251, 253, 255, 257, 259）。
- 1795991753 に `sortie_confirm`、1795991803 に `order_launched`（lines 262, 280）。

これは出撃前の実在証拠にはなるが、battle resource audit が言う「この戦闘で使えた卵」の直接証拠ではない。

### 2. 直前のシャルドネ戦: 卵メニュー・召喚の直接証拠はここに属する

- 1795991861: フィールド遭遇はナストリーニ（line 332）。
- 1795991867: `battle_start` は **ナストリーニ vs シャルドネ**、ally HP66 / enemy HP56（line 341）。
- バグストーム選択後、1795991908 に ally HP22 / enemy HP28 で `battle_survival`、1795991910 に ally HP13 / enemy HP28 の menu open wait（lines 384, 387）。
- 1795991911: `battle_survival_select` の label は `たまごをつかう`（line 390）。同時刻の `battle_card_menu_skipped_confirmed_kit`（line 389）と合わせ、issue の直前 trail に見える行である。しかしこの敵はベーグルではなくシャルドネである。
- 1795991933: `summon_dialogue_paced`（line 407）。
- 1795991934: `monster_menu_choice` は `owner="ally"`、`ally_hp=1207`、召喚獣 `バール`、menu `もうどく / マリオネット / たまごにもどれ`（line 410）。1795991937 には `ally_monster="バール"` の敵コマンド待ちもある（line 413）。
- 1795991964: シャルドネ戦 `battle_result` は win。metric は `egg_selected=1`、`egg_summon_seen=True`、`egg_white_seen=True`、`egg_battle=True`、`egg_uses=1`、`egg_uses_source="ledger"`（line 438）。

したがって、白行・召喚・メニュー選択は対象戦ではなく直前のシャルドネ戦の実測である。しかも単に台帳だけではなく、シャルドネ戦では卵を実際に使った強い証拠がある。

コード上も `egg_selected` はその戦闘内でのみ残存卵の否定に使われ、台帳は「selection alone is not a use receipt, so neither this gate nor _egg_recheck invents a decrement」と明示されて減算されない（`src/docich/hanjuku/judgment/battle.py`）。さらに `_egg_recovery_targets` は「An attempted summon makes the sortie count stale ... never decrements stock」と明示し、卵使用試行後の台帳を stale 扱いで再確認対象へ入れる（`src/docich/hanjuku/strategy/economy.py`）。少なくとも監査イベント上は、直前戦の `egg_selected=1` / `egg_summon_seen=True` がベーグル戦の否定条件へ効かず、古い `egg_uses=1` だけが残る。

### 3. 対象のベーグル戦: 最初の完全観測が既に敗北状態

- 1795991972: ナストリーニのハシオクラム侵入が `attack_observed`（line 447）。
- 1795991973-1975: 画面は unknown（lines 448-449）。
- 1795991976: battle 画面らしきものが出るが decision はまだ無い（line 450）。
- 1795991978: 対象戦の最初の `battle_start` は **ナストリーニ vs ベーグル / ハシオクラム** で、既に **ally HP0 / enemy HP91**（line 452）。
- その後 1795991979-1987 は `castle_defender_seen` と battle 画面の再観測だけで、menu / survival / egg / summon / card 判断は無い（lines 454-460）。1795991988-1993 は unknown と map target / Y jump 系へ進む（lines 461-467）。
- 証拠 decision log は 1795991993 で終わる。incident 自体は 1795991996.133 に作られ、battle event は loss / ally HP0 / enemy HP91 / egg ledger-only を記録している（month_audit.jsonl line 1）。

したがって、対象戦について bot の観測系では「HP>0 のうちに B を開いて卵を選ぶ」機会が一度も現れていない。#5944 と同じく、仮に卵が実在したとしても、この occurrence を「卵を残して敗北した操作ミス」とは言えない。さらに本件では、直前戦で卵使用済みだった証拠があるため、台帳値1をそのまま残存卵と見る根拠はより弱い。

## month_audit 側で起票された理由

`_battle_resources` は `egg_uses_source == 'ledger'` のとき、

- `egg_available_unused` が無く、
- 台帳正数があり、
- `egg_selected` が無く、
- `egg_battle` でない

場合に `egg_ledger_only=True` として `egg=1` を残存資源へ入れる。

対象戦の新しい battle state では、直前戦の `egg_selected=1` / `egg_battle=True` / `egg_summon_seen=True` が引き継がれず、menu unavailable も観測されない。結果として `egg_ledger_only=True` / `egg_uses=1` / `egg_selected=0` / `egg_summon_seen=False` の event が作られ、`battle_loss_with_resources` が high confidence のまま記録された。confidence を medium へ下げる既存の限定条件は `cards_unconfirmed_only` のみで、本件は card が無いため適用されない。

## #5910 / #5944 / PR #5916 との関係

### #5910 との異同

- 同じ fingerprint なのは、fingerprint が chapter/kind/egg signal だけで作られるため。
- #5910 は、対象戦で通常戦闘メニューが実際に開かれ、labels は `きりふだ` / `たいきゃく` で「たまごをつかう」の白行が無かった。そのため使用不能が実測でき、誤検知だった。
- 本件は対象戦で menu 自体が開かれていない。#5910 型の「使用不能を実測」は無いが、代わりに「最初の観測が already HP0」「直前戦で卵使用」という別の反証がある。

### #5944 との異同

共通点:

- issue の直前決定 trail は対象戦ではなく直前戦のもの。
- 対象戦の最初の完全観測が既に ally HP0。
- 対象戦に menu / survival / egg selection / summon の直接証拠がない。
- 台帳値を対象戦の残存卵とみなしたことによる誤検知。

相違点:

- #5944 では直前戦に白行実測があり、卵が実在した蓋然性が高かったが、対象戦での使用機会が無かった。
- 本件では直前シャルドネ戦で白行だけでなく `egg_selected=1`、召喚 dialogue、ally owner の monster menu、`ally_monster=バール` まであり、卵使用の直接証拠がより強い。台帳 `egg_uses=1` は消費後も減らない stale positive である可能性が高い。

### PR #5916（v1633、merged）との関係

PR #5916 の summary が明示する範囲は、

- 破損卵・卵なし、または通常戦闘メニューで白い「たまごをつかう」が実測できなかった場合に、台帳の古い正数で起票しない、
- ただし「戦闘メニューを一度も開かず台帳正数で敗北した既存検知は維持」する、

というものである。

本件はまさに対象戦で battle menu を一度も開かなかった型なので、PR #5916 の抑止対象外である。run version `hanjuku-chart-v1651-sortie-lifecycle-enum` は v1633 より後だが、`egg_menu_unavailable_seen=False` のため抑止は発火しない。これは PR #5916 の目的範囲に対する不履行ではなく、隣接する未カバー型である。

一方で、本件は PR #5916 の残した「menu を開かず ledger-only の敗北は残す」設計が、連戦・即死・stale egg ledger と組み合わさったときに誤検知を出すことを示す。特に直前戦で `egg_selected` / `egg_summon_seen` があっても減算や cross-battle invalidation が無いため、menu 非到達の次戦で台帳だけが残る。

## 判定と示唆

### 判定

**(c) 誤検知**。

「ナストリーニがベーグル戦で使用可能な卵を残したまま敗北した」は証拠不成立。対象戦には卵使用の判断機会が観測されず、卵の直接証拠は直前シャルドネ戦へ帰属する。

### 実装しないが検知改善材料となる点

1. `battle_start` の最初の完全観測が already ally HP0 で、それ以前に menu / survival / egg 判断が無い battle は、resource-left incident を suppress または medium/low へ降格する。
2. 同じ将軍の直前戦で `egg_selected>0` または `egg_summon_seen=True` だった場合、次戦の ledger-only positive を残存卵証拠から外すか、少なくとも cross-battle attribution として confidence を下げる。
3. issue の直前 trail に敵名または battle instance id を残す。現状は近い時間の複数戦闘が同じ step/general に見え、1911/1933 のシャルドネ戦行をベーグル戦の行と誤読しやすい。

### 別件として残る可能性のある問題

ナストリーニはシャルドネ戦後に HP13 のまま直ちにハシオクラムへ侵入し、ベーグル戦の最初の可読観測で HP0 だった。これは出撃・連戦・回復判断の戦略上の問題かもしれないが、この issue が主張する「卵を残して敗北」の実欠陥を直接証明するものではない。

## 訂正（2026-11-30 09:48 owner 指摘を受けて）

owner 指摘：「味方HPゼロから始まることはありえない」。本記録の「対象戦の最初の完全観測が既に ally HP0 だったため、卵を使う機会がなかった」という推論は誤りであり、撤回する。

実測の時系列は次のとおりである。ナストリーニはシャルドネ戦を ally HP13 で勝利し（line 438）、そのままハシオクラムへ侵入した（lines 444-447、1795991972）。戦闘画面は 1795991976.97 に現れたが（line 450）、パネルが読めたのは 1795991978.38 で、その時点で既に HP0 だった（line 452）。つまり戦闘は HP13 で始まっており、bot は戦闘の序盤を観測できていなかった（観測ギャップ）。「初回観測が HP0」ことは「戦闘が HP0 で始まった」ことの証拠にはならず、「使用機会がなかった」ことの根拠にもならない。

結論 (c) 誤検知 自体は維持する。根拠は HP ではなく、卵が直前のシャルドネ戦で実際に使用済みだったこと（egg_selected=1 / egg_summon_seen=True / 召喚獣バール出現・勝利）に置く。ベーグル戦に残っていた卵は無く、台帳の egg_uses=1 は減算されない stale positive である。したがって「卵を残して敗北」は成立しない。

なお、戦闘画面の出現からパネル読解まで約1.4秒（侵入からは約6秒）の観測ギャップがあり、その間に HP13→0 まで進んだ点は、戦闘序盤の観測遅延として別途留意する。本 issue の主張（卵）には影響しない。

## 再訂正（2026-11-30 09:51 owner 質問を受けて）— 結論を (d) 判定不能 へ変更

owner 質問：「シャルドネ戦で卵を使い切った証拠は？一つ使っただけでは無くならないけど。こわれたの？」

再確認の結果、「卵を使い切った」という主張には直接の証拠が無いことを認め、(c) 誤検知 の根拠からも撤回する。証拠の実態は次のとおり。

- 出撃前のステータス実測（house_egg_seen、1795991638）では、ナストリーニの卵は いっぱつエッグ・uses=1・broken=false だった。
- シャルドネ戦では卵を1つ選択し召喚が確認された（egg_selected=1 / egg_summon_seen=True、召喚獣バールは生存し勝利）。しかし、その後に卵の残数を再読した記録は無い。台帳 egg_uses は仕様上、選択・使用では減算されず（battle.py の _own_egg_empty / _own_egg_positive のコメント参照）、使用後は再読まで「汚れた」扱いになるが、本件では再読が起きていない。ベーグル戦と翌月の台帳値 1 は、この未減算の台帳の値にすぎず、実残数の証拠にはならない。
- 割れた証拠も無い。ベーグル戦の battle_event は egg_broken_known=False で、broken=true の観測は全窓に無い。
- 召喚獣のメニューには「たまごにもどれ」が含まれており、1回の使用だけで卵が消えるとは限らない（owner 指摘のとおり）。

したがって、ベーグル戦時点で卵が残っていたかは、このログでは確定できない。加えて、戦闘序盤が観測できていないため、使用機会があったかも確定できない。よって本件の結論は **(d) 判定不能** に変更する。(c) の根拠だった2点（初回観測 HP0、直前戦での使い切り）はどちらも撤回済みである。

## 再々訂正（2026-11-30 09:57 owner 指摘を受けて）— 結論を (a) 実欠陥 へ変更

owner 指摘：メニューは戦闘に入って相手にダメージを与える前に開ける。つまり、戦闘開始直後からメニューを開く機会はあった。

この事実により、「観測が間に合わなかったので機会がなかった」という前回の整理は成り立たない。確定している事実は次のとおり。

- ナストリーニは HP13 でハシオクラムへ侵入し、卵（いっぱつエッグ、uses=1、割れていない）を保持していた。
- ベーグル戦で bot はメニューを一度も開いていない。戦闘中の決定は皆無で、最初の戦闘フレーム（1795991976.97）は何の行動も生まず、パネルが読めた 1795991978.38 には既に HP0 だった。
- メニューは戦闘開始直後、相手にダメージを与える前に開ける（owner）。したがって機会は戦闘開始時点から存在し、bot はその窓をパネル観測だけで消費した。

よって本件は **(a) 実欠陥** とする。欠陥の所在は卵の判断ロジックではなく、戦闘開始直後の振る舞いである。瀕死（HP13）の将軍が卵を持って戦闘に入ったのに、bot はパネルの読み取りを優先し、メニューを開く試行を一度もしなかった。
