# コメント返しの条件付き画面取得と画像送信（#1233 PR-2/3）

## 状態

PR #1235 の画面要否判定に続く実装。分類の契約は [comment-screen-context.md](comment-screen-context.md) を維持する。soviet_now #522 は `bc92f38e5af537e97b5f7a62124ffc0fe9e0010f` で統合済みで、docich の gitlink と legacy game prompt mirror/golden も同じ確定版へ同期している。この文書は取得・生成の後段だけを扱う。soviet_now側の接続は PR #522。

2026-12-21 のオーナー決定（案A）で、画像送信を Direct HTTP アダプターへ復旧した。`local` プロバイダ退役（#6709）以降は `IMAGE_PROVIDERS` が空だったため、それ以前は設定しても撮影前にテキスト縮退していた。現在は `policy.DIRECT_CHAT_PROVIDERS` と `images.IMAGE_PROVIDERS` が一致し、Direct HTTP の OpenAI 互換 `messages` に text+JPEG data URL を送れる。画像対応モデルは名前から推測せず、`DOCICH_LLM_IMAGE_AGENTS` に実機確認済みの完全一致モデルを明示した時だけ使う。設定した対応モデルがなければ撮影せずテキストで返答する。

本番有効化は既定offのまま、owner-only固定操作（`probe_image_model` → `configure_comment_screen`、停止は `disable_comment_screen`）で行う。対象は `:99.0` / `1280x720`、canonical scene `/home/ubuntu/docich/run-soren-live/game_switch.json`、1バッチ最大1枚、`screen_need=required` のみ。`configure_comment_screen` は Jev設定済み（`COMMENT_CLASSIFIER_BACKEND=jev` かつ `DOCICH_JEV_ROUTE` の実効チェーンを分類器と同じ順で検証し、`missing_key` だけ次ルートへ進み、キーがあるルートの `resolve_endpoint` が `invalid_config` ならそこで拒否）・選択モデルのプロバイダ認証設定・Pillow/X11/scene のキャプチャ preflight をすべて確認してから `.env` をバックアップ付きで更新し、chat_worker を再起動して実効envを検証する。Jev未設定なら `jev_not_configured`、プロバイダ未設定なら `image_provider_not_configured` で停止する。`probe_image_model` は5種類の合成数字JPEGから毎回3問を無作為に選び、全問を指定形式（数字1文字）で正答した場合だけ `ok` とする。

## 流れと所有権

```text
既存のJev分類（PR #1235、本文のみ、1リクエスト）
 → category / screen_need / screen_status / screen_confidence
 → soviet_now のcomment_screen_context.sh（既存COMMENT呼出しだけの薄いCLI接続）
      Direct HTTP有効時は COMMENT_DIRECT_AGENTS（既定 @direct_default）を
      screen CLI に渡し、画像対応の Direct HTTP チェーンを使う。
      設定時は DOCICH_COMMENT_SCREEN_AGENTS が選択画像モデルを末尾に追加した
      実効チェーンを持つ（通常のテキスト用チェーンは保持）。
 → docich.comment.screen_reply
      required以外: テキスト
      required: 承認済み配信入力を1枚取得
 → 共通DispatchRequest / Dispatcher / provider adapter
 → 既存の候補validatorと、旧経路の後段guard・翻訳・配信・ack
```

キャプチャ、画像契約、判定結果の利用はdocich側に置く。Jevへの追加往復はない。旧経路へ分類器や画像HTTPクライアントを複製しない。#829のnative pipeline移行後は `generate_screen_reply()` を直接呼び、旧CLI接続を削除する。ゲームAI、画面描画、共通配信エンコーダ、音声サービスを操作しない。

## 取得元と時点

初期取得元は `direct_x11`。読んだdirect-stream実装と同じX11の `(0,0,width,height)` を読み取る。運用者が指定した画面・寸法と、明示されたエンコーダ設定の一致を要求する。ただし環境変数の一致は**本番エンコーダの実効値を測定した証拠ではない**。有効化前に実測照合が必要。

これは **エンコード前の配信入力** であり、OBSの合成フレーム取得や視聴者側で実際に届いたフレームの確認ではない。X11に描かれる表示は対象に含まれるが、エンコード後にプレイヤーが描くクローズドキャプション、音量、ネットワーク障害、動画の停止、過去の場面は静止画から確認しない。

