# VERIFY-5910 — [半熟英雄] 卵を残して敗北: ch7 ゼウス

- 対象: azumag/docich#5910 / fingerprint `e8b5ae1e37f69aad` / occurrence(incident_id) `a7c2e1a6e5c4038401fe`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1630-general-jump-absent-backoff` / 月 ch7 17-2
- 戦闘: ゼウス vs ショコラ @ ベンゴディ、side=attack、outcome=loss、HP ally 0 / enemy 56
- 証跡: issue 本文・再発コメント2件、`/home/hatch/work/evidence-5910/decisions-5910.jsonl`、`/home/hatch/work/evidence-5910/month_audit.jsonl`
- worktree: `verify/5910`（`.git` の HEAD 参照を確認）。`src/docich/hanjuku/version.py` は観測版と同じ `hanjuku-chart-v1630-general-jump-absent-backoff`
- handoff: このセッションでは `DOCICH_HANDOFF_PATH` の明示参照がなく、環境読取用の shell 実行も拒否されたため、正本は**未読**として扱う（AGENTS.md §1）。GitHub 操作・git 書き込み・実装修正はしていない。

## 結論: **(c) 誤検知**

「ゼウスが使用可能な卵を残したまま敗北した」という本文の解釈は、今回取得できた decision log では成立しない。bot は敗北前に救済メニューを実際に開き、そのパース済みメニューの白行ラベルは **`["きりふだ", "たいきゃく"]`** だけだった。`たまごをつかう` は読めていない。卵選択 `egg_selected=0`、召喚戦 `egg_summon_seen=false`、白行実測 `egg_white_seen=false` であり、卵を使えると実測しながら選ばなかった記録ではない。

issue が卵ありと判定した根拠は、戦闘時点の実残数ではなく、ゼウスについて以前観測された **台帳値 `egg_uses=4`** だった。現行コードでは、通常戦闘パネルを読むとこの台帳正数から `own_egg_positive_observed` が立ち、卵戦へ入っていない場合に `_egg_available_unused()` が true を返す。監査はこれを「実測フラグ」として `egg_uses=1` に正規化し、`egg_ledger_only=false` にする。ただし `egg_white_seen=false` が示すとおり、この戦闘で白い卵行を見たわけではない。言い換えると、**台帳由来の正数で起票され、直接メニューの否定証拠は監査へ反映されなかった**事案である。

#5542 の訂正では、台帳が stale なだけでは実残数 0 を証明できないため (d) とされた。本件は異なり、敗北したその戦闘で開いた救済メニューの labels が残っている。labels には卵行がなく、他の2行は読めているため、「使用可能な卵行を確認しながら放置した」とはいえない。単発 OCR 脱落の可能性まで完全には消せないが、利用可能な証跡が示す範囲では誤検知と判定するのが妥当である。

## 1. 実戦闘ログの経緯

`evidence-5910/decisions-5910.jsonl` より:

1. line 63 (`battle_start`, at 1795970044.921083): 最初に読めた戦闘パネルで、ゼウス ally_hp **1** / ally_soldiers 0、ショコラ enemy_hp 56。すでに即死圏だった。
2. line 65 (`battle_survival`): HP・兵士数・戦闘力で不利なため救済手段を確認。
3. line 66 (`battle_egg_before_retreat`): `observed_metric.egg_uses=4` により、退却より先に実メニューの召喚可否を確認。ここでの 4 は台帳値で、実メニュー観測ではない。
4. line 67-69: B で通常戦闘メニューを開く計画と、描画待ち。
5. line 73 (`battle_survival_unavailable`, at 1795970047.670297): `observed_metric.labels` は **`["きりふだ","たいきゃく"]`**。`たまごをつかう` は無い。理由は「読み取れる未試行の救済手段がないため白兵へ戻る」。
6. line 72: `confirmed_kit` は空で、使える切り札も無いと判断されている。
7. line 92 (`battle_result`, at 1795970065.2326946): outcome=loss、ally_hp 0 / enemy_hp 56。`egg_selected=0`、`egg_summon_seen=false`、`egg_white_seen=false`、`egg_uses=4` / `egg_uses_source=ledger`、しかし `egg_available_unused=true`。

この系列から、bot は卵を確認せずに敗北したのではなく、**HP1 の状態で一度メニューを開き、卵行の無いことを確認して白兵へ戻った**ことが分かる。退却選択もしていない。

## 1.1 再発コメント2件の扱い

issue の再発コメントは次の2件である。

