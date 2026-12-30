# モデルチェーン棚卸し（2026-12-21 更新、Direct HTTP cloudflare 既定反映済み）

AI 呼び出しの整理（#6721 まで）の後、「モデルチェーンの定義はどこにあり、どれが実際に使われるか」を
リポジトリだけで実測した記録。2026-12-14 に、docich 側の TOML チェーンから longcat / space-bunny を外し、
読み手のない `[retro_corner] improve_direct_agents` を削除した状態へ更新した（§8）。

- 基準: docich `main` `28f620593c` ＋上記の TOML 整理（2026-12-14 更新）。§2 の解決順序、§3 の解消前の表、
  §6 の WebUI 実測は 2026-12-11〜12 の記録のままで、再実測していない。
- 範囲: リポジトリで読める定義（`games/soviet_now/core/config.sh`、`src/docich/webui_resources/defaults.json`、
  `config/*.toml`、`src/docich/` の読み手）。
- 範囲外: 本番 VM の `.env` と稼働状態。ここは §6 に「未確認」としてまとめる。この文書は `.env` の中身も VM 固有の値も
  含めない（リポジトリは public）。

## 1. 2 系統のチェーン

| 系統 | 定義 | provider | 主な利用者 |
| --- | --- | --- | --- |
| シェル系 | `config.sh` の `AI_COMMON_AGENTS` ほか（`.env` が上書き） | `opencode:` / `opencode-go:` / `vercel:` / `amd:` などのプレフィックス。直接 HTTP の `*-api` は使わない | Soren 本体のラジオ・コメント・改善ループ |
| `docich.llm` 系 | `config/*.toml` の各コーナー節（`*_agents` / `*_direct_agents`） | CLI 系、または直接 HTTP の `*-api`。**1 つのチェーンに混在させると `invalid_config`** | docich のコーナー（PAPER・時事・追立て・半熟など） |

`docich.llm` 側のレーンは COMMENT / RADIO / CORNER / IMPROVE / RESEARCH。Phase 3 のラベル移行が
完了し、コーナー系は `CORNER:`、市場改善系は `IMPROVE:` になった。`RADIO:` が残るのは
`native-script`、シェル経由の `hanjuku-commentary`、見送り中の `hanjuku-chart-adjust` だけである。
直接 API を許すのは
COMMENT / RADIO / CORNER / IMPROVE だけで、RESEARCH・PREPASS を含むラベルは CLI のみ
（`direct_label_allowed()`、`src/docich/llm/policy.py`）。チェーン文字列の検証は `direct_chain()` に集約済みで、
以前は個別の検証が残っていた `paper_corner.py`、`hanjuku_chart_adjust.py`、`hanjuku_speedrun/` の複製、
`nethack_daily_improve.py`、`trading/cli.py`、`trading/markets/__main__.py` の 6 ファイルもすべて
`direct_chain()` を使う（#6732 / #6736）。

## 2. シェル系の解決順序

ワーカーは先に `.env` を `set -a; . ./.env` で読み、その後に `config.sh` を source する（実測: `eloop_lib.sh` の
10 行目と 13 行目。ほかの worker スクリプトも同じ形で `.env` を先に source する）。`config.sh` は未設定のキーだけを
既定値で埋める。`config.sh` を source した時点で決まるもの（1〜4）と、呼び出し時に効くもの（5〜7）に分けて書く。

1. **`.env`**。ほとんどのキーは `${VAR:-既定}` なので、空文字は「未設定」と同じ扱い。例外が 2 組ある。
   `VERCEL_FREE_AGENTS` と `VERCEL_CATEGORY_A/B_AGENTS`、および `PEAK_HOURS_WINDOWS` は `${VAR-既定}` で、
   **明示的な空文字は「停止」または「ウィンドウなし」** を意味する。
2. **Vercel 枠の展開**。`VERCEL_CATEGORY_A/B_AGENTS` → `VERCEL_FREE_AGENTS` → `_VERCEL_FREE_CHAIN`。
   `VERCEL_FREE_AGENTS` を空にすると、共通チェーンと `PEAK_HOURS_AGENT_PREFERENCE` の既定から Vercel が消える。
