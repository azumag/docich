# 自動復旧（auto recovery）

owner が席を外していても、検証済みの定型復旧を VM 自身が実行する（2026-12-24 owner 決定）。
`docich-auto-recovery.timer` が30分ごとに `src/docich/auto_recovery.py` を呼ぶ。健全なら
1回の判定で終わる。異常があるときだけ、その回の中で1分ごとに見直し、最大25分まで復旧を進める。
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
| `rotation-unowned` | `dispatched` 予約の実行プロセスが生きているのに、対象 corner の owner state に同じ request id が無い | 15分 | 対象プロセスが属する reviewed rotation service を stop（timer が次の tick を起こす） |
| `rotation-execute-overdue` | `dispatched` 予約の exact owner が active のまま hard end を越え、stable な game-switch が同じ runtime を映し続ける | 5分 | 対象プロセスが属する reviewed rotation service を stop（owner state と latch は編集しない） |
| `switch-fifo-expired` | game-switch が `draining` / `quiescing` / `stopping` のまま、検証できる deadline を超えている | 15分 | `docich-game-switch-fifo.timer` を enable/start し、`docich-game-switch-fifo.service` を no-block restart（同じ `maintain-fifo` 経路。canonical phase や台帳は編集しない） |
| `yield-unpark` | 譲渡コーナー中に裏のソ連ゲームが停止したまま | 5分 | `recover_soren_yield.sh` |
| `soren-round` | ソ連ゲームの盤面が固まっている（MOVE は30分、STOP / GAMEOVER は10分更新なし。切替待ち中も含む） | 1分 | `recover_soren_round.sh`（盤面を退避して試合を作り直す） |
| `hanjuku-dead` | 半熟英雄が稼働中の記録なのに、死亡を証明できる（生存確認が偽、window 消滅、command port が2回無応答） | 5分 | `recover_hanjuku_runtime.sh` |
| `dead-runtime` | ほかのゲームで死亡を証明できる（CLI ゲームは生存確認が偽で所有プロセスも無い） | 5分 | `recover`（検知時の state と一致する場合だけ） |
| `bgm-mute` | BGM の再生がミュートされ、設定上は無音の意図が無い | 2分 | `recover_bgm_mute.sh` |

- 固まった試合・死んだ runtime の復旧では、その試合の進行を捨てる（2026-12-24 owner 決定）。
  実行する script も同じ条件を自分で再検証し、証明できなければ何も変えない。
- 意図した無音は `SOREN_GAME_BGM_VOLUME_PCT=0` か `tmp/mute_local_bgm` で表す。どちらかが
  あるとき、または `.env` を読めないときは、ミュートを外さない。
- `recover_soren_round.sh` は復旧に成功しても終了コード1を返す（子プロセス全体の終了を
  証明できないため）。成否は盤面が再び進んだこと（`healthy` へ戻ること）で判断する。
- `rotation-unowned` は、owner state を書く前の停止だけを対象にする。game/text_game/nethack/meriken 系は game-switch 要求の前に owner state を書くので、同じ request id が無い間は corner runtime を落とさない（shared な display/audio/stream 準備は冪等で、corner 本体ではない）。owner file を読めない、別 request の owner が非終了状態、heartbeat が古い、プロセスの cgroup から reviewed rotation unit を証明できない場合は触らない。停止直前には owner 初回作成と同じ flock を取り、owner state・heartbeat・cgroup を取り直し、対象 pid/request だけの prestart cancellation を書いてから unit stop の完了を待つ。復旧側が落ちても flock は kernel が外し、cancellation を見た execution は owner を書かずに中止し、rotation は同じ予約を失敗扱いせず次の tick で再試行する。登録済みの stop job は systemd が継続する。これにより、検証後に起動処理へ進んだ corner を止めず、復旧途中死で rotation を永久停止にもしない。試行回数は pid ごとではなく同じ request id で数える。
- `rotation-execute-overdue` は、owner が自分で終えるはずの期限だけを根拠にする。明示の `hard_ends_at` がある owner、または retro 系の `rotation_runtime_id` を持ち `ends_at` を厳密な slot 終端として使う ownerだけを対象にし、interactive corner や固定期限を持たない半熟英雄が `ends_at` 後の処理を続ける設計までは停止しない。stable でない game-switch、runtime identity の不一致、owner の terminal/restoring 移行、古い heartbeat、reviewed unit 証明の欠落では触らない。停止直前に canonical・owner・heartbeat・cgroup を取り直す。owner state と rotation latch は編集しないので、kill された execute は latch を書かず、次の timer tick が同じ予約の crash-resume を1か所だけで再生する。これが「latch は execute() 退出後にしか書かれない」不変条件を保つ境界である。
- 発生から復旧の開始までは、最大で30分と表の継続時間を足した程度かかる。
- 1回の判定での操作は最大1つ。切替・盤面・runtime・ローテーション・音の順に判定する。
- 同じ異常への試行は5回まで（間隔は5分・15分・30分・60分）。健全な状態が30分続くと回数を戻す。
- 5回試しても直らないときは、Twitch の視聴者アンケート（2分）で「もう一度復旧を試す／このまま
  待つ」を聞く。賛成が多数のときだけ、同じ復旧をもう1回試す。同数・0票・読み取り失敗は待つ。
  同じ異常で聞き直すのは2時間に1回まで。アンケート中に直れば終了する。`TWITCH_POLLS_ENABLED=1`
  でないときや、復旧の対象外と確定した異常では聞かない。
- アンケートの票数と判定は `vm-corner-monitor.yml` が Issue「[auto recovery] 視聴者アンケート: …」
  に反映する（障害1件につき1つ。聞き直しは同じ Issue に追記し、直ったら自動で閉じる）。
- 期限切れの `draining` と中断した切替は、従来どおり `docich-game-switch-fifo.timer` が復旧する。`switch-fifo-expired` はその担当 timer/service が残した停止だけを拾う予備経路で、期限前または deadline を検証できない切替中には触れない。timer 自体が止められていると1回の service restart 後に定期監視が戻らないため、復旧操作では timer も idempotent に enable/start する。restart 後の実際の cancel ACK・FIFO 再駆動も既存の `maintain-fifo` だけが行う。
- game-switch の排他ロックを誰かが保持していても、`switch-fifo-expired` だけは atomic な canonical state を lock なしで読み、同じ期限切れ request を再確認して restart できる。これは lock 保持中に固まった `maintain-fifo` を拾うための狭い読み取り経路で、receipt 台帳やほかの故障判定には使わない。canonical が不正・欠落・別 request へ進んでいる場合は従来どおり触らない。
- メリケンAIの停止マーカーの取り残しは soviet_now の `_soren91_stop_in_progress` が15分で外す。

## 自動では行わないこと

- 正常に進んでいる試合の中断、生死を確認できない runtime の停止
- 証拠の足りないラッチの強制解除（視聴者アンケートの結果でも行わない）、予約の破棄、台帳の編集
- owner が `stop` で止めた状態や、手動で置いた pause の解除
- VM・ネットワーク・外部サービス自体の停止

これらは corner monitor などの Issue に残るので、人が判断する。

## 確認と停止

```bash
journalctl --user -u docich-auto-recovery.service -n 20 --no-pager
cat run-soren-live/auto_recovery.json          # 現在の異常、試行回数、最後の結果
touch run-soren-live/auto_recovery.disabled    # 緊急停止。削除すると再開する
```

`status` は `healthy` / `waiting` / `attempted` / `polling` / `exhausted` / `busy` / `disabled`。
`exhausted` は自動では直らなかったことを表す。
