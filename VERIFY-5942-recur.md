# VERIFY-5942-recur — docich#5942 修正後「再発」3件の read-only 再検証

対象: GitHub issue #5942 への monitor 投稿3件（fingerprint `027badaeab36deeb`）
目的: (A) 修正入り世代での真の再発か、(B) 修正前の出来事の遅延投稿かの判定

## 実施範囲と制約

- read-only。git の書き込み操作・gh CLI・GitHub/Slack 投稿は未実施。
- 入力: `evidence-5942-recur.jsonl`（本番 `soren_deadline_audit` の incident 3件）、
  `evidence-5942-monitor-lines.jsonl`（本番 `deadline_misplacement_monitor.jsonl` 対応3行）。
- 補助参照: `src/docich/soren_deadline_audit.py`、`src/docich/hanjuku/month_audit.py`、
  `scripts/systemd/docich-soren-deadline-audit.{service,timer}`、`ops/vm_actions/ensure_soren_deadline_audit_timer.sh`、
  `tests/test_soren_deadline_audit.py`、ローカルの soviet_now 参照 checkout
  （`/home/hatch/work/soviet_now-939/` = pre-#943、`/home/hatch/work/soviet_now-943/`、`/home/hatch/work/soviet_now/`）、
  および GitHub issue #5942 の公開ページ（webfetch、コメント全文）。
- **SHA-256 の実再計算は未実施**。この環境では python3 / node / perl / jq / sha256sum / date 等の
  実行系コマンドが全て拒否された（VERIFY-5936 と同じ制約。先のゲートは #5936〜#5942 の7件で
  fingerprint・occurrence の再計算一致を確認済み）。本検証ではハッシュに依存しない
  タイムスタンプ・フィールド照合で判定した。残る不確実性は「残る不明点」に記す。
- 作業用に `verify_5942_tmp.py` を worktree 直下へ作成したが、削除コマンドも拒否されたため残置。
  未追跡ファイルであり commit していない。

## 1. タイムスタンプ照合（各件）

各 incident で `created_at` = `decisions.before[0].at` = monitor 行の `ts` が一致することを
証拠ファイル上で直接確認した（3件とも同一値）。

| # | monitor ts | created_at / before.at | JST 換算（手計算） | turn | x | type | 実着地 top | 代替（安全x/top） | incident_id |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 1795085959 | 1795085959.0 | 2026-11-19 19:59:19 | 98 | 1.88 | 6 | 3.508 | x=3.0 / 2.704 | soren-deadline-9633e431370f8d47631c |
| 2 | 1795320698 | 1795320698.0 | 2026-11-22 13:11:38 | 75 | -1.5 | 10 | 3.436 | x=-3.0 / 3.325 | soren-deadline-4b3f2b7839a919859128 |
| 3 | 1795394324 | 1795394324.0 | 2026-11-23 09:38:44 | 68 | -2.8 | 11 | 3.39 | x=-0.97 / 3.26 | soren-deadline-f910828d7fbf4a0f89ea |

JST 換算は epoch 1767225600（2026-01-01T00:00Z）からの差分を手計算したもの。
依頼文の「19:59 / 13:11 / 09:38」と一致する。

## 2. `ts` の意味（発生時刻としての妥当性）

- monitor（soviet_now `deadline_misplacement_monitor.py`）の `append_event` は
  `{"ts": int(time.time()), ...}` を**イベント書き込み時の wall-clock** で付与する
  （pre-#943 版 `/home/hatch/work/soviet_now-939/deadline_misplacement_monitor.py` 252-256行、
  および `/home/hatch/work/soviet_now/deadline_misplacement_monitor.py` 243-248行で同一実装を確認）。
  履歴レコードの時刻を転記するのではない。
- 3件の monitor 行はいずれも `prev_pieces` / `curr_pieces` を持たず、incident 側も
  `prev_piece_count=0 / curr_piece_count=0`・`verification="monitor_status"`。
  これは soviet_now#943 以前の legacy event であり、docich audit は
  `_declared_safe_alternative()` fallback で受理する設計
  （`src/docich/soren_deadline_audit.py` 332-370行）。
