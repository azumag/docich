# 軽量・フリーゲーム（CLI/TUI・SDL/X11）

Issue #15 で拡充した、ROM や非再配布データを必要としない軽量フリーゲーム群の
導入・操作・再利用可能な `native`（SDL/X11）アダプタの仕様をまとめます。

## 対象タイトルと Ubuntu 24.04 利用可否・ライセンス

| ゲーム ID | タイトル | アダプタ | Ubuntu 24.04 パッケージ | ライセンス | 設定ファイル |
|---|---|---|---|---|---|
| `robots` | Robots | `cli` | `bsdgames` (`universe`) | BSD-3-Clause | `config/games/robots.toml` |
| `nsnake` | Snake | `cli` | `nsnake` (`universe`) | GPL-3+ | `config/games/nsnake.toml` |
| `ninvaders` | Space Invaders | `cli` | `ninvaders` (`universe`) | GPL-2+ | `config/games/ninvaders.toml` |
| `pacman4console` | Pac-Man | `cli` | `pacman4console` (`universe`) | GPL-2+ | `config/games/pacman4console.toml` |
| `moon-buggy` | Moon Buggy | `cli` | `moon-buggy` (`universe`) | GPL-2+ | `config/games/moon-buggy.toml` |
| `bastet` | Bastet (Tetris) | `cli` | `bastet` (`universe`) | GPL-3+ | `config/games/bastet.toml` |
| `freedroid` | Freedroid | `native` | `freedroid` (`universe`, `freedroid-data` 依存) | GPL-2+ | `config/games/freedroid.toml` |

いずれも Ubuntu 24.04 (`noble`) `universe` で amd64 / arm64 向けに提供されており、
リポジトリへ ROM やバイナリアセットを含めません。

## インストール

既存 Soren 本番環境へ影響を与えない `--no-upgrade` 方針で `scripts/setup_ubuntu_arm.sh`
に全パッケージを登録しています。個別に導入する場合は次のように実行します。

```bash
sudo apt-get update
sudo apt-get install -y --no-upgrade \
  bsdgames nsnake ninvaders pacman4console moon-buggy bastet freedroid
```

## 基本操作

```bash
bin/docich games
bin/docich start freedroid
bin/docich obs freedroid
bin/docich send freedroid '{"type":"key","keys":["Return"]}'
bin/docich switch ninvaders
bin/docich stop
```

## タイトル別の注意点

### CLI/TUI ゲーム（`nsnake` / `ninvaders` / `pacman4console` / `moon-buggy` / `bastet` / `robots` / `gnurobots` / `twenty48` / `minesweeper` / `sokoban` / `connect4` / `astroterm` / `chess-tui` / `pokete` / `wumpus` / `awkaster` / `astra`）

- 5 タイトルは `games/cli-wrappers/*_docich.sh` と `brains/<game>/brain.py` を組み合わせ、
  低遅延ローカル bot による無人自走とスコア記録（scorelog）を行います。
- `robots` は resolver brain が盤面を解析して自動プレイし、scorelog に記録します。
  `gnurobots` は `games/gnurobots/gnurobots_docich.sh` が試合を回し、同梱の Scheme
  スクリプトが自動プレイとスコア記録を行います。どちらも production の `text-game` 親枠に登録されています。
  `gnurobots` は apt パッケージではなく、`games/gnurobots/README-docich.md` の手順で
  ビルド・配置した `/usr/local/bin/gnurobots` がある環境だけが抽選候補になります。
- `twenty48` / `minesweeper` / `sokoban` / `connect4` はリポジトリ内のPythonで完結する
  自動プレイゲームです。詳細は [`self-contained-text-games.md`](./self-contained-text-games.md) を参照してください。
- `astroterm` はターミナル製プラネタリウムで、高速アニメーションを自動上映します。
  導入方法と動作は [`astroterm.md`](./astroterm.md) を参照してください。
- `chess-tui` はターミナル製チェスTUIで、同梱PGNのオートプレイを上映します。
  導入方法と動作は [`chess-tui.md`](./chess-tui.md) を参照してください。
- `pokete` は実パッケージを外部オートプレイヤーが操作します。
  詳細は [`pokete.md`](./pokete.md) を参照してください。
- `wumpus` は古典Hunt the Wumpusの実バイナリを内蔵オートプレイヤーで操作します。
  詳細は [`wumpus.md`](./wumpus.md) を参照してください。
- `awkaster` はAWK製レイキャスターFPSを自動操作で上映します。
  詳細は [`awkaster.md`](./awkaster.md) を参照してください。
- `astra` はPure Python製のASCII 3D都市探索を自動シティツアーで上映します。
  詳細は [`astra.md`](./astra.md) を参照してください。
- `ninvaders` は `src/docich/ninvaders/` に `play -> evaluate -> improve -> verify -> promote/rollback`
  の自己改善ループ（sandbox / arena / store）を持ちます。
- `pacman4console` は最小 `29x32` の pane を要求するため、`config/games/pacman4console.toml` で
  `cols = 29`, `rows = 32` と `cell_aspect = "1:2"`（配信側のみの正方形セル補正）を指定しています。
- Robots の詳細は [`docs/games/robots.md`](./robots.md) を参照してください。

### SDL/X11 ゲーム（`freedroid` と再利用可能な `native` アダプタ）

- `src/docich/adapters/native_x11.py` が汎用 `native` アダプタ（`NativeX11Adapter` および
  `NativeX11CoordinatorAdapter`）を提供します。
- `[native]` テーブルで任意の小規模 SDL/X11 アプリを起動できます:
  - `command`: 実行コマンド（文字列または配列。`/usr/games` も自動探索）
  - `window_pattern`: `xdotool search` でフォーカス・起動確認するウィンドウ名パターン
  - `audio_enabled`: `true` 時は `PULSE_SINK = g.audio.sink_name`（既定 `docich_sink`）へ分離、
    `false` 時は `SDL_AUDIODRIVER=dummy` を設定
  - `sdl_software_render` / `projection_sdl_software_render`: ヘッドレス Xvfb 環境向けソフトウェア描画指定
  - `env`: 追加環境変数テーブル（`DISPLAY` の上書きは名前空間分離維持のため禁止）
  - `readiness_probe`: `type = "window"`（既定）または `type = "process"`
- 配信の `viewport_width/height` が設定されている場合、`NativeX11CoordinatorAdapter` は
  ゲーム本来のウィンドウ寸法を維持したまま `presentation.py` 経由で 960x540 枠へ
  contain 投影します（Soren の `:99` や既存配信エンコーダを再起動しません）。
- `freedroid` は `-w`（ウィンドウモード）で起動し、既定では `[agent] enabled = false`
  かつ自動ローテーション対象外です。今後リアルタイム用低遅延 bot・改善ループを追加する際は、
  既存の `ninvaders` / `brains/` と同様にゲーム本体と分離して接続します。
