# TTS 共通部品化 C4 — 責務分割と昇格設計 (2026-08-17)

本稿は `docs/common_parts_tts.md` §5 の「C4 昇格時に責務分割を先に設計する」を受けた
設計である。**ユーザー合意済み** (2026-08-17、handoff §3.7-5 の合意ゲートを通過)。

> **ステータス**: S1 (合成) の docich 正典を実装済み (2026-08-17)。
> `src/docich/speech.py` + CLI `docich voicevox synth|speakers`。

## 1. 責務分割 (現状の一体 → 5 責務)

`games/soviet_now/say_enqueue.sh` (2,572 行) が一体で持つ責務を分割する。

| # | 責務 | 現状 | C4 での扱い | 正典の置き場 |
|---|---|---|---|---|
| S1 | 合成 (TTS クライアント) | `voicevox_tts.sh` / `google_tts.sh` / `coeiroink_tts.sh` | **docich へ昇格** (本 PoC で実装) | `src/docich/speech.py` (VOICEVOX) |
| S2 | キュー (FIFO 排他) | `say_enqueue.sh` の mkdir ロック | 参照実行のまま (docich は追加キューを作らない) | `say_enqueue.sh` 所有 |
| S3 | 再生 | `say_enqueue.sh` 内の paplay/afplay 等 | 参照実行のまま。docich からは `--dry-run` / `--render-only` のみ | `say_enqueue.sh` 所有 |
| S4 | 字幕 | `src/docich/captions.py` (正典) + `lib/closed_captions.{sh,py}` | **既に昇格済み** | `src/docich/captions.py` |
| S5 | 話者運用 | `tmp/voicevox_voice.txt` / `.voice` sidecar / `SAY_VOICEVOX_SPEAKER_OVERRIDE` | docich 側は環境変数と引数で選択。sidecar 運用は soviet_now 側のまま | docich config / env |

## 2. 昇格方針

### 2.1 今回実装するもの (S1)

- `src/docich/speech.py`: VOICEVOX HTTP API の純 Python クライアント (stdlib-only)。
  `voicevox_tts.sh` の契約をそのまま移植する。
  - URL フェイルオーバー (`PRIMARY` → `URL` → `FALLBACK` → `LOCAL`、ヘルスチェック
    `GET /speakers`)
  - チャンク分割 (句点・読点・改行、`VOICEVOX_MAX_CHARS` 既定 200)
  - 読み替え辞書 (`config/voicevox_word_replace.txt`、TAB 区切り、行頭 `#` コメント)
  - `#` / `＃` 除去、`audio_query` (ピッチ/テンポ/抑揚適用)、`synthesis`
  - Python `wave` モジュールによる WAV 結合
- CLI: `docich voicevox synth -f <text> -o out.wav [--dry-run]` /
  `docich voicevox kana` / `docich voicevox speakers` (実装済み)

#### 標準CLIの読み替え辞書選択（#2389 → マージ方式へ更新）

1. `<repo_root>/config/voicevox_word_replace.txt` がファイルとして存在すれば docich 側
   正本として使う。`VOICEVOX_WORD_REPLACE_FILE` が
   `<repo_root>/games/soviet_now/config/voicevox_word_replace.txt` の実ファイルを指す場合は
   **fallback として併用**し、重複する置換前は docich 側を優先する（マージは最長一致順）。
   Sorenの `voicevox_tts.sh` はこの環境変数を渡す。相対パスは従来の環境変数指定と同じく
   呼び出し時の作業ディレクトリから解決する。辞書・config・submoduleのシンボリックリンクで
   固定位置の外へ移る指定、別名ファイル、未存在・ディレクトリは採用しない。
2. docich 側辞書がない場合は、明示指定されたサブモジュール辞書のみを使う。
3. 環境変数がない場合はsubmodule辞書を自動採用せず、従来どおり追加辞書なしで合成する。

`repo_root` を渡さない既存の `SpeechConfig.from_env()` 利用では、環境変数のパスを
そのまま保持する動作を維持する。標準CLIの許可対象をこのlegacy動作へ広げない。

