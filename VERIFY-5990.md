# VERIFY-5990 — docich#5990 [半熟英雄] 築城可能なまま月一終了: ch8 21-11

- 対象: fingerprint `c79f3c63b7a8f78f` / occurrence `18250523827efe7fedfb`
- run `g1373-b4c4126f` / generation 1373 / bot `hanjuku-chart-v1678-stall-window-progress`
- 証拠: `evidence-5990.jsonl`（本 worktree 内の写し。原本はサンドボックス外の `audit-5990.jsonl`。以下の行番号は `src/docich/hanjuku_speedrun/hanjuku/month_audit.py` と `src/docich/hanjuku_speedrun/hanjuku/flows/month.py`）
- 前提: `DOCICH_HANDOFF_PATH` 未設定のため handoff.md は未読。git 書き込み・Slack 投稿・SSH・pytest は未実施（指示どおり）。

## 1. fingerprint / incident_id の式確認

`month_audit.py` の `_build_chikujou_incident`（L2786-2839）より:

- `incident_id = sha256(f"{runtime_id}|{generation}|{kind}|{event.month}|{chapter}")[:20]`（L2833-2835）
- `fingerprint = _fingerprint(chapter, kind, [kind])` = `sha256(f"{chapter}|{kind}|{kind}")[:16]`（L2837、L4116-4118）

レコードの値から逆算した入力:

- fingerprint 入力: `8|chikujou_available_at_end|chikujou_available_at_end`（chapter=8, kind=event 名で一致）
- incident_id 入力: `g1373-b4c4126f|1373|chikujou_available_at_end|21-11|8`（evidence.identity / month / chapter と一致）

**ハッシュ値の再計算は未実施**: 本環境の exec は読み取り系コマンドのみ許可され、`sha256sum` / `openssl dgst` / `python3` / `node` / `perl` / `ruby` / `cksum` / `shasum` は全て拒否された。式と入力値はコード呼び出し箇所とレコードから確認済みであり、記録値 `c79f3c63b7a8f78f` / `18250523827efe7fedfb` は Issue 記載と一致する。再計算による確定は環境制約で不能（判定不能要素として明記）。

## 2. 証拠レコードの直接観測事実

`chikujou_event`（outcome=ended, decision=month_done, month=21-11）:

- gold=9034, reserve=30, affordable=true, buildable=true, shop_status=done
- candidates=staffed_candidates=['いちじょうだに']（唯一の未試行候補）
- tried=['あるまむーん','おかざき','おだわら','しらかわ','ながはま','まつやま']（6城）
- upgrades=['まつやま']（当月増築済み）
- maxed=['あるまむーん','おかざき','おだわら','しらかわ','ながはま']（**いちじょうだには含まない**）
- unavailable=[] / refused_castles=[] / cost_declined=false / reserve_skipped=false / menu_unreadable=false / affordability_unverified=false / held_for=null
- terminal_diagnostic: deviation_reason=`castle_scan_exhausted`、reason「築城一覧を端まで往復しても未試行候補行を確認できないため、城を推測して確定せず戻る」、screen_kind=text、scrolls=36、stalled=0
- 最終画面 text: `034Gしらかわ5おだわら5ながはま5まつやま5これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?`、visible=['しらかわ','おだわら','ながはま','まつやま']
- confidence=high / confidence_reasons=[] / auto_file=true（説明系 hold フラグが無いため high で起票された）

`month_summary`: duration_s=354.09、observations=179、max_gap_s=5.77、first_tick=191035 / last_tick=191213。

`decisions.counts`（直近120秒・計58件）: chikujou_scroll=41, chikujou_held=1, chikujou=2, chikujou_confirm=1, chikujou_continue=1, chikujou_leftover_refusal=2, chikujou_max_level_seen=2, buy=1, month_done=1 ほか。

`decisions.before`（末尾30件）の時系列（epoch → UTC 換算: created_at 1796050701.01 ≈ 2026-11-30 14:58:21Z）:

- 1796050654.26〜1796050695.80（≈14:57:34〜14:58:16Z）: `chikujou_scroll` が連続。reason は全件「未試行の所有城が画面外に残るため、4行の築城一覧を上下へ送って確認する」。before 内の scroll は約26〜27件。このうち 14:57:50Z 以降は16〜17件で、Issue 記載の「chikujou_scroll 17回（14:57:50〜14:58:17Z）」と整合する。残りは before 窓より前の同月 scroll（counts の41件に含まれる）。
- 1796050697.16（≈14:58:17Z）: `chikujou_held`、reason は castle_scan_exhausted と同文。
- 1796050700.99（≈14:58:21Z）: `chikujou`（「築城を見送った／結果と支払いを照合できないため追加の増築は行わない」、screen_kind=month_menu）→ `month_done`（「月一の購入を終了」）。
- 全 scroll レコードの `screen_kind` は `text` で一定。`observed_metric` は before 行に含まれず、各スクロール時の visible/seen/missing は証拠からは読めない。

