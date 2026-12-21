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
| `COMMENT_BUG_ISSUE_TEXT_MODE` | `none` | `redacted` で伏字済み本文を Issue に引用 |

## 重複排除と上限

- 正規化した本文の SHA-256 先頭 32 桁を fingerprint とし、同じ fingerprint の
  Issue は 1 つだけ作る。Issue 本文の `jev-comment-bug fingerprint=<fp>` マーカーで
  既存 Issue を探し、検索 index の遅延に備えて直近 100 件の一覧も確認する。
- 新規起票は 1 時間に 4 件、1 日に 12 件まで。
- `gh` 失敗時は 5 分間 retry を抑止し、状態を壊さず次回に回す。

## 本文の扱い

既定（`none`）では、Issue には次だけを書く。

- fingerprint、症状候補（音声・映像・コメント/字幕・worker/遅延・その他）、
  検出時刻、取得元、batch hash、診断 event id

視聴者名は書かない。生のコメント本文は既存の restricted spool
（`tmp/diag_restricted_spool/<event_id>.json`、TTL 内）だけに残る。

`COMMENT_BUG_ISSUE_TEXT_MODE=redacted` を明示した場合だけ、秘密情報を伏字にした
本文を未信頼データとして引用する。投稿前には `ops/vm_actions/secret_scan.py` で
走査し、clean でなければ本文を落として metadata だけで起票する。

## 失敗時

起票は fail-open。`gh` 不在、認証切れ、ネットワーク断、状態ファイル破損、
同時実行ロック競合のいずれでも、コメント返答の生成・再生は止まらない。
状態は `0600` の JSON で、fingerprint・Issue 番号/URL・時刻だけを保持する。

## 実装

- 呼び出し: `scripts/comment/comment.sh` の
  `_file_stream_bug_issues_from_classification`（診断 event 記録の直後）
- 本体: `src/docich/comment_classifier/incident_issue.py`
- テスト: `tests/test_comment_incident_issue.py`
