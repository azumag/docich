# Hunt the Wumpus

Eric S. Raymond版 `wumpus`（1974年Atari版Hunt the Wumpusの忠実な移植）を
`text-game` 親枠で自動プレイします。

## インストール

Ubuntu 24.04では標準パッケージに含まれないため、環境に合わせて導入します。
docichは自動インストールしません。

- ソースビルド: <http://www.catb.org/~esr/wumpus/> のtarballを取得して `make`
- x-cmd: `x env use wumpus`
- Homebrew（macOS）: `brew install wumpus`

`config/games/wumpus.toml` の `[retro_corner].requires = ["wumpus"]` を満たす環境だけが
抽選対象になります。`WUMPUS_BIN` でPATH外の実体を指定する場合は `requires` にも
その絶対パスを設定してください。

## 自動プレイ

`games/wumpus_auto.py` が実バイナリを疑似端末経由で起動し、
`INSTRUCTIONS (Y-N)` / `SHOOT OR MOVE (S-M)` / `WHERE TO` / `NO. OF ROOMS` /
`ROOM #` / `SAME SETUP (Y-N)` のプロンプトを解析して自動応答します。
洞窟の20部屋グラフを探索し、臭い・風・コウモリの警告から危険を避け、
Wumpusの位置が絞れたら矢を放ちます。

`games/cli-wrappers/wumpus_docich.sh` が `DOCICH_TARGET_MATCHES`（既定3）まで
試合を回し、1試合ごとに `<state_dir>/scores/wumpus.jsonl` へ
勝敗・手数・矢数から算出したスコアを記録します。

## 手動確認

```bash
wumpus
```

`m` で移動、`s` で射撃、`q` で終了です。