- monitor は game_history をほぼ実時間で tail するため、`ts` ≈ 着地検出＝配置発生時刻とみなせる。
  ただし monitor の bootstrap（起動時に末尾300行を再処理）は**現在時刻の ts** でイベントを出すため、
  「古い ts = 確実に当時の発生」とは言えるが、逆に「ts 時点でゲームがそのコード世代だったか」は
  gitlink のマージ時刻との比較で別途判定する（次節）。

## 3. 修正マージ時刻との突合

| 出来事 | 時刻 (JST) | 根拠 |
|---|---|---|
| soviet_now PR #960 マージ（safe_postcondition lane 再適用 + geometry guard 分岐順） | 2026-11-30 17:40 | 依頼文の既知タイムライン（本検証では gh 未使用） |
| docich gitlink PR #5995（→ 81eaddff9）マージ | 2026-12-01 02:30 | 同上。ローカル git log でも `4ee6f22537 2026-12-01 02:23:58 +0900 chore(soviet_now): gitlink を 81eaddff9 へ進め` を確認 |

3件の発生時刻（11-19 / 11-22 / 11-23）は**いずれも修正マージの 1〜2 週間前**であり、
当時の本番 soren は #960 未適用の世代である。gitlink 更新（12-01 02:30）以前の出来事が
修正後世代で起きた可能性はない。

## 4. GitHub 側の対応確認

issue #5942 の公開ページを取得し、コメント18〜20が本検証の3件と一致することを確認した
（turn / x / piece type / top / 安全代替 x・top / `検証: monitor_status` / incident_id が
全て一致）。GitHub 表示日は "Dec 1, 2026"（UTC 日付）で、依頼文の投稿時刻
2026-12-02 06:01 JST（=12-01 21:01 UTC）・08:11 JST（=12-01 23:11 UTC）と整合する。
同 issue には 11-29〜12-01(UTC) にわたり計20件の「再発」コメントがあり、
今回の3件はその末尾3件である。

## 5. 遅延投稿の仕組み（コードから説明できる範囲）

- `build_incident()` は `created_at = event["ts"]`、すなわち **incident の created_at は
  監査実行時刻ではなく monitor イベントの発生時刻**（`soren_deadline_audit.py` 429-465行）。
  よって incident レコード上の日時は「いつ起きたか」であり「いつ投稿されたか」を示さない。
- 収集は systemd timer（5分毎）→ `soren_deadline_audit scan --spawn`
  （`scripts/systemd/docich-soren-deadline-audit.timer` `OnCalendar=*:0/5`、
  `.service` `ExecStart=... scan --spawn`）。スキャンは monitor ログ末尾最大8MBを読み、
  `event_identity`（canonical JSON・ts除外の SHA-256 先頭20hex）で seen 管理し冪等
  （`scan_log()` 583-692行、`MAX_LOG_BYTES=8MiB`、`MAX_SEEN_EVENTS=500`）。
- 確定ごとに `record_incident` で `hanjuku_month_audit.jsonl` へ追記し、
  `spawn_issue_filer` が detached 子プロセスで `month_audit file --incident <id>` を起動
  （`month_audit.py` 5282-5329行）。`file_issue` は同一 fingerprint の既存 issue #5942 へ
  occurrence コメントし、bot コメントから3600秒の cooldown
  （`COMMENT_COOLDOWN_BY_KIND['soren_deadline_misplacement']=3600`）と
  occurrence マーカー重複チェックを行う（7045-7122行）。
- `render_comment` は全コメントを「再発:」と題するため、**遅延投稿も見た目上は再発に見える**。

### 遅延の説明としてコード上成立する経路（本番未実測）

