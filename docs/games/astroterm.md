# astroterm

`astroterm` はターミナル上に星・惑星・星座・月相をASCII/Unicodeで描画する
プラネタリウムです（MIT、C実装）。productionでは `text-game` 親枠のサブゲームとして
自動アニメーションで上映します。

## インストール

Ubuntu 24.04の標準aptリポジトリには含まれていないため、環境に合わせて次のいずれかで
導入します。docichは自動インストールしません。

- x-cmd: `x install astroterm` または `x env use astroterm`
  （<https://www.x-cmd.com/ja/install/astroterm>）
- 公式リリースの実行ファイル、または `da-luce/astroterm` のソースからビルド
- Arch/Fedora/Homebrew/Nix/Guixなどのディストリビューションパッケージ

`config/games/astroterm.toml` の `[retro_corner].requires = ["astroterm"]` を満たす
環境（`PATH` 上に `astroterm` がある、または `ASTROTERM_BIN` で実体を指定）だけが
抽選候補になります。`ASTROTERM_BIN` はCLIランチャー経由でゲームペインへ渡されますが、
`requires` の判定は `PATH` 上の `astroterm` を見るため、`ASTROTERM_BIN` にPATH外の実体を
指定する場合は `requires` にもその絶対パスを設定してください。

## 自動プレイ（上映）

`games/cli-wrappers/astroterm_docich.sh` が `astroterm` を次の高速アニメーション設定で
起動し、`ASTROTERM_SCENE_SECONDS`（既定15秒）ごとに地点を切り替えて
`DOCICH_TARGET_MATCHES`（既定3）シーン上映します。

```text
--color --constellations --grid --unicode --speed 10000 --fps 64
```

地点は東京・ロンドン・シドニー・シンガポール・ニューヨーク・カイロを順に巡回します。既定3シーンでも6地点へ到達できるよう、次回開始位置は `<state_dir>/astroterm_location_rotation` に保持した巡回位置から再開します。
各シーン終了時に `<state_dir>/scores/astroterm.jsonl` へ記録を1行追記します
（プラネタリウムのためスコアは0固定）。

## 手動確認

```bash
astroterm --color --constellations --grid --unicode --speed 10000 --fps 64 \
  --latitude 35.6762 --longitude 139.6503
```

`q` または `ESC` で終了します。