#### 読み正規化 (`src/docich/speech_reading.py`)

辞書適用に加えて、`sanitize_text()` は `speech_reading.normalize_for_speech()` を通す。
字幕 (CC) テキストは一切変更せず、合成に渡す文字列だけを正規化する。

1. 固定・複合語辞書: 内蔵の複合語読み + 上記2辞書を最長一致優先でマージ適用
   （docich側 > submodule側 > 内蔵の優先順位）。大文字小文字は一致が必要。
   - 1'. ASCII の置換前は、大文字小文字を無視した一致も適用する（`NetHack` の行が
     `nethack` にも効く）。こちらは前後が英数字でないことが条件（`AI` は `mail` に当たらない）。
2. 文脈正規表現ルール: `円札`・`札を数え` 等の共起パターンと、読みが一意な
   同形異音語フレーズ（一日中・人間・時間・空を 等）。
3. 単独「札」の文脈解決: 直前の複合語・助詞パターンで ふだ/さつ を決め、
   未解決なら `SAY_CONTEXT_LABEL`（カード・ゲーム系→ふだ、market/trading系→さつ）
   のデフォルトを適用。どれにも当たらない場合は VOICEVOX に委ねる。
   `resolver` コールバックを渡せば未解決語を外部解決へ委譲できる（既定 None、外部通信なし）。
4. 読み自然化ルール（必ず 3 の後。数字・漢数字は「札」の判定材料なので先に開かない）:
   - 保護: URL・メール・パス・バージョン・時刻・日付・ハッシュは退避し、以下のどのルールも当てない。
   - 記号: `「」『』【】` と三点リーダは読点にする（`！？` の直前の三点リーダはそのまま）。
     数字に挟まれた `＋ − × =` と、`÷ ＝` は読みに開く。
   - 数字: 下の表にある助数詞だけを変換する。0〜9999 以外、小数（`倍` を除く）、
     符号つき、桁区切りは触らない。
   - 英字1字: `Dレンジ` → `ディーレンジ`。英文の中（隣の単語が英字）と `C++` / `C#` は触らない。
     後ろに日本語が続かない `w`（`草w`）は笑いなので触らない。2字以上は辞書に任せる。
   - 後始末: 重複・文頭・文末・句点の隣の読点を消す。

| 入力 | 読み |
|---|---|
| `毎分90回転` | まいふんきゅうじゅっかいてん |
| `100回転` | ひゃっかいてん |
| `3分の1` | さんぶんのいち |
| `1.5倍` | いってんごばい |
| `平均0` | 平均ゼロ |
| `12センチ` | じゅうにセンチ |

表に足すのは実音声で誤読を確かめた語だけにする（`speech_reading._NUMBER_RULES` の行を
足すと、その行の例がテストされる）。候補（未検証）: `2組`（にくみ/ふたくみ で読みが分かれる）。

#### 読み上げの調整スイッチ

すべて既定 ON。`0` で止める。`.env` を起動時に一度しか読まない worker は再起動が要る。

| 環境変数 | `0` にすると |
|---|---|
| `VOICEVOX_READING_RULES` | 上の 1'（大小文字無視）と 4（読み自然化）を無効にする |
| `VOICEVOX_INTONATION_VARY` | 文ごとの抑揚変化を無効にする（`？！` を残す文分割はそのまま） |
| `VOICEVOX_SUDACHI_LOG` | Sudachi の状態・補正ログを書かない |
| `VOICEVOX_SUDACHI_FIX` | Sudachi 誤読パッチ自体を無効にする |

#### 文分割と抑揚

文は `。！？!?` で区切り、記号は残す（`本当？` を `本当？。` にしない）。`？！` で終わる文は
抑揚（`intonationScale`）を 1.12 倍、40字以上の文は 0.92 倍にする（`VOICEVOX_INTONATION` の
±15% 以内）。同じ値が続く文は1回の合成にまとめ、値が変わる箇所だけ合成を分けて WAV を
連結する。分けた箇所の間の長さは実音声で未確認。