- ch7 17-2 キャンディー / incident `2476c55d3bcb6add7abd`: `egg_ledger_only=True`、台帳値1、選択0、結果根拠 `battle_end`。
- ch7 17-3 チキータ / incident `a09a79f6f8cd726161c1`: `egg_ledger_only=True`、台帳値1、選択0、結果根拠 `battle_end`。

この2件は主 occurrence より弱い証拠しか持たない。主 occurrence は `egg_available_unused=true` で `egg_ledger_only=false` に見えるが、前述のとおり白行実測ではない。再発2件はその区別すらない純粋な台帳-only なので、実残数や使用可能性を補強しない。したがって再発コメントは結論を変えず、同じ検知構造が短時間に繰り返し発火したことを示すに留める。

## 2. コード上の原因切り分け

### 2.1 台帳値が実残数ではないこと

`src/docich/hanjuku/flows/battle.py` の `battle_result` metric は `egg_uses_source: 'ledger'` を付け、`egg_uses` に台帳値を残す。`egg_available_unused` は `_egg_available_unused()` の結果である。

`src/docich/hanjuku/flows/battle.py` `_egg_available_unused()`（1793-1822行）の条件:

- `egg_white_seen` があれば true
- `egg_selected` がある場合は、再度 white row を見た場合だけ true
- 召喚戦 (`egg_summon_seen` / `egg_battle`) では台帳だけでは true にしない
- 一方、**召喚戦でない通常戦闘では `own_egg_positive_observed` が true なら true を返す**

`own_egg_positive_observed` は `src/docich/hanjuku/judgment/battle.py` `_own_egg_positive()`（3457-3467行）が作る。これは実メニューの白行ではなく、`mem['egg_uses'][ally]` の named observed count が正なら true になる台帳由来フラグである。

### 2.2 監査側で provenance が薄まること

`src/docich/hanjuku/month_audit.py` `_battle_resources()`（1466-1488行）では、`egg_uses_source == 'ledger'` の場合に限り、

- `egg_available_unused is True` なら measured とみなす
- measured でなく、卵戦・選択が無ければ `egg_ledger_only=true` にする
- measured または ledger_only なら `egg=1` として resources に入れる

本件は `egg_available_unused=true` だったため `egg_ledger_only=false` になり、台帳値 4 ではなく「卵残数 1」として描画された。しかし前述のとおり `egg_available_unused` は白行実測ではなく、通常戦闘では台帳正数由来で立ちうる。`egg_white_seen=false` が event に残っているため、この区別は raw event では追えるが、issue 要約の `egg_ledger_only=false` だけを見ると実測卵のように見える。

### 2.3 survival の判定と矛盾しないこと

`src/docich/hanjuku/flows/battle_menus.py` `_survival_menu()`（737-903行）では、

- `egg_ready = 'たまごをつかう' in labels and not egg_spent and not _own_egg_empty(...)`
- critical 時や通常の救済順でも、`egg_ready` なら `たまごをつかう` を選ぶ
- どの救済手段も無い場合だけ `battle_survival_unavailable` を記録する

本件では `egg_selected=0` で卵試行はなく、台帳 4 なら `_own_egg_empty` は false である。したがって `battle_survival_unavailable` が出た以上、コードロジック上も、そのメニューでは `たまごをつかう` が labels に無かったことになる。実ログ line 73 の labels と一致する。

## 3. 退却・切り札方針との関係

- `battle_egg_before_retreat` は proactive な確認記録であり、docs/operations/hanjuku-month-audit.md の記載どおり単独で issue 化するものではない。
- `battle_retreat_banned` は 2026-11-23 以降のオーナー方針（退却一律禁止）に従う記録であり、本件の `retreat_selected=false` と整合する。卵・切り札を使い切ってから退却する旧方針に反して退却した事案ではない。
- 切り札は `cards_selected=[]` / `cards_used=[]` / `cards_remaining=[]`、実ログの `confirmed_kit` も空で、残留切り札の証拠はない。

## 4. 過去の検証・既存修正との関係

- #5505 / #5536 / #5542 と同じく、`egg_uses` は最終観測台帳値であり、戦闘中の選択・消費・破損を差し引いた実残数ではない。
- #5542 訂正では「台帳が stale でも実残数 0 は証明できない」ため (d) だった。本件は、その欠けていた実メニュー証拠が decisions log に残り、labels に卵行が無かったため、(d) ではなく (c) に寄る。
- v1514 で台帳値をそのまま残存卵として数えない方向へ修正され、v1533/v1537/v1540 で `egg_available_unused`・`egg_white_seen` が導入された。しかし現行 v1630 でも、通常戦闘では台帳由来の `own_egg_positive_observed` が `egg_available_unused` を立て得る。
- v1624/v1626 では、卵＋未確認札の high 維持を白行実測限定にする修正が入った。ただし今回は札を伴わない卵のみの incident であり、この降格条件には掛からない。