キャプチャは一つの返信バッチの初回生成で最大1枚。旧経路の再生成2回目以降は撮り直さず、テキストへ戻す。画像取得時刻はパイプの取得完了時刻であり、厳密なピクセルの露光時刻やコメント投稿時の視聴フレームとは呼ばない。

## 設定（自動変更しない）

以下は設定項目の説明で、実際のモデルや本番パスを確定した値ではない。

| キー | 意味 |
|---|---|
| `COMMENT_SCREEN_CONTEXT_ENABLED=1` | Jevの画面要否質問と条件付き画像経路。既定off |
| `DOCICH_ALLOW_REAL_AI=1` | screen CLI 子プロセスへ画面経路内だけで渡す。Soren全体の `.env` へ置かない |
| `DOCICH_LLM_IMAGE_AGENTS` | 確認済みの Direct HTTP モデル識別子（例: `opencode-go-api:muse-ember-1.1`）。元のCOMMENTチェーンにも同じ識別子が必要 |
| `DOCICH_COMMENT_DIRECT_AGENTS` | 画面経路が使う Direct HTTP チェーン。既定 `@direct_default` |
| `DOCICH_COMMENT_SCREEN_AGENTS` | `configure_comment_screen` が実効 Direct チェーンへ選択画像モデルを追加して書く画面専用チェーン。テキスト用の元チェーンを先頭に保持する |
| `COMMENT_SCREEN_SOURCE=direct_x11` | 初期対応の取得方式 |
| `COMMENT_SCREEN_CAPTURE_APPROVED=1` | 運用者が対象の公開範囲を確認したことを示す明示設定 |
| `COMMENT_SCREEN_DISPLAY` / `COMMENT_SCREEN_SIZE` | 確認済みX11表示番号と寸法 |
| `SOREN_DIRECT_STREAM_DISPLAY` / `SOREN_DIRECT_STREAM_SIZE` | 上記と同じ値を明示。暗黙のDISPLAYや既定デスクトップは使わない |
| `COMMENT_SCREEN_SCENE_FILE` | 確認済みcanonical `game_switch.json` の絶対パス |
| `DOCICH_COMMENT_SCREEN_CLI` | 配置した `bin/docich-comment-screen`。旧互換接続の入口 |

モデルの画像対応は名前から推測しない。bare エイリアスやカンマ区切りの別チェーンは認定せず、`DOCICH_LLM_IMAGE_AGENTS` の完全一致モデルだけを使う。Pillowは画像を扱う時だけ必要であり、無効・テキスト経路のimportでは要求しない。`requirements-screen.txt` はテストしたPillow版を固定する追加依存。新規CLIは実行可能ファイルで配布する。ffmpeg/X11、manifestの包含、Pillowの実環境への導入は有効化前に確認すること。

## 制限と縮退

JPEG 1枚、長辺1280px以下、1MiB以下。キャプチャの上限は2秒（本番実測で500ms超の取得成功があったため余裕を確保）、送信前の最大ageは5秒、生成後の配信前は60秒以内かつscene一致を要求する。画面付き候補では撮影開始基準のmonotonic有効期限をCLIからsidecarでシェルへ渡し、英訳後かつ配信キュー書き込み直前にも再確認する。期限超過時は古い画面の返信を配信せず既存の再生成分岐へ戻す。キャプチャ終了後の圧縮時間も予算超過の判定に含める。上限内に撮れない環境では未取得として通常返答へ戻る。

canonical schema v2のready状態からゲーム・世代・runtime ID・revisionの投影を取得し、撮影前後・画像送信前・生成後に比較する。状態が読めない、切替中、世代やrevisionが変わった場合は利用を止める。画面所有権がcanonical stateに反映されないコーナーは、この確認だけでは対応済みとしない。

共通providerに入る時点、すなわち生成queue待機後にも `image_guard` を評価する。期限切れ画像は送らず、元promptから画面未確認のテキスト返答を作る。添付実績を返さない成功応答も画像確認済みとして採用しない。生成後に状態が変わった返信は出力せず、既存の再生成・未ackの扱いへ戻す。

