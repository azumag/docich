# Pokete（実パッケージ＋外部オートプレイ）

`lxgr-linux/pokete` の実パッケージを導入し、docich側の外部オートプレイヤーが
PTY経由でキー操作します。ゲーム本体のコードは改変しません。

## インストール

次のいずれかで `pokete` コマンドを導入します（docichは自動インストールしません）。

```bash
pip install pokete
# または
x install pokete
```

`config/games/pokete.toml` の `[retro_corner].requires = ["pokete"]` を満たす
環境だけが抽選対象になります。`POKETE_BIN` でPATH外の実体を指定する場合は
`requires` にもその絶対パスを設定してください。

## 外部オートプレイ

- ドライバー: `games/pokete_auto.py`
- 試合ループ: `games/cli-wrappers/pokete_docich.sh`
- 保存先: `<state_dir>/pokete_save/pokete.json`（進行をシーン間で持続。`POKETE_SAVE_DIR` で変更可）

ドライバーは `pokete --save_dir <dir> --no_audio --no_mods` を疑似端末で起動し、
導入済みの実ゲームへ `y`（決定・クイック攻撃）、`w/a/s/d`（移動）、`Enter`/`Space`
（決定）のキーを外部から送信します。1シーン既定55秒、`DOCICH_TARGET_MATCHES`
（既定3）シーン上映します。HP/AP/XP/所持金/捕獲状態はシーン間で持続し、
次シーンの開始位置だけ草地へ正規化します。各シーンの増分スコアを
`<state_dir>/scores/pokete.jsonl` へ記録します。
ゲーム切替時は1シーン完走とスコア保存後の `Another game?` 境界を待ってから停止します。

## 手動確認

```bash
pokete
```