## 5. 仕様メモとテストの食い違い（結論には影響しない）

`docs/operations/hanjuku-month-audit.md` 147-179行には、

- 卵はこの戦闘で使える白行を見た場合を実測とする
- 台帳由来の `egg_available_unused` だけでは戦闘時点の残数の実測にならない
- 卵だけが残る敗北は `confidence=medium` (`egg_count_not_current_battle_proof`) とする

という記述がある。一方、現行コードには `egg_count_not_current_battle_proof` が無く、`tests/test_hanjuku_egg_loss_detection.py` の `test_t5_ledger_only_positive_is_a_high_egg_loss` は台帳のみ正数の卵のみ敗北を high と固定している。`month_audit.py` にも owner 2026-11-26 (option B) に基づき、卵戦に入っていない台帳正数を「使わなかった」証拠として残すコメントがある。

このため、卵のみの ledger-based incident を high で起票すること自体は、現行テスト・実装コメント上は意図された挙動と読める。docs と実装/テストの整合は別途確認が必要だが、本件の (c) 判定はその解釈に依存しない。直接開いた救済メニューに卵行が無かったことが、より強い戦闘内証拠だからである。

## 6. fingerprint / occurrence の算出方法

ハッシュ不一致は主張しない。専用 builder の raw を確認した。

### fingerprint

`src/docich/hanjuku/month_audit.py` `_fingerprint()`（4048-4050行）:

```python
raw = f"{chapter}|{kind}|{'+'.join(signals)}"
sha256(raw)[:16]
```

battle resource incident では `_build_battle_resource_incident()`（1775-1783行）が、卵を含む場合に限り signals を `[kind, f"{kind}_with_egg"]` にする。したがって本件の理論 raw は:

```text
7|battle_loss_with_resources|battle_loss_with_resources+battle_loss_with_resources_with_egg
```

旧式の `7|battle_loss_with_resources|battle_loss_with_resources` ではない。shell / python 実行が拒否されたため独立再計算は未実施だが、issue 値 `e8b5ae1e37f69aad` は桁数・形式・使用 builder と矛盾しない。

### occurrence (incident_id)

同関数（1770-1773行）の raw は:

```text
runtime_id|generation|kind|comma_joined_resources|general|step|int(now)
```

本件では理論上:

```text
g1373-b4c4126f|1373|battle_loss_with_resources|egg|ゼウス|I:37492d:65e6438d|1795970065
```

`created_at=1795970065.277569` なので `int(now)=1795970065` で一致する。こちらも shell / python 実行拒否のため独立再計算は未実施。不一致は主張しない。

## 7. 検知改善の候補（実装はしない）

今回は (c) なので実装修正は行わない。再発を減らす場合の候補は次のとおり。

1. `_survival_menu()` がパースした labels に `たまごをつかう` が無かった事実を、`labels` だけでなく `egg_unavailable_observed` のような battle 内フラグとして残す。
2. `_egg_available_unused()` では、同じ戦闘で開いた救済メニューに卵行が無かった実測があれば、台帳由来の `own_egg_positive_observed` による true を抑止する。
3. docs・現行テストのどちらを正にするかを決め、卵のみ ledger-based incident の confidence を `egg_count_not_current_battle_proof` で medium にするか、または docs を現行 owner option B に合わせて更新する。
4. issue 本文にも `egg_white_seen` / `egg_available_unused` / labels を bounded export し、`egg_ledger_only=false` が白行実測を意味しないことを判読できるようにする。

## 8. 検証範囲と未実施事項

- 実施: issue 本文・コメント、evidence decisions/month_audit、現行コード、関連 docs、過去 issue #5542/#5898 と v1624/v1626 の静的照合。
- 未実施: 実装修正、pytest、git 書き込み、GitHub 投稿、VM/本番操作。`hanjuku_speedrun/` は編集していない。`BOT_VERSION` は変更していない。
- shell 実行が拒否されたため `python3 -m compileall` も未実行。ただし変更は markdown の検証記録のみで、Python ソースの変更はない。テストは CI を正とする。
