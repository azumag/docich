# Astra 3D

`KGBos/astra` はPure Python標準ライブラリだけで動く、ターミナル向けの
ASCII 3D都市探索ゲーム／レイキャスティングエンジンです（MIT License）。
疑似3Dの街並み、自律走行する車、歩行者、昼夜サイクル、天候、GPSミニマップを備えます。

## 同梱ソース

- 上流リポジトリのスナップショットを `games/astra/` に同梱
- 実行: `python3 games/astra/main.py --demo`
- `--demo` は `_update_demo_camera()` による自律シティツアーです
  （道路に沿って自動前進し、交差点で旋回、街並み・車・天候・昼夜が自動で進行）

## 自動プレイ（上映）

`games/cli-wrappers/astra_docich.sh` が `main.py --demo` を
`ASTRA_SCENE_SECONDS`（既定20秒）だけ実行し、シーンごとにシードを
`5 → 42 → 101 → 7 → 23 → 256` と切り替えて `DOCICH_TARGET_MATCHES`（既定3）シーン上映します。次回開始位置は `<state_dir>/astra_city_rotation` に保持した巡回位置から再開します。
終了時に子プロセスを停止し、`<state_dir>/scores/astra.jsonl` へ記録します
（探索鑑賞コーナーのためスコアは0固定）。

`requires = ["python3"]` のみで、追加パッケージは不要です。
`ASTRA_MAIN` でPATH外のエントリポイントを指定する場合は `requires` も合わせて設定してください。

## 手動確認

```bash
python3 games/astra/main.py --demo --seed 5 --fps 15 --width 80 --height 24
```

手動操作時は `W/A/S/D` 移動、`Q/E` 旋回、`M` ミニマップ、`T` 時間帯、`R` 天候、
`X` / `Esc` 終了です。
