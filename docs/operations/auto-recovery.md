# 自動復旧（auto recovery）

owner が席を外していても、検証済みの定型復旧を VM 自身が実行する（2026-12-24 owner 決定）。
`docich-auto-recovery.timer` が約1分ごとに `src/docich/auto_recovery.py` を1回呼ぶ。
GitHub Actions と owner の workflow 実行には依存しない。手動の operator は従来どおり
owner-only のまま残る。

## 対象

| rule | 条件 | 継続時間 | 実行する既存経路 |
| --- | --- | --- | --- |
| `plane-recover` | game-switch が `failed` | 10分 | `recover`（検知時の state と一致する場合だけ） |
| `plane-recover` | `idle` で `retiring` の片付けが残る | 2分 | 同上 |
| `loop-pause` | `idle` で、切替が置いた `soren_loop.paused` が残る | 3分 | `OrphanedLoopPauseRelease`（所有者を証明できた場合だけ） |
| `base-game` | 失敗の結果として稼働ゲームが無い | 2分 | `start sorengame` |
| `rotation-latch` | ローテーションが `recovery_required` | 10分 | `recover_corner_rotation.sh`（operator の `recover-failed` と同じ） |
| `yield-unpark` | 譲渡コーナー中に裏のソ連ゲームが停止したまま | 5分 | `recover_soren_yield.sh` |

- 1 tick の操作は最大1つ。上から順に判定する。
- 同じ異常への試行は5回まで（間隔は5分・15分・30分・60分）。健全な状態が30分続くと回数を戻す。
- 期限切れの `draining` と中断した切替は、従来どおり `docich-game-switch-fifo.timer` が復旧する。
- メリケンAIの停止マーカーの取り残しは soviet_now の `_soren91_stop_in_progress` が15分で外す。

## 自動では行わないこと

- 進行中の試合を終わらせる操作（`recover_soren_round`、`recover_soren_game`、`ready` での `recover`、半熟の `recover-runtime`）
- 証拠の足りないラッチの強制解除、予約の破棄、台帳の編集
- owner が `stop` で止めた状態や、手動で置いた pause の解除
- BGM のミュート解除（意図したミュートと区別する証拠が無い）
- VM・ネットワーク・外部サービス自体の停止

これらは corner monitor などの Issue に残るので、人が判断する。

## 確認と停止

```bash
journalctl --user -u docich-auto-recovery.service -n 20 --no-pager
cat run-soren-live/auto_recovery.json          # 現在の異常、試行回数、最後の結果
touch run-soren-live/auto_recovery.disabled    # 緊急停止。削除すると再開する
```

`status` は `healthy` / `waiting` / `attempted` / `exhausted` / `busy` / `disabled`。
`exhausted` は自動では直らなかったことを表す。
