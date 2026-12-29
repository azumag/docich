# 全cornerの24時間rolling rotation

## 構造とcatalog

`config/docich.soren-live.toml` の `[corner_rotation].corners` がproduction登録の正本。
CLI/端末ゲーム17本（NInvaders・nsnake・Bastet・Moon Buggy・pacman4console・Robots・GNU Robots・
2048・Minesweeper・倉庫番・Connect Four・astroterm・chess-tui・Pokete・Wumpus・awkaster・Astra 3D）は
`adapter="text_game"` の1つの親枠 `text-game` に登録し、枠の実行時に実行可能な
サブゲーム1本を `request_id` から決定論的に抽選する。PAPER・メリケン・NetHack・
半熟英雄は独立した項目のままである。視聴者向け名称は「テキストベースゲームコーナー」。
カタログ移行前の個別CLI枠で記録された予約・履歴・解放監査は、対象ゲーム名をpinとして保持したまま
`text-game` のidentityへ引き継ぐ。ただし半熟英雄はVM限定ROMのため、
ROM/core/adapter適格性を通った項目だけを有効数Nに数える。ゲーム設定の無効化、実行ファイル不足、catalogの
`paused=true`、`state_dir/corners/<id>.paused` を反映し、Nを固定しない。

ついたて将棋も自動抽選の候補とする。既存のWorker statusが終局状態
(`stopped` / `finished` / `queue_timeout`)かつ`readyForNextRun=true`の場合だけ
適格とし、対局中・終局未確認・制御経路不通の間はNから除外する。
1枠で1局を実行し、既存の最大時間・停止確認・元画面への復帰・cooldownを維持する。

失敗したSoren復元世代が`retiring`に残り、別leaseのSoren ownerが`ready`で
稼働している場合、正規の`docich recover`は同一外部singletonの旧世代を収束できる。
正確なretiring identity、進行中broker request/ack/resourceがないこと、loop/watchdogの
一意な生存、検査前後のcanonical一致を要求し、現在のSorenを停止しない。
証拠不足なら旧世代の停止も拒否する。収束後に固定`recover-failed`で予約を解決する。

`adapter="game"`の項目には`target_matches`（整数1〜100）、
`adapter="text_game"`の項目には`target_matches`または`target_matches_by_game`を任意指定できる。
省略時は従来の`retro_corner.target_matches`（既定3）を継承する。
productionの`text-game`では`nsnake`だけを1試合とし、開始以降のscorelog保存を確認して既存の終了・復帰へ進む。
時間上限、試合境界待ち、次slotの間隔とcooldownは維持する。試合数はNに加算しない。
Moon Buggyに未評価の改善候補がある場合は、次の枠をABBAの4試合（途中終了なら残り試合）にし、
各試合の開始時にbaseline/candidateの重みを固定する。scorelogには腕と重みSHA-256を残す。
4試合後、各腕2試合の平均スコアが高い方を採り、同点はbaselineを維持する。候補は
headless評価の点差だけでは棄却しない。4試合目のスコア記録後、candidateの平均が
baselineを上回ればその場でstrategyとlive brainへ反映する。baselineが勝つか同点なら
現行戦略を維持する。比較中にstrategyが別変更されていた場合も上書きしない。
試合数を扱わないPAPER/メリケン/専用NetHack adapterへの指定と不正値は設定エラーとする。

`corner_catalog.py` は登録検証、`corner_rotation.py` は選択・時刻・履歴・予約、
`corner_adapters.py` はcorner固有managerの構築と実行、
`CornerExecutionCoordinator` は共通program slotの排他を担当する。
実際の開始・境界待ち・停止・子プロセス解放・復帰は既存`GameSwitchCoordinator`へ委譲する。
スケジューラにgame/PAPER/メリケンの選択分岐や固定時刻優先はない。

PAPERは`PaperCornerManager`の逐次生成・発話完了待ちを維持する。catalogと実行stateの
`live_eligible=false`を固定し、PaperBroker、仮想約定、取引側の安全ゲートは変更しない。
ニュースや理論値から実注文へ接続する経路は追加しない。
メリケンは既存のliveness監視と声、NetHackは既存の保存境界を引き継ぐ。

JEVは自動有効化されていない手動のplayer-policy試験であり、従来から定期cornerではない。
`config/market-paper.toml`の株式/FXも現行設定では双方無効。これらの有効化は本変更に含めない。
新adapterが必要な項目を未対応名でcatalogに追加した場合は起動時に拒否する。

## rotation tickの入口は複数あり、環境を揃える

rotation tickは `docich-corner-rotation.service`（`corner-rotation tick`）だけでなく、
専用PAPERの `docich-paper-corner.service`（`paper-corner tick`）からも回る。同じ台帳と同じ
lockを使い、毎分lockを先に取った方がdispatchして、そのプロセスでcornerを実行する。
このため、入口ごとに環境変数が違うとcornerの適格判定が入口で変わる。例えば
`DOCICH_NEW_CORNER_ENABLED=1` が無い入口では見聞コーナー（kenbun）が不適格になり、固定一周の
消化でそのentryが黙って捨てられる。rotation tickを回すunitは同じゲート環境を持たせる
（`docs/operations/paper-corner-environment.md`）。

見聞（kenbun）の各トピックは配信ネイティブの情報画面として、`display.width/height`
（本番 1280×720）が既知なら `(0, 0, width, height)` の全画面に提示し、コーナー中だけ
ステータス枠・通知枠を覆う（2026-12-23 オーナー依頼）。AI文明観察
（ai-civilization-observer）も同じ扱いで全画面に提示する（2026-12-27 オーナー依頼）。
ビューHTMLは960×540を基準に縦横比維持で拡大し、`display.width/height` が無い環境では
従来の `viewport` へ fallback
する。枠の位置・サイズは変更せず、終了は既存 GameSwitch の復帰経路で元画面へ戻す。
見聞・AI文明観察以外の新規コーナー（research-paper）は従来の viewport のまま。

## dispatch policy（`schedule_mode`）

- `interval`: 通常終了したcornerの `duration_class` ごとの終了後ギャップで次を待つ。
  `very_short_gap_minutes` / `short_gap_minutes` / `medium_gap_minutes` /
  `long_gap_minutes`（分）が正本で、production は 2026-12-20 オーナー判断どおり
  short=15・medium=30・long=30（暫定）、2026-12-23 オーナー指定で
  very_short=5。明示がなければ medium/long は `interval_minutes`、short はその半分、
  very_short はその4分の1を使う。`very_short` は連続視聴ランキングのような
  ごく短い枠（duration 5分、終了後ギャップ5分）用。
  したがって長時間cornerが画面を占有しても、その終了後に同じギャップを取る。
  異常終了・開始失敗・中断ではこのギャップを待たず、直近の失敗cornerを避けて次を即時起動する。
  全eligible cornerがcooldown中なら、最初に明けるまでコーナーを出さずソ連ゲームを続ける
  （2026-12-30 オーナー決定。残り最短を繰り上げる2026-11-22の例外は廃止）。
- `queue`: 間隔アンカーを使わず、共有スロットが空き次第、rolling cooldown外の候補から
  **一様ランダム**に1本選んで連続発火する。乱数は `seed`・`slot`・corner IDのSHA-256で
  与えるため、同じledger seedと同じslotでは再現でき、再起動で再抽選しない（`slot`は発火ごとに
  進むので順序は毎回引き直される）。全eligible cornerがcooldown中（候補が空）のときは、
  最初にcooldownが明ける時刻まで待つ。`next_due_at`は「次に発火可能な時刻」の
  意味になり、この待機ではその明ける時刻になる。
  発火は常に1本ずつで、重複・並行起動はしない（pending・共通program slotは両modeで同じ）。
- `prediction_hold_wait_minutes`（既定90、0〜180）は予想in-flight中にdueコーナーを
  待たせる上限。`prediction_handoff_seconds`（既定180、0〜900）はコーナー直後に
  予想を先に開始する猶予。
- `cooldown_hours`（既定24、productionは8）は同一cornerを再選択できるまでのrolling窓。小さいほど連続性が上がる。
  どのmodeでも予約・実開始・終了・手動使用をcooldownへ数える。自動選択がcooldown中のcornerを
  開始する例外は無い（手動起動だけがcooldownを無視する）。長すぎると空き時間が増えるため、
  productionは実測の一巡（2026-12-30時点で約8.6時間）より少し短くしている。
- queue modeの実効間隔は、候補がある間は `max(cooldownが許す範囲, 直前cornerの所要時間 + 改善レーンの待ち)`。
  全eligible cornerを消化した後は、最初のcooldown明けまで待つ。
- queue modeでは次のcornerは前の改善ジョブの終端を待たない（`resources_released`の
  改善待ちを外す）。改善ジョブは `locks/corner-improve-lane.lock` の共有レーンで直列化し、
  同時実行を1本に制限する。レーン待ちは1800秒で打ち切り、取得できない回は
  `status=skipped` / `reason_code=lane-busy` をdurable recordに残す。corner本体と
  次の発火は止めない。interval modeは従来どおり改善ジョブの終端を待つ。
- 改善ジョブが共有stateの上書きと競合しないよう、retroのspawnは確定済みの
  `started_at` / `ends_at` をepoch秒でjobへ明示する（`--started-at` / `--ends-at`）。
  次コーナーが先にstateを書き換えても、jobは自分のコーナー期間だけを評価する。

## 視聴者アンケートによる自動調整（2026-12-24 オーナー決定）

12時間ごとのTwitchアンケート（`games/soviet_now/workers/poll_worker.sh`）は、
`tmp/state/corner_poll_plan.json` があればその計画に従って種類を切り替える。
計画の生成と結果の適用は docich の `corner_poll.py` が担当し、既定の巡回は
`casual → popular → casual → interval`（`DOCICH_CORNER_POLL_KINDS` で変更可）。

- `casual`: 従来どおりAIが雑談アンケートを生成。ローテーションへの影響なし。
- `popular`: 「また見たいコーナーは？」を自動抽選対象から最大4件で尋ねる。
  選択肢に出て0票だったcornerは、cooldownを基本の `cooldown_hours` 1回分ずつ加算する。
  加算は0票のたびに積み上がり、上限も期限もない（1回で2倍、2回で3倍）。
  1票でも入ったcornerは、1位でなくても加算が0に戻る（2026-12-30 オーナー決定）。
  同票でも同じ規則を使う。誰も投票しなかった回と集計不明の回は変更しない。
  選択肢に出なかったcornerは変わらない。
  負け数は `corner_tuning.json` の `losses` に持つ。勝者のcooldownを縮める以前の
  ブースト（`boosts`）は廃止し、ファイルに残っていても無視する。以前はブースト中に
  固定一巡を止めていたため、`!rotation` が予定を出せなくなっていた。
- `interval`: 「コーナーの間隔は？」（5分短く / 今のまま / 5分長く）を尋ねる。
  過半数のときだけ、既知の `*_gap_minutes` をまとめて±5分（5〜60分の範囲）調整する。
- 調整値は `state_dir/corner_tuning.json` に保存し、削除すればTOMLの値に戻る。
  緊急停止は `DOCICH_CORNER_POLL=0`。

## 時間と重複排除（interval mode）

- 通常終了後の待ち時間は、終えたcornerの `duration_class` に対応する
  `very_short_gap_minutes` / `short_gap_minutes` / `medium_gap_minutes` /
  `long_gap_minutes`。`interval_minutes` は medium/long の既定値と、
  実行中の予告・legacy ledger fallback の基準である。未設定時の従来型anchorは86400/N秒で、
  毎tickに実効Nを再評価する。ただし active な固定一巡の間は、implicit ギャップ導出と fallback
  anchor の基準は一巡の cadence 水準（下記）を下限として縮まない。N=0なら待機する。
- 選択候補は有効cornerのうち、予約・実開始・終了・手動使用が直近24時間にないもの。
  終了時刻も使用に数える保守的な契約とし、長時間枠・遅延開始でcooldownが短くならない。
  24時間ちょうどで再び候補になる。したがってclass別ギャップとfallback cadenceは目標であり、
  遅延やcornerの長さによって本数/日を保証しない。候補空は待機せず、最後の使用が最も古いcorner（残りクールダウン最短）を
  次の枠で開始する。次の枠はinterval modeではinterval anchor、queue modeでは共有slotが
  空いた時点。予約済みmanualのcornerと休止・無効のcornerはこのfallbackから除外する。
- 初回はdue。既存retro履歴があれば引き継ぐ。取りこぼしは1回にまとめ、過去slotを連発しない。
  通常終了が確定したslotは、終了時刻へ `duration_class` 別ギャップを加えた時刻を `next_due_at` にする。
  実行中やlegacy ledgerだけが見える間は、実際に受理/開始したslotから `interval_minutes`（未設定なら24/N）を
  fallback anchorとし、queuedの遅延開始が分かれば更新する。
