# ADR 0008: 外部オフロード優先（Offload-First）と VM 単体フォールバックの境界設計

- 状態: **方針確定（2026-12-17）**。本 ADR は方針と判断基準だけを定める。コード・設定・本番 `.env`・systemd は変更しない。§6 の各段階は独立 PR・独立ゲートで進める。
- 関連: [ADR 0001](./0001-worker-capability-separation.md)（worker 権限分離）、[ADR 0002](./0002-opencode-db-retention.md) / [ADR 0006（opencode session）](./0006-opencode-session-file-retention.md)（opencode セッション管理）、[ADR 0006（soviet_now 境界）](./0006-soviet-game-only-repository-boundary.md)、[ADR 0007](./0007-direct-stream-single-owner-supervisor.md)（直接配信エンコーダー境界）、docich #6709（Direct HTTP 層の正規化と `local` provider の一時撤去）
- 方針: 平常時は推論・調査・生成を外部へ出して VM を軽く保つ。外部サービスが全面停止しても、配信プラットフォーム接続を除いて配信本体を止めない。

## 1. 基本原則（Offload-First / Graceful Fallback）

1. **平常時（Primary）は外出しする。** LLM 推論・Web 検索・外部データ取得は外部サービスへ出し、VM の CPU・メモリ・ディスク負荷を低く保つ。
2. **外出しの標準はステートレスな直接 HTTP API とする。** 対象は `src/docich/llm/direct_http.py` と `*-api` provider（`DIRECT_CHAT_PROVIDERS` = `amd-api` / `openrouter-api` / `vercel-api` / `cloudflare-api` / `sarashina-api`）。`opencode CLI` 呼び出しは、VM 上でプロセスを起動し、セッション DB（ADR 0002 / 0006）へ書き込む。この負荷を減らすため段階的に縮退・削減する。
3. **外部が落ちても配信本体は止めない。** 例外は配信プラットフォーム接続（Twitch / Kick / Discord の送受信）だけで、これは外部が落ちれば当然止まる。それ以外の外部サービスが全面停止したときは、映像・ゲーム進行・VOICEVOX 読み上げ・コメント処理を VM 単体で続ける。
4. **黙ることは正当な着地先である。** 外部が無いときに無理に何かを生成せず、無音・字幕なし・コーナー見送りで着地してよい。ただし「黙った」ことは状態・診断から分かるようにする。

## 2. 3 層の責務境界

| 層 | 内容 | 外部 API | 停止の扱い |
| --- | --- | --- | --- |
| **Layer 0: VM コア** | ゲーム本体と操作（決定論 bot）、画面描画・共通オーバーレイ、配信エンコーダー（ADR 0007）、ローカル VOICEVOX、音声・コメント・出力キュー管理 | **直接呼ばない** | 絶対に止めない |
| **Layer 1: VM 内フォールバック** | 外部が使えないときだけ動く縮退経路。下の Tier A → Tier B の順で縮退する | 呼ばない | 異常時のみ稼働 |
| **Layer 2: 外部サービス** | クラウド LLM（`cloudflare-api` / `amd-api` / `openrouter-api` / `sarashina-api` / `vercel-api`）、JEV 分類、Cloudflare / Exa Web Search、外部データ API（気象庁・論文・文明観察・衝立将棋の公開棋譜等）、既存の `opencode CLI` 経路 | 呼ぶ | 落ちてよい上乗せ |

### Layer 1 の縮退順

- **Tier A（負荷ゼロ・最優先）**: 決定論テンプレート実況、ローカルキャッシュ・保存済みアーカイブの再生、無音、外部前提コーナーの見送り、裏方ジョブ（`improve_agents` 等の改善ループ）の見送り。
- **Tier B（必要箇所のみ・オンデマンド）**: コメント返答や会話など、決定論だけでは不自然な箇所に限り VM 内ローカル LLM を使う。**現時点では未実装の目標**である（§5.2）。

Layer 0 の構成要素は Layer 1 / 2 の失敗を待たない。たとえば半熟英雄のキー送信は決定論 bot だけが行い、LLM は操作経路の外で非同期に提案するだけである（`config/games/hanjuku-hero.toml` の `[hanjuku.chart_adjust]` 注記）。

## 3. 境界契約（外部呼び出しの必須ルール）

