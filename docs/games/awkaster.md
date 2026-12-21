# awkaster

`TheMozg/awk-raycaster` はAWK（gawk 4.0以上）で書かれたターミナル向け
レイキャスターFPSです（MIT License）。Wolfenstein 3D風の疑似3Dダンジョンを
探索し、モンスターを撃ちながらエレベーターを起動して脱出します。

## 同梱ソースと配信向け調整

- 同梱: `games/awkaster/awkaster.awk`（上流のMITライセンスを保持）
- 上流からの調整: 端末サイズを `w=40`, `h=24`（80x24端末に収まる解像度）、
  描画を軽量な文字モード（`colormode = 1`）、エレベーター到着を300ムーブに調整
- `AWKASTER_AUTO=1` のとき、内蔵の `autoplay_key()` が
  マップのBFS経路探索でエレベーター地点（`inPosition()`）へ向かって移動・旋回し、
  近くのモンスターへ射撃します。手動実行時は従来どおりWASD/JL/Space/Xで操作できます。

## 実行資格と自動プレイ

`config/games/awkaster.toml` の `[retro_corner].requires = ["gawk"]` を満たす
環境だけが抽選対象になります。`GAWK_BIN` でPATH外の実体を指定する場合は
`requires` にもその絶対パスを設定してください。

`games/cli-wrappers/awkaster_docich.sh` が `DOCICH_TARGET_MATCHES`（既定3）まで
`gawk -f games/awkaster/awkaster.awk` を自動実行し、試合終了時に
`<state_dir>/scores/awkaster.jsonl` へスコアを記録します。

## 手動確認

```bash
gawk -f games/awkaster/awkaster.awk
```

操作: `W/A/S/D` 移動、`J/L` 旋回、`Space` 射撃、`X` エレベーター起動、`Q` 終了。