- 永続seed、slot番号、corner IDのSHA-256順位で候補を選ぶ。登録順に依存せず、同じseedと
  clockで再現可能。seedは初回だけ生成し、再起動による再抽選をしない。全cornerがcooldown中なら
  最初に明けるcornerを、明けた時刻に開始する（同時刻ならcorner ID順で安定）。
- 時刻逆行は以前の観測時刻へ戻るまで待つ。観測間隔が24時間を超えた場合は、長期停止と
  大幅時計変更を区別できないため24時間隔離する。判定は `last_seen_at` だけでなく
  ledger が最後に書いた活動時刻（`last_result.at`・history・`last_slot_at`・
  予約の `selected_at`）の最新値で行うため、1枠が24時間超ロックを保持して正常終了
  した場合は隔離しない。本当に停止していた場合は新しい行が書かれないので従来どおり
  隔離する。clock/seedはテストへ注入できる。

## 次コーナーの予告（`next_corner.json`、2026-11-07 オーナー依頼）

コーナーとコーナーの間（sorengameが表に出ている間）、右サイドバーに
「次：〜 / 18:00 予定」を出す。予告は推測ではなく、共通timerが
**dueより前に確定させた次の1枠**である。

- `CornerRotationManager._next_corner_notice` が次のcornerと開始可能時刻を決める。
  interval mode で固定一巡がある間はその先頭を使い、無い場合だけ dispatchと同じ規則
  （interval anchor → 全eligible cornerがcooldown中なら最初に明けるcornerとその時刻 → 予約済みmanualが
  先ならそれ）で決める。動的順位はdispatchと同じ
  `seed`・`slot`・corner IDのSHA-256。
- 決定は `state_dir/next_corner.json` へboundedに投影する。seed・slot・request UUIDは
  含めない。`corner` / `label`（視聴者向け表示名）/ `when`（表示用時刻）/
  `due_at` / `source`（auto|manual）/ `hold` / `remaining_games` / `decided_at` /
  `updated_at` だけ。`remaining_games` は予想round（v2）の残り試合数（0〜100）で、
  `hold="prediction"` のときだけ意味を持つ。
- dispatchは、固定一巡がある間はその順序を優先し、無効なentryだけをdispatch時にskipする。
  固定一巡が無い場合は、予告したcornerがまだ候補ならそれを優先する。一度出した予告を
  別のcornerへ差し替えないためで、候補から外れた（pause・cooldown・manual予約との
  競合）ときだけ引き直して投影も更新する。
- 枠の開始（pending確定）時に投影を消す。sorengameへ戻った次のtickで次の予告を出す。
  `game_switch.json` の `active.game` が `sorengame` でない間（他コーナー・special view・
  復帰失敗）は出さない。queue modeは間隔が無いので、予約済みmanualがあるときだけ出す。
- **予想ガード（48試合のprediction）中も予告は出す。** in-flightのpredictionは
  コーナー入りの境界を待たせるため開始時刻を約束できない。`hold="prediction"` と
  `remaining_games` を記録し、配信側はコーナー名と「N試合後」を表示する
  （残数不明/0なら「予想終了後」）。読み上げは行わない。
- **コーナー終了直後は予想を先に始める猶予を出す。** `last_result` がterminal
  （completed / interrupted / expired）で `prediction_handoff_seconds` 以内、
  prediction workerが稼働中、predictionがin-flightでない、次の決定がauto、かつ
  次のdueが猶予より先なら `hold="prediction-pending"` を出し、配信側は
  「予想開始待ち」と表示する。予想が始まれば次のtickで `hold="prediction"` に変わる。
  猶予が切れても予想が始まらない場合は `hold=null` の時刻掲示へ戻し、その時刻は
  prediction作成の抑止（下記）で守る。queue modeは時刻約束がないためこの猶予を出さない。
- **予想中のdueコーナーは10分でexpireさせない。** auto dispatchは掲示が
  `prediction` の間 `prediction-hold`、`prediction-pending` の間
  `prediction-handoff` として待つ。上限は `prediction_hold_wait_minutes`（既定90分）で、
  超過時は `prediction-hold-timeout` をstateへ記録して通常のboundary待ちへ戻す
  （固まった予想で永久に塞がない安全弁）。マニュアル予約は既存経路のまま。
- **予想と改善の開始はsoviet側で掲示と実行中のコーナーに連動する。**
  `lib/corner_notice_state.py` が `next_corner.json` を読み、`time`/`prediction`/未知holdでは
  新規48試合予想を作らない。`prediction-pending` のときだけ、acc>0や改善running/lockが
  あっても予想の作成を許す（A/B・hot streak・48試合条件は維持）。改善ロック作成は `hold` が
  付いている間は行わず、試合消化だけを続ける。
- **WebUIのコーナー欄は予想roundの進捗と待ち理由を表示する。** 予想がin-flightの間は
  `current_prediction.json` の `games_completed` / `max_games` / 残り試合と、
  `prediction_retry/resolve.json` のretry状態・`regression_check_in_progress` の有無を
  boundedに投影し、「起動要求済み」のpendingが予想の完了待ちなのか、48/48完了後の精算待ち
  なのかを区別する。`next_due_at` はローテーションの目安であり、予想ホールド中の実際の
  開始時刻ではない。予想roundが48/48で完了しているのに境界が更新されていない場合は
  「精算の反映待ち」として表示する（境界の公開は従来どおりSoren側が行う）。
- **コーナー実行中も新規予想を始めない。** コーナーが始まると `next_corner.json` は消えるため、
  掲示だけではSoren gameが裏にいる間の予想開始を防げない。`corner_notice_state.py` は同じ
  `game_switch.json` の `phase`/`active.game` も読み、`ready` + `sorengame` 以外（PAPERの
  `paper-view`、切替中、failed/recovery_required、idle）では新規予想を作らない。
  `game_switch.json` が未読・破損・未知phaseのときはfail-openで予想を止めない。改善の開始は
  この判定では変えない（従来どおり掲示中の `hold` だけが抑止する）。
- **枠確定からコーナー開始までの間も新規予想を始めない。** 回転は pending 確定時に
  `next_corner.json` を消し、試合境界・オーディオ待ちのあと `game_switch` を切り替える。
  この間 `game_switch` はまだ `sorengame` なので、`corner_rotation.json` の
  `pending` / `manual_pending` が非空の間も `corner_notice_state.py` は新規予想を作らない
  （2026-11-15 13:32 の PAPER で、枠確定後の待ち時間に作られた予想がコーナー中に残るのを観測）。
  さらに interval では `next_due_at` まで `LEAD_SECONDS`（300秒）以内も同じ扱いにする。
  `next_corner.json` の欠落・遅延があっても予定直前の予想開始を防ぐためで、queue mode は
  時刻約束がないので pending / active だけで守る。台帳が未読・破損・未知schema・非数値の
  `next_due_at` のときは fail-open。改善バッチの加算はこの判定では変えない。
- 枠の終了後、`last_result` がterminal（completed / interrupted / expired）かつ
  30分以内なら、共有audio queueへ1回だけ「次のコーナーは〜、18時からの予定です。」を
  入れる。`notice_spoken_for`（request UUID）で冪等にし、`dedup_scope` も同じ
  requestに結ぶ。復元未確認（`unverified`）では読み上げない。
- 配信側は `overlays/direct_broadcast_overlay_state.mjs` が
  `<docich>/run-soren-live/next_corner.json` を読み、`nextCorner` として
  `/__soren_overlay/broadcast/state` に載せる。
  `overlays/direct_broadcast_overlay.html` は右サイドバー上部のカード
  （`#next-corner`）として描画する。記録が10分更新されない・予定時刻を15分過ぎた
  （`hold` なし）・未知の `hold` のときは出さない。`hold="prediction"` は予定時刻を
  過ぎても表示を続け、`remaining_games` を「N試合後」として表示する
  （不明/0は「予想終了後」）。`hold="prediction-pending"` は「予想開始待ち」。
- 投影・読み上げはbest-effortで、書けない・届かないことは rotation の選択・実行・
  復帰を止めない。
- 反映の注意: 共有サイドバーの state (`/__soren_overlay/broadcast/state`) を組み立てる
  のは共有オーバーレイサービス (`/home/ubuntu/soren/lib/shared_overlay.mjs`) で、
  docich の state builder を import 時に読む。`overlays/direct_broadcast_overlay.html` を
  変える deploy は workflow が `reload_shared_overlay.sh` を自動実行するが、
  **gitlink 同期だけの deploy（soviet 側の配線変更）は自動では再起動されない**ので、
  正規の `ops/vm_actions/reload_shared_overlay.sh` で再起動して
  `/__soren_overlay/broadcast/state` に `nextCorner` が出ることを確認する。
  同じ deploy は Soren91 の inline GAME/OPS レールも `refresh_soren_inline_overlay.sh` で
  再描画する（2026-11-15 追加）。inline レールは install 時に HTML を読むため、
  この step が無いと overlay HTML の変更が次の gitlink 変更まで配信へ出ない。
  `ops/vm_actions/soren_inline_overlay_refresh_epoch` を bump しても再描画できる。

## 自動コーナーの一巡予定（`timetable.json`、`!rotation`、2026-12-20 オーナー依頼）

interval mode では、次の自動コーナーを最初に決められる時点で、その先の自動抽選対象を
**1回ずつちょうど1巡**する順序も確定する。目的は、サイドバーの「次のコーナー」だけでなく、
そこから先にどの自動コーナーへ進むかを視聴者へ示すことである。queue mode では
間隔ベースの一巡を作らない。

- 生成タイミングは、前の枠が終わり `pending` / `manual_pending` が無い idle tick で、
  auto の次コーナー決定が初めて成立した時点である。not-due 待ちや prediction hold /
  prediction-pending でも生成する。pending write-ahead まで待たないため、通常は
  `next_corner.json` の予告が出るのと同じタイミングで一巡も存在する。ただし予告と同じく、
  共有 game switch 上で sorengame 以外が映っている間は生成せず、チャットへの自動投稿も行わない。
- roster は生成時点の auto eligible 集合。`manual_only`・disabled/paused・adapter unavailable は
  既存の eligible 判定で除外する。未来時刻の manual 予約がある corner は、その manual 実行が
  事実上その順番を担うため roster から外す。生成後に catalog へ追加された corner は次の一巡から入る。
- 先頭はその時点の既存 auto 次コーナー決定（有効な既存予告を含む）に合わせる。残りは
  seed/slot/corner の SHA-256 rank・rolling cooldown・人気投票による加算を
  shadow history / shadow slot 上で1 interval ずつ進めて決める。shadow 候補はその一巡で未選択の
  roster corner に限り、各1回までとする。全員がcooldown中なら最初に明ける時刻まで
  時計を進める。一巡の長さ（基本cooldownの方が長ければそれ）を過ぎても明けないcornerは、
  その一巡には入れない。一巡が固定するのは順序だけであり、各 entry の
  実際の開始間隔は通常の interval mode と同じく終了時刻へ `duration_class` 別ギャップを加えた
  end-to-start で決まる（長時間cornerが後続のギャップを食い潰さない #7416 の契約を一巡内でも維持する）。
  24h/N の動的 interval を使う設定では、active な一巡の cadence 基準を途中で短くしない。
  基準は生成時点の間隔を下限とする水準線で、eligible 数が増えても縮まない一方、pause 等で
  eligible 数が減って 24h/N が長くなればその長い方へ合わせ、一度長くなった水準は eligible が
  戻っても一巡の間は維持する。この基準は implicit ギャップ（`*_gap_minutes` 未設定時）の
  導出と、実行中・legacy ledger の start+interval fallback anchor の両方に使う。
  保護の範囲は一巡の entry それぞれの開始までであり、最終 entry を消化した時点で一巡は
  終了する。最終 entry の完了後に次の一巡の先頭を待つギャップは、その時点の実効 N と
  class別ギャップに従う（次の一巡は新しい roster と生成時点の基準で作り直される）。
  shadow simulation の interval 刻みは cooldown 順位の近似であり、実際の間隔は終了時刻+
  class別ギャップで動くため、short 主体の一巡では実開始が simulated 時刻より早くなり、
  実行時に先頭がまだcooldown中のことがある。その場合は開始せず一巡に残し、
  次の明けているentryを先に実行する。
- 生成後にcooldownが明けたcornerは、tickごとに一巡へ加える（2026-12-30 オーナー依頼）。
  位置は明けているentryの後ろ、まだ明けていないentryの前。加えたcornerは `added` に記録し、
  残りが `added` だけになったら次の一巡として作り直し、そこで自動投稿する。
  これで `!rotation` には、明けているcornerが常に全部載る。コーナー実行中はtickが
  進まないため、実行中に明けた分は終了後の最初のtickで加わる。