3. **共通チェーンの継承**。`AI_COMMON_AGENTS` が基底で、`RADIO_AGENTS` / `RADIO_PREPASS_AGENTS` /
   `COMMENT_AGENTS` 系はそれを継承する。`BATCH_COMMENTARY_AGENTS` は `RADIO_AGENTS` を継承する。
   `MODEL_IMPROVE_LIST` は別系統（opencode / opencode-go のみ。`amd:` は改善ループの `run_cmd()` で
   モデル指定が保持されないため含めない）。`MODEL_IMPROVE_PEAK_LIST` は空なら `MODEL_IMPROVE_LIST` を継承する。
4. **退役 MiniMax の除去と `export`**（`config.sh` 末尾、1172 行付近のループ）。`MODEL_IMPROVE_LIST`・
   `AI_COMMON_AGENTS`・`RADIO_*`・`COMMENT_*`・`PEAK_HOURS_*`・`BATCH_COMMENTARY_AGENTS` など 30 個の変数について、
   設定済みなら `minimax` を含むトークン（大文字小文字を区別しない）を除いて `export` し直す。`.env` 由来の値にも
   既定値にも効く。解決の最終段で、値の追加はしない。
5. **ピーク帯の並べ替え**（呼び出し時。`helpers.sh` の `_peak_priority_agent_list`）。`PEAK_HOURS_AGENT_PREFERENCE` に
   一致する候補を優先順に先頭へ寄せる。**並べ替えだけで、候補の追加・削除はしない**（チェーンに無いモデルは無視される）。
6. **`RADIO_MAIN_AGENT` / `RADIO_MAIN_FALLBACK` / `RADIO_MAIN_PREPASS_AGENT`**。`radio_engine.sh`（primary / second）と
   `radio_corners.sh`（research 用）が参照する。適用順の詳細は今回未確認。
7. **`<CHAIN>_PAUSED`**。WebUI だけが読み書きする記録で、シェルは読まない（実測: `games/soviet_now` と `src/` の
   `.sh` / `.py` に、WebUI 以外のチェーン用の読み手なし）。WebUI は停止中のモデルを本体チェーンから除いて保存するので、
   シェルから見えるチェーンには最初から含まれない。

### 半熟の定期解説だけは TOML から env を通す

`config/games/*.toml` の `[hanjuku.periodic_commentary] agents` は、`hanjuku_periodic_worker.py` が環境変数
`HANJUKU_PERIODIC_AGENTS` に入れ、`scripts/hanjuku_scene_generate.sh` が `scene_agents` として使う。
`config.sh` の `BATCH_COMMENTARY_AGENTS` は通らない。docich の TOML を正本にして、シェルへ env で渡す構成が
すでに 1 つある（§7 の前例）。

## 3. ドリフト: `config.sh` と WebUI の `defaults.json`

> **2026-12-12 解消（#6731）**: オーナー決定（§8）に従い、`defaults.json` の 3 キーを `config.sh` の既定（Vercel A+B 展開後）に
> 合わせた。下表は解消前の記録。4 件が既定に戻らないことは `tests/test_opencode_go_free_chain.py` で固定している。

`defaults.json` は手で保守している「表示用の既定値」で、`config.sh` と同期する仕組みが無い。
`config.sh` の既定（Vercel A+B を展開した後）と機械的に突き合わせた結果（解消前）:

| キー | `config.sh` | `defaults.json` | `defaults.json` だけにある | `config.sh` だけにある |
| --- | --- | --- | --- | --- |
| `AI_COMMON_AGENTS` | 13 | 16 | longcat-2.5-preview-free / space-bunny-free / mimo-v2.6-flash-free / mimo-v2.6-flash | `vercel:poolside/laguna-s-2.1-free` |
| `MODEL_IMPROVE_LIST` | 6 | 10 | 同上の 4 件 | なし |
| `PEAK_HOURS_AGENT_PREFERENCE` | 11 | 14 | 同上の 4 件 | `vercel:poolside/laguna-s-2.1-free` |

どのキーでも、共通部分の順序は両者で同じ。`RADIO_AGENTS` / `COMMENT_AGENTS` / `RADIO_PREPASS_AGENTS` /
`COMMENT_TRANSLATION_AGENTS` / `MODEL_IMPROVE_PEAK_LIST` は `defaults.json` で空（継承）。

履歴（`git log -S`）では、`config.sh` に longcat / space-bunny / mimo-v2.6 が入ったことは一度も無い。
laguna は 2026-09-05 に「本番から同期」として `config.sh` に入ったが、`defaults.json` には入っていない。
利用可能な履歴の範囲では、2 つの定義は最初から食い違っている。