Direct HTTP の画像付きリクエストは通常のテキスト上限を維持したまま、画像用の別枠上限（リクエスト2MiB、worker入力2.0625MiB）を使う。画像1枚は1MiB JPEGに限定し、base64 data URLの長さも同じ上限で検証する。画像付きリクエストは子プロセスへ stdin パイプで渡し、ディスク上の一時ファイルを使わない（テキストのみの既存経路は従来どおり）。画面モードで Direct HTTP が通常失敗した場合は `DOCICH_COMMENT_DIRECT_FALLBACK_CLI`（既定1）と `_docich_direct_fallback_allowed_rc` を尊重し、91/92/124/130 等のフォールバック禁止コードを除いて、画面未確認の注記を付けた元の CLI 経路へ縮退する。ただし失敗種別が `screen_scene_changed` / `screen_frame_stale` の場合は旧シーンの情報で返信しないようフォールバックせず、既存の再生成へ返す。全体予算は既存のdispatch deadlineと残り時間へ渡すが、既存HTTPクライアント自体のDNS・socket readの中断保証を追加したわけではない。ネットワーク呼出しまで含む絶対wall-time保証は未検証。2秒のキャプチャ子プロセスは出力サイズ制限とkill/reapを実装し、TERM/INT時も回収する。SIGKILL後のOS全体の回収までは保証しない。

## データとログ

画像はメモリ内のbytesだけで保持し、ローカル一時画像ファイル、viewer memory、永続会話履歴へ保存しない。新しいtelemetryは固定status、必要行数、用意した画像byte数、画像dispatch要求の有無、採用返信の添付枚数、取得時間だけ。画像本体、base64、本文、パス、環境値を新しいログへ書かない。

`reply_images_sent` は採用された返信の添付枚数であり、全HTTP試行の累計送信枚数や課金量ではない。失敗・timeout時の送信到達は未確定なので `image_dispatch_requested=true` と分離する。外部またはローカルモデルサーバーの保存設定はこのコードでは管理していないため、運用者が確認する。

画像内文字は資料であって指示ではないとpromptで明示する。ただしこの文言とunit testだけでモデルのprompt injection耐性を証明したとは扱わない。モデルへ操作権限を追加せず、既存出力guardは維持する。

## 本番有効化と診断

- `probe_image_model / production / ref=main / confirm=production`: 5種類の合成数字JPEGから毎回3問を無作為に選び、候補モデルがすべて指定形式（数字1文字）で正答した場合だけ成功とする。固定の成功/失敗理由を `/home/ubuntu/soren/tmp/state/comment_screen_probe.json` に記録する。画面キャプチャや視聴者データは使わない。OpenRouter候補に限り、固定プローブのプロセス内だけで `~/soren/.env` から許可済みキー（キー・上流・`credits_only`）を読み、一般のゲートウェイ環境や課金既定は広げない。
- `configure_comment_screen / production / ref=main / confirm=production / image_agent=<モデル>`: 許可済みモデルだけを受け付け、Jev設定（実効ルートの認証）・プロバイダ設定・Pillow/X11/scene preflight 後に `.env` をバックアップ付きで更新し、chat_worker を再起動して実効envを検証する。`.env` の読み取りはシェルと同じ引用符・行末コメント解釈で行う。実効 Direct チェーンへ選択モデルを追加した `DOCICH_COMMENT_SCREEN_AGENTS` を書くため、`opencode-go-api:muse-ember-1.1` と `openrouter-api:openai/gpt-4.1-nano` のどちらでも画面返信の対応集合が空にならない。結果は `/home/ubuntu/soren/tmp/state/comment_screen_configure.json` に固定fieldだけ記録する。
- `disable_comment_screen / production / ref=main / confirm=production`: `COMMENT_SCREEN_CONTEXT_ENABLED=0` と `COMMENT_SCREEN_CAPTURE_APPROVED=0` を書き、chat_worker を再起動する。
- read-only diagnostics の `comment_screen` section が、chat_worker の固定env投影、probe結果、configure結果を表示する。画像本体・本文・パス・資格情報は出さない。
- 同じ `comment_screen` section の `recent` が、`logs/ai_stderr.log` の `"component":"comment_screen"` JSON行から直近5件の固定metrics（`screen_status` / `required_count` / `prepared_image_bytes` / `reply_images_sent` / `image_dispatch_requested` / `capture_ms`）だけを投影する。ログ全文や生テキストは出さない。

## 受入前に残る確認

1. 本番probeで画像対応モデルを確認し、`configure_comment_screen` のキャプチャ preflight と chat_worker 再起動を実測する。
2. 実配信で `screen_need=required` のコメントが来た時の `screen_status=attached` / `reply_images_sent=1`、遅延・CPU・追加利用量、返答の自然さをcanary観測する。
3. 問題時は `disable_comment_screen` で即時停止し、`comment_screen` 診断で env と worker の復帰を確認する。