seen は monitor の全イベント行（status 不問）を消費し上限500件
（`_remember` は ignored にも記録）。monitor は着地ごとにイベントを書くため
500件は短期間で循環し、8MB tail に残る過去の `inappropriate` イベントは
seen から追い出されるたびに**再確定→incident 重複追記→filer 再spawn**される。
初回投稿が cooldown（3600秒）や spawn 失敗で欠けた incident は、
occurrence マーカーが無いため後のサイクルで初めてコメントされる。
これにより「数週間前の出来事が数日遅れで投稿される」挙動がコード上成立する。
実際 issue #5942 には 11-29 から 12-01(UTC) まで約20件のコメントが
時間をおいて drip しており、この経路と整合する。

ただし以下は本検証では確定できない（**不明**）:

- 本番 `logs/deadline_misplacement_monitor.jsonl` の実サイズ・増加速度
  （8MB tail が 11-19〜11-23 の行を 12-02 時点でまだ含むかは未実測）。
- 本番 `tmp/state/soren_deadline_audit/soren_deadline_audit.json` の
  `seen` / `last_scan` の実履歴（再確定サイクルが実際に起きたか）。
- 3件の初回 filing が cooldown / spawn 失敗 / その他で欠けたかどうか、
  および最初に確定された正確な時刻（incident に recorded_at 相当の項目が無い）。
- systemd timer の本番 enable 時刻（issue #5942 が 11-29 に起票されていることから
  少なくとも 11-29 までに filing 経路は稼働していたと推定されるが、厳密な起動時刻は未確認）。

## 6. ハッシュ再計算について

`event_identity()`（373-381行）と `FINGERPRINT`（68-70行）の式は
`VERIFY-5936.md` §2 と同一コードで確認済み。本検証では実行系が拒否されたため
SHA-256 の独立再計算は未実施。ただし以下の内部整合は全て取れている:

- fingerprint は kind 固定値であり3件とも `027badaeab36deeb`（設計どおり同一）。
- incident_id は3件とも `soren-deadline-` + 20hex で互いに distinct。
- monitor 行 ↔ incident `soren_event` ↔ GitHub コメント本文の数値
  （turn / decision_x / type / top_y / 代替 / decision_reason / deadline_y）が全件一致。
- `created_at = decisions.before[0].at = monitor ts` が3件とも一致
  （`build_incident` の `created = event["ts"]` と整合）。

ハッシュ不一致の可能性を排除はできないが、仮に digest が再計算と違っても
タイムスタンプの直接照合（§1〜§3）はハッシュに依存せず、結論を左右しない。

## 7. 結論

**3件とも修正前（soviet_now #960 マージ 11-30 17:40 JST より前、11-19 / 11-22 / 11-23）の
出来事が、監査パイプラインの遅延投稿で 12-02 未明(JST) に GitHub へ投稿されたものであり、
修正入り世代での再発ではない。**

- (a) 実欠陥（修正後再発）: **非該当**。発生時刻が修正マージより1〜2週間前。
- (b) 設計どおり / (c) 誤検知 の区別: 「再発」という見え方は誤検知（(c)寄り）だが、
  遅延投稿そのものは監査の increment scan + seen 循環 + one-shot filer + cooldown
  という現行設計の帰結であり、設計どおりの副作用とも言える。いずれにせよ
  **修正の有効性を否定する証拠ではない**。
- (d) 判定不能: ハッシュ未再計算・遅延の直接原因（seen 循環か初回 filing 欠落か）は
  本番 state 未参照のため不明だが、**発生時刻 < 修正マージ時刻**という決定的事実により
  「修正後再発ではない」判定は (d) にはならない。

### 推奨

- follow-up の実修正 issue 起票は**不要**（再発が確認できなかったため）。
- 任意の改善検討（別 issue 候補、今回の判定範囲外）:
  - `render_comment` の「再発:」固定タイトルが遅延投稿を再発に見せる点。
  - one-shot filer が cooldown/失敗で欠けた incident を seen が追い出した後の
    再確定サイクルでしか再投稿しない点（最大で日単位の遅延・重複 incident 行）。
  - incident に filing/recorded 時刻を持たせると遅延投稿の切り分けが容易になる。
