# VERIFY-5870 — [半熟英雄] 読めない画面でAを連打: ch6 battle

- 対象: docich#5870 / fingerprint `a2e7e8b4a98f1ee6` / occurrence(incident_id) `085ae48f81b6d9296903`
- key: `a2e7e8b4a98f1ee6/14-3/107009`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1622-recall-dispatch-owner` / 月 ch6 14-3
- 検証基準: worktree 内 main `343e49d35`（v1622系）のコード。本番 decision log や診断フレームには直接アクセスできないため、issue 本文の JSON・決定列と現行コードを証拠にした。
- `handoff.md` 正本: `DOCICH_HANDOFF_PATH` の確認自体がこの環境の承認で拒否されたため未読。推測で内容を補っていない。

## 結論: **(c) 誤検知**

`blind_a_streak` の発火条件そのもの（battle 系 phase・unknown/text・plain A 3回）には形式的に一致しているが、少なくとも streak の先頭の A は「読めない画面への既定/盲目入力」ではなく、カーソルと一覧の読取結果を使う reviewed な切り札選択だった。監査が、意図の異なる A を同一の盲目的連打として合成した誤検知である。

特に重要な数値整合:

- incident の `created_at` / `battle_event.at` は `1795913101.0830433`、`streak_seconds` は `30.9`。
- 直前決定の `battle_card_selected` は `1795913070.2155337`。
- 差は `30.8675096` 秒で、小数1位では `30.9` 秒。`streak_seconds` は小数1位へ丸められるため厳密な同一時刻証明ではないが、決定列上この窓に競合する A 入力の記録はなく、streak の `first_at` の具体的な対応先はこの `battle_card_selected` observation である。
- この A は `src/docich/hanjuku/flows/battle_menus.py` L2297-L2332 の経路である。ここは一覧行・カーソル位置・damage gate を確認し、`battle_card_selected` を記録して初めて `return [pad('a')]` する。既定位置へ無条件に A する経路ではない。
- `screen_kind` が `text` でも、orchestrator は切り札 flow がある text/unknown を card list 経路へ回す（`src/docich/hanjuku/orchestrator.py` L2225-L2232）。したがって coarse な画面種が `text` であることは、そのまま「切り札一覧を読めない」ことや「盲目入力」を意味しない。

## 決定列との時系列整合

### 召喚メニュー部分は streak の構成要素ではない

issue の決定列:

1. `1795912984.9707344` `monster_menu_drawing` / `screen_kind=monster_menu_pending`
2. `1795912986.4377608` `monster_menu_choice` / `screen_kind=monster_menu`
3. `1795913000.7278743` `monster_menu_choice` / `screen_kind=monster_menu`
4. `1795913015.6063216` `monster_menu_choice` / `screen_kind=monster_menu`
5. `1795913018.6020796` `battle_draw_hold` / `screen_kind=unknown`
6. `1795913044.5653512` `battle_result` / `screen_kind=map`

これらは streak へ入らない。

- `monster_menu_drawing` は `monster_menu_pending_step()` が入力なし `[]` を返す表示待ちである（`battle_menus.py` L1095-L1104）。
- 3件の `monster_menu_choice` は `screen_kind=monster_menu` であり、`blind_a_streak` の eligible 条件 `unknown/text` を満たさない（`month_audit.py` L2024-L2025）。
- `battle_draw_hold` は wait 系 action であり plain A でも空入力でもないため、tracker では streak を切る側に作用する（`month_audit.py` L2033-L2047）。
- `battle_result` は `map` であり、少なくともここで前の戦闘文脈は終わっている。

したがって、召喚メニュー表示待ちや「けんをかざす」選択が今回の `A 3回 30.9秒` を直接構成したわけではない。streak はその後の別戦闘（`battle_start` 1795913063.5962763）の切り札処理中に形成された。

### 切り札処理部分

issue の決定列:

1. `1795913063.5962763` `battle_start` / `screen_kind=battle`
2. 同時刻 `battle_card`（開幕使用のチャート既定）
3. `1795913070.2155337` `battle_card_selected` / `screen_kind=text` — 上記のとおり streak 先頭に対応
4. `1795913071.6373682` `battle_card_candidate` / `screen_kind=text`
5. `1795913087.0494993` `battle_card_announce_retry` / `screen_kind=text`
6. `1795913097.9083476` `unknown_hold_advance` / `screen_kind=text`
7. `1795913101.0676253` `situation_held` / `screen_kind=unknown`
8. `1795913101.0830433` incident 発火

`battle_card_announce_retry` 自体は `return []` であり、その observation では A を送らない（`battle_menus.py` L2401-L2413）。ただしコメントどおり、この retry は「同じ札をもう一度選択する」ために stage を list へ戻す。実際の再選択 A は後続 observation で起こりうる。

issue の決定列に2回目の `battle_card_selected` が見えないことは、再選択が無かった証拠ではない。`brains/hanjuku/bot.py` L141-L151 は同一 generation 内で byte-identical な decision record を dedupe する。同じ札・同じ一覧・同じ gate で再選択した場合、2回目の `battle_card_selected` は JSONL / issue 集計に残らない可能性がある。一方で bot は dedupe 前の `records` を `month_audit.observe` へ渡している（`brains/hanjuku/bot.py` L854-L861）。したがって監査側は「この A が reviewed decision に紐づくか」を原理的には区別できる入力を持っているが、現行 `_track_blind_a()` は `records` を受け取らず、`actions`・`screen_kind`・`phase` だけで数えている。

`1795913097.9083476` の `unknown_hold_advance` は、汎用の unreadable-screen recovery による A である。これは reviewed な切り札選択ではないが、無制限な勝手入力でもなく、`unknown_hold_advance()` が明示的に記録する有界 recovery である（`orchestrator.py` L1158-L1236）。最後の `1795913101` の A を直接説明する decision row は issue JSON にない。ただし、本番 action log / frame を読めない今回の証拠だけでも、少なくとも先頭 A が盲目でない以上、「3回とも読めない画面への盲目的な既定 A」という high-confidence 判定は成立しない。

## 監査ロジックの構造的原因

`src/docich/hanjuku/month_audit.py`:

- L66-L75: 対象は「読めない画面で既定のAだけを連打」であり、battle 系 phase は閾値3。
- L2024-L2025: `unknown/text` かつ safe phase 以外なら eligible。
- L2033-L2039: plain A なら decision の由来を見ずに count。
- L2040-L2044: 空入力なら保持し、plain A 以外なら streak を切る。
- L2052-L2064: battle 系では3回で発火し、`streak_seconds` は first A から発火時まで。

この実装には「A がどの decision によって計画されたか」の条件がない。そのため、

- reviewed な `battle_card_selected`
- 同じ札の再選択（dedupe されうる）
- 汎用の `unknown_hold_advance`

を、時系列が近いだけで1本の「blind A streak」へ合成する。本件はその合成がそのまま issue 化したものである。

## fingerprint / occurrence の再計算

ハッシュ再計算用コマンド `python3` と `sha256sum` は、この環境では承認拒否された。したがって一致・不一致はここでは断定せず、検品ゲートで再計算できるよう式と入力値だけを確定して残す。

### fingerprint

builder:

- `month_audit.py` L3951-L3953:
  `raw = f"{chapter}|{kind}|{'+'.join(signals)}"`
  `sha256(raw.encode('utf-8')).hexdigest()[:16]`
- `_build_battle_resource_incident()` は blind_a_streak でも `_fingerprint(mem.get('chapter'), event['kind'], [event['kind']])` を使う（L1695-L1697）。

本件の理論入力:

```text
6|blind_a_streak|blind_a_streak
```

期待値（issue 記載値）: `a2e7e8b4a98f1ee6`

### occurrence / incident_id

builder:

- `month_audit.py` L1692-L1695:
  `raw = f"{runtime_id}|{generation}|{event.kind}|{','.join(event.resources)}|{event.general}|{event.step}|{int(float(now))}"`
  `sha256(raw.encode('utf-8')).hexdigest()[:20]`

blind_a_streak では `resources=[]`、`general=None`、`step=phase='battle'`。issue JSON の `now` / `created_at` は `1795913101.0830433` なので `int(float(now))` は `1795913101`。

本件の理論入力:

```text
g1373-b4c4126f|1373|blind_a_streak||None|battle|1795913101
```

期待値（issue 記載値）: `085ae48f81b6d9296903`

### month key

`_month_key()` / `_month_key_marker()` は `fingerprint/month/first_tick` を使う（`month_audit.py` L3956-L3980）。本件の構成は `a2e7e8b4a98f1ee6/14-3/107009` で、issue 提示の key 形式と一致する。

## 残る改善余地（本検証では PR を作らない）

実修正は検品ゲート側で判断すべきだが、監査精度の修正候補は明確である。

1. `_track_blind_a()` に現在 observation の `records` を渡し、plain A が reviewed な入力 decision（少なくとも `battle_card_selected`、将来的には `monster_menu_choice` / `battle_menu_plain_command` 等）に紐づく場合は blind count へ入れない、または streak を切る。
2. dedupe 済み JSONL ではなく、bot がその observation に渡す生の `records` を見る。これにより、2回目の同札選択が decision log から消えていても監査は入力由来を識別できる。
3. `unknown_hold_advance` を blind として数えるかは別途 owner 判断が必要である。これは意図された有界 recovery だが、入力自体は画面未読のままの A である。
4. 補助観察: `unknown_hold_advance()` は battle 中の digest が毎フレーム変わることを前提に total count で A を出す一方、burst budget は新 digest ごとに `presses=0` へ戻る（`orchestrator.py` L1187-L1191）。battle アニメーションが続く画面では `UNKNOWN_HOLD_BURST_MAX=3` の実効性を別途確認する価値がある。ただし本件の3回だけでは、この上限破りや実害が発生したことは証明できない。

## 作業範囲

- 変更したファイルはこの `VERIFY-5870.md` のみ。
- git commit / push / gh 操作はしていない。
- 本番 VM、decision log、診断フレームにはアクセスしていない。

## Slack #agent-council 完了報告（本レーンでは投稿不能）

`slack-remote` MCP の tools 列挙が失敗し、read-only の channel search を含む MCP 呼び出しも実行拒否された。Slack CLI の有無確認も実行拒否されたため、本レーンからは投稿できない。検品ゲートまたは手段のある環境で、指定スレッド `#agent-council` / ts `1795913625.231769` へ下記を投稿してほしい。

```text
<@U0CCCH69XMW> docich#5870 read-only 検証が完了しました。

結論: **(c) 誤検知** — streak 先頭は reviewed な `battle_card_selected`（切り札選択）に対応し、召喚メニューの表示待ち・選択は `monster_menu` / wait で blind streak の構成要素ではありませんでした。`battle_card_announce_retry` は再選択のための意図された経路で、監査が入力由来を見ずに reviewed な A と汎用 recovery の A を合成しています。

VERIFY ファイル: `/home/hatch/work/docich-5870/VERIFY-5870.md`
ハッシュは python3 / sha256sum とも承認拒否のため再計算未実施。計算式と入力値を VERIFY に記録し、検品ゲートでの再計算へ委ねます。git commit / push / gh 操作はしていません。
```
