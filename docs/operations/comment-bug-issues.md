# コメント分類からの配信不具合Issue起票

Jev のコメント分類器が `stream_bug_report`（配信・コーナーの挙動に問題あり）と
判定したコメントを、重複排除つきで GitHub Issue にする経路。

## 有効化

`COMMENT_CLASSIFIER_BACKEND=jev` の環境では既定で有効。停止するときだけ
`.env` で次を設定する。

```sh
COMMENT_BUG_ISSUE_ENABLED=0
```

前提は次の 3 つ。満たさなければ何もせず、コメント処理はそのまま続く。

- `COMMENT_CLASSIFIER_BACKEND=jev`（分類器の backend が Jev）
- `gh` が chat worker の PATH にあり、対象 repo を操作できる認証がある
- `COMMENT_BUG_ISSUE_ENABLED` が `0` ではない（既定は有効）

| 変数 | 既定 | 意味 |
|---|---|---|
| `COMMENT_BUG_ISSUE_ENABLED` | `1` | Issue 起票の有効化（`0` で停止） |
| `COMMENT_BUG_ISSUE_REPO` | `azumag/docich` | 起票先 |
| `COMMENT_BUG_ISSUE_STATE_DIR` | `tmp/state/comment_bug_issues` | 重複排除・レート制限の状態 |
| `COMMENT_BUG_ISSUE_TEXT_MODE` | `redacted` | 伏字済み本文を Issue に引用。`none` で非掲載 |
| `COMMENT_BUG_ISSUE_EVIDENCE_DIR` | `tmp/state/comment_bug_issue_evidence` | 起票用の短期証拠（配信画像・固定動作要約）の保持先 |

## 重複排除と上限

- 正規化した本文の SHA-256 先頭 32 桁を fingerprint とし、同じ fingerprint の
  Issue は 1 つだけ作る。Issue 本文の `jev-comment-bug fingerprint=<fp>` マーカーで
  既存 Issue を探し、検索 index の遅延に備えて直近 100 件の一覧も確認する。
- 新規起票は 1 時間に 4 件、1 日に 12 件まで。
- `gh` 失敗時は 5 分間 retry を抑止し、状態を壊さず次回に回す。

## 本文の扱い

Issue は VM に入れないエージェントが読む前提で書く。起票時に次を載せる。

- 視聴者の報告（未信頼データとして引用）。秘密情報・スキーム付き/主なスキームなしURL・
  メール・電話番号・`-` や `.` を含む `@` 付きの名前・投稿者名を伏字にし、600字で切る。
  制御文字や幅ゼロ文字で区切った秘密情報風文字列も、伏字前に制御文字を外して検出する
- fingerprint、症状候補（音声・映像・コメント/字幕・worker/遅延・その他）、
  検出時刻、取得元、batch hash、診断 event id
- 症状候補ごとの「何を直せばいいか」
- 修正の手がかり: 検出時のメイン画面、本番 checkout のコミット、画面のゲームと症状に
  対応するコードの path、その path の直近の変更、公開監視ログの引き方、完了条件
- 受信時点に近い配信サムネイル（取得できた場合）。画像は GitHub の
  user-attachments へ upload され、Issue 本文へ埋め込まれる
- 受信時点の固定形式の動作要約（現在のゲーム・切替状態・作業中バナー・
  改善/A-B状態など。半熟英雄系では bounded な game-state メモも含む）

起票後は、切り離したプロセスが読み取り専用の `collect_diagnostics.py` を1回実行し、
「検出直後の本番状態」を Issue コメントへ1件追記する。載せるのは `corner_health` と
`hanjuku_live_status` が公開用に絞った固定の状態名と数値、停止中の worker 名、AI生成の
失敗数、配信エンコーダと送出の1分履歴、半熟英雄系の直近の判断名だけで、診断の生出力は
載せない。返信生成はこの処理を待たない。取得できなければ、できなかったことを追記する。
診断コメント自体が投稿前スキャンで弾かれた場合は、元本文を含まない固定の
「スキャンで省略した」通知だけを追記する。scanner自体を読めない場合は未走査の
通知も投稿せず、追記しない。

視聴者名は書かない。生のコメント本文と視聴者名は既存の restricted spool
（`tmp/diag_restricted_spool/<event_id>.json`、TTL 内）に残る。

証拠の収集も `COMMENT_BUG_ISSUE_ENABLED=1`・Jev backend・`gh` 利用可能な場合だけ行う。
証拠画像は分類前のコメント受信直後に取得し、`0600` の一時ファイルとして
batch hash 名で保持する。comment-screen の明示承認設定がある環境では、同じ
canonical scene の前後一致を確認したエンコード前X11画面を優先する。利用できない
環境では Twitch の公開配信サムネイルを縮退証拠に使う。upload 時は拡張子だけでなく
JPEG/PNG/GIF/WebP の magic bytes と 5 MiB 上限を検証する。動作要約は raw log ではなく、
既存のプロンプト用運用状態生成器が作る固定形式の bounded snapshot で、
`screenshot_source` と半熟英雄系の measured game-state メモを含め、本文全体を
投稿前スキャンする。画像 upload やスキャンに失敗しても Issue 起票自体は続行し、
その場合は metadata-only / 画像なしへ縮退する。証拠ファイルは 24時間または64件を
超えた分から best-effort で削除する。

GitHub の公開 Issue API には画像を直接 attach する公式REST操作がないため、画像だけは
`gh issue create --attach` と同じ user-attachments 受け口を host固定・redirect無しで
使う。custom/Enterprise の起票先へ誤送信しないよう、画像 upload は既定の
`azumag/docich` のときだけ行う。操作ログは画像としてではなく、bounded text
として Issue 本文へ直接入れる。この互換 upload が失敗しても起票は止めない。

本文の引用は 2026-12-26 に既定へ変更した（metadata だけでは、VM に入れない
エージェントが何を直すか判断できなかったため）。投稿前には `ops/vm_actions/secret_scan.py` で
走査し、clean でなければ本文を落として metadata だけで起票する。この metadata fallback
には直近変更のコミット件名を含めず、検証済みの固定メタデータと path / SHA だけにする。

## 失敗時

起票は fail-open。`gh` 不在、認証切れ、ネットワーク断、状態ファイル破損、
同時実行ロック競合のいずれでも、コメント返答の生成・再生は止まらない。
状態は `0600` の JSON で、fingerprint・Issue 番号/URL・時刻だけを保持する。

## 実装

- 呼び出し: `scripts/comment/comment.sh` の
  `_file_stream_bug_issues_from_classification`（診断 event 記録の直後）
- 本体: `src/docich/comment_classifier/incident_issue.py`
- 修正材料と診断の追記: `src/docich/comment_classifier/incident_materials.py`
- 画面取得: `src/docich/comment/screen_context.py`（承認済みX11 captureの再利用）
- テスト: `tests/test_comment_incident_issue.py` /
  `tests/test_comment_incident_materials.py` / `tests/test_comment_screen_context.py`
