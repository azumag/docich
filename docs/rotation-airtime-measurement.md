# rotation 占有時間の計測手順（ADR 0009 段階 1）

[ADR 0009](./adr/0009-sorengame-background-play.md) 段階 1 の計測項目のうち、
「rotation 占有時間の実測」を owner が本番帳簿コピーに対して実行するための手順。
ツールは `tools/rotation_airtime.py`（docich#7402）。本番の稼働中サービス・設定には
一切触れず、**コピーしたファイルだけ**を読む。

## 1. 手順

1. 本番 VM から帳簿のコピーを取る（read-only。コピー先は任意のローカルパス）:

   ```
   cp <本番の corner_rotation.json> ./corner_rotation.copy.json
   ```

   本番パスは rotation 運用の現行配置に従う（`docs/corner-rotation.md` の永続化節参照）。
   **直接編集・上書きはしない**。コピーを取ったら本番側には戻さない。

2. 集計を実行する:

   ```
   python3 tools/rotation_airtime.py ./corner_rotation.copy.json
   ```

   - JST 基準の日別集計は `--offset-hours 9`（既定は UTC 区切り）。
   - 機械可読な出力が要る場合は `--json`。

3. 出力を ADR 0009 の計測記録（issue または handoff）へ貼る。貼るのは集計値だけで、
   帳簿の生行（request id 等）は貼らない（ツールも集計値しか出さない）。

## 2. 出力の読み方チェックリスト

レポートが次を満たすことを確認してから計測値として採用する:

- [ ] 日別に **corner ごとの占有分数**と **sorengame 稼働時間（= 24h − 占有合計）**が出ている
- [ ] 集計対象期間（history の最古・最新の timestamp）が意図した期間を覆っている
- [ ] `unclosed_starts` / `unmatched_completions` / `failures` の unknown 件数が
      小さい（大きい場合は帳簿 history の有界ロールで pair が欠けている可能性。
      その旨を注記して採用するか、直近の complete な期間に限定して読む）
- [ ] 複数日またぎの長時間 corner（半熟英雄等）が日またぎで按分されている
- [ ] 異常終了した corner は占有にカウントされず failures 側に立っている
      （占有は実際には短時間発生している点に留意。ツールの limitation として出力にも明記される）

## 3. 解釈上の注意

- 帳簿 history は有界なので、古い start がロールアウトしている pair は unknown になる。
  長期トレンドを見たい場合は定期的にコピーを残し、各コピーで集計する。
- sorengame 稼働時間は「共有スロットが空いていた時間」であり、実際の試合数とは
  別指標（試合数は soviet_now 側の帳簿）。両者を突き合わせて初めて
  「時間圧縮 vs 時間当たり効率」が分離できる。
- 2026-12-20 並行セッション共有のインターバル 3 段階化（short=15/medium=30/long=30 分）は
  history pair 計測に影響しない（reservation/completion の意味は不変）。