## 3. コードとの照合（直接確認できた事実）

- `buildable` は画面観測ではなく台帳由来: `affordable and staffed_candidates and not refusal_covered and not cost_declined`（month_audit.py L2662-2663）。「築城可能」は「支払える・ staffed な未試行候補が台帳上残っている」の意味であり、候補行が実際に画面へ出たことは意味しない。
- `maxed` は `chikujou_max_level_seen` 記録からのみ構成される（L2597-2604）。レベル5は `_chikujou_visible_maxed` が実一覧の行を読んだ時だけ学習される（flows/month.py L1855-1874, L2083-2091）。**行が一度も表示されなかった城は maxed に入り得ない**ため、いちじょうだにがゲーム内で既に上限でも台帳は候補と見なし続ける。
- スクロール終了条件は2系統（flows/month.py L1667-1676）: (i) `end_down and end_up`（カタログ両端の証明）、(ii) `since_new_row >= len(labels)+4`（新規行なしの一周）。カタログ端判定 `_chikujou_catalog_end`（L1492-1511）は「先頭カタログ城が先頭行」「末尾ボスを除く最終カタログ城が末尾行」を要求する。ch8 カタログ（hanjuku_chart.py L488-489）: `あるまむーん,おかざき,しらかわ,えど,おだわら,ながはま,いちじょうだに,しまばら,まつやま,ひめじ,ボス`。down 端は `ひめじ`（labels[-2]）であり、ひめじの所有は証拠からは不明。
- 一覧は所有城の部分集合を表示する: 最終 visible はカタログ index で {2,4,5,8}（しらかわ・おだわら・ながはま・まつやま）と非連続であり、えど(3)・いちじょうだに(6)・しまばら(7) が窓内に無い。docstring（L1436-1440）も「可視4行は章カタログの連続区間とは限らない（docich#5803）」と明記。各行の末尾「5」は `_chikujou_visible_maxed` が読むレベル桁と整合し、可視4城は全てレベル5表示。
- 「これいじょうのぞうちくはできませんぞ」は per-castle の増築不可表示として処理される（L2026-2072）。chosen=None のまま `ぞうちくなさいます` と hand 読取があれば `chikujou_leftover_refusal`（counts=2 と一致）へ進み、グローバルな上限とは推測しない設計（L2027-2028 コメント）。最終画面でこの文が まつやま5 の直後に続くのは、選択/カーソル位置の城（レベル5）への通知か前回拒否の残存文のいずれかであり、証拠だけでは帰属を確定できない。
- `castle_scan_exhausted` は「城を推測して確定せず戻る」fail-closed で、hold 後に B で月一メニューへ戻り月が終了した（L1674-1676, L1954-1955）。
- 証跡の欠落: `_chikujou_terminal_diagnostic`（month_audit.py L2694-2720）は hold metric から `visible/scrolls/stalled/castle/text/stage/screen_kind` のみを残し、`seen`/`missing`/`selected`/`direction`/`mode`（flows/month.py L1639-1642 で記録済み）を落とす。issue 描画（L6165-6177）も同じ範囲しか出さない。**走査中にいちじょうだにの行が一度でも表示・認識されたかは、この証拠からは判定不能**。

## 4. 判定

**(a) 実欠陥**

直接観測できた事実に基づく結論:

1. gold 9034 / reserve 30 で、台帳上 staffed・affordable・未試行の候補 `いちじょうだに` が残ったまま、`castle_scan_exhausted`（36 scrolls / stalled 0）の fail-closed 上限で築城を断念し、`month_done` で月が終了した。築城されなかった事実は decisions と chikujou_event の双方で一致する。
2. オーナー指示（2026-11-28、#5811 前例）により、fail-closed 上限到達で作業が失われた事象を (b) 設計どおりで終わらせない。同型事象の前例 #5704（VERIFY-5704.md / IMPLEMENT-5704.md）は「buildable 候補が残るのに一覧停滞で月を諦める」ことを実欠陥と判定し双方向走査へ修正済みであり、本件はその改良後（schema 3 / v1678）でも候補行を確認できずに作業を失った再発である。
3. (c) 誤検知ではない: 監査の `buildable` は台帳状態の忠実な写像であり、ランタイム自身が `castle_scan_exhausted` を記録している。台帳と実画面の乖離が原因だとしても、それは別の実欠陥（下記）であって監査の誤報ではない。

