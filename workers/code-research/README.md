# docich-code-research

公開リポジトリのコードを調べて、**実際に読んだ行の完全一致引用**だけを根拠として返す
Cloudflare Worker。現時点ではどこからも呼び出されておらず、未デプロイ。

## 構成

```
POST /v1/code-research
  └ src/index.js      認証 → 入力検査 → リクエストごとに新しい Durable Object
      └ src/container.js  コンテナ起動 → 調査 → 必ず destroy
          ├ src/research.js  有限回のループと根拠の検証
          ├ src/llm.js       OpenAI 互換 API（Worker 側からだけ呼ぶ）
          └ src/sandbox.js   コンテナ内の固定コマンド（git / rg）
```

`src/auth.js` は Bearer 認証、`src/validate.js` は入力・LLM アクション・パスの検査。

## API

`GET /healthz` → `{"ok": true}`（認証なし）

`POST /v1/code-research`（`Authorization: Bearer <CODE_RESEARCH_TOKEN>`、`Content-Type: application/json`、本文 16KiB まで）

```json
{ "question": "…（1〜1024 文字）", "repos": ["azumag/docich"], "timeout_ms": 30000 }
```

`repos` は 1〜3 件で allowlist と完全一致。`timeout_ms` は省略可（5000〜40000、既定 30000）。

応答:

```json
{ "status": "ok", "notes": "取得資料 …\n完全一致引用: …", "sources": [
  { "repo": "azumag/docich", "path": "…", "line": 12, "quote": "…", "url": "https://github.com/…/blob/<sha>/…#L12" } ] }
```

| status | 意味 |
| --- | --- |
| `ok` | すべての根拠を検証できた |
| `partial` | `requireAllRepos` 指定時のみ。一部の repo の根拠がない（HTTP API からは指定できない） |
| `clarify` | 質問が曖昧 |
| `unavailable` | 時間切れ・上限超過・内部エラーなど |

HTTP エラーは 400 / 401 / 404 / 405 / 413 / 415 / 503（トークン未設定）。それ以外の失敗は
200 の `unavailable` になる。

## 環境変数

| 名前 | 種類 | 内容 |
| --- | --- | --- |
| `CODE_RESEARCH_TOKEN` | secret | 呼び出し元の認証。32 文字未満だと全リクエストが 503 |
| `LLM_API_KEY` | secret | LLM の API キー |
| `ALLOWED_REPOS` | var | 調査してよい `owner/repo` のカンマ区切り |
| `LLM_BASE_URL` | var | `https://…/v1` 形式。空のままだとコンテナを起動せず `unavailable` |
| `LLM_MODEL` | var | モデル名 |

secret は `wrangler secret put <NAME>` で登録し、ファイルには書かない。

## テスト

```sh
cd workers/code-research
npm test
```

依存パッケージはなく、`npm install` は不要。テストはネットワーク・本物の git・コンテナを使わない
（`exec`、`fetch`、`ctx.container` は偽物）。このディレクトリを対象にする CI はまだない。

## セキュリティ設計

境界として当てにしているもの:

- **コンテナに秘密を渡さない。** `start()` の `env` は空。`exec` の `env` は固定の `GIT_ENV` だけ。
  LLM の呼び出しは Worker 側で行う。
- **固定 argv。** シェルを使わず、LLM が決められるのは repo（allowlist 内）、固定文字列の検索語、
  制限した glob、manifest にあるパスと行範囲だけ。
- **manifest による絞り込み。** `git ls-tree` の通常ファイルのうち、dotfile と機密らしい名前を除いた
  ものだけを検索結果・読み取りの対象にする。
- **サーバ側の引用検証。** この調査で実際に `read` した行に `quote` が完全一致で含まれなければ回答全体を
  捨てる。`notes` は固定書式で、LLM の自由文は返さない。
- **上限。** 8 ラウンド、grep 4 回、read 4 回（1 回 80 行・16KiB）、プロンプト 80KiB、LLM 応答 64KiB、
  各コマンドに `timeout -k 2`。

境界として当てにしていないもの:

- `exec` の `user: "10001:10001"`。Cloudflare の文書では、`durable_object` スケジューリングの
  コンテナではこの指定はプロセスの権限を制限しない。
- コンテナのネットワーク。clone のために `enableInternet: true` で、宛先は絞っていない。

## `ctx.container`（Sandbox SDK 1.0 世代）を使う理由

Durable Object の `ctx.container` を直接使うと、`start` / `exec` / `destroy` だけで足り、
npm 依存を増やさずに済む。コンテナ内に常駐サーバも要らない（`sleep infinity` に `exec` する）。
引き換えに `scheduling_policy = "durable_object"` は公開ベータで、API が変わる可能性がある。

`cloudflare:workers` を import しないので、DO は RPC ではなく `stub.fetch()` で呼ぶ。

## Python 版（`src/docich/reply_research.py`）との差分

| | Python 版 | この Worker |
| --- | --- | --- |
| 隔離 | VM 上の bwrap | リクエストごとのコンテナ |
| ソース | 承認済み・ハッシュ固定の manifest を複製 | 実行時に allowlist の repo を shallow clone（HEAD の SHA を URL に固定） |
| Web 検索 | あり（search / fetch） | なし（コードのみ） |
| 検索 | なし（read のみ） | `grep`（rg、固定文字列）を追加 |
| 不正なアクション | その場で終了 | 1 ラウンド消費して続行 |
| 検証に失敗した回答 | その場で終了 | 不採用にして続行（返すのは検証済みだけ） |
| LLM | OpenCode CLI / API | OpenAI 互換 API |

## デプロイ前に確認が必要なこと（未検証）

- Cloudflare の文書では `max_instances` は `scheduling_policy = "durable_object"` で未対応。
  `wrangler deploy` が拒否する場合は `wrangler.toml` の該当行を外すか、方式を見直す。
- `wrangler deploy`、コンテナイメージの build、実コンテナ上の `exec` はまだ一度も実行していない。