- 確定した順序は `corner_rotation.json` schema v1 の optional `timetable` に保存する。
  ledger schema version は変えない。形式は `{"schema":1,"entries":[corner,...],"generated_at":...,
  "announcement_key":...,"history_markers":{...}}` で、`entries` はこれから自動実行する残りだけを保持する。
  実行・skip 済みの corner は残さない。`history_markers` は生成時に観測済みだった corner ごとの
  最終使用時刻で、生成後の manual / 系外実行だけを検出する内部基準である。`announcement_key` は重複投稿抑止用の内部値で、
  公開投影や本文には出さない。壊れた `timetable` は順序を勝手に再構成しないため fail-closed で
  `RotationError` とする。旧 ledger の欠落は「一巡なし」として読める。
- active な一巡がある間、`next_corner.json` の auto 予告は `entries` の先頭を使う。
  ただし manual reserved・生成後の実使用という既確定の無効化だけは先読みし、次の有効な entry を示す。
  eligibility の一時変化では先読み skip せず、固定順の先頭を表示し続ける。
  このため pause や一時的な disabled が起きた場合でも、実際の skip は dispatch 時にだけ確定する。
  例外として auto eligible が0件の間は既存仕様どおり予告自体を出さないが、ledger の残り順と
  `timetable.json` は保持する。retired / catalog から削除された corner は復帰しない永続除去として
  load 時に entries から除く。
- dispatch は `entries` の先頭から最初に安全な corner を選ぶ。cooldown 順位は生成時の
  shadow simulation で近似済みである。cooldown中のentryは消費せず残し、明けているentryを選ぶ。
  明けているentryが無く一巡の外に明けたcornerがあれば、一巡を残したままそちらを実行する。生成後に roster 外の corner が新しく
  明けても既存entryの相対順は変えない。無効になるのは、catalog から外れた・pause/disabled/adapter unavailable・
  manual reserved・生成時点の `history_markers` より新しい実使用がある entry である。
  それより前の corner はその dispatch の state 保存で skip として消費し、後続順は維持する。
  残せる entry が1件も無ければ例外的に旧一巡を破棄し、その slot は従来の動的選択へ退避する。
  次の idle tick から新しい一巡を作る。manual 実行は一巡の枠を消費しないが、同じ corner が
  生成後に実行されていれば後で skip される。
- schedule mode が interval 以外へ切り替わった tick では、古い固定順は破棄する。queue mode の
  動的 dispatch に interval mode の順序を持ち越さない。interval へ戻ったときは新しい一巡を作り直す。
- `state_dir/timetable.json` は公開投影で、`{"schema":1,"corners":[...],"updated_at":...}` だけを持つ。
  corner ID は `next_corner.json` で既に公開している運用 identity なので含めるが、seed・slot・
  request UUID・announcement key・開始時刻・generated_at は含めない。`updated_at` は投影自体の
  更新時刻として含める。`entries` が空ならファイルを消す。
  投影はラベルを持たず、表示側・投稿側は `corner_notice.corner_label` を使う。
  コーナー実行中も残り順は有効なので、pending だからという理由だけでは消さない。
  projection の書き込み・削除失敗は dispatch を止めない。
- 開始時刻は載せない。2番目以降の開始時刻はコーナー長・prediction hold・manual割り込みで動くためで、
  確定できるのは順序だけである。次の1件の時刻は従来どおり `next_corner.json` が示す。
- 新しい一巡を保存したら、その保存成功後に1回だけチャットへ全件の予定を投稿する。
  保存そのものが投稿権利の claim であり、送信失敗・chat pause・deferred・保存後の crash でも
  再送しない（best-effort / at-most-once）。投稿は既存の Soren outbound queue 経路を使い、
  430 UTF-8 bytes 以下へラベル単位で分割する。説明文も同時に投稿し、bot の通常投稿として
  既存の self/announcement 分類に乗せる。Helix announce API は使わない。予定本文だけでなく
  説明文・固定文も送信直前に同じ broadcast filter / 禁止文字 / byte 上限で検査し、
  1件でも unsafe ならその投稿を行わない。
- `!rotation` はチャット本文が完全一致したときだけ反応する。入口は既存の
  `bin/docich-puyo-chat-inbox` → `docich.puyo_chat_inbox.append_chat` で、soviet_now の
  chat daemon は変更しない。処理は GameSwitch lock や puyo slot の有無に依存せず、
  `corner_rotation.json` や rotation lock は読まず `timetable.json` だけを読む。
  投影が無い・不正なら固定文「次の一巡の予定はまだ決まっていません。
  決まりしだいチャットでお知らせします。」を返す。一巡の最後のcornerの実行中や復旧待ちが該当する。
- コマンド応答は残りの予定を同じ 430 bytes 規則で投稿し、続けて `!rotation` の説明文を投稿する。
  説明文は行頭を `!rotation` にせず、チャット入力・ユーザー名・msg-id を含めない。
  全体 cooldown は120秒で、専用 lock と `corner_timetable_reply.json` に atomic claim する。
  同一 msg-id の再配信は600秒・最大64件の bounded dedup で抑止する。claim 後の送信失敗でも
  その場で再送せず、cooldown 中は無応答とする。コマンド処理が失敗しても puyo inbox への
  通常 mirror は従来どおり続行する。
- 初回デプロイでは既存 pending/running を対象外とし、その完了後の最初の idle tick から生成する。
  ledger migration や backfill は不要。rollback した旧コードは未知の `timetable` を保持するだけで、
  従来の動的選択を続ける。

## 永続化、キュー、所有権

`state_dir/corner_rotation.json` schema v1にseed、slot、適格性、履歴、next_due、
last_seen、pending、request UUID、結果をatomic writeする。
`locks/corner-rotation.lock`を実行/復帰まで保持し、timerの重複tickは即座に待機する。
選択をside effectより先に記録する。program境界やFIFO待ちではpendingを消さず、
同じrequest UUIDを既存game-switch receiptへ再投入する。

## コーナー入りの境界（`boundary_ready`: Soren予想 + オーディオキュー、#2236）

実行枠を取る前に、`program_slot(wait_boundary=True)`が共有境界（`src/docich/corner_boundary.py`）を
待つ。待ちは既存の`rotation_wait_minutes`（既定10分）で有界で、期限切れは`CornerWaitExpired`として
**実行せず**`queued`/`expired`でその回を飛ばす（latchは残さない）。境界は次の2つ。

1. **Sorenの予想がin-flightのとき**だけ、`tmp/state/corner_boundary_prediction.json`の
   `completed_at`が要求時刻以降になるまで待つ。`prediction_worker`が停止・休止中は
   `ACTIVE`/`LOCKED`が残っていても待たない（停止したworkerが全コーナーを永久に塞がない）。
2. **共有オーディオキュー（`COMMENT_QUEUE_DIR`、既定`<soren>/tmp/.comment_queue`）が
   完全に静かになるまで待つ**。対象は`comment_*.txt`（キュー待ち）と`comment_*.playing`
   （再生中）の両方で、どちらかが1件でもあれば開始しない（視聴者コメントや他コーナーの
   告知の後ろにイントロが割り込まないため）。キューが無い・読めない場合は「静か」とみなし、
   壊れたキューで全コーナーを塞がない。

- ディレクトリ解決は`src/docich/comment_queue.py`の1箇所で、soviet_nowのshell sink
  （`lib/outbound_queue.sh` → `broadcast/comment.sh`の`get_comment_backlog_counts`）と同じ規則:
  プロセス環境の`COMMENT_QUEUE_DIR` → `<soren>/.env`の`COMMENT_QUEUE_DIR` → `tmp/.comment_queue`。
  相対値はSoren root基準（shellはcwd=Soren rootで動く）。
- **改善サイクルとA/Bはこのboundaryではゲートしない**（試合/ラウンド境界はgame-switch
  coordinatorが所有し、A/Bは一時停止して再開する）。掲示中の改善**開始**はsoviet側の
  `corner_notice_state` ゲートが抑止する。
- 境界待ちをするのは`wait_boundary=True`のコーナー（view系=weather/tsuitate/yoso、
  external video、paper/retroの通常経路）。**NetHackとSoren91（Meriken）は既存設計で
  `wait_boundary=False`**であり、この境界を待たない（Soren91はoverlay-only linkage、
  NetHackは自前のround boundaryが正本）。この除外は#2236でも変更していない。
- 無線の背景ラジオは専用の`RADIO_DEFERRED_QUEUE_DIR`（`tmp/.radio_deferred_queue`）で流れるため
  この境界では待たない。コーナー告知は共有キューへ`comment_announce_*`として入るので待つ。
- **出口側の待ち**: 衝立将棋の感想戦（`tsuitate_narration.wait_for_audio_boundary`）も
  同じ「audio queue が完全に静か」を待ってから読み上げる。入りと違い**有界（既定180秒）で
  fail-open**: 期限切れでも感想戦は読み、queue が読めない場合も即座に進む（コーナーの復帰を
  遅らせない）。結果は `review.boundary`（`quiet` / `timeout` / `unavailable` / `skipped`）に残す。
- 残る注意: `audio_worker`自体が停止していると`.txt`/`.playing`が残り続け、全コーナーが
  期限切れを繰り返す（開始しないだけで、枠・latch・他workerは壊さない）。診断の
  `corners.boundary.audio`（`queued`/`playing`/`oldest_age_sec`/`reason`）とworker健全性で
  切り分ける。

### 失敗したcornerの隔離とlatch（`failed_corners` / `status=recovery_required`、#2187）

**1つのcornerの失敗で他のcornerのローテーションを止めない。** 予約後の実行が例外で終了した
場合は、次の順で判定する。

1. 当該requestのadapter state、同一requestのterminalなrollback receipt、復帰先のcanonical
   owner、残存資源を照合し、失敗したstartが一度もcornerをactiveにせず安全に元へ戻ったと
   全て確認できれば、corner stateを`interrupted`として予約を確定する（cooldown維持・二重起動なし）。
   手動予約ではledgerに記録された`state_file`を使い、そのcorner固有の手動stateだけを照合する。
2. そのterminal証拠が無い場合でも、**共有program slotとgame-switch planeが当該requestを
   保持していないと証明できれば**（`_slot_reusable()`: canonicalが`idle`/`ready`で安定した
   非corner runtimeを所有、`operation`/`request_id`/`deadline_at`/`candidate`/`previous`/`retiring`
   が空、当該requestのreceiptがterminalまたは不在、FIFOに当該requestが残っていない、
   adapterの`resources_released()`が真）、予約を解放して**次のcornerをそのまま起動する**。
   このとき
   - `corner_rotation.json`の`failed_corners`へ`{corner, request_id, at, resolution, reason_code,
     error_kind}`を**固定shape・有界件数（16件）**で追記し、`resolution=released-unverified` /
     `reason_code=failed-corner-slot-released`として残す（直すための記録。request identityは
     診断・UIへ出さない）。同時に`released_requests`（cornerごとに直近の解放requestを1件だけ持つ
     有界な写像）へも記録する、
   - 失敗した使用を`history`へ`source=failure`で記録する（rolling cooldownは通常どおり効くので、
     同じcornerは既定24時間後にまた抽選されうる）、
   - 共有program slotのowner記録（`docich_program_active.json`）が**当該cornerのstate fileだけを
     指名している**ときは、そのrowも解放する（`release_program_owner()`）。削除はprogram flockを
     保持した状態でのみ行い、flockが取れない場合（他cornerが実行中）・別cornerの所有・rowの不在/
     破損はfail-closedでrowを残す。`_observe()`も同じ解放を毎tick再実行するため、修正前に書かれた
     rowも次tickで消え、SSHによる手作業の復旧を要さない（#2282）、
   - `status`は`waiting`/`ready`のままで、`tick()`は止まらない。
   解放済みの失敗はadapter観測が`failed`等のBUSYのまま残り得る。`_observe()`は
   `released_requests`が指すrequestに限り、**その時点で`_slot_reusable()`が
   再び真のときだけ**BUSY観測を枠占有として数えない（後で別ownerが所有すれば即座に待機へ戻る）。
   adapterがowner-onlyの`recover_failed` hookを持たない場合（`no-hook`）も、2回連続の
   failed観測をstale証明として同じslot解放経路へ渡す（2026-11-16。これが無いと、解放できる
   失敗rowが`status=waiting`のまま永続的に次枠を塞ぐ）。
   ただし解放前に書かれたrowが残っている間は、次のcornerはまず共有slotの待ちに落ちる。slot待ちの
   tickは`corner-rotation.lock`を保持し続けるため他のtickは`already-running`を返し、rowの解放は
   そのtickが待ち窓（`CornerExecutionCoordinator`の`wait_seconds`、既定600秒）を使い切った後の
   最初のtickで行われる。この形は`status=recovery_required`のlatchを作らないので
   `recover_corner_rotation.sh`の対象外である。
   released ownerがadapter側でまだretireされていない間（`settle_released_failure`が`None`=延期、
   または`False`=hook未実装/retire不可）、その共有state fileはselectionから外れる
   （`excluded[<id>]=released-owner-unretired`）。同じfileへの再dispatchは別requestの失敗を量産し、
   有界auditから元requestの解放証拠を押し出すだけなので行わない（#3682）。
   解放証拠を全て失った古い`failed` ownerの復旧は、固定operation
   `check-release-stale-failed-owner` / `release-stale-failed-owner`による
   （本書末尾「証拠を失った failed owner の固定解放（#3682）」参照）。
