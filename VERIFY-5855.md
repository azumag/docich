# VERIFY-5855 — [半熟英雄] 読めない画面でAを連打: ch5 battle_intro

検証範囲: read-only。公開 issue #5855 本文と、この worktree の現行コードだけを使った。本番 decision log はローテーション済み、診断フレーム 30 枚は本番 VM 側で参照できないため、実画像そのものは見ていない。git 書き込み操作・gh コマンド・コード修正は行っていない。

## 結論

**(c) 誤検知**（issue としては誤検知。入力そのものは設計済みの fallback）。

`battle_intro` / `unknown` に対する A 3 回・3.0 秒は、監査ルールの文字どおりには一致する。しかし、直前は章末セーブ確認 → 先発隊 3 人選択 → `starter_confirm` であり、ゲーム仕様上この直後は次章の導入画面へ進む正常な章遷移である。`battle_intro` は実戦闘の存在を証明する状態名ではなく、明るい枠を持つ遭遇/結果プロンプト風画面を拾う coarse phase にすぎない。`unknown` も「戦闘コマンド欄」ではなく、reader が文字・カーソル・既知画面を何も読めなかったことを意味する。最小閾値ちょうど 3 観測しかなく、実際にコマンドを誤確定した証拠も、実戦闘があった証拠もない。したがってこれは #5849/#5854 のボス戦欠陥ではなく、章遷移の通常演出を battle 系 phase の低閾値が拾った誤検知と判定する。

## ハッシュ再計算

`python3` の実行が承認却下されたため、SHA-256 の再計算は **未実施** である。検品ゲートが再計算できるよう、現行 `src/docich/hanjuku/month_audit.py` の式と入力値を残す。

### fingerprint

現行実装:

- `_fingerprint(chapter, kind, signals)` は `raw = f"{chapter}|{kind}|{'+'.join(signals)}"` を UTF-8 で SHA-256 し、hex 先頭 16 桁を返す。
- `_build_battle_resource_incident()` は blind_a_streak でも `_fingerprint(mem.get('chapter'), event['kind'], [event['kind']])` を使う。

本件の入力:

- `chapter = 5`
- `kind = blind_a_streak`
- `signals = ['blind_a_streak']`

したがって raw は:

```text
5|blind_a_streak|blind_a_streak
```

期待される一致先（issue 本文）: `c7ec849729e569b0`。**計算自体は未実施**。

### occurrence / incident_id

blind_a_streak は `_build_battle_resource_incident()` で作られ、現行実装の raw は:

```python
raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
       f"{event['kind']}|{','.join(event['resources'])}|"
       f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
incident_id = sha256(raw utf-8).hexdigest()[:20]
```

本件の入力:

- `runtime_id = g1373-b4c4126f`
- `generation = 1373`
- `event['kind'] = blind_a_streak`
- `event['resources'] = []` なので `','.join(...)` は空文字列
- `event.get('general') = None`（Python f-string では文字列 `None`）
- `event.get('step') = battle_intro`
- `now = 1795891178.5472236` なので `int(float(now)) = 1795891178`

したがって raw は:

```text
g1373-b4c4126f|1373|blind_a_streak||None|battle_intro|1795891178
```

期待される一致先（issue 本文）: `cd6d2737c024ac7ed7c2`。**計算自体は未実施**。

### month key

`_month_key()` は `(fingerprint, month, month_summary.first_tick)`、表示は `<fingerprint>/<month>/<first_tick>`。本件の入力は `12-9` / `92217` で、期待される key は `c7ec849729e569b0/12-9/92217`。fingerprint 計算が未実施なので、この key も独立検算は未実施。

## A の送出経路