1. **呼び出し口を一本化する。** LLM 呼び出しは `src/docich/llm/` ゲート（`docich.llm.dispatch` → `providers.call_agent`）へ統一する。コーナーごとに独自の CLI を呼ぶこと、`eloop_lib.sh` 経由で新しい呼び出しを追加することは禁止する。既存の `eloop_lib.sh` 経由（§4.3）は移行対象として扱い、増やさない。
2. **タイムアウトと着地先を必ず組で持たせる。** すべての外部呼び出しは有限の壁時計タイムアウトと、失敗時の Layer 1 着地先（Tier A または Tier B）を持つ。PR では「どこで時間切れになり、どこへ着地するか」を書く。着地先が「コーナー見送り」なら、その見送りが前の画面への復帰まで含めて成立することを示す。
3. **サーキットブレーカーと一括オフライン切替を目標にする。** 現在は `src/docich/llm/backoff.py` のファイルベースバックオフ（provider ごとの rate limit 待機と失敗連続回数）がある。これに加えて、外部の全面障害時や検証時に **1 つのフラグで Layer 0＋1（VM 単体モード）へ強制切替**できる仕組みを目標にする。現状 `src/docich/llm/` にこのスイッチは無い（`grep -i offline src/docich/llm/` で該当なし、2026-12-17 確認）。

## 4. 現行コードベースの棚卸し（2026-12-17、`origin/main` 304fcece12 のコードで確認）

ここに書くのはリポジトリのコードと設定ファイルで確認した事実である。toml の値はリポジトリの既定値で、本番で実効する値の証拠ではない（§4.5）。

### 4.1 すでに Layer 1 の逃げ道がある機能

| 機能 | 外部依存（Layer 2） | 逃げ道（コードで確認） | 限界 |
| --- | --- | --- | --- |
| コメント分類 `src/docich/comment_classifier/` | JEV（`COMMENT_CLASSIFIER_BACKEND=jev` のとき） | `classify_file()` は常にローカル heuristic（`heuristic.baseline`）を先に計算し、JEV が失敗すれば heuristic の行をそのまま残す | なし（Tier A で完結） |
| 衝立将棋の感想戦 `tsuitate_narration.py` / `tsuitate_review.py` | 公開棋譜（`beta.tsuitate.info`）、`[tsuitate_corner] review_agents` | 棋譜取得は失敗で `None`（fail closed）、文章は `fallback_text()` の決定論感想戦へ戻る（kind=`fallback`） | 対局そのものが外部の衝立将棋 BOT 制御 API に依存し、確認できなければ `AdapterError`（§4.2 と同型） |
| AI 探偵ミステリー `mystery_narration.py` | `narration_agents`（既定 `""`） | 空なら決定論文だけ。生成失敗も `fallback` へ戻る | なし |
| PAPER コーナー `paper_corner.py` | `script_agents` / `improve_agents` | `_ensure_fallback_script()` が各スロットのオフライン文（`render_fallback`）を最初に用意し、AI が無い・失敗したスロットはそれを読む | 改善ジョブは Layer 2 依存（見送りでよい） |
| 時事ニュース `jiji_news_briefing.py` / `jiji_news_program.py` | 見出し取得、`script_agents` | 生成結果が空・異常なら `_fallback_speech_text()` の決定論文。速報は保存済みアーカイブから選ぶ | 未解説アーカイブが尽きると `AdapterError`（見送り） |
| 天気 `weather.py` / `adapters/weather_program.py` | 気象庁 JSON（固定ホストのみ） | 15 分キャッシュ（`CACHE_TTL = 15 * 60`） | 「No provider fallback」。期限切れの予報は意図的に読まない。15 分を超える気象庁障害ではスナップショットが stale になり `AdapterError`（見送り） |
| 半熟英雄の実況 `[hanjuku.narration]` / `[hanjuku.scene_commentary]` / `[hanjuku.periodic_commentary]` | LLM（§4.3） | 生成失敗・期限切れ・材料不足は**無音**（固定文へ戻さない、toml 注記） | 無音は正当な Tier A 着地 |

### 4.2 逃げ道が欠落している・弱い機能