3. 共有slotの安全が証明できない場合だけ、`status=recovery_required` /
   `reason=execution-or-state-unverified` / `error_kind=<固定enum>`でlatchし、`tick()`は
   自動開始と手動startを拒否する。この場合も`failed_corners`へ`resolution=recovery-required`の
   行を残す（**同一requestにつき1行**。latchを毎分再判定しても増やさない）。
   latchは**毎分のtickが同じ判定を再試行**する: 1.のterminal commitか2.のslot証明が
   成立した時点で、operator無しで自動解除して次のcornerへ進む（証明が成立しない限り解除しない）。

例外本文はstateに書かない（provider出力やcredentialを含み得るため）。`failed_corners`にも
例外本文・payload・request identityは保存しない（固定reason_codeと固定`error_kind`のみ）。
手動予約（`manual_pending`）も、1.のterminal commitか2.のslot証明が成立した時点で自動解放する
（2026-11-16 オーナー判断: 1つのコーナーの失敗で次のコーナーを止めない）。解放時は
`manual_pending`だけを消し、requestとfailureは`failed_corners`/`history`に残す。
証拠が成立しない間は従来どおり待機/latchを維持する（fail-closed）。

#### 終了済みcornerが枠を保持している場合（reclaim、#2187）

2.のslot判定でcanonicalが**そのcorner自身のgame**を所有している場合でも、そのcornerが
**すでに終了している**なら枠は空きとして扱う（reclaim可能）。終了済みruntimeはgame-switchが
停止して切り替えられる残骸であり、「枠が埋まっている」ことを停止理由にしない。

- 終了済みと認定するのは、adapter観測が当該requestで `status ∈ {completed, interrupted, expired, idle}`、
  または `status=failed` かつ `started_at` がある場合だけ。**起動前失敗（`started_at` なし）や
  `active`/`restoring` 等は生きたコーナーの可能性があるため reclaim しない**（従来どおりlatch）。
- timerはまずadapterの`recover_failed_restore()`（review済みrestore復旧の狭い入口。prelaunch失敗の
  確定・general retry・game選択/起動を含まない）でbase game（recorded `previous_game`）への復帰を試す。
  **この入口を持つのはretro系（game / Meriken）とview系（tsuitate / weather / yoso）**で、
  view系は `status=restoring` に記録済みのrestoreだけを、記録済み`previous_game`へ再実行する
  （新しいcornerの選択・forecast再取得・beta制御はしない）。元のrestore requestはterminal失敗で
  再開できないため、**最初の試行が1本だけfresh request idを`restore_recovery`へdurableに記録し、
  以降の試行は同じidを再利用**する（1 restoreにつきreplayは1本。失敗したreplayを作り直さない）。
  NetHackはrotation lockを取るためtimerからは呼ばず、固定operatorの
  `nethack-corner recover-failed-rotation`が担う。
  予算は**requestごとに3回**、間隔は**5分・15分・45分**（`auto_restore` recordへdurableに保存）。
  各試行は既存の420s上限・boundary延長なし・durable recordの再利用に従う（新しいrequestを乱造しない）。
- 復帰に成功すればcorner stateがterminalになり、1.または2.で予約が確定して次のcornerへ進む。
- 復帰に失敗しても、**枠がreclaim可能な限り予約を解放して次のcornerへ進む**。
  このとき`failed_corners`へ`reason_code=base-game-unrestored`を記録し、base gameが
  戻っていないことを後から直せるようにする（履歴・cooldownは通常どおり）。
- 枠がreclaim可能になるまで（planeが`ready`でない・in-flight・receipt未終端・FIFO未終端・
  資源未解放など）は自動試行を続け、3回で打ち切って`reason_code=restore-recovery-exhausted`を
  **1回だけ**記録しlatchを維持する（以後はoperatorの固定operation）。
- 予算の状態は診断 `corners.corner_rotation.auto_restore_*`（corner / attempts / attempt_limit /
  next_at / last_status）で見える。request identityは出さない。

#### plane自体がterminal failedに残った場合の自動復旧（2026-11-16）

失敗したswitchがrollbackできず、canonicalのgame-switch planeが`failed`/`recovery_required`の
まま残るとslot証明が成立せずlatchが続く。tickは同じ予約に対して、**安定したterminal phaseだけ**を
対象にreview済みの`GameSwitchCoordinator.recover()`を自動で再試行する（in-flightのswitchは触らない）。
予算はrequestごとに3回・5/15/30分のbackoffで、上限到達後はlatchを維持する。復旧が成立すると
同じtickがterminal/slot証明を再評価し、成立すれば予約を解放して次のcornerへ進む。
予算の状態は診断 `corners.corner_rotation.auto_plane_recovery_*`（corner / attempts /
attempt_limit / next_at / last_status）で見える。request identityは出さない。

復旧は固定operation `recover-failed`（`ops/vm_actions/recover_corner_rotation.sh`）だけ:

1. `bin/docich --config ... corner-rotation recover` がlatchを解決する。
   - adapter観測に同じrequestの**terminal**があれば、それを確定する
     （request identity・history・cooldownを保ち、**二重起動しない**）。
     失敗startのterminal rollback証拠が揃う場合は`interrupted`として確定する。
     `rolled_back` でない `quiesce_failed`（試合終了境界の待機中にSorenの
     lifecycleが停止したなど、canonical側の復旧対象が残らない失敗）は
     `retro-corner-operator recover-failed` が `interrupted` として確定する
     （#1044）。受領記録が `switch` / `status=failed` /
     `error_code=quiesce_failed` / cornerが記録したのと同じ
     `from_game`→`to_game` を証明し、かつcanonicalが別ゲームを所有したまま
     静止している場合のみ確定する。**再実行はしない**（同じ切替の
     drainingへ再入して同じ失敗を繰り返すため）。
     start方向の受理codeは `start_failed` / `agent_start_failed` /
     `quiesce_failed` / `readiness_timeout` と、**要求全体のdeadline超過
     `timeout`**（`game_switch._failure_code`）を含む（#2187）。`timeout` も
     自身のrollbackでprevious gameへ戻るため、他のcodeと同じ証拠ゲート
     （receiptが`rolled_back`・双方向game一致・`restored_generation`とcanonical
     activeの一致・cleanup完了・candidate/previous/retiring不在・request/generation一致）
     を全て満たす場合だけ確定する。証拠不成立は従来どおり`failed`のまま。
     この受理はretro系（game / NetHack / Meriken。`RetroCornerManager`を継承）と
     view系（tsuitate / weather / yoso）の両方に適用される。
     `recover-failed` のowner routingは、**自動予約の**NetHack/Merikenは専用CLI、
     tsuitate / weather / yoso / PAPER と**手動予約の**NetHack/Merikenは
     corner固有CLIを挟まず `corner-rotation recover` に直接進む（それらの失敗証拠は
     自managerが持ち、adapterの `reconcile_failed_start` が確定する。専用CLIは
     自動予約のstate fileしか所有せず、retro CLIは当該fileを見られないため、
     その拒否/queueが本来の解除stepを塞いでいた。#2187）。retro gameと
     未知のownerは従来どおりretro CLIの復旧を先に通す。
     PAPERの `reconcile_failed_start` は常にFalseを返す（PAPERにretro型の
     per-request reconcileは無く、`reconcile_terminal_failures` が正規の書き手）。
     予約は次のtickのterminal観測で解放され、次コーナーへ進む。
     コーナー**完了後**のrestore失敗（state=`failed`、`completed_at`あり、
     restore receiptが `switch`/target=記録済みprevious/terminal
     （`rolled_back`/`failed`/`succeeded`）で、`switch_request_id`が
     `rotation_request_id`と別）も同じ固定operationで扱う（#1868/#1870）。
     1. canonicalが`ready`で記録済みprevious gameを所有し、証跡
        （`rolled_back`は `restored_generation` 以上のactive generation、
        `succeeded`はactive identity一致）を確認できる場合は `interrupted`
        として確定する。`completed_at`/`last_error` は証跡として保持し、
        改善ジョブは起動しない。
     2. canonicalが`ready`でcorner gameを所有したまま（rollbackのまま）の
        場合は、元receiptと最新canonical resultを照合して復旧対象を確認する。
        rollbackは現在active generationと`restored_generation`の一致、
        boundary失敗の`failed`は`retained_active`本人一致とcancel済みを要求する。
        旧bot leaseを再利用せず、検証した現在のgame/runtime/generation/leaseを
        **全ゲームのexpected_source fence**としてcoordinatorへ渡す。
        fresh request ID・元restore ID・source・phaseは`restore_recovery`へ
        dispatch前にatomic保存し、queuedやdriver中断は**同じID/payload**で再開する。
        準備時刻と420s後のabsolute deadlineを同じrecordへ保存し、FIFO receiptにも
        同じdeadlineを一度だけ保存・照合する（再送で延長しない）。
        再実行は420s上限・boundary延長なしで行い、
        成功後に `interrupted` として確定する。タイムアウト・失敗は
        `failed` のまま残り、terminal receiptと現在ownerを検証できる場合だけ
        次の固定operationが新しい試行を準備できる。
     Case A/Bとも終端前に`retiring=[]`と最新cleanup証拠を確認する。
     receiptはfinalize前に保存されるため、成功receiptだけでは資源解放を認定しない。
     generationは正整数、cleanupは欠落/nullまたは厳密なfalseだけを受け入れる。
     明示error codeを旧復旧文言より優先する。timerはこのrestore経路へ
     **自動では入らない**（固定operationが実行する）。ただし後述の「end失敗の自動restore再実行」だけは
     timerも同じreview済み経路を試行上限・backoff付きで呼ぶ（#2187、オーナー判断2026-10-14）。
     restore候補のreceiptが欠落・不正でもgeneral retryへfallbackしない。
     accepted driverの中断は同じrequestのcoordinator recoveryへ収束させる。
     ただし初回source検査前の`validating`ではsource fenceを先に確認し、
     他runtimeを復旧対象にしない。commit直後にreceipt未確定なら、同requestの
     canonical resultを照合してreceipt確定とfinalizeを同じwriter lockで完了する。
     receipt欠落・不一致、canonicalが`ready`でない、別gameがactive、
     cleanup未完了のときは確定しない（latch維持、fail-closed）。
     自動予約は `pending`、手動予約は `manual_pending` を同じ規則で解決し、
     手動のcompletedだけ `manual-completion` の履歴行を足す。
   - そのrequestが**一度も起動していない**自動予約なら、ledgerは `waiting`/`execution-pending`
     のまま予約を保持して戻す。以降は通常の `tick()` がgame-switch phase・program slot・
     cooldown・所有権を検証してから同じrequestで実行する。原因が残っていれば再度latch
     され、`error_kind` が固定分類として残る。
   - 自分のrequestが**実行中／corner側が要復旧**（列挙順に依存しない。1件でもbusyなら拒否）、
     `pending` と `manual_pending` の同時存在、catalogから削除された予約、時計逆行は
     拒否してlatchのまま（exit非0、unitには触れない）。
   - **手動予約でterminal観測がまだない**（一度も起動していない）場合は、予約を消さずに
     `waiting` / `manual-request-needs-resume-or-recovery` へ戻す。以降の `tick()` は
     自動発火を止めて待ち、**同じ手動 start が同じrequestで再開**するか、当該cornerの
     手動 stop/recover と game-switch receipt が終了を証明するまで保持する
     （操作者のスロットを暗黙に捨てない。観測が有れば同じ規則でcommitする）。
   - 時計の逆行は**どの分支より先に**拒否する（復旧が `last_seen_at` を過去へ書き換えない）。
   - 成功時だけ `last_seen_at` を現在時刻へ進める（長期latch後の復旧で、次のtickが
     長期停止の隔離（24時間）へ落ちないようにするため。cooldownは履歴だけが決める。
     前方ジャンプを隔離で検知できるのはこの復旧操作を経由した場合だけ、という意図的な非対称）。
2. 成功した場合だけ `systemctl --user --no-block restart` でreviewed unitを起動し、
   直後のtickが同じrecorded gameを再試行する。**成否の契約は「試した」ではなく
   「ledgerから `recovery_required` が消えた」こと**で、残存時と、ledgerが存在して読めない
   場合はCLIが非0（exit 4）を返してunitを触れない（ロック競合・rotation無効時も同じ。
   ledgerが存在しなければlatchは無いので0）。結果JSONには `latch_resolved` を含め、
   ログを読む側はexit codeとこのフラグで判定する。