`docich voicevox synth --show-normalized` で正規化後テキストを確認できる
（`-o` 不要。合成は行わない）。

回帰テストは標準CLIから `audio_query` に渡る置換後テキストまでを、HTTPをモックして確認する。
入力テキストファイルは変更しない。これは実音声の発音・アクセントの受入確認ではない。

#### 読みの確認 (`docich voicevox kana`)

本番と同じ経路（正規化 → 分割 → 抑揚グループ → `audio_query` → Sudachi 補正）の kana と、
誤読しそうな箇所の警告を表示する。`synthesis` は呼ばず、端点の状態ファイルもログも書かない。
kana が正しくてもアクセント・抑揚は別なので、最終確認は実音声で行う。

```
docich voicevox kana "遊星歯車でDレンジ。本当？"
docich voicevox kana -f script.txt            # 1行1件、-f - で標準入力
docich voicevox kana --json-script lines.json # 表示文/読み文の台本
  [--json] [--offline] [--url URL] [--context-label LABEL]
```

| 警告 | 意味 | 終了コードに数える |
|---|---|---|
| `READ?:ALPHA` | 英字2字以上が残っている（URL・パス内はその旨を表示） | はい |
| `READ?:SYMBOL` | 読み方が不定な記号が残っている | はい |
| `TTS_MISMATCH` | `tts_text` が表示文と対応せず、表示文を読む | はい |
| `QUERY_FAILED` | `audio_query` が失敗した | はい |
| `READ?:DIGIT` | 数字が残っている（たいてい正しく読まれる） | いいえ |
| `SUDACHI_PATCHED` | Sudachi の補正が入った（前後の kana を表示） | いいえ |

終了コード: `0` 警告なし / `1` 警告あり / `2` 入力・引数エラー /
`3` どの端点にも接続できない（正規化結果は表示する）。`--offline` は接続せずに警告だけ出す。

#### 表示文と読み上げ文の分離 (`src/docich/speech_text.py`)

字幕用の `text` と、同じ内容の読み向け表記 `tts_text` を行ごとに持てる。

```
docich voicevox synth --lines-json lines.json --playlist-dir out/
docich tts say ... --wav-playlist out/playlist.txt --caption-chunks out/captions.txt
```

台本は `[{"text": ..., "tts_text": ...}]`、`{"lines": [...]}`、`{"scenes": [{"lines": [...]}]}`
のいずれか。文単位で対応づけて1文1 WAV を作る。文の数・文末記号が合わない、または長さが
極端に違う（1/3 未満か 4 倍超）行は `tts_text` を捨てて表示文を読み、`voicevox_text.log` に
記録する（字幕と声が別の内容にならないようにする）。画面と声で意図的に内容を変えている
コーナー（overlay 本文と朗読を分けているもの）は対象外。

#### Sudachi 誤読パッチ (`src/docich/speech_sudachi.py`)

辞書で追いつかない誤分割漢字（例: 乱高下→ランダカクダリ）を自動補正する。
`audio_query` 応答の `kana` と SudachiPy `SplitMode.C` の `reading_form` を
突合し、読みが明確に食い違う漢字トークンだけをひらがな読みに置き換えて
`audio_query` を最大1回だけ再実行する。一致した漢字は漢字のまま残るため
VOICEVOX 本来のイントネーションを維持する。字幕/CC テキストには影響しない。

- 有効化: `VOICEVOX_SUDACHI_FIX`（既定 `"1"`、`"0"` で無効化）
- 依存: `sudachipy` + `sudachidict-core`（任意依存・fail-open。
  未導入・初期化失敗・再クエリ失敗時は1回目の query をそのまま使う）
- 導入: `python3 -m pip install -r requirements-voicevox-sudachi.txt`
  （speech 合成が動く環境、通常は本番 VM のみ）
- SplitMode.C でも連語として取れない語は `config/voicevox_word_replace.txt`
  に最小限補完する（例: `ある種` → `あるしゅ`）