| 機能 | 外部依存（Layer 2） | 失敗時の現状（コードで確認） | 欠けているもの |
| --- | --- | --- | --- |
| LLM ゲート `src/docich/llm/` | 全 provider | provider ごとのバックオフ（`backoff.py`）だけ。`local` / `local:*` は `policy._parse_one()` が「local providerは廃止されました」で拒否する（#6709 で一時撤去、fail closed） | VM 内 LLM（Tier B）と一括オフライン切替（§3.3） |
| Discord 会話 `discord_chat.py` | direct chat API | 送信前に失敗すれば固定の通知文 `FAILURE_REPLY`（「今は返答を作れませんでした。…」）を返す | 会話の中身の代替（通知文は「失敗した」と伝える Tier A であり、正当な着地ではある） |
| 字幕翻訳 `cc_translation_adapter.py` | 上流 provider chain | 上流を共有期限内で順に試し、全滅すると 502。配信は止まらず字幕が出ないだけ | 翻訳の代替（字幕なしは正当な Tier A 着地）。下流の表示側の挙動は未確認 |
| native RADIO `radio/consumer.py` / `radio/script.py`（opt-in） | direct API | 失敗は型付き status（`bridge_error` 等）で返し、「旧生成へ黙って戻らない」設計 | 代替原稿（無音は正当な Tier A 着地） |
| 配信コメント返答・ラジオの参照実行 `chat.py` | soviet_now の shell dispatcher 経由の LLM | `chat.py` は参照実行ラッパーで本番経路ではない（§4.3）。本番のコメント・ラジオ生成は soviet_now 側 | 外部停止時の挙動はこのリポジトリから確認できない |
| 論文コーナー `adapters/research_paper_program.py` | 論文 discovery・一次資料・LLM 下書き | どれかが取れなければ開始時に `AdapterError` | キャッシュ・保存済み回の再生（catalog は `manual_only = true`） |
| 新コーナー `adapters/new_corner_program.py` | `draft_agents`（direct API） | `draft_agents` 未設定または record 生成失敗で `AdapterError` | 保存済み回の再生 |
| 文明観察 `adapters/ai_civ_observer_program.py` | 外部の観察データ、`narration_agents` | passive observation が取れなければ `AdapterError` | 保存済み回の再生（catalog は `manual_only = true`） |

補足:

- **Tier B は「欠落」ではなく未実装の目標である。** 撤去前の `_local()` の既定接続先は tailnet 上の Ollama で、そのアドレスは `bench/results/2026-10-09_rtx3060_smoke.json` で Windows デスクトップ（RTX 3060）と記録されている。つまり VM 内で完結する LLM 経路は、これまで一度も無かった。
- 開始時の `AdapterError` を GameSwitch がどう巻き戻すかは、失敗分類の定数（`start_failed` / `rollback_failed` 等）だけ確認した。巻き戻しの経路そのものと、ローテーションが次候補へ確実に進むかは未確認（§4.5）。

### 4.3 現在も `opencode CLI` を呼んでいる経路

**判定根拠**: `src/docich/llm/providers.py:309` は provider が `amd` / `openrouter` / `opencode` / `opencode-go` / `vercel`（`-api` なし）のとき `_opencode()`（`opencode run` の子プロセス）を呼ぶ。つまり **`-api` の付かない `amd:` は opencode CLI 経路**である。`src/docich/` で opencode バイナリを起動するのは `llm/providers.py` と `reply_research.py`（`reply_research_bridge.py` はその隔離実行の中継）。`src/docich/` 外では `ops/self_repair/broker.py` が `/snap/bin/opencode run` を直接呼ぶ（稼働状態は未確認）。`scripts/` と soviet_now 側は網羅的には調べていない。

| 場所 | 値（リポジトリ既定） | 備考 |
| --- | --- | --- |
| `src/docich/llm/chain_defaults.py` `_AI_COMMON_AGENTS` / `_MODEL_IMPROVE_LIST` / `_PEAK_HOURS_AGENT_PREFERENCE` | すべて `amd:` / `opencode-go:` | **全レーンの既定チェーン**の生成元で、影響範囲が最も大きい |
| `config/docich.soren-live.toml` `[paper_corner] script_agents` / `improve_agents` | `amd:` + `opencode-go:` / `opencode:` | direct 版 `direct_script_agents` / `improve_direct_agents`（`cloudflare-api`）は `DOCICH_PAPER_*_DIRECT_ENABLED=1` のときだけ使われる |
| 同 `[tsuitate_corner] review_agents` | `amd:DeepSeek-V4-Flash` | |
| 同 `[jiji_news_corner] script_agents` | `amd:DeepSeek-V4-Flash` | |
| `config/games/hanjuku-hero.toml` `[hanjuku.chart_adjust] agents` / `[hanjuku.periodic_commentary] agents` | `amd:` + `opencode-go:` | `direct_agents = ""` |
| `config/games/hanjuku-speedrun.toml` 55 行 / 95 行 `agents` | `opencode-go:` + `amd:` | 別管理のため段階 2 の移行対象外（変更・同期しない） |

`eloop_lib.sh`（soviet_now の shell dispatcher）に依存する経路は次のとおり。