### WebUI の `_effective_value` が再実装している解決と、食い違う点

`_effective_value`（`webui.py`）は §2 の 1・3 だけを再実装している。

- `.env` に値が無ければ `config.sh` ではなく **`defaults.json` を返す**。§3 の表の差は #6731 で解消したが、
  同期する仕組みは無いので、今後 `config.sh` だけを変えると画面の「実効値」と実際がずれる。
- `VERCEL_FREE_AGENTS` の空文字による停止を扱わない（`defaults.json` に Vercel の項目が固定で入っている）。
- ピーク帯の並べ替え（§2-5）と退役 MiniMax の除去（§2-4）は反映しない（これは「基底」の表示としては妥当）。
- 画面の「実効値」・ピーク状態・バックオフの既知エージェント一覧は、いずれも `defaults.json` を元にしている。

## 4. TOML のチェーンキーと、読み手の生死

`config/` の全 19 ファイルを `tomllib` で走査し、セクション付きでキーを列挙した（チェーンを持つのは下表の
4 ファイルだけ。`soren91.toml` の `agent_*_env` は環境変数名で、チェーンではない）。各キーを `src/` から引き、
`ops` / `scripts` / `.github` / `docs` も検索した。区分の意味:
**自動** = 通常運転で呼ばれる経路、**手動のみ** = 手動 CLI だけ、**読み手なし** = `src/` に読む所がない。

| 節 / キー | 読み手 | 区分 |
| --- | --- | --- |
| `[paper_corner] script_agents` | `paper_corner.py` `_script_agents_for_dispatch` | 自動。ただし `DOCICH_PAPER_SCRIPT_DIRECT_ENABLED=0`（既定）のときだけ使う |
| `[paper_corner] direct_script_agents` | 同上 | 上の env が `1` のときだけ使う。env の本番値は未確認 |
| `[paper_corner] improve_agents` | 市場 PAPER の `trading/markets/__main__.py` `_improvement_agents`（TOML を直読み） | 読み手あり（間接）。`[ai] agents` が空で `DOCICH_MARKET_PAPER_DIRECT_ENABLED=0`（既定）のときのフォールバックに使う。市場 PAPER の AI 改善が本番で起動するかは未確認。なお `PaperCornerManager.improve_agents`（`paper_corner.py:112`）への代入は、`src/` に読み手がない（テストだけが読む） |
| `[paper_corner] improve_direct_agents` | `_paper_corner_improve_agents`（`DOCICH_PAPER_IMPROVE_DIRECT_ENABLED=1` のときだけ） | 実質の読み手なし。結果は上記の未使用属性に入るだけ。検証は構築時に走り、env が `1` で値が空だと例外になる。市場 PAPER は自前の `[ai] direct_agents` を使うので、このキーは読まない。それでも、削除すると `DOCICH_PAPER_IMPROVE_DIRECT_ENABLED=1` の環境で初期化例外となり、rotation 全体が失敗するため残す（`CornerRotationManager` は構築時に catalog の全 adapter を作り、PAPER の adapter がこの検証を通る） |
| `[retro_corner] improve_agents` | `retro_corner.py` `improve_once` | 手動のみ（終了時の自動起動は撤去済み。`retro-corner improve-once`） |
| `[retro_corner] improve_direct_agents`（削除済み） | 見つからない | 2026-12-14 に `config/docich.soren-live.toml` から削除した。削除前の検索範囲（`src/`・`ops`・`scripts`・`.github`・`docs`・`tests`）では参照なし |
| `[nethack_corner] daily_improvement_direct_agents` | `nethack_daily_improve.py` | 手動のみ（日次 timer は撤去済み。`docich nethack-daily-improve`） |
| `[research_paper_corner] script_agents` | `adapters/research_paper_program.py` `build_session_payload` → `research_paper_draft.generate_record` | 手動のみ。`research-paper` は manual-only catalog 登録済みで、preflight で discovery/primary/draft を実行する。`direct_chain()` で検証し、`DOCICH_ALLOW_REAL_AI=1` が無ければ fail-closed。manual 1-slot 受入後でないと自動抽選には入らない |
| `[ai_civ_observer_corner] narration_agents` | `adapters/ai_civ_observer_program.py` `build_session_payload` → `ai_civ_observer_narration.generate_narration` | 自動抽選対象。`ai-civilization-observer` は preflight で passive observation/diff/narration を実行し、地図は画像レイヤー、フレームは音声解説つきで表示する。`direct_chain()` で検証し、課金ゲート未設定・生成失敗・不正出力では決定論日記へ fallback する。入力は deterministic diff/topic/health のみで、metrics/topic/provenance は LLM が書き換えない |
| `[tsuitate_corner] review_agents` | `tsuitate_narration.py` | 自動。非空であること自体が課金実行の同意になる |
| `[jiji_news_corner] script_agents` | `adapters/jiji_news_program.py` | 自動 |
| `[mystery_corner] narration_agents`（空） | `mystery_narration.py` | 経路は生きているが、空なので機能オフ（opt-in） |
| `[new_corner] draft_agents` | `adapters/new_corner_program.py` | 読み手あり。`new_corner` が有効な構成かは未確認 |
| `[hanjuku.chart_adjust] agents` / `direct_agents` | `hanjuku_chart_adjust.py`、`comment/game_profile.py`（画面の説明文の出し分けだけ） | `agents` は読み手あり（`enabled = true`）。`direct_agents` は `direct_enabled = false` で未使用。チャート調整の実起動条件は未確認 |
| `[hanjuku.periodic_commentary] agents` | `hanjuku_periodic_worker.py` → env → `hanjuku_scene_generate.sh` | 自動（§2 末尾） |
| `config/market-paper.toml` `[ai] agents`（空）/ `direct_agents` | `trading/markets/__main__.py` `_improvement_agents` | `DOCICH_MARKET_PAPER_DIRECT_ENABLED` が `0`（既定）なら `agents`、空なら上の `[paper_corner] improve_agents` へフォールバック。`1` なら `direct_agents` だけを使い、フォールバックしない |