`tick()` は証明（terminal commit / slot証明）が成立した範囲でのみlatchを自動解除し、
証明の無いlatchを強制clearしない（毎分のtimerが同じ判定を再試行する）。
ledgerの手編集・`pending`の強制clear・state削除・seed再生成・時計調整は復旧手順ではない。
`error_kind` は**初回のlatch時**の固定分類として、次にlatchし直すまでledgerと診断に残る。
復旧操作が拒否された時に上書きしない（拒否理由より元原因の分類を残す）。
診断は `corners.corner_rotation` に `error_kind` と `pending_corner` / `pending_phase` /
`pending_age_sec` / `pending_owner` / `pending_owner_status` を固定投影し（予約が在る限り、
latch中かどうかを問わず出す）、latch自体を総合 `warn` としてruntime health alertへ届ける。
失敗したcornerは `failed_corners`（直近8件、`corner` / `at` / `resolution` / `error_kind`）として
固定投影する。`resolution=released-unverified` は「記録して他cornerのローテーションを継続した」、
`recovery-required` は「共有slotの安全が証明できずlatchを維持した」を表し、
request identity・例外本文は出さない。
この固定投影を入力に、10分ごとの監視workflowがコーナー不正終了とローテーション異常
（latch・overdue・解放済みownerの未退役・timer停止など）を固定タイトルのIssueへ
自動起票し、解消時に自動closeする。判定・重複排除・本文の固定fieldは
`ops/vm_actions/corner_health.py`、運用手順は
[`corner-health-monitor.md`](operations/corner-health-monitor.md) を正本とする。
復旧操作はこの監視に含めない。
復旧後の `tick()` のcooldown再検証は `phase=="selected"` の予約だけで、
`dispatched` の復元はdispatch時の履歴行がcooldownを担保する。
`cooldown_exempt` は2026-12-30より前に作られた予約にだけ残りうる互換fieldで、新しい予約には付けない。

起動済みcornerは無効化後も安全な終了・復帰を継続する。まだ起動していない予約が無効化
された場合は予約を保持して待機する。pending対象のcatalog削除は要復旧。
各managerのstateには`rotation_request_id`と`rotation_runtime_id`を記録する。
同名ゲームでもruntime世代が違えば復帰せず要復旧。終了境界不明、timeout、停止未確認、
canonicalの危険phase、failed/restoringの他ownerも次の開始を阻止する。例外はPAPERの
手動枠が復帰失敗を記録した後、stateに完了時刻があり、`recovery_required`でなく、canonicalが
`ready`で記録済みの元ゲームへ戻っていることを確認できる場合だけである。読み取り観測は
terminalとして扱い、rotation tickは次のdispatch前にPAPERの既存writer guardとcanonicalの
共有lockを取得して`status=completed`を保存する。元のエラー・完了時刻・要求IDは保存し、
次のゲームへの遷移後に古い失敗が再びbusyへ戻ることを防ぐ。lock競合時は次のdispatchを待つ。
canonicalが読めない、遷移中、元ゲームが
一致しない場合は従来どおりfail-closedで次の開始を阻止する。
PAPERの専用stateは`game=null`の旧手動記録も観測する。canonical欠落や`previous_game`キー欠落は
復帰の証拠としない。明示された`previous_game=null`だけは、実在するcanonicalのidle/activeなしを要求する。
この例外は現行catalogと削除済みPAPERの双方に適用し、retroなど他cornerのfailed判定は変えない。
自動実行の同志カード大賞（`doushi-view`）が開始失敗を`doushi_corner.json`へ記録した場合も、
同じ証明（完了時刻があり、`recovery_required`でなく、canonicalが`ready`で記録済みの元ゲームへ
戻っている）がある場合だけterminalとして観測する。recordと失敗理由は診断用に残し、書き換えない。
証明できない場合は従来どおりfail-closedで次の開始を阻止する（#2278）。
共有program slotのowner記録にも同じ観測判定を使い、復帰済みPAPER/同志のraw failedで再び待たせない。
対象は同じcanonical stateディレクトリ内のPAPER専用stateと`doushi_corner.json`だけで、
読み取り専用のslot観測はstateを変更しない。
完了時刻は有限非負数またはtimezone付きISOを要求し、`recovery_required`がある場合はboolean falseのみ許可する。
共通encoder/audio/通知/statusの停止・再起動経路は追加しない。

終了後の独立改善ジョブは既存の実行方式を維持し、次のcornerはlock解放とその実行以後の
終了記録を待つ。retroは`corner_improve_<game>.json`、PAPERは既存
`trading/paper_improve_status.json`。改善ジョブは開始時に`running`を書き、終了時に
terminal記録を書いてからlockを離す。`failed`は、corner完了以後の`started_at`と
`started_at`以後の有限な`completed_at`、解放済みlockを確認できる場合に限り、
この実行のterminalとして次の開始を許可する。記録は削除・上書きせず診断に残す。
SIGKILL後のrunning、終了記録欠落、corner完了より古い`started_at`、`completed_at`の欠落・逆行、
`recovery_required`、所有権不明を停止済み扱いにしない。安全なPID所有権証明なしにkillする代替経路は設けない。

手動startも共通lock/program slotを通し、同じrolling cooldownに**使用を記録する**
（以後の自動選択とcooldown集計は今までどおり）。ただし**手動start自体はrolling cooldownで
選択を拒否しない**（オーナー決定2026-09-23: 手動起動はcooldownを無視。one-off runnerで
テスト・operator起動を即座にできるため）。latch・自動pending・他ownerのprogram slotは
引き続き手動startを拒否する。
独立manual stateと既存のduration等は維持する。自動pendingがあれば手動startを拒否する。
manual予約も`manual_pending`にrequest UUIDとowner state名を保存する。途中で切れた場合は、
同じmanual startで同じrequestを再開するか、既存のmanual stop/recoverおよびgame-switch
receiptを照合して復旧するまで次の自動枠を待たせる。暗黙の別cornerへの置換やキュー削除はしない。

owner-only `corner-rotation recover` は、自動pendingのcorner stateが`failed`でも、同じ
request IDを持つterminal `rolled_back` receipt、対象/元gameとerror codeの一致、canonicalの
`ready`な元game、復帰generation以上のactive generation、candidate/previous/retiring不在、
cleanup未完了でないことを確認できた場合だけ、その失敗startを`interrupted`として記録する。
記録済み`completed_at`、pending request、cooldown履歴は保ち、同じcornerを二重起動しない。
corner資源解放も確認し、receipt欠落・cleanup不明・別runtime・解放待ちはラッチを維持する。
operatorはラッチ解消後にだけcorner rotation timerを再開する。

## 移行と互換入口

`corner_rotation.enabled=true`のとき、旧retro/PAPER/メリケン/専用NetHackのtickは
共通tickへ委譲する。旧profileはそのままlegacy動作を維持する。
productionのretroゲーム一覧はcatalogから導出し、二重のリストを編集しない。
canonical unitは`docich-corner-rotation.service/timer`で、serviceが
`corner-rotation tick`を実行する。移行期間は`docich-retro-corner.service/timer`が
canonical名へのrelative aliasになり、旧名と新名を独立timerとして二重enableしない。
移行は`ops/vm_actions/corner_rotation_timer_migration_epoch`をreview済みで追加した
deployだけが実行し、旧timerのstop/disable後でなければ切り替えない。旧serviceが
activeならkillせず中断する。review済み内容と一致しない旧unitは上書きしない。
rollbackはcanonical operator workflowの固定operation `rollback-timer`（またはowner-only `exec`）が
`ops/vm_actions/rollback_corner_rotation_timer.sh`を実行し、新timerを停止して
旧regular unitを復元する。state、lock、pause marker、game-switch receiptは
移行・rollbackで変更しない。`bin/docich`は全corner入口を既存trading Python環境で
実行可能にする。

初回移行はretroの選択履歴とnext_dueを取り込む。legacy active/starting/pendingがあれば
先に旧実行の終了・復旧を要求する。壊れたJSONや未知schemaは空stateとして再作成しない。
既存PAPER/メリケン/manual stateの実使用もcooldownに取り込む。
失敗stateの削除、seed再生成、時計を進めてcooldownを回避する操作は移行手順ではない。

## 診断とローカル検証の引継ぎ

新しい常駐worker/外部queueは追加しない。既存timerとgame-switch FIFOを使用する。
`docich-corner-rotation.timer`はdeploy時にreview済みunitを再配置してenableし、enable直後/boot後の
30秒tickと60秒間隔のmonotonic tickを持つ。移行前の`docich-retro-corner.timer`は
同じunitへのaliasとして解決される。read-only diagnosticsは`corners.corner_rotation`に
状態、待機理由、slot、next_due、last_seen、last_slot、interval、適格数、pending有無を固定投影し、
`corner_rotation_timer`に支配的なunit名（移行後は`docich-corner-rotation.timer`）と
active/enabled、旧名が正しいaliasかを示すbounded boolean `legacy_alias`だけを投影する。
seed、prompt、生成文、adapter例外は公開しない。
各cornerの固定投影には実行stateの`target_matches`（有効な整数1〜100のみ）も含める。

本変更の実装・テストは専用worktreeで行う。本番受入はPR/required CI/protected main/
canonical VM deploy後に、timer active/enabled、待機理由、game-switch/FIFO、実開始を別々に
確認する。timerの有効化は共通配信基盤を再起動せず、review済みのowner-only deploy hookだけが行う。

未実施の受入ゲート:

1. 本番相当Linuxでcatalog適格性とN、timerからtrading interpreterへの経路を確認する。
2. legacy状態と改善ジョブのterminal証明を確認して移行し、pending/FIFOの途中再起動を試す。
3. 各ゲームの試合終了/保存境界、旧AI/改善job/子プロセスの停止、共有PID維持を実測する。
4. PAPERの表示・仮想約定・発話終端、メリケンの入力/映像/声、全ゲームの960x540 contain表示を確認する。
5. 24時間以上の観測で実開始履歴・cooldown・休止/再有効化・時計異常・手動復旧を確認する。

ローカルのmockテスト成功は、これらruntime/E2Eや配信品質の成功を意味しない。

### 終了後改善ジョブの投入環境（#947）

終了後改善ジョブは tick の `KillMode=control-group` から逃がすため `systemd-run --user` の
transient unit として投入する。このクライアントは user manager の bus を `XDG_RUNTIME_DIR`
（または `DBUS_SESSION_BUS_ADDRESS`）から解決するが、timer 起動の user service は
`XDG_RUNTIME_DIR` を継承しないことがある。どの unit が tick を実行しても同じように動くよう、
spawn 側（`docich.procs.user_bus_env`）が `XDG_RUNTIME_DIR` 未設定時に `/run/user/<uid>` を
既定化し、bus socket が存在する場合だけ `DBUS_SESSION_BUS_ADDRESS` を補う。unit テンプレートの
`Environment=XDG_RUNTIME_DIR=%t` は二重の防御であり、これを唯一の根拠にしない。

投入失敗時は親 cgroup へフォールバックしない。`retro` / `paper` は systemd-run の rc と stderr を
bounded な durable record（`improve_job.error`）に残し、`corners.*.improve_job` として
read-only diagnostics に投影される。

### 2026-09-21 ローカル検証結果

- 基点: `origin/main = efb353de7944c6060f995f991997ecb744a155cb`（ローカル参照）。
  専用branch: `codex/corner-rotation-unification`。共有checkoutは編集していない。
- 最終focused/回帰: `python3 -m pytest -q -p no:cacheprovider` に
  `test_corner_rotation{,_execution}.py`、retro/PAPER/manual/restore/watchdog、
  Soren91、NetHack、corner_boundary/improve、game_switch/security、coordinator、
  program_view、diagnostics、hanjuku registrationを指定。
  **535 passed / 80 subtests passed、15.99秒、終了コード0**。タイムアウトなし。
- 先行した広い関連回帰: 952 passed / 102 subtests passed、40.71秒。
  診断projectionを含む追加検証: 65 passed、6.65秒。
- 全体pytestは`--maxfail=5`で終了コード1（204.59秒、786 passed、3 skipped、
  249 subtests passed）。失敗は今回未変更のLinux/実行環境依存領域:
  `test_moomoo_opend_service.py`の2件はmacOSの`stat`に`-c`がないため、
  `test_restart_radio_worker.py`の1件はLinux `/proc/<pid>/cmdline`前提、
  `test_captions.py`の2件はsandboxでUnix socket bindが`Operation not permitted`。
  今回のcorner関連退行は全体pytestでも検出されていない。
- 独立レビューで報告されたMeriken環境、restoring世代、停止要求、NetHack状態、catalog削除、
  diagnostics固定キーの6点を実装・テストで対応。CI、実機/E2Eは未実施。

### 変更ファイル一覧

新規:

- `src/docich/corner_catalog.py`
- `src/docich/corner_rotation.py`
- `src/docich/corner_adapters.py`
- `src/docich/corner_ownership.py`
- `tests/test_corner_rotation.py`
- `tests/test_corner_rotation_execution.py`
- `docs/corner-rotation.md`

更新:

- `src/docich/retro_corner.py`
- `src/docich/paper_corner.py`
- `src/docich/soren91_corner.py`
- `src/docich/nethack_corner.py`
- `src/docich/corner_boundary.py`
- `src/docich/corner_improve.py`
- `src/docich/__main__.py`
- `config/docich.soren-live.toml`
- `bin/docich`
- `scripts/systemd/docich-retro-corner.service`
- `ops/vm_actions/collect_diagnostics.py`
- `ops/vm_actions/tests/test_collect_diagnostics.py`
- `tests/test_hanjuku_retro_registration.py`
- `tests/test_retro_corner.py`
- `docs/retro-rolling-rotation.md`
- `docs/operations/runtime-diagnostics.md`

### 2026-09-22 名称移行 第1段階（docich-retro-corner → docich-corner-rotation）

- 目的: 実態が全corner共通rotationである旧unit名をcanonical名へ段階移行する。
  第1段階は互換準備（実装・テスト・自己レビューと互換deploy）まで。
  production timerの切替（旧timerのstop/alias化）は
  `corner_rotation_timer_migration_epoch`を追加する後続段階で行う。
- 基点: `origin/main = b5e98bc147905eed360b5cf53db7cb502fccd0b6`（#907の
  `corners.rotation_evidence`と#909の改善復旧修正を含む最新main。固定キーは
  維持したまま共存させている）。
- 追加: `scripts/systemd/docich-corner-rotation.service/timer`、
  `ops/vm_actions/migrate_corner_rotation_timer.sh`、
  `ops/vm_actions/rollback_corner_rotation_timer.sh`、
  `ops/vm_actions/authorize_corner_rotation.py`、
  `ops/vm_actions/restart_corner_rotation.sh`、
  `ops/vm_actions/recover_corner_rotation.sh`、
  `.github/workflows/corner-rotation-operator.yml`。
- 移行は`ops/vm_actions/corner_rotation_timer_migration_epoch`をreview済みで追加した
  deployだけがdeploy hook経由で実行する（第1段階では未追加。hookは旧timerのみを維持）。
- 検証: 最低限回帰 401 passed / 1 skipped / 92 subtests passed（17.16秒）。
  migration/rollback実行テスト21件（fake systemctl、state/lock/pause/receipt不変、
  二重timerなし、active service中断、disable中のtick復元、drift拒否、冪等、
  alias上書き拒否を含む）。関連広域 1961 passed / 223 subtests passed。1 failedは
  サブモジュール未初期化の環境依存で、未変更ベースでも同一。`systemd-analyze verify`は
  macOSで未利用のためskip（Linux CIで実行される）。
- 本段階のdeployでは旧timerを維持し、canonical unitはVMへ配置しない。実機での
  canonical切替（epoch追加後の後続段階）と24時間観測は未実施。

### 2026-09-22 名称移行 第2段階（canonical timer 切替・実測）

- PR #919でepoch `ops/vm_actions/corner_rotation_timer_migration_epoch` を追加し、
  merge後のpush deployでdeploy hook経由のmigrationを実行した。
- 基点/結果: main `f941164f1f18cea66e7e479c23b2c351d7c166c7`。VM operations run
  `35674462543`（deploy `uploaded`→`deployed`→`executed`、`Ensure corner rotation timer`
  success、radio worker再起動なし＝restart marker 0件）。
- 移行前 diagnostics（run `35674191799`）:
  - `corner_rotation_timer = {unit: "docich-retro-corner.timer", active: true, enabled: true, legacy_alias: false}`
  - `corner_rotation = {slot: 2, last_slot_at: 1790037296.195363, next_due_at: 1790048096.195363,
    eligible_count: 8, interval_seconds: 10800, pending: false, status: "waiting", reason: "not-due"}`
- 移行後 diagnostics（run `35674493731`）:
  - `corner_rotation_timer = {unit: "docich-corner-rotation.timer", active: true, enabled: true, legacy_alias: true}`
  - `corner_rotation` は slot / last_slot_at / next_due_at / eligible_count / interval_seconds /
    pending が移行前と同一。`last_seen_at` のみ毎分更新（timerが継続tickしている証跡）。
  - 総合 status ok、`tracked_drift.drift_detected=0` / `scan_complete=1`、workers 16 running、
    `required_down` / `required_stale` 空、`stale_locks=0`、`game_switch` は `ready`/`sorengame` のまま。
- `status` operation（run `35674552301`）: `configured` at `f941164f`。
- 旧timerのstop/disableとcanonical timerのenableのみで、共有配信・FFmpeg・音声・通知・
  `docich.service` の再起動は行っていない。state / lock / pause marker / game-switch receiptも
  変更していない（上記のstate一致）。
- 未実施: rollback操作の実機試験（rollback helperはowner-only `exec`で実行可能。固定operationへの
  配線は後続）、24時間観測、受入ゲート1〜5の残り。epochはmainに残っているため、rollbackを
  恒久化する場合はepochをrevertするPRが必要。

### 2026-09-22 名称移行 第3段階（rollback operation配線）

- canonical operator workflow `.github/workflows/corner-rotation-operator.yml` に固定operation
  `rollback-timer` を追加し、`ops/vm_actions/authorize_corner_rotation.py` の許可operationへ加えた。
  owner / actor ID / protected main / current-main一致 / production確認 / 新旧workflow path完全一致の
  既存契約は不変。legacy workflow（`retro-corner-operator.yml`）にはoperationを追加しない。
- rollbackはcanonical serviceがactiveならkillせず中断し（exit 33）、state / lock / pause marker /
  game-switch receiptを変更せず、共有配信・FFmpeg・音声・通知・`docich.service`をrestartしない。
- epochはmainに残っているため、rollback後も次のdeployで再migrationされる。恒久rollbackは
  epochのrevert PRが必要。
- 実機rollbackは未実施。受入は固定operationのreview/CIと、配線後のdeployでcanonical維持が
  継続することまで。

### 2026-11-25 正規経路への一本化（canonical user timer を唯一の rotation owner に）

本番で rotation の実行主体が二重化していた。system scope の
`docich-soren91-corner.timer`（2026-09-15 に root で手置き、enabled）が
`corner-rotation.lock` と `retro-corner-tick.lock` を保持し、`docich-soren91-corner.service`
（`soren91-corner tick`）が 2026-11-23 から rotation を所有していた。正規の user
`docich-corner-rotation.timer` は enabled+active のまま、毎分の tick が
`{"reason":"already-running"}` で終了していた。deploy hook
`ensure_corner_rotation_timer.sh` は user scope だけを管理するため、この system scope の
手置き unit は検知も停止もされない。

- rotation owner は常に **user の `docich-corner-rotation.timer` ただ1つ**。
  system scope への手置きは行わない。`docich-soren91-corner.*` は rotation 無効の
  legacy 構成専用で、canonical timer と同時に enable しない。
- 一本化は owner-only の固定 operation `check-rotation-owner` / `consolidate-rotation-owner`
  が `ops/vm_actions/consolidate_corner_rotation_owner.sh` を実行する。任意の unit 名・
  コマンドは受け付けない。
  - `check`: 変更せず、canonical unit、legacy unit、rotation ledger、heartbeat、lock 所有者を
    固定 boolean / enum / age だけで返す。
  - `apply`: 前提（canonical timer enabled+active、legacy ExecStart がレビュー済み、
    rotation が running/waiting/ready、clock hold なし、heartbeat が同一 request で 120 秒以内、
    passwordless sudo 可）を確認してから、legacy timer を `disable --now` → service を
    `stop` → service を `disable`。その後 canonical user service を起動し、heartbeat の
    pid と age で引き継ぎを確認する。`systemctl mask` は /etc に置かれた unit を
    shadow できず EEXIST で失敗するため使わない（2026-11-25 実測）。
  - 実行中コーナーは `corner_rotation_heartbeat.json` の park 判定（fresh 180 秒）で
    quarantine されず継続する。停止から canonical の tick まで最大60秒の空白が生じるが、
    ゲーム・エンコーダ・音声・表示・state・lock・game-switch receipt は変更しない。
  - 引き継ぎに失敗した場合は legacy timer/service の `enable` + 再開で旧 owner に戻す。
    unit ファイルは変更・削除しない。
  - 引き継ぎ後に state / game_switch / 共有 PID が変わった場合は、二重 owner を作らないため
    legacy を戻さず `invariant_mismatch` として非0で報告する。
- 再発検知: diagnostics の `corners.corner_rotation_timer.system_legacy`（system scope の
  legacy service/timer の active/enabled）と `duplicate_owner`、および corner health の
  `rotation_owner_duplicate` 行。deploy hook は user scope 専用のまま（system へ触れない）。
- 受入: legacy service/timer が inactive・disabled、canonical timer が enabled+active、
  heartbeat の request/corner 不変で pid が canonical、`clock_hold_until` なし、
  `game_switch` と announce marker 不変、共有配信 PID 不変。
- 以後の rotation worker のコード更新は `restart-service` operation を使う
  （system scope の unit を直接 restart しない）。

### 2026-10-06 本番運用メモ: 「待機中なのに始まらない」とweather復帰後のSoren

#### 1. 半熟の残留 `manual_pending` が全rotationを塞いだケース

本番WebUIが「待機中」のまま次cornerを開始しない場合、cooldownやtimer停止だけで判断しない。
2026-10-06 JST の実例では、古い半熟英雄の手動予約が `manual_pending` に残り、
次枠のweatherは `queued_manual` に入っていたが、rotationは
`manual-request-needs-resume-or-recovery` で安全側に停止していた。

初動では次を一緒に確認する。

- `corner_rotation.manual_pending` / `manual_pending_corner`
- `corner_rotation.queued_manual`
- `corner_rotation.reason`
- `retro_program_queues.manual/scheduled`
- GameSwitch `phase` と FIFO queued/head
- 対象corner owner / matching receipt

今回の原因は、半熟の program queue に historical `error` が残り、既存admin releaseが
`program_queue_unverified` でfail-closedしていたこと。PR #1754で、`error` を単純terminal扱いせず、
共有program lockを含む全writer lock下で owner / registry / canonical / receipt / reservation fingerprintを
再検証した場合だけ管理解除できるようにした。PR #1755で、Issue #1752の固定owner-only入口から
check/releaseできる運用経路を追加した。

本番では check run `37338975002` が `admin-eligible`、その後のrelease run
`37339075733` が `admin-released`。同runのread-only postconditionでも
`manual_pending=false` と旧blocker reasonからの脱出を確認した。weather予約は保持し、
その後通常timerから自然dispatchした。

**運用上の注意:** ledgerやqueueファイルを手編集・削除しない。結果不明時にreleaseを連打しない。
まずread-only診断→固定check→eligible時だけ1回releaseの順にする。

#### 2. weather終了後、sorengame画面は戻ったが一時的にゲームが進まなかったケース

weatherのrestore成功で `game_switch.active_game=sorengame` になっても、Sorenのゲームloopが
同時刻に完全復帰済みとは限らない。今回、画面はsorengameへ戻った直後にゲーム進行が止まって見えた。
直後のVM runtime monitor（run `37340396532`）では
`required_down_loop=1`、`paused_loop=0`、pause ownership 0件、
`corner_game_switch_busy=1` だった。その後は手動介入なしでゲーム進行が自然復帰した。

したがって「画面がsorengameへ戻った」ことと「Soren loopが再稼働した」ことは別に確認する。
再発時は、まず `required_down_loop`、lifecycle state、GameSwitch phase、
`soren_loop.paused` の有無/ownershipをread-onlyで確認する。pause markerが無いのにloopだけdownなら、
fresh-start/lifecycle復帰の途中またはsupervisor再起動待ちを疑う。
画面復帰直後だけを見てpause markerを削除したり、共有runtime全体を再起動したりしない。

今回の実測では自然復帰したため、weather restore自体の失敗とは扱わない。
一方、同じ見かけの停止を受入成功として見逃さないよう、Weatherの本番観測はterminal/restoreだけで
終了せず、復帰先が `sorengame` の場合は `soren_loop` alive、main strategy runner alive、
`game_state` が `MOVE|DROP|WAITING` かつ30秒以内に更新されていることまで確認する。
この条件を満たすまでは `Soren resumed=false` として観測を継続する。復帰先がSoren以外なら
この追加条件は `not_applicable` とする。共有runtimeの再起動やpause marker変更は行わない。

本番観測窓は「216回poll」のような回数指定ではなく、開始から18分のwall-clock deadlineで区切る。
`ls-remote` / `fetch` / SSH status / diagnosticsもそれぞれ、観測開始時に確定したdeadlineまでの
残り秒数で `timeout --kill-after` を掛ける。loop先頭の時刻確認だけでは、最後のnetwork呼出しが
詰まった場合にGitHub Actionsの25分上限を越え得るためである。各呼出し後とsleep前にも残り時間を確認し、
deadline到達時はその時点のbounded観測値を書き出して終了する。workflow timeoutによる強制cancelに
依存しない。