- `src/docich/chat.py`: soviet_now の `generate_comment_response` / `_radio_generate_and_play` を呼ぶ**参照実行ラッパー**で、本番のコメント生成経路ではない（docstring）。本番のコメント・ラジオ生成は soviet_now の `eloop_lib.sh` 側にあり、ADR 0006（soviet_now 境界）第 4 段階で**未移行**。
- `src/docich/hanjuku_scene_worker.py` `generate_prompt()`: `scripts/hanjuku_scene_generate.sh` を通して soviet_now の shell dispatcher を参照実行する。`amd:` を含むときは AMD の鍵を環境へ渡す。
- soviet_now 側 shell の実際の provider 解決は、このリポジトリの外にあり**未確認**。

### 4.4 `reply_research.py` の扱い

- 平常時は Direct Web 経路を使う。対象は単一会話向けの `direct_web_research()`（`DOCICH_REPLY_WEB_DIRECT_ENABLED=1` かつ scope=`web`）と、コメントバッチ向けの `comment_classifier/web_batch.py`（OpenCode を起動しない）。
- `reply_research.py` 内の OpenCode 隔離調査（bwrap 内の `opencode run`）は、`DOCICH_REPLY_OPENCODE_MODEL` / `DOCICH_REPLY_OPENCODE_API_KEY` が無ければ `authentication_unavailable` を返して動かない。
- **当面は現状維持する。** 予備のフォールバック手段として削除せず、本番で動いている `opencode CLI`（§4.3）の整理を優先する。RESEARCH ラベルは `policy.direct_label_allowed()` で direct API を使えない（§5.1）ため、ここを動かすには方針変更が別途要る。

### 4.5 VM・本番で未確認のこと（本 ADR の前提にしない）

- 本番 `.env` が上書きしている実効チェーン（`AI_COMMON_AGENTS`、`RADIO_AGENTS`、`BATCH_COMMENTARY_AGENTS`、`HANJUKU_PERIODIC_AGENTS` 等）。本番 `.env` は toml の既定値を上書きしうるため、§4.3 の表は「リポジトリが既定で opencode CLI を指している箇所」であって、本番の呼び出し実績ではない。
- `DOCICH_REPLY_WEB_DIRECT_ENABLED`、`DOCICH_REPLY_OPENCODE_MODEL`、`DOCICH_PAPER_SCRIPT_DIRECT_ENABLED` 等の本番値。`ops/vm_actions/reply_radio_cloudflare_rollout.sh` は `DOCICH_REPLY_WEB_DIRECT_ENABLED=1` を設定するが、適用状態は未確認。
- コーナー開始時の `AdapterError` の後、ローテーションが次候補へ確実に進むか、失敗スロットとして停滞するか。
- 外部全面停止時の VM 単体負荷（Tier B を入れる余地があるか）。
- `cc_translation_adapter` が 502 を返したときの字幕表示側の挙動。

## 5. 判断基準

### 5.1 `opencode CLI` 呼び出しを「残す／Direct HTTP へ寄せる／廃止する」の判定

| 判定 | 条件 | 例 |
| --- | --- | --- |
| **Direct HTTP へ寄せる**（既定） | 1 回の補完で済む生成（実況・原稿・要約・分類）で、ラベルが `COMMENT` / `RADIO` / `CORNER` / `IMPROVE` のいずれか、かつ `RESEARCH` / `PREPASS` を含まない（`direct_label_allowed()`） | `chain_defaults.py` の各既定、PAPER / 衝立 / 時事 / 半熟実況の `amd:` チェーン |
| **残す**（当面） | ツール実行・ファイル参照・隔離サンドボックスなど CLI エージェントの機能そのものが要る、または RESEARCH / PREPASS ラベルで direct が方針上禁止されている | `reply_research.py` の OpenCode 隔離調査（予備）、改善ループのうちエージェント的にコードを読む処理 |
| **廃止する** | Direct HTTP 版が本番で稼働実績を持ち、CLI 版がフォールバックとしても呼ばれていないことを実測した | 寄せた後の旧 `amd:` / `opencode-go:` 既定値 |

寄せる作業の注意点:

- **チェーン単位で置き換える。** `parse_agents()` は direct provider と CLI provider の混在を「direct chat のfallbackは明示したbounded direct APIだけに限定されます」で拒否する。先頭に `*-api` を 1 つ足すことはできず、そのチェーン全体を `*-api` だけで組み直す必要がある。
- `amd:` を `amd-api:` に替えるには、direct 側の上流設定（`DOCICH_CHAT_AMD_UPSTREAM` と鍵）が実効環境にあることを先に確かめる。

### 5.2 Tier B（VM 内ローカル LLM）を入れる条件

Tier B の導入は本 ADR では決めない。次のすべてを満たす別 PR で判断する。