longcat / space-bunny は、シェル系の共通チェーンに加えて TOML 側からも除去済み（2026-12-14）。残るのは
生成物の `config/games/hanjuku-speedrun.toml` の chart_adjust チェーン、`src/docich/llm/backoff.py` の組み込み
86400 秒、`defaults.json` の `AI_BACKOFF_SEC_ITEMS`（いずれも speedrun の再生成待ち）。

## 5. WebUI から `defaults.json` の値が `.env` に書き込まれる経路

`PUT /api/config`（`webui.py` の `_handle_put_config`）は、許可リスト内のキーを `.env` に書く。値が非空なら
そのまま `KEY=値` になり、空文字なら行を削除して既定へ戻す（`PEAK_HOURS_WINDOWS` だけ例外）。

> **修正済み（#6737）**: 未変更の `config.sh` 既定値を、保存時に `.env` へ固定しないようにした。`.env` に無いキーは、
> 値が空か、表示中の既定値・実効値と同じなら送らない。編集した値と、すでに `.env` にあるキーは今までどおり送る。

以下は修正前の記録。フロントは次の 2 経路で、`defaults.json` 由来の値を送り得た。
**どちらも静的なコード読みで確認した経路で、画面操作での再現はしていない。**

- **(A) ピーク設定の「保存」（`#peak-save` → `savePeak()`）**。`PEAK_HOURS_AGENT_PREFERENCE` を**常に**送る。
  初期値は `pr.value || pr.effective || pr.default` で、`.env` に当該キーが無ければ `effective` が
  `defaults.json` の値になる。つまり、ピーク時間帯を変えて保存しただけで、`defaults.json` の 14 件が
  `PEAK_HOURS_AGENT_PREFERENCE` として `.env` に固定される。
  - 影響は限定的: §2-5 のとおり並べ替えのみなので、チェーンに無い 4 件は無視される。残る差は 2 つで、
    laguna が優先対象から外れること、固定された後は `config.sh` 側の既定の変更が効かなくなること。
- **(B) チェーン設定の「保存」（`#chains-save` → `saveChains()`）**。「継承」を外すと、編集の起点は `effective`
  （`.env` が空なら `defaults.json`）になり、そのまま保存すると `AI_COMMON_AGENTS` などに書き込まれる。
  明示的な操作（継承を外す）が要る。書き込まれた場合は、共通チェーン本体に 4 件が入り、laguna が抜け、
  `VERCEL_FREE_AGENTS` による Vercel 停止も効かなくなる。

## 6. 本番の状態

### WebUI で実測したこと（2026-12-11 19:41 UTC、読み取りのみ）

本番 WebUI の Chains タブと、同じ画面が使う `GET /api/config` で確認した。値そのものはここに書かない。