- 稼働確認: 状態は `voicevox_chain.log` の `SUDACHI ok|missing|init_failed ...` 行
  （状態が変わった時。異常が続く間は6時間ごと）。適用した補正は `voicevox_sudachi.log`。
  どちらも端点の状態ファイルと同じディレクトリに出る。その場の確認は `docich voicevox kana`

### 2.2 今回実装しないもの (S2/S3)

- キューと再生は本番で広く使われている `say_enqueue.sh` のまま。docich は
  `docich say` (参照実行) で契約を固定する (common_parts_tts.md §4)。
- 合成だけを docich 正典にし、`docich say --render-only` と組み合わせられるよう
  `--engine` は追加しない (二重管理を避ける)。docich 正典の WAV 出力は
  `say_enqueue.sh --wav-playlist` 等の入力にそのまま使える。

### 2.3 soviet_now 側のラッパ化 (将来、別 PR)

- soviet_now 側は `voicevox_tts.sh` を薄いブリッジ (docich `voicevox` 呼び出し) に
  置き換える。これは **soviet_now リポジトリへの変更と外部 push を伴うため、
  Codex の作業完了を確認してから別途 PR で行う**。docich 側の push も
  ユーザー承認後に実施する。

## 3. 安全条件 (S1)

1. 合成は `-o <wav>` を必須とし、既定で再生しない (S3 は参照実行側に委ねる)
2. `--dry-run` は合成せず argv/env を表示
3. 外部コマンドを呼ばない (stdlib のみ)。シェル結合なし
4. 標準CLIの読み替え辞書はdocich側 `config/voicevox_word_replace.txt` を優先し、
   明示指定されたサブモジュール内 `config/voicevox_word_replace.txt` をfallbackとして
   マージする（§2.1）。任意パスを新たに許可しない
5. `speakers` は読み取りのみ (合成しない)

## 4. 検証計画

- unit tests: チャンク分割・読み替え・URL フェイルオーバー・audio_query 適用・WAV 結合を
  モック HTTP で検証
- 実施済み (2026-08-17): `tests/test_speech.py` 16 件 + 全体 443 件全緑、
  `docich voicevox synth --dry-run` 確認
- 実機検証は VOICEVOX が起動している環境 (VM 等) で `docich voicevox synth` を実行し、
  出力 WAV のヘッダ/サイズを確認する。初回は本番キューに触れない別 checkout で行う
- **実機合成は完了 (2026-08-17)**: ローカル VOICEVOX (127.0.0.1:50021, v0.25.2) で
  `docich voicevox speakers` (話者一覧) と `docich voicevox synth` (267,308 bytes WAV,
  RIFF ヘッダ確認) を実行して成功。VM とは独立したローカル合成で本番に触れていない。

## 5. TTS 残判断の解決 (2026-08-19)

common_parts_tts.md で「将来」「優先度低」とされていた未解決判断を確定する。

### 5.1 他の TTS (google_tts / coeiroink / english_tts) の HTTP 共通化 → 実施しない

CHAT/ラジオの判断と同様、docich には翻訳や TTS の「第三実装」を作らない。
VOICEVOX 合成 (S1) だけが docich 正典 (`src/docich/speech.py`)。google/coeiroink/
english の HTTP クライアント共通化は価値が低く (API トークン管理・chunk 結合の移動費が
見合わない)、参照実行のままとする。「優先度低」→ **実施しない**。

### 5.2 soviet_now 側ラッパ化 (S1 の委譲) → 将来の別 PR (外部 push ゲート)

soviet_now 側 `voicevox_tts.sh` の薄いブリッジ (docich `voicevox` 呼び出し) 化は、
soviet_now リポジトリ変更 + 外部 push を伴うため、Codex 作業完了とユーザー承認の後に
別 PR で行う。**現時点では実施しない** (docich からの作業範囲外)。

### 5.3 話者運用 (S5)

docich 側は環境変数 (`SAY_VOICEVOX_SPEAKER_OVERRIDE`) と引数で話者を選択。sidecar
(`.voice`) 運用は soviet_now 側のまま。docich 実装は変更なし。