1. #6709 の `local` 拒否を解除する明示的な決定（オーナー承認）。
2. 接続先が **VM 内**であること。撤去前の `local` の既定接続先は VM 外の Windows デスクトップだった（§4.2 補足）ので、同じ接続先での復活は Tier B にならない。
3. 外部全面停止の条件で VM の CPU・メモリの余裕を実測し、配信エンコーダー・ゲーム・VOICEVOX（Layer 0）を圧迫しないことを示す。
4. 呼び出し箇所をコメント返答・会話に限定し、常駐させない（オンデマンド起動か、異常時だけの起動）。

## 6. 機能カテゴリ別の縮退ポリシーと段階的移行計画

### 6.1 カテゴリ別の着地先

| カテゴリ | 層 | 平常時 | 外部停止時の着地先 |
| --- | --- | --- | --- |
| ゲーム本体・操作・画面・エンコーダー・VOICEVOX・キュー | Layer 0 | VM 内 | 変わらず継続 |
| 配信プラットフォーム送受信（Twitch / Kick / Discord） | 対象外 | 外部 | 止まる（本 ADR の範囲外） |
| コメント分類 | L2 → L1 Tier A | JEV | ローカル heuristic（実装済み） |
| コメント返答・会話（配信コメント、Discord） | L2 → L1 | direct API / shell dispatcher | 当面は無音、または固定の通知文（Discord の `FAILURE_REPLY`、実装済み）。Tier B は §5.2 の条件を満たしたときだけ |
| ラジオ・実況（半熟実況、ラジオ原稿） | L2 → L1 Tier A | direct API / CLI | 無音、または決定論文がある箇所はそれ |
| 情報コーナーの読み上げ（PAPER、衝立、時事、ミステリー） | L2 → L1 Tier A | LLM | 決定論テンプレート（実装済み） |
| 外部データ前提コーナー（天気、論文、新コーナー、文明観察） | L2 | 外部取得 | キャッシュの有効期間内はそれで続け、切れたらコーナー見送り（前の画面へ復帰） |
| Web 検索付き返答 | L2 | Direct Web | 返答見送り、または固定の不足文（調査なし返答へ落とす場合は `docs/reply-routing.md` の fail-closed 契約変更が必要） |
| 改善ループ（`improve_agents`、PAPER 改善、半熟 chart_adjust） | L2 | LLM | 見送り（次回に再試行） |

### 6.2 段階

| 段階 | 内容 | 本番影響 | ゲート |
| --- | --- | --- | --- |
| 0（本 PR） | 本 ADR（境界・棚卸し・判断基準） | なし | CI |
| 1 | §4.5 の未確認事項を実測する（本番の実効チェーン、Direct Web の適用状態、`AdapterError` 後のローテーション挙動） | なし（読み取りのみ） | 実測記録 |
| 2 | §4.3 のチェーンを 1 チェーン 1 PR で `*-api` だけの構成へ置き換える。影響の大きい `chain_defaults.py` は、本番 `.env` が上書きしているかを段階 1 で確かめてから着手する。`config/games/hanjuku-speedrun.toml` は別管理のため対象外とする。 | 該当チェーンのみ | CI + 本番で direct 経路の呼び出しを実測 |
| 3 | `src/docich/llm/` に一括オフライン切替（1 フラグで Layer 2 を呼ばず Layer 1 へ着地）を追加する。外部停止を模した検証手段も兼ねる | 既定は通常動作。緊急停止スイッチとして使う | CI + 配信外での切替実測 |
| 4 | 会話系（Discord、配信コメント返答）の Tier A 着地を明示する（無音の記録、診断への表示） | 失敗時の表示のみ | CI + 実測 |
| 5 | Tier B（§5.2）を導入するかを判断する | 別 ADR / 別 PR | オーナー承認 + 負荷実測 |
| 6 | 旧 CLI 既定値を廃止する（§5.1「廃止する」の条件を満たしたもの） | 該当経路のみ | 呼び出し 0 件の実測 |

soviet_now 側（`eloop_lib.sh`）の経路は ADR 0006（soviet_now 境界）第 4 段階の移行と合わせて進め、本 ADR 単独では変更しない。

## 7. 却下した案

- **VM 内ローカル LLM を常駐の主経路にする**: VM 負荷を下げる目的に反する。Layer 0 と CPU・メモリを奪い合う。
- **外部停止時に opencode CLI へ戻る**: CLI も外部 provider を呼ぶので、外部停止時の逃げ道にならない。しかも VM 上にプロセスとセッション DB の負荷を足す。
- **期限切れキャッシュを読み続ける（天気等）**: 古い予報や情報を事実として読み上げるほうが、見送るより害が大きい。`weather.py` の現行方針（期限切れは読まない）を維持する。