- チェーン系のキー（`AI_COMMON_AGENTS` / `MODEL_IMPROVE_LIST` / `MODEL_IMPROVE_PEAK_LIST` / `RADIO_AGENTS` /
  `RADIO_PREPASS_AGENTS` / `COMMENT_AGENTS` / `COMMENT_TRANSLATION_AGENTS` / `PEAK_HOURS_AGENT_PREFERENCE`）は、
  すべて `.env` で上書きされている（画面のバッジは「`.envあり`」）。**本番では `config.sh` のチェーン既定はほぼ使われない。**
- どの上書き値にも、longcat / space-bunny / mimo-v2.6 の 4 件は含まれない。
- §5 の 2 経路で `defaults.json` の古い一覧が `.env` に固定された跡は無い（上書き値は `defaults.json` と一致しない）。
  この実測は #6737 より前のもので、#6737 後の画面操作は確認していない。

### 未確認

- 本番にデプロイ済みの `config.sh` が、このリポジトリの内容と同じか（Soren への反映は A/B 稼働中は保留される）。
- `.env` を書き換えた後、実行中のワーカーの派生値（`RADIO_AGENTS` など `config.sh` の source 時に決まるもの）が
  いつ作り直されるか。`runtime_toggles.sh` の hot-reload は帯域脱出機構のトグル用と書かれており、チェーン変数を
  再計算するかは今回確認していない（WebUI は保存後に「10 秒以内に反映」と表示する）。
- `DOCICH_PAPER_SCRIPT_DIRECT_ENABLED` / `DOCICH_PAPER_IMPROVE_DIRECT_ENABLED` /
  `DOCICH_MARKET_PAPER_DIRECT_ENABLED` の本番値。
- 本番に `~/.config/docich/paper-ai.env` があるか。`ops/vm_actions/enable_paper_ai.sh` はこのファイルに
  `DOCICH_PAPER_SCRIPT_DIRECT_ENABLED=1` と `DOCICH_PAPER_IMPROVE_DIRECT_ENABLED=1` を書き、
  `docich-corner-rotation.service` はこれを読む。ある場合、rotation の PAPER の台本は TOML の `script_agents`
  ではなく `direct_script_agents` を使う。
- `new_corner` とチャート調整が、本番で実際に起動する構成か。

## 7. 統合の方向（案。(2)(3) は未実装）

- **正本は docich に置き、シェルは env か launcher で受け取る。受け取れなければ従来値に戻す（fail-open）。**
  リポジトリで実測した前例は §2 末尾の `HANJUKU_PERIODIC_AGENTS`（TOML → env → シェル）。コメント profile の切り出し
  （docich が正本、シェルは launcher を呼ぶだけ）も同じ形だが、今回は再確認していない。
- 段階案: (1) `defaults.json` を実際のチェーンに合わせ、WebUI が `.env` に既定値を固定する経路（§5）を止める。
  (2) docich 側のチェーン正本から、シェルへ env で渡す。(3) 旧シェル既定を撤去する。
  (1) は #6731 / #6737 で完了済み。
  Phase 4a（docich 正本モジュール `src/docich/llm/chain_defaults.py` ＋
  `build_webui_resources.py` の同期/CI 検証＋ `bin/docich-chain-defaults` launcher 整備）は完了し、
  残るは Phase 4b（`soviet_now` 側での接続）である。
- 制約: `config.sh` は別リポジトリ（`azumag/soviet_now`）なので、変更はそちらの PR と docich の gitlink 更新が要る。
  既定値の変更は worker の完全再起動まで効かず、A/B 稼働中は Soren の反映が保留される。
- ドリフトを防ぐテストは、submodule の本文に完全一致する基準を置かない（gitlink の更新のたびに docich の CI が赤くなる）。
  docich 内で完結する不変条件（重複なし・エージェント名の書式など）に限る。

## 8. オーナー判断（2026-12-12、2026-12-14）

1. 本番 `.env` は `AI_COMMON_AGENTS` / `MODEL_IMPROVE_LIST` を上書きしているか → **している**（§6 で実測）。
2. longcat / space-bunny / mimo-v2.6 をシェル系の共通チェーンに入れるか → **入れない**。
   これに従い `defaults.json` を `config.sh` に合わせた（§3）。docich 側の TOML チェーン（PAPER・時事・追立て・半熟）に
   残る longcat / space-bunny は、この決定の対象外で、この時点では変えなかった（下の 3 で扱う）。
