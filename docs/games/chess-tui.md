# chess-tui

`chess-tui` はRust製のターミナルチェスTUIです（GPL-3.0）。ローカル対戦、
UCIエンジン（Stockfish等）、Lichessに対応し、PGNビューアのオートプレイ機能を持ちます。

## インストール

Ubuntu 24.04の標準aptリポジトリには含まれていないため、環境に合わせて導入します。
docichは自動インストールしません。

- x-cmd: `x install chess-tui` または `x env use chess-tui`
  （<https://www.x-cmd.com/ja/install/chess-tui>）
- Cargo: `cargo install chess-tui`
- 公式リリースの `.deb` / バイナリ
- Homebrew: `brew install thomas-mauran/tap/chess-tui`

`config/games/chess-tui.toml` の `[retro_corner].requires = ["chess-tui"]` を満たす
環境だけが抽選候補になります。`CHESS_TUI_BIN` でPATH外の実体を指定する場合は
`requires` にもその絶対パスを設定してください。

## 自動プレイ（PGNオートプレイ）

`games/cli-wrappers/chess_tui_docich.sh` が同梱の19世紀の名局PGNを
`chess-tui --pgn <file> --no-sound --skin ASCII` で開き、PGNビューアの
`Space`（オートプレイ切替）と `+`（速度上げ）をtmuxペインへ送信します。
`CHESS_TUI_SCENE_SECONDS`（既定20秒）ごとに次の対局へ切り替え、
`DOCICH_TARGET_MATCHES`（既定3）シーン上映します。上映位置は
`<state_dir>/chess_tui_pgn_rotation` に保存し、次回のコーナー起動時に
未上映の名局から再開します。

同梱PGN:

- `games/chess-tui/pgn/opera_game.pgn`（Paul Morphy、1858年、17手）
- `games/chess-tui/pgn/immortal_game.pgn`（Adolf Anderssen、1851年、23手）
- `games/chess-tui/pgn/evergreen_game.pgn`（Adolf Anderssen、1852年、24手）
- `games/chess-tui/pgn/zukertort_immortal.pgn`（Johannes Zukertort、1883年、33手）
- `games/chess-tui/pgn/lasker_bauer.pgn`（Emanuel Lasker、1889年、38手）

各シーン終了時に `<state_dir>/scores/chess-tui.jsonl` へ記録を1行追記します
（名局再生のためスコアは0固定）。StockfishやLichess接続は使いません。

## 手動確認

```bash
chess-tui --pgn games/chess-tui/pgn/opera_game.pgn --no-sound --skin ASCII
```

PGNビューアで `Space` を押すとオートプレイが始まり、`+` / `-` で速度を変更できます。