またmain更新が連続する環境では、productionが最新mainへdeployされるまでの短い遅延を
「観測不能」と扱わない。各pollでproductionの実HEADをstatusから取得し、runnerが取得した
protected mainの直近128コミット内の祖先であることを `cat-file` と
`merge-base --is-ancestor` で検証できた場合だけ、その実HEADを指定してdiagnosticsを読む。
diagnostics gatewayの応答は `{status, sha, diagnostics}` envelopeとして検証し、
`status=diagnosed` かつ `sha` が要求したproduction HEADと一致する場合だけ
`diagnostics` objectを投影する。main系譜外・深さ上限外・status不一致・SHA不一致・
diagnostics欠落はfail-closedでそのpollを捨てる。

### 手動コーナーの時刻指定予約（#1759）

WebUI の手動操作は即時開始に加えて、1回限りの `trigger_at` を持つ
**not-before予約**を作れる。指定時刻に現在のcornerを割り込ませる機能ではない。
`trigger_at` より前は対象cornerを開始せず、到達後に既存の
program slot / GameSwitch / owner / pause / recovery gateを通って、最初の安全な空き枠で開始する。

予約は既存 `corner_manual_queue.json` の単一ownerモデルを使う。
`trigger_at` はtimezone付きISO日時または有限なepoch秒として受け付け、
保存時はepoch秒へ正規化する。欠落は従来の即時manual予約として扱う。
過去時刻は誤操作防止のため拒否する。時刻前の予約は独立inboxに保持するため、
自動rotation全体を止めない。ただし同じcornerを予定前に自動実行してしまうと
予約直前の二重利用になるので、予約対象cornerだけは自動候補から外し、
他のeligible cornerは通常どおり発火できる。

通常timerが時刻到達を検出すると、同じrequest UUIDのまま
`queued_manual` → `pending(source=manual)` へatomicに移す。
そこから先は既存manual予約と同じでcooldownだけを無視し、disabled / paused /
recovery latch / busy ownershipは迂回しない。停止中に指定時刻を過ぎても、
復帰後の最初の正常tickで同じ予約を1回だけ処理する。

予約取消は、まだ独立inboxにあるscheduled requestだけに許可する。
dueになってledgerへ移った後は取消とのraceを作らず、既存のstop/recovery経路へ委譲する。
同じcorner・同じtriggerの再送は同一requestとして冪等、別corner・別triggerとの
単一queue競合は拒否する。

### 半熟英雄の次枠手動予約

固定operator `start-hanjuku` は `hanjuku_corner` から `queue_manual('hanjuku-hero')` を呼ぶ。
現在のコーナーが実行lockを保持していても、独立した短時間lockで
`state_dir/corner_manual_queue.json` に1件の予約をatomic writeする。
同じ依頼の再送は同一request UUIDを返し、異なる依頼との競合は拒否する。
共通timerは実行lockの下でinboxを `corner_rotation.json.queued_manual` へ保存した後に
inboxを削除する。転送途中のcrashは同一UUIDで再開する。
既存pending/manual_pendingとadapter資源が全て解放された後、自動選択より先に
queued_manualをpendingへ移す。現在の枠・試合を中断せず、program-slotとgame-switchの
境界契約も通常経路を通す。手動起動の既存方針に従いcooldownだけを無視する。
無効化・利用者のpause・recovery latchは維持する。待機中にpauseされた予約は保持して待機する。
追加workerはなく、既存timerが消費する1件の運用queueである。diagnosticsは予約有無のみを
固定booleanで出し、UUIDや任意payloadは公開しない。配備でtimerを強制再起動しない。

半熟英雄 スピードランチャレンジ（`hanjuku-speedrun`）は、同じ `hanjuku_corner` に `--game hanjuku-speedrun` を渡す固定operator `start-hanjuku-speedrun` で手動予約する。2026-12-23 のオーナー指示で catalog の `manual_only` を外し、自動抽選にも入る（試走が終わるまで枠を占有する）。WebUI の開始予約も共通 coordinator の同じ queue を使う。最新セーブからの再開（`--resume-latest`）と第1話からの新規開始は元コーナー専用で、半熟英雄 スピードランチャレンジでは `invalid_value`（終了コード85）として拒否する。

WebUI の半熟英雄には3つの起動方法がある。

- **開始予約**: 従来の境界判定に従う。直前が画面停滞・入力停滞なら検証済みセーブから自動再開する。半熟英雄 スピードランチャレンジは停滞の後も必ず最初から始める。
- **最新セーブから再開**: 明示的に検証済みのセーブを引き継ぐ。未精算の再開要求は既存の復旧検証を通す。
- **第1話から新規開始**: 確認ダイアログ後、`POST /api/corners` の `action=new-game`,
  `corner=hanjuku-hero`, `confirm=true` で予約する。現在の枠の終了・資源解放を待ち、
  `new_game=true` を同じ予約UUIDのままdispatchまで保持する。新しいgenerationの
  `states/`・`saves/` で起動し、過去のセーブ・SRAM・bot状態を読み込まない。

新規開始は既存セーブの削除・上書きを行わない。過去の実行にセーブは残るが、
新規開始後の「最新セーブから再開」は新しい実行が対象となり、古い実行を選び直すUIはない。
通常開始・再開・新規開始の予約は相互に上書きせず、異なるモードの要求は競合として拒否する。
新規開始も無効化・pause・復旧待ちの制約を維持する。未精算のcheckpoint要求がある場合も
その要求を消さず起動を拒否し、既存の復旧を必要とする。時刻指定は従来の境界判定のままで、
新規開始との組合せは扱わない。

#### dispatch前の手動予約の取消（check-cancel-queued-hanjuku / cancel-queued-hanjuku）

`cancel_scheduled_manual` が扱うのは時刻指定予約がまだ独立inboxにある場合だけであり、
即時予約や取り込み済みの `queued_manual` には取消経路がなかった。
`CornerRotationManager.cancel_queued_manual` は、inbox と `queued_manual` の両方を対象に、
非ブロックの実行lockと manual-queue lock を保持して予約全体を検証し、dispatch 前だけを
取り消す。枠の実行中は lock が取れず `busy` で拒否する。`pending`/`manual_pending` へ
進んだ予約、recovery latch、時計逆行、別cornerの予約、指紋不一致は固定理由で拒否し、
以後は従来どおり stop/recovery 経路に委譲する。

`resume_latest` 予約が作った `hanjuku-resume/hanjuku_resume.json`（prepared/queued）と
シール済み `<request_id>.state` は、request_id 照合のうえ `discard_unclaimed` で先に破棄する。
claimed/verified の受領や別要求の記録は解除しない（dispatch消費済み＝recovery領域）。
取消は audit `last_queued_manual_cancel` に元予約を残し、cooldown・履歴・休止・
他owner/receipt/runtime は変更しない。check は予約全体の sha256 指紋を返し、apply は
レビュー済み指紋の一致を必須とする。canonical operator の固定 operation は
`check-cancel-queued-hanjuku` / `cancel-queued-hanjuku`。

### 長時間コーナー中の再起動（slot heartbeat）

ローテーションは枠の実行中、tick が flock を保持したままコーナー終了まで待つため、
`last_seen_at` はコーナーが終わるまで進まない。24時間を超えるコーナーの途中で
deploy / サービス再起動 / クラッシュ復帰をすると、停止していないにもかかわらず
`now - last_seen_at > DAY` となり clock-gap quarantine に入っていた（2026-11-05 実測）。

枠を実行しているプロセスは `state_dir/corner_rotation_heartbeat.json` に
`schema` / `corner` / `request_id` / `pid` / `at` を30秒ごとに書く。再起動後の tick は、
ledger が `status=running` かつ pending が同一 request で、heartbeat が
`HEARTBEAT_FRESH_S`（180秒）以内のときだけ「park していた」と判定し、quarantine を
付けずに `last_seen_at` を更新して継続する。heartbeat が古い・別 request・
`running` でない場合は従来どおり fail-closed で1日 quarantine する。
heartbeat は枠の正常終了時に削除される。

### clock-gap quarantine 中の半熟手動予約（clear-hanjuku-clock-quarantine）

長時間の停止（now - last_seen_at > DAY）を検知した rotation は、cooldown の基準が
信頼できないため clock_hold_until = now + DAY を保存し、clock-gap-quarantine で待機する。
この間も queued_manual は保持されるが、timer は予約を処理しない。
restart-service は state の hold を消さないため、これだけでは解除できない
（slot heartbeat 導入後は、park 中の短時間再起動では hold 自体が作られない。
既に hold が入っている場合は下記 operator が必要）。

canonical operator の固定 operation clear-hanjuku-clock-quarantine は、次を全て満たす
時だけ clock_hold_until を削除する。ゲームの開始・停止・切替は行わない。

- reason = clock-gap-quarantine
- clock_hold_until が未来
- status が running ではなく、pending / manual_pending が無い
- last_seen_at が現在より未来でない（clock regression でない）
- queued_manual.corner = hanjuku-hero

解除後は reason = manual-clock-hold-cleared として保存し、既存の timer tick が
通常の予約・program-slot・game-switch 境界契約を通して queue を処理する。
clock_hold_until が無い・期限切れ・queue が別 corner の場合は解除せず、operator は非0で
終了する。これは downtime の安全性を消すのではなく、owner が明示した1件の手動予約に限って
hold を外す経路である。

### 予想王コーナー（`yoso` adapter、自動抽選＋手動予約）

`config/docich.soren-live.toml` の catalog に `{ id = "yosou-oh", adapter = "yoso",
game = "yosou-view", enabled = true, audio_enabled = true }` を登録している
（2026-10-14 に有効化、2026-10-15 に `manual_only` を解除して自動抽選へ追加・読み上げを有効化）。
チャネルポイント予想の
的中率ランキング（上位予想者のみ集計）を 960×540 の読み取り専用 view で表示する。
配信では天気予報と同じく配信ネイティブの情報画面として扱い、`display.width/height`
（本番 1280×720）が既知なら `(0, 0, width, height)` の全画面に提示して、コーナー中だけ
ステータス枠・通知枠を覆う（occlusion。#2237、2026-10-15 オーナー判断。枠の位置・サイズは
変更せず、終了は既存 GameSwitch の復帰経路で元画面へ戻す。枠を隠す/戻す専用経路は追加
しないため `audio-complete` 早期終了と復帰が二重にならない。`display.width/height` が無い
環境では従来の `viewport` へ fallback する）。
詳細は `docs/features/yosou-oh-corner.md` と `AGENTS.md` の全画面例外を参照。
記録・集計は `prediction_leaderboard.py`、view は `yoso_view.py`、lifecycle は
`yoso_corner.py`、program adapter は `adapters/yoso_program.py`。台帳は read-only で、
view は Twitch・ゲーム・encoder に触れない。表示は既定 2 分（本番 catalog は部門ごとの読み上げのため
`duration_minutes = 4`、設定可能範囲 1〜14 分）が**上限**で、読み上げを入れた run は発話が共有 queue から消えた時点で
`end_reason = "audio-complete"` として早期に終了する（天気予報 corner の音声完了と同じ考え方）。
queue が混んで発話が上限まで残る場合は従来どおり `end_reason = "duration"` で終わる。
common slot の停止・復帰は既存 GameSwitch 経路を通る。

`manual_only` を付けないため24時間 rolling rotation の自動抽選に入り、WebUI の手動予約
（`queue_manual`）も従来どおり使える。`enabled = false` の行は rotation の適格判定で
`disabled-or-paused` になるので、WebUI の手動予約も拒否される。`manual_only = true` に戻せば
適格判定で `manual-only` として自動抽選から外れ、手動予約だけを受け付ける。
diagnostics は `yoso_corner.json` の
status / timestamps / counts だけを投影し、視聴者名やランキング内容は出さない。

### Soren 予想の台帳記録（`soren_predictions.tick`、#933 PR-2b）

common timer の `tick()` は半熟英雄の予想 tick の隣で `soren_predictions.tick(g)` を呼ぶ。
Soren の `twitch_predictions.sh` が追記する
`<soren_root>/tmp/state/prediction_resolved.jsonl`（最大50行）を bounded に読み、
`record_settled(corner='soren')` で台帳へ冪等に記録する。行は resolve 成功時の
`RESOLVED` row と、不成立キャンセル時の理由付き `CANCELED` row（`cancel_reason`
は固定語彙 `no-contest` のみ。PR-6）。理由の無い `CANCELED` row と理由を持つ
`RESOLVED` row は handoff 全体を拒否する。
変更の無いファイルは `<state_dir>/soren_predictions_cursor.json` の size/mtime で飛ばすため、
毎分の timer が台帳を読み直さない。symlink・oversize・契約違反の行は記録せず固定コードを返し、
台帳の read/write に失敗した tick は cursor を進めないので同じ row を再試行する。
この tick は best-effort で、失敗しても rotation の tick は止めない。
診断は `prediction_leaderboard`（件数のみ。キー一覧と閾値は
`docs/operations/runtime-diagnostics.md` の `prediction` セクションが正本）と `soren_predictions`
（handoff の存在・行数・cursor の有無）を投影し、視聴者名・title・row 本文は出さない。
hard ceiling で `corners` が落ちても同じ bounded dict を top-level `prediction` から読める（#2805）。