3. （2026-12-14）TOML チェーンからも longcat / space-bunny を外すか → **外す**。2 はシェル系の共通チェーンについての
   決定で、3 はその対象外だった docich 側の TOML チェーンにも同じ扱いを広げる。生成物の
   `hanjuku-speedrun.toml` は手編集せず、再生成で反映する。
4. （2026-12-15）Vercel枠を一旦外し、AMD DeepSeek の次に `opencode-go:muse-ember-1.1-free` を指定するか →
   **そうする**。docich 正本（`chain_defaults.py`→`defaults.json`）と `config.sh` の既定
   （`AI_COMMON_AGENTS` / `PEAK_HOURS_AGENT_PREFERENCE` / `PEAK_HOURS_PRIORITY_AGENT`）から Vercel を外し、
   AMD の直後へ muse-ember-1.1-free を置いた。Vercel の dispatch/backoff 実装と env での再有効化経路
   （`VERCEL_FREE_AGENTS` / `VERCEL_CATEGORY_*_AGENTS` の明示設定）は残す。本番 VM の `.env` 実効値は未確認。
5. （2026-12-17）OpenCode Go が `muse-ember-1.1-free` を廃止した（`ModelDeprecated`）。
   `opencode-go:muse-ember-1.1` に置き換える。本番 VM の opencode 1.18.27 で応答を確認した。
   `-free` と違い Go の利用枠を消費する可能性がある。生成物の `hanjuku-speedrun.toml` は
   手編集せず、次の再生成で反映する。本番 `.env` はチェーンを上書きしているので別に置換する。
6. （2026-12-17）無料の AMD を有料の Go モデルより先にする。`script_agents` / `improve_agents` /
   `hanjuku-hero` の `agents` は `amd:DeepSeek-V4-Flash` を先頭にした。それまで docich の AMD は
   `AMD_API_KEY` が無いため毎回 `Login required` で失敗していた。`amd:` を呼ぶときだけ
   `~/.config/soren-litellm.env`（`DOCICH_AMD_ENV_FILE` で差し替え可）から読む。鍵は複製しない。
   soren の改善系チェーンは実行側が `amd:` に対応していないので変えていない。
7. （2026-12-17）`hanjuku-hero` の30分実況（`[hanjuku.periodic_commentary] agents`）も
   `amd:DeepSeek-V4-Flash` を先頭にした。この経路はシェル dispatcher なので、AMD を含むときだけ
   `hanjuku_scene_worker.py` が同じ方法で鍵を渡す。先頭候補には残り時間がすべて渡るため、AMD は
   持ち時間（300秒）の半分までで同一モデルの再試行もせず、失敗したら残りを有料の後続に使う。
   本番の実測（12-12〜12-17 のラジオ）は AMD の成功が25〜277秒、30分実況の後続は中央値47秒・
   95% が137秒以内だった。
8. （2026-12-17）Direct HTTP（`amd-api` / `opencode-go-api` / `cloudflare-api`）も、プロセスの環境変数に
   無い値だけをオーナー管理ファイルから補う。corner-rotation（user systemd）・WebUI 手動実行
   （`systemd-run --user`）・tmux では `soren-runtime.service` の環境変数が届かないため。
   systemd unit は変えない。呼び出し元の値（`*_FILE` を含む）を常に優先し、補った値は
   `_direct_chat()` のローカルな dict にだけ入れる（`os.environ` も子プロセスも変えない）。読むのは次のキーだけ。
   - `amd-api`: `AMD_API_KEY` を `~/.config/soren-litellm.env`（`DOCICH_AMD_ENV_FILE`）から。
     `DOCICH_CHAT_AMD_UPSTREAM` を `~/.config/docich/direct-chat.env`（`DOCICH_DIRECT_CHAT_ENV_FILE`）から。
     接続先 URL は公開リポジトリに書かず、この owner-only ファイルにだけ置く。
   - `opencode-go-api`: `OPENCODE_GO_API_KEY` を `~/soren/.env`（`DOCICH_SOREN_ENV_FILE`）から。
     `soren-litellm.env` の同名キーは古い鍵なので読まない。
   - `cloudflare-api`: `DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID` と、`CLOUDFLARE_API_TOKEN` か
     `CLOUDFLARE_API_TOKEN_FILE` の片方を `~/soren/.env` から。
   ファイルは symlink 不可・通常ファイル・group/other 権限なし・64 KiB 以下に限る。`openrouter-api` /
   `vercel-api` / `sarashina-api` は補わない。本番に `direct-chat.env` と Cloudflare の資格情報が
   あるかは、この変更とは別にオーナーが用意する（2026-12-17 時点ではどちらも VM に無い）。