確定できない部分（結論の根拠から分離・推測として明示）:

- いちじょうだにの行が走査中に一度でも描画・認識されたかは、terminal_diagnostic が `seen`/`missing`/`selected` を落とすため証拠から判定不能。以下はいずれも証拠と整合する仮説であり、断定しない:
  - (推測1) ゲームの築城一覧にいちじょうだにが存在しない（所有・出馬状態の台帳が古い、またはゲーム内で既に増築不可）。この場合、選択→拒否/上限読取の経路が一度も走らず台帳が永久に候補と見なし続け、毎月同じアラートになる構造的欠陥。
  - (推測2) 行は描画されるがラベル照合・行認識に失敗している。この場合 `castle_list_unread` 系の wait が先行するはずだが、before 窓にその記録は無く（counts にも無し）、可能性は低いが窓外の観測は排除できない。
  - (推測3) スキャンの終端判定（`since_new_row >= len(labels)+4` または誤った catalog end）が候補行へ到達する前に発火した。end_down は未所有の可能性がある `ひめじ` を要求するため、所有城部分集合の一覧では到達不能で `since_new_row` 頼みになる構造があり得る。
- 「これいじょうのぞうちくはできませんぞ」がいちじょうだに個別の拒否なのか、レベル5行への通知/前回拒否の残存なのかも証拠からは確定できない（chosen=None の leftover_refusal 経路と整合）。

## 5. 機構側の改善指摘（オーナー指示に基づく）

1. **証跡の保全**: `_chikujou_terminal_diagnostic`（month_audit.py L2694-2720）と issue 描画（L6165-6177）に、hold metric が既に持つ `seen`/`missing`/`selected`/`direction`/`mode` と、各 `chikujou_scroll` の `observed_metric`（visible/seen/missing/action）を bounded な形で残す。現状では「候補行が一度も出なかった」のか「出たが認識/選択できなかった」のかを事後に区別できず、今回も判定不能となった。
2. **未出現候補の台帳照合**: 全走査を尽くしても候補行が確認できない城について、次月以降も無条件に候補扱いし続けると同一アラートが再発する。走査枯渇時に「一覧未出現」として bounded に記録し、所有・garrison・レベルの再観測機会へ繋ぐ経路の検討。
3. **終端判定の所有城モデル**: `_chikujou_catalog_end` の down 端は章カタログ末尾ボス直前（ch8 では `ひめじ`）を要求するが、築城一覧は所有城のみを表示する。未所有の境界城を要求する end は構造的に到達不能になり得るため、一覧の実到達範囲（連続 signature の一周）との整合を確認する。
4. **confidence の扱い**: `castle_scan_exhausted` は work loss を伴う fail-closed だが、`_build_chikujou_incident`（L2755-2770）の confidence 削減対象（held_for / menu_unreadable / affordability_unverified / reserve_skipped）に含まれず high で起票された。意図的かは要確認。

## 6. 検証上の制約

- fingerprint / incident_id のハッシュ再計算は未実施（§1。exec が読み取り系のみ許可）。式・入力はコードとレコードで確認済み。
- pytest 未実行（指示どおり。正否は CI）。
- handoff.md 未読（`DOCICH_HANDOFF_PATH` 未設定）。
- `evidence-5990.jsonl` は commit しない検証用写し。本ファイル VERIFY-5990.md のみを成果物とする。

## 検品ゲート追補

- fingerprint 再計算（ゲート実施）: raw `8|chikujou_available_at_end|chikujou_available_at_end` → `c79f3c63b7a8f78f` ✓（issue 値と一致）。
- incident_id 再計算（ゲート実施）: raw `g1373-b4c4126f|1373|chikujou_available_at_end|21-11|8` → `18250523827efe7fedfb` ✓（issue の occurrence と一致）。
- 結論 (a) 実欠陥を維持する。fail-closed 上限（castle_scan_exhausted、36 scrolls / stalled 0）で築城が失われた事象であり、2026-11-28 の owner 指示により (b) 設計どおりで終わらせない。#5704 の前例とも整合する。
- owner コメント（issue #5990、01:52:29 JST）との突き合わせ：owner は「欠陥の可能性が高いが、断定には証拠が足りません」とし、この occurrence の診断フレームは保存されていないため一覧の各スクロール位置を復元できないとしている。証拠不足の指摘は §4 の「確定できない部分」と一致するが、(a) の結論は fail-closed による作業損失そのものを指すもので、owner の frame 保存の次の一手（次のラウンドで owner 自身が実装）および修正 issue #5993 の証跡保全と整合する。