### 半熟予想 round の owner-only 復旧（`cancel-prediction` / `sync-prediction`、#2216）

半熟の予想 round が「未検証の記録から settlement を作らない」fail-closed で止まったとき、
WebUI の `POST /api/predictions/action` では復旧できない（あの経路はSoren側の
`twitch_predictions.sh` と `tmp/state/current_prediction.json` を操作し、半熟の durable
ledger `hanjuku_predictions.json` は触らない）。正規の遠隔復旧は canonical な
`corner-rotation-operator` workflow の固定 operation 4つ。

| operation | 動作 |
| --- | --- |
| `check-cancel-prediction` | cancel の対象が居るかを読み取り専用で確認する。対象が無ければ非0で拒否 |
| `cancel-prediction` | 台帳が所有する round を remote で `CANCELED` にして返金し、ローカル所有を解除する |
| `check-sync-prediction` | sync の対象が居るかを読み取り専用で確認する |
| `sync-prediction` | 所有 round を remote の権威状態へ合わせる（終了済みなら結果を記録して解除、生きていれば実 id を再取り込み、不在なら stale 所有だけを捨てる） |

- 手順: まず `check-<op>-prediction` を流して対象が居ることを確認し、次に同じ `<op>-prediction`
  を流す。`confirm` は `production`。
- 入力は `operation` と `confirm` だけ。**prediction id・outcome index・任意コマンドは取らない。**
  認可は owner 本人・`refs/heads/main`・`ref_protected`・本番 SHA 一致・canonical workflow のみ
  （`ops/vm_actions/authorize_corner_rotation.py`）。
- 両操作とも**既に記録された round の照合だけ**を行う。新しい round を作らず、勝者を選ばず、
  target / middle / 選択肢を変えず、他コーナーの賭けに触れない。
- round は消さず `status=CANCELED` の終端 tombstone として残す。これが同一 run での
  二つ目の賭けを止める（別 runtime の後続 run は通常どおり作成できる）。
  参加実績の記帳に失敗したときは未解決のまま残し、次の tick が同じ id を1回だけ記帳する。
- remote が同じ id を別 shape（title / outcome id）で返す場合は `remote_mismatch` で拒否し、
  ローカル所有を消さない。GET が対象 id を返さない場合だけ不在として扱う。
- malformed な durable `result` は tombstone に残さない。元の不正証拠を
  `hanjuku_prediction_recovered_result_<予想IDのSHA-256>.json` へ退避してから row の `result` を
  空にし、通常 loader が受理する終端 row に収束させる（残すと次tickも後続runtimeも
  `invalid_state` で止まる）。証拠を保存できなければ拒否する。
- 不成立キャンセルの記帳根拠は CANCELED 応答の shape に依存させない。応答が counts を
  省いても、取消前に保存した no-contest snapshot から記帳する。記帳できるまで DONE にしない。
  通常 tick も `sources=(remote, snapshot)` を渡すため、`_record_canceled` は証拠の濃さ
  （`top_predictors` あり > counts あり > なし）で candidate を選び、sparse な応答で
  保存済みの人数・ポイントを 0/0 に劣化させない。
- 一時的な記帳失敗で未解決のまま残る row（`*_record_pending`）も、malformed な `result` を
  保持していると次tickが `_load` で `invalid_state` になり再試行できない。終端時だけでなく
  pending 時も証拠を退避してから永続化する。
- `check-` は所有台帳を検証できない場合も拒否する（apply と同じ判定）。
- 本番 profile は script が `--config config/docich.soren-live.toml` で明示的に束縛する
  （gateway 環境は `DOCICH_CONFIG` を継承しない）。
- 恒久修正 (#2213) で終端理由の受理集合は一致済み。残る停滞（durable `result` の契約違反など）は
  tick の `_load` が fail-closed のまま拒否し続けるので、operator だけが
  `_load_recoverable` を使う。**所有権は厳格に検証したまま** durable result の契約だけを
  緩く扱う。壊れた台帳そのものは修復も上書きもせず `ledger_unreadable` で拒否する。
- 実装: `ops/vm_actions/control_hanjuku_prediction.sh` →
  `src/docich/hanjuku_prediction_control.py`（check は
  `src/docich/hanjuku_prediction_control_check.py`）。固定コードだけを返し、
  token・remote payload・視聴者名・台帳本文は出さない。
- 連続失敗の可視化は診断の `hanjuku_predictions.health`（`consecutive_errors` /
  `last_error` / `last_ok_at`）で見る（`docs/operations/runtime-diagnostics.md`）。

### 不成立キャンセルの参加実績と5指標ランキング（#933 PR-5）

対立する投票が無い不成立キャンセル（`CANCELED` / `no-contest`）でも、証拠のある参加を
台帳へ1回だけ記録する。半熟英雄の予想 tick は `CANCELED` を確定した直後と、既に `CANCELED` の
row を再観測した時に `hanjuku_predictions._record_canceled` で記録する。返金は元本返却として
「得たポイント」「失ったポイント」へ二重計上せず、的中率の分子・分母は勝敗が確定した
`RESOLVED` の round だけで数える。集計は的中率・賭けたポイント・得たポイント・失ったポイント・
賭けた回数の5部門で、それぞれ独立した最低数・並び順を持つ。定義と表示の正本は
`docs/features/yosou-oh-corner.md` §2.1 / §3.1。不成立以外のキャンセルと Soren 側の記録は未対応。

### 予想王コーナーの発表（読み上げ・eventOverlay、#933 PR-4）

予想王 corner は view を表示するだけでなく、active になった直後に1回だけ
`yoso_narration.announcement()` を呼ぶ。共通 eventOverlay の既存 `prediction` category へ
**コーナー紹介と ranking の2件**（overlay は的中率ランキングのみ）を bounded（本文 `OVERLAY_BODY_LIMIT` 以内、`source_id =
yosou:intro:<request_id>` / `yosou:ranking:<request_id>`。共有 queue は `source_id` ごとに
最新1件だけを残すため分ける）に積む。catalog の `audio_enabled = true` を明示したときだけ、
発話は紹介 `context="yosou:intro"` の後に**部門ごとに1件**（的中率 → 賭けたpt → 得たpt → 失ったpt →
賭けた回数、`context="yosou:board:<metric>"`、各部門の上位3名、各上限300字、共有 audio worker の既定音声）を
enqueue する。画面（view）は共有 queue の `.playing` マーカーを読み取りだけで観測して
読み上げ中の部門を出す（`/api/yosou` の `voice`、adapter が `--queue-dir` で渡す。詳細は
`docs/features/yosou-oh-corner.md` §3.1）。

読み上げを入れた run は、`yoso_narration.voice_items_in_flight()` が自分の
`yosou:intro` / `yosou:board:<metric>` の queue マーカー（`.txt` / `.playing`）を数え、
0 になった時点で `audio-complete` として早期終了する。共有 audio worker は再生前に
`.playing` へ rename し、再生試行が終わってから削除するため、マーカーの不在が
この queue で得られる唯一の完了証拠である（他 source のコメントや他 corner は数えない）。
内容重複で sink が落とした発話はファイルを作らないため、その場合も「待つものが無い」として
同じ扱いになる。`duration_minutes` は上限として残り、queue が混んで発話が残る run は
`duration` で終わる。

呼び出しは `announce_request_id` を副作用の前に state へ保存する at-most-once で、
crash / resume で同じランキングを二度読まない。sink 失敗は `overlay_announcements`
（sent/failed/skipped）と `narration`（enqueued/delivery_failed/skipped）の件数カウンタに
残し、corner 本体・GameSwitch は失敗させない。診断は件数のみを投影し、例外本文・
視聴者名・overlay 本文は出さない。音声は opt-in なので、既定（`audio_enabled` 未設定）では
overlay のみが出る。TwiCa 前景への表示は TwiCa 側の配信フィードが必要なため docich 単独では
行わない。

### AI探偵ミステリーコーナー（`mystery` adapter、視聴者参加型・#684）

`config/docich.soren-live.toml` の catalog に `{ id = "mystery", adapter = "mystery",
game = "mystery-view", enabled = true, duration_minutes = 30, audio_enabled = true }` を登録した
（2026-10-18 オーナー承認）。1 slot で1事件が完結する参加型マーダーミステリーで、
事件の答え（犯人・手法・動機・手がかり配置）は決定論エンジン `mystery_case.py` が開始時に
seed から確定し、コミットメント（SHA-256）を配信ボードへ常時表示する。終了時に seed を
開示し、誰でも公開コードで再計算・照合できる。LLM 出力はゲーム状態・答えにならない。

進行は intro → 調査アンケート×2（Twitch polls、`TWITCH_POLLS_ENABLED=1`）→ 尋問
アンケート×2 → 推理タイム（残りの部屋・容疑者の資料を一括公開し、全手がかりと全アリバイを
照合表で提示する）→ 犯人予想（チャネルポイント予想、`TWITCH_PREDICTIONS_ENABLED=1`、
`hanjuku_prediction_api` の共有 Helix クライアントを再利用）→ 開示（判定・全容・動機・
推理の4部構成）の順。予想を出す時点で全室の手がかりと全容疑者のアリバイが公開済みで、
そこから犯人が一意に導ける（#2757）。アンケート・予想が
使えない場合や票が0件の場合は seeded なAI探偵が進行する展示モードで、視聴者0人でも完走する。
予想は作成後必ず精算または返金する（不成立は #933 の 2026-10-15 オーナー方針どおり
CANCELED）。`ends_at` が唯一のハード上限で、全待機は reveal/復帰 reserve（300秒）を
差し引いた予算内にクランプする。

表示は読み取り専用 view（loopback 8807）で、天気予報・予想王と同じ配信ネイティブ
全画面例外として `(0, 0, display.width, display.height)`（本番 1280×720）に提示する
（2026-10-21 オーナー依頼。`display.width/height` が無い環境は 960×540 viewport へ
fallback）。commit 時は配信タイトル・カテゴリを `AI探偵ミステリー` / Just Chatting へ
切り替え、復帰時に前のゲームへ戻す。コーナー中は Soren の共有フラグ
`tmp/.program_corner_active` でラジオの新規生成と deferred 再生を止める。view は corner が
書く `mystery_view.json`（0600・256KiB上限・atomic）だけを読み、generation 束縛で別世代には
出ない。ナレーションは `[mystery_corner].narration_agents` が非空のときだけ共有 LLM
dispatch を使い、失敗時は定型文へ fallback する。reveal は常に定型文。
セッション中に slot が別 owner へ動いた場合は `operator-moved-during-mystery` で
interrupted になり、予想があれば精算したうえで復帰する。設計・制限の正本は
`docs/features/mystery-corner.md`。

### 証拠を失った failed owner の固定解放（#3682）

`waiting` 状態で、古い `failed` owner の解放証拠が `released_requests` pointer・`failed_corners` の有界audit・`released_settle_pending` pin のいずれにも存在しない場合、通常の `recover-failed` は対象外です。owner-only の `corner-rotation-operator` で `check-release-stale-failed-owner` を先に実行し、`admin-eligible` を確認してから、同じ fingerprint を指定して `release-stale-failed-owner` を実行します。手動で ledger・state file を編集してはいけません。

fingerprint は対象 observation の `corner` と `rotation_request_id` から `sha256(json.dumps({"corner": corner, "request_id": request_id}, sort_keys=True, separators=(",", ":")))`（UTF-8）で導出する64桁の小文字16進数です。対象の一意性、共有slotの解放、canonical の安定性は各操作時に再検証され、条件が変われば拒否します。成功時は `failed_corners` に `resolution=released-unverified` / `reason_code=stale-owner-admin-released`、`released_requests` pointer、および最大16件の `stale_owner_admin_releases` 監査記録を書き戻し、adapter の settle を試みます。settle が成功しない場合も再dispatchは許可しません。

`_observe` は解放済み owner の settle が `True` 以外（`None` または `False`）なら、その共有 state file を選択対象から外します。これは同じ state file への再dispatchによる失敗・audit証拠の押し出しを防ぎます。pointer は同じ corner の新しい解放記録で上書きされ得るため、別の未retire ownerがpointerのみに依存する場合は再びfail-closedとなり、対象を再確認して別途checkが必要です。実際のコーナー起動失敗の根本原因は別途調査してください。