9. （2026-12-21）Direct HTTP の既定チェーン（`[llm.chains] direct_default`）の cloudflare 段を
   `cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214` から
   `cloudflare-api:meta/muse-ember-1.1` へ変更する。Cloudflare REST API の第三者モデル
   `meta/muse-ember-1.1` を固定 allowlist に追加し、`cf/...` は従来どおり送信時に
   `@cf/...` へ投影する。第三者モデルは Cloudflare の Unified Billing で課金される。
10. （2026-12-21）Direct HTTP の長時間レーン（RADIO / CORNER / IMPROVE）の共有予算を 120 秒から
    240 秒へ広げ、`GENERATION_LIMITS.max_timeout_sec` も 240 秒に揃える（シェル既定の
    `RADIO_CODEX_TIMEOUT=240` と一致）。ネイティブ dispatcher の generic provider failure の
    backoff / streak は、シェルの `ai_generate_policy.sh` と同様にラベルスコープ
    （`radio_prepass` / `radio_main` / `default`）へ分離する。これにより RADIO のタイムアウトが
    COMMENT / CORNER / IMPROVE を cloudflare へフォールバックさせない。429 の明示 rate-limit
    backoff は従来どおりエージェント単位で全用途共通とし、`AI_BACKOFF_SEC_ITEMS` の照合は
    大文字小文字を無視する。
11. （2026-12-21）`cloudflare-api:meta/muse-ember-1.1` の本番失敗は Cloudflare の
    Unified Billing credits 不足（HTTP 402 / code 2021）で、コード修正では解消できない。
    クレジット追加までは Cloudflare 段が失敗するため、`opencode-go-api:muse-ember-1.1` を
    Direct HTTP の allowlist と既定チェーンへ追加する（本番 `/chat/completions` 200 確認）。
    DeepSeek のピーク時間帯（`PEAK_HOURS_WINDOWS` / `PEAK_HOURS_TZ` /
    `PEAK_HOURS_AGENT_SWAP_ENABLED`）は、Direct HTTP チェーンの `muse-ember-1.1` 候補を
    削除せず先頭へ安定並べ替えする。Cloudflare の第三者モデルを使うには Cloudflare AI Gateway
    ダッシュボードでクレジットを追加する必要がある。
12. （2026-12-30）無料モデルを amd の直後に置く。使うのは OpenCode Go に含まれる `beam-contributor`
    （料金 0。入出力が学習に使われる条件、保持 30 日）で、CLI 系は `opencode-go:beam-contributor`、
    Direct HTTP は `opencode-go-api:beam-contributor`。ピーク帯の並べ替えも無料候補を ember より前に出す。
    Zen の無料モデル（`opencode:*-free`）はどの位置にも使わない（オーナー指示 2026-12-30）。同日の本番実測:
    - 直接 API では 429 `FreeUsageLimitError`。Zen の文書も、無料枠のチャットモデルは OpenCode 専用としている。
    - CLI では、利用上限に達すると OpenCode が 429 を内部で再試行し続け、呼び出し側の時間切れ
      （COMMENT 90 秒 / RADIO 240 秒）まで戻らない。時間切れは backoff の対象外なので毎回待つ。
    `iceman-contributor-free` も Go で使えるが、短い依頼に 31〜43 秒かかり、COMMENT の Direct HTTP 予算
    （45 秒）に収まらないため入れない。改善ループ（`MODEL_IMPROVE_LIST`）は amd を含まず、DSH 側の
    モデル登録が別に要るため対象外。
13. （2026-12-30）`beam-contributor` の品質実測（本番の実プロンプト、設定違いを含め 30 回）: 空応答 2 回
    （既定の思考量のみ）、本文の後ろへのチャット内部表現の漏れ 6 回、本文への英単語の混入 9 回。同時に測った
    `muse-ember-1.1` / `deepseek-v4.1-flash` は各 6 回で 0 件。対策として思考量を `low` に固定し
    （Direct HTTP は `reasoning_effort`、CLI は `--variant low`）、漏れた表現以降を捨てる。英単語の混入は残る。