1. 先発隊画面は専用 owner `flows/starter.py` が最優先で処理する。`starter_confirm` では、下側の実先発隊欄で 3 人を確認し、`うむッ!` に対して A を返す。issue の 18:39:30Z `starter_confirm` はこの正常経路に一致する。
2. `starter_confirm` 後、`starter.py` は `unknown` / `transition` を「出発確認済みの別画面」として扱わず、owner としては `None` を返す。そのため次観測は通常の orchestrator fallback へ進む。
3. `phase='battle_intro'` は `os_layer/phase.py` の粗い画像分類で、草地/水などの屋外背景上に明るい枠があると返る。コメント上も encounter/result prompt の検出であって、`mem['battle']` や `attack_observed` のような実戦闘証拠ではない。
4. `screen_kind='unknown'` は `os_layer/screen.py` の `classify_text()` 末尾まで落ちた状態である。既知メニューでもなく、カーソル/マーカーもなく、OCR 文字列 `t` も空の場合に返る。実画面がコマンド欄だったことを意味しない。
5. `legacy_actions()` は `field` / `field_menu` / `battle` では盲 A を返さないが、`battle_intro` を除外していない。したがって `battle_intro` は末尾の「Scripted scenes, battle prompts and dark cutscenes use confirm」に落ち、単発 A が返る。
6. この A は `event_text_advance` ではない。`EVENT_TEXT_ADVANCE_PHASES` は `concert` / `event` / `dialogue` だけで、`battle_intro` を含まない。`yes_no` でもないため `prompt` 経路でもない。また `unknown_hold_advance` / `no_input_fallback` を待つ前に、`legacy_actions()` が先に A を返す。

よって本件の A は、厳密には event_text_advance / prompt の延長ではなく、**battle_intro に対する設計済み generic phase-default A** である。ただしそれは即座に #5849/#5854 型の実欠陥を意味しない。章遷移の導入文・演出を進める用途でも同じ fallback が働く。

## blind_a_streak 監査条件の適用

現行実装では:

- `screen_kind` が `unknown` / `text`
- phase が safe phases（`dialogue` / `event` / `concert` / `title_or_intro` / `title` / `transition` / `shop` / `month_menu`）以外
- plain A のみ
- `battle` / `battle_intro` では 3 回で発火

本件は `unknown` / `battle_intro` / A 3 回なので、実装上の条件には正しく一致する。`a_presses=3`、`streak_seconds=3.0` は観測周期どおりの最小閾値到達である。

一方で、監査には以下の区別がない。

- `starter_confirm` 直後の章遷移中かどうか
- 実際に `attack_observed` / `battle` / `mem['battle']` があるかどうか
- A がメニューへ届いたか、単に導入文・フェード・typewriter を進めたか

`battle_intro` は視覚分類であって実戦闘の証明ではないため、章遷移演出が同じ見た目を持つと今回の形で最小閾値発火する。これが誤検知の構造的原因である。

## #5849 / #5854 との切り分け

- #5849/#5854 はボス突入後の実戦闘で、卵・切り札判断や `mem['battle']` の構造的欠落が問題である。
- 本件の直前決定は、章末セーブ確認を読んだ `prompt`、先発隊選択、`starter_confirm` であり、ボスへの `attack_observed` ではない。
- 本件の `battle_event.phase` は `battle_intro` であり、`boss_window` ではない。現行 `_track_blind_a()` は `boss_entry_eggs` 窓が有効なら phase を `boss_window` に書き換えるので、少なくともこの発火時点ではボス窓扱いではなかった。
- 出撃カウントは確定 0 / 発射 0 / `order_start` 0 / `order_launched` 0 で、新章開始直後の行軍・戦闘が既に進行していた証拠もない。

したがって、同じ「generic A」という入力機構を共有するだけで、#5849/#5854 のボス戦欠陥とは別事案である。

## 残る未確認点

- VM の診断フレーム 30 枚を見れば、画面が章導入文だったか、実際の戦闘コマンドだったかを直接確認できる可能性がある。今回のセッションからは参照できない。
- ただし現時点のコンテキスト（章末→先発隊→出発直後、最小閾値 3 回、戦闘証拠なし）だけでも、issue を実欠陥として扱う根拠は不足しており、誤検知判定が妥当である。
