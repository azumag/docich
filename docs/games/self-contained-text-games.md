# 自己完結テキストゲーム（自動プレイ）

外部パッケージやROMに依存せず、リポジトリ内のPythonスクリプトだけで動く
テキストベースゲームです。productionでは `text-game` 親枠のサブゲームとして
24時間rolling rotationに登録されています。

| ゲームID | タイトル | 種類 | 自動プレイ |
|---|---|---|---|
| `twenty48` | 2048 | スライドパズル | 盤面評価 + 期待値探索 |
| `minesweeper` | Minesweeper | 推理パズル | 確定推論 + 低リスク推測 |
| `sokoban` | 倉庫番 | 運搬パズル | 有界BFSで解法探索 |
| `connect4` | Connect Four | 対戦ボード | alpha-beta探索 |

## 構成

- ゲーム本体: `games/text-games/<game>.py`
- 試合ループ: `games/cli-wrappers/selfplay_docich.sh <game>`
- 設定: `config/games/<game>.toml`

ラッパーは1試合ごとにゲームスクリプトを `--auto --scorelog <path>` で起動し、
`DOCICH_TARGET_MATCHES`（既定3）まで再起動します。終了時は子プロセスツリーを
止め、スコアは `<state_dir>/scores/<game>.jsonl` に1試合1レコードで追記します。
ゲーム本体は `--seed` で再現でき、`DOCICH_SELFPLAY_DELAY` で1手あたりの表示間隔を
調整できます（既定 0.15 秒）。
試合結果の保存後、各CLIラッパーは `Another game?` の試合終了境界を表示して
短く待機します。ゲーム切替時はこの境界を待ってから旧ゲームを停止するため、
進行中の試合結果が失われません。

## 操作・表示

これらは配信用の自動プレイ枠として起動します。`[agent] enabled = false`、
`[corner] self_play = true` で、CLIアダプタの80x24端末にボードと進行状況を描画します。
手動で試す場合は次のように実行できます。

```bash
python3 games/text-games/twenty48.py --auto --seed 1
python3 games/text-games/minesweeper.py --auto --seed 1
python3 games/text-games/sokoban.py --auto --seed 1
python3 games/text-games/connect4.py --auto --seed 1
```

## 実行資格

`requires = ["python3"]` を満たす環境でだけ抽選候補になります。追加のaptパッケージや
ROMは不要です。
