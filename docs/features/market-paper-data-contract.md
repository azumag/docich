# 株・FX PAPER コーナーのデータ契約と開始制御（設計確定案）

2026-12-21 時点の設計確定案。対象は #581 / #603 の Windows kabu/MT5 + Tailscale bridge を使う
**PAPER 限定**の株・FXコーナーである。実注文経路、実資金口座への発注、live 昇格は対象外。
この文書は後続の実装PRが従う契約を固定するもので、market の `enabled`、Tailscale、Windows、
production service、secret、deploy をここで変更しない。

## 1. 構成と信頼境界

```text
Windows (read-only only)
  kabuステーション / MT5 Demo
    -> market bridge (loopback HTTP, marketごとに1プロセス)
    -> Tailscale Serve (owner承認後に限定公開)

Linux production VM
  MarketBridgeProvider (marketごとに1つだけの network client/publisher)
    -> <state_dir>/market-data/market-{stocks,fx}-envelope.json へ atomic publish
    -> 必要なら PUT /v1/subscriptions だけを bridge へ送る

  read-only consumers
    -> MarketCorner readiness
    -> resident PAPER worker の quote input
    -> stocks selector の candidate input
    -> owner-only diagnostics
```

原則:

- Windows は価格・ランキング取得専用とし、order/cancel/account/proxy endpoint を作らない。
- Linux 側の台帳、戦略、集計、番組状態を正本とする。Windows cache や bridge の状態を台帳へ逆流させない。
- network を読むのは market ごとに1つの provider だけにする。corner、worker、dashboard、diagnostics は
  bridge へ直接接続せず、publish 済み envelope を読む。
- consumer は publisher プロセス内のメモリではなく、ディスク上の最新 envelope だけを見る。
  これにより corner の oneshot プロセスと resident worker が同じ判定材料を共有する。
- publisher は単一 writer。consumer は書き換えず、検証失敗時は fail-closed で売買・開始を止める。

## 2. envelope の consumer 検証

publish 済み envelope の consumer 側検証は少なくとも次を行う。

1. schema version、market、source allowlist を検査する。
2. `host_epoch` が現在の Linux boot id と一致することを検査する。VM reboot 後に残った古い ready を信頼しない。
3. `lease_deadline` が現在時刻より未来で、publish 時刻から異常に長くないことを検査する。
4. `source_ts` / `received_ts` の未来時刻、逆転、鮮度を検査する。
5. envelope 内部で `generation` が一致していること、quotes/candidates のサイズと symbol 形を検査する。
6. worker が売買に使うのは `status="ready"` の envelope だけにする。`warming_up` は接続障害ではないが取引可能状態ではない。
7. ファイルが無い、壊れている、期限切れ、market/source が違う場合は `provider_unavailable` 系の固定 reason で fail-closed にする。

provider は publish 前に quote を1件ずつ検査し、stale/future/crossed/malformed な quote は欠損として落とし、
有効な quote だけを envelope に残す。これにより探索専用銘柄の古い気配が、新鮮な保有銘柄の気配まで消すことを防ぐ。
必須銘柄の quote が落ちた場合は worker 側で missing として fail-closed し、落ちた件数は provider diagnostics に出す。
consumer は publish 済み envelope 内の quote がすべて個別検証を通っていることを変わらず確認する。

lease の設計値は poll 周期より十分長く取る。provider の lease は publish 完了時刻から `lease_ttl_s`（既定15秒）とし、
想定 poll 周期5秒の3周期分を許容する。poll 開始時刻から起算すると upstream 取得時間が毎回 lease を食い、
周期と同じ長さの lease では1回の遅延・欠損で必ず期限切れになる。consumer の `max_lease_age_s` も15秒を既定とし、
quote 個別の鮮度上限（15秒）を超えて lease だけが生きている状態を作らない。bridge client の socket timeout は
接続用の下限ではなく deadline 全体とし、遅いが健全な応答を1秒で切らない（wall-clock 全体は Caller の deadline が抑える）。

consumer は `source_epoch` を外部設定値として固定しない。epoch/generation の採用は publisher の責務であり、
consumer は publisher が検証済みの envelope を読む。これは envelope の検証を省略する意味ではなく、
Windows 再接続ごとの運用値を corner/worker の設定へ散らさないための境界である。

## 3. source_epoch / generation / sequence の採用

bridge の `source_epoch` は Windows terminal/session の epoch であり、再接続や端末世代の変化で変わり得る。
したがって固定設定値として全 consumer に配るのではなく、provider が次の規則で採用する。

1. 初回観測では、認証・schema・market/source が正しい1つの完全な snapshot から
   `(generation, source_epoch)` を原子に採用する。
2. 同じ generation では source_epoch を変えない。変わったら `generation_conflict` として拒否する。
3. 同じ generation では `upstream_sequence` の非単調増加を `sequence_regressed` として拒否する。
4. より大きい generation は、完全な1 snapshot が認証・検証を通ったときだけ採用し、epoch と upstream sequence をその世代へ切り替える。
5. より小さい generation は常に拒否する。provider 再起動後は最後に publish した envelope を cursor として読み、
   少なくともその世代より古い generation へ戻らない。
6. cursor ファイルが無い初回だけ bootstrap を許可する。inventory 後は必要に応じて owner 設定で
   `expected_source_epoch` を pin できるようにするが、corner/worker へは配らない。

publish 済み envelope 自体が generation/epoch を含むため、これを cursor の正本に使う。別の cursor ファイルを
使う場合も envelope と矛盾したら fail-closed にする。envelope を削除すると再 bootstrap が必要になるため、
容量GCの対象にしない。

Windows 側 adapter は process 起動ごとに新しい世代を採番する。既定では generation を起動時刻のミリ秒から、
source_epoch を process ごとの一意な値から採番し、再起動で同じ generation の sequence 初期化が起きないようにする
（同じ generation のまま sequence が戻ると provider は契約どおり `sequence_regressed` で拒否し続ける）。
system clock が大きく逆行した場合は小さい generation となり provider が拒否するため、fail-closed のまま
owner 調査とする。owner は inventory 後に明示値を設定してもよいが、その場合は再起動のたびに値を更新する運用が要る。

## 4. symbol 正規化

wire 上の canonical symbol は次の形に固定する。

- 株: `JP.` + 4文字の英数字（例: `JP.7203`）
- FX: 6文字の英大文字（例: `USDJPY`）

既存 PAPER worker の内部 symbol は従来どおりとする。

- 株: `7203`
- FX: JPY建てだけ `USD_JPY` / `EUR_JPY`

変換は consumer 側の1箇所に集約する。`USDJPY` は `USD_JPY` へ変換するが、JPY建て以外の cross は
損益換算 feed が無いため読み捨てる。1:1 換算や暗黙の円換算をしない。株の `JP.` prefix は wire 側だけの識別子であり、
既存台帳の銘柄表記は変更しない。

## 5. stocks selector と ranking candidate

kabu ranking は全銘柄の完全なリアルタイムスキャンではない。50銘柄上限の quote 登録とは分けて扱う。

### 5.1 wire が運ぶもの

bridge/provider は ranking の**観測値**を運び、戦略スコアを確定させない。candidate の wire schema は次の形である。

- `symbol` / `rank` / `score` / `source_ts`
- `price`（現在値の観測値）
- `cumulative_volume` / `cumulative_turnover`（当日累積の売買高・売買代金）
- `received_ts`（bridge 受信時刻）

`price` と累積数量は decoder 互換のため wire 上は optional だが、Linux feature builder は欠けている candidate を
`invalid_schema` として fail-closed にし、0 や前回値で補完しない。負の累積値・非正の price・非正の
`source_ts` は wire validation で拒否する。ranking 銘柄ごとの古い/未来の `source_ts` は、他銘柄の fresh な観測まで
無効化しないよう feature builder がその銘柄だけを除外する。rank/score は ranking の順位情報として残してよいが、
docich selector の momentum/volume/volatility 特徴量とは混同しない。

### 5.2 特徴量を計算する場所

momentum、volume acceleration、volatility、rolling turnover は Linux worker 側の stateful feature builder で計算する。
Windows bridge は生の ranking 観測を返し、Linux worker は連続した envelope からだけ時系列を作る。
これにより戦略・比較実験・hysteresis を Linux 側へ閉じ込め、Windows の再構成で戦略状態が変わることを避ける。

feature builder の実装契約:

- 状態は `<state_dir>/market-paper/stocks/selector-feature-state.json` に bounded 保存し、diagnostics は
  `selector-feature-diagnostics.json` に出す。状態ファイルが壊れた場合は履歴を作ったことにせず warmup へ戻る。
- 同じ `(generation, source_epoch, host_epoch)` の連続した envelope だけを時系列へ使う。generation/epoch が変わったら
  価格・数量履歴を捨てる。Linux host が変わった場合は provider sequence cursor も含めて feature state を破棄し、
  reboot を跨いだ古い sequence と新しい sequence を比較しない。provider-issued envelope sequence が同じ host で
  逆行した場合は provider 再起動バグまたは世代混在の可能性があるため、その銘柄だけでなく selector feed 全体を
  `sequence_regressed` で fail-closed にする。provider は同一 host/publisher の最後の published envelope から
  sequence cursor を復元し、process restart だけで counter を 0 へ戻さない。
- 観測不足の間は candidate を作らず、selector warmup として扱う。window 内で 10 秒を超える観測 gap がある場合は
  短時間変化率を計算しない。
- momentum は window 内の最初の連続観測から最新観測までの価格変化率、bps。volatility は同じ window の
  high/low range を mid で割った bps とする。欠損期間を補間しない。
- rolling turnover は `volume_window_s` 内の `cumulative_turnover` 差分、volume acceleration は同じ window を
  前半/後半へ分けた cumulative volume の秒間増加量の比とする。前半が 0 のときは、後半も 0 なら 1、後半が正なら
  上限 100 とする決定的な写像であり、観測しない平均出来高を捏造しない。
- 逆行した累積値・逆行した観測時刻はその銘柄の履歴だけを捨てる。未来時刻・欠損した raw metric は使わない。

### 5.3 spread/tradeable の tri-state

ranking だけでは bid/ask spread と気配の tradeable 状態が分からない。そこで selector candidate の
spread/tradeable は `known` / `unknown` を区別する。unknown を 0 spread や tradeable=true へ捏造しない。

- 同じ envelope に個別 quote がある場合は、その bid/ask/size から spread/tradeable を計算し `known` として使う。
  spread が既知なら selector policy の max spread と score penalty に使う。
- quote が無い場合は `spread_bps=None` / `tradeable=None` の unknown として扱う。unknown は 0 spread や
  tradeable=true に捏造せず、max spread filter と spread penalty には使わない。実際の新規 entry は必ず個別 quote の
  spread/tradeable 検証を通るまで行わない。
- ranking に現れることは約定可能性の証明にしない。
- selector が wide spread の銘柄を選んでしまっても、worker の execution quote gate が entry を止める。

quote 欠損の cooldown は、まだ subscription 対象になっていない ranking 銘柄を不公平に叩かないよう、前回 tick で
focused/held だった symbol だけを対象に数える。対象 symbol が envelope quote を 3 回連続で欠いたら 60 秒間は
selector candidate から外し、欠損回数・active cooldown・残り秒数を `selector-feature-diagnostics.json` に出す。
quote が回復したら失敗カウンタと cooldown を解除する。selector improvement の forward measurement でも
unknown spread を 0 cost にせず、その観測は execution cost 未知の sample として採用しない。

## 6. quote subscription 計画

worker/selector が必要とする quote symbol は Linux 側で決める。corner や worker が Windows へ直接接続せず、
次の间接契約にする。

```text
worker/selector
  -> <state_dir>/market-data/market-stocks-subscriptions.json (atomic write)
  -> Linux provider が schema/symbol/個数を検証
  -> PUT /v1/subscriptions (quote subscription のみ)
```

優先順位は保有銘柄、focused universe、探索対象の順とする。worker が新規 entry に使う symbol は最大20件を維持する。
保有銘柄は決済監視のため常に探索対象より優先する。selector improvement の forward measurement では、残っている
subscription budget に baseline/candidate 両方の focused universe を探索対象として入れ、challenger だけが選ぶ銘柄を
quote 欠損のまま採否判定へ使わない。探索対象は重複除去後の残り枠だけに切り詰め、20件を超えたことで保有銘柄と
focused universe を含む desired state 全体の更新を拒否しない。quote 反映待ちの探索 symbol は subscription desired state には含めるが、
execution quote feed も market-bridge の場合、execution quote の読取対象は保有銘柄と同じ envelope で quote が確認できた
symbol に限る。探索 symbol の quote 欠損で、利用できる保有銘柄の決済監視まで止めない。実行 quote feed が file 等の
独立した feed の場合は、selector 側 envelope に quote が無いことだけを理由にその feed の銘柄読取を止めない。

kabu の登録解除は共有端末で副作用を持つため、初期は additive-only を既定とする。
`/unregister/all` は実装しない。個別 `/unregister` も、Windows inventory で他 kabu client がいないことと、
bridge が自分で登録した銘柄だけを persistent に区別できることが確認されるまで使わない。
additive-only の間は登録枠の消費を diagnostics に出す。Linux provider の diagnostics には少なくとも
desired count、上限、process-local で送信成功した unique symbol 数、additive-only であること、上限到達フラグを含める。
process-local 情報は provider 再起動で失われるため、永続的な登録台帳ではない。上限に達したら新しい探索銘柄の
quote を取らず `upstream_unavailable` 系で fail-closed にする。保有銘柄を外さない。

## 7. kabu 取得方式と token

初期実装は PUSH websocket を必須にしない。次の REST budget で開始する。

- ranking: 5秒ごとを上限
- board quote: 保有 + focused の最大20件を5秒周期で上限（4 req/s）
- その他 metadata は cache し、情報系の秒間10件の目安を超えない

5秒周期でも `quote_age_s=15` の既存上限内に収まる。遅延実測が悪い場合だけ PUSH cache を別設計で検討する。
PUSH へ移行しても consumer 契約は変えない。

board quote は1銘柄ごとに degrading する。1銘柄の例外・null・ malformed 応答で全銘柄の読取を止めず、
その銘柄だけを欠損として残りを返す。欠損銘柄は downstream で missing＝fail-closed（その銘柄は何もしない）となる。
全銘柄が失敗した場合は系統障害として従来どおり読取全体を unavailable とする。

token は Windows 実機 inventory で他 client の有無を確認するまで、bridge が無制限に再発行しない。
初期は owner 管理の token を外部から読む形を基本とし、401/token expiry を fail-closed で通知する。
専用端末であることが確認できた場合だけ、owner-local secret からの bounded token refresh を別PRで許可する。
早朝の強制 logout へ無制限 retry や PC 再起動で応えない。

## 8. 09:00 株コーナーの warmup と skip/cancel

kabu ranking は朝にクリアされ、09:00 直後まで空になり得る（kabu API 公式の記載は「9:00過ぎ頃」）。これは接続障害ではなく `warming_up` である。
adapter 側の warm-up 窓は開場時刻＋`preopen_grace_minutes`（既定5分）とし、時間単位の粗い判定で 09:00 ちょうどの
正常な空応答をデータ障害にしない。grace 経過後も空の場合は異常であり、 warming_up には戻さない。
ranking が空でも登録済み銘柄の気配が読める間は、それらの quote を返す ready 読取とし、決済監視を止めない。
quote も candidate も1件も読めない読取は、ゼロ値の `source_ts` で ready を偽らず unavailable とする。
一方、現行実装のように開始前 readiness が1回 false なら即 skip すると、正常な寄り付き待ちで毎日コーナーが始まらない。
したがって株コーナーの開始制御を次の状態機械にする。

```text
scheduled
  -> checking
       ├─ hard failure             -> skipped_unavailable
       ├─ ready                    -> waiting_boundary
       └─ warming_up               -> warming_up
                                        ├─ ready (deadline内) -> waiting_boundary
                                        ├─ hard failure       -> skipped_unavailable
                                        └─ warmup deadline    -> skipped_unavailable

waiting_boundary
  ├─ hard failure -> skipped_unavailable
  └─ ready + boundary -> starting -> active

active
  └─ failure -> cancelling -> restoring -> cancelled_unavailable
```

契約:

- warmup 状態では program slot を取得せず、画面も切り替えない。通常番組を維持する。
- warmup deadline は株コーナー開始予定 + 180 秒（09:03）を初期値とする。10:00 の終了時刻は延長しない。
- waitable reason は `warming_up` / `preopen_empty_ranking` に限定する。`stale_data`、auth failure、schema failure、
  bridge unreachable は warmup にしない。
- 初回 ready 後に boundary/turn を待つ間も readiness probe を続ける。切替直前に必ず再検査する。
- 初回 ready 後に hard failure へ落ちた場合は同じ枠を skip する。ready 後に再び warmup へ戻った場合も、
  切替前に安定したデータ供給が証明できないため同じ枠は skip とする。
- skip/cancel 済みの `(market, JST放送日, slot start)` は provider 復旧や timer 再実行で再開しない。
- 株の 08:55 precheck は resident provider の連続 readiness と owner-only diagnostics で行う。corner 本体が
  08:55 から program slot を占有する実装にはしない。
- FX では `warming_up` を現時点の正常状態として扱わない。将来必要なら市場ごとの waitable reason を明示設定する。

entry 停止と強制清算は分離する。`allow_entries` が false になる理由（selector warm-up、lease heartbeat の一時欠損、
entry cutoff 通過、corner のキャンセル）はいずれも保有ポジションを即時清算する理由ではない。保有分は通常の
exit policy（stop/take/max_hold/trailing/signal_reverse）で決済し、強制清算（`session_end`）は硬い終了 backstop
`end - 30秒`（09:59:30）以降にだけ発動させる。entry cutoff は `end - max_hold_s - exit_buffer` にあるため、
通常経路では backstop 前に自然決済が終わる。risk stop は別経路で従来どおり即時決済する。

`starting` を保存した後は pre-start の結果（`skipped_unavailable`）へ戻れない。switch が完了・途中・未開始の
どれでもあり得ず、元ゲームが既に止まっているかもしれないため、skip 確定は元ゲームへ戻さず市場画面を残す。
復旧 tick は canonical state を見て分岐する: 市場 view が既に active なら switch をやり直さず adopt して継続し、
元ゲーム（または無）が残っていれば switch を完了する。他ゲームが canonical なら operator の選択として
引き戻さず cancel 経路で終える。可用性の再判定は pre-start の skip ではなく active ループの cancel 経路に任せる。
slot 再取得が競合で期限切れになっても `expired` に確定せず、回復可能な状態のまま次 tick に再試行する。

## 9. worker の market-bridge feed

`feed="market-bridge"` は file feed と同じく read-only input だが、consumer は legacy 複数ファイルではなく
1つの envelope を検証する。worker の既存 `quote_age_s`、spread、板数量、JPY建て、市場開場 gate は維持する。

- readiness と quote を同じ envelope/generation から読む。別ファイルの組み合わせで fresh/stale を混在させない。
- 必要 symbol が envelope に無い場合は fail-closed。subscription 反映待ちの間も無い価格を捏造しない。
- 株では selector が無効または candidate 不足でも、保有銘柄の quote があれば exit-only を継続する。
- FX は常駐 worker を止めず、データ欠損期間は entry 停止・report 不完全として記録する。後から通過価格を補填しない。
- MT5 の tick には気配数量が存在しないため、wire 上の FX quote の size は 0（不明）が正直な値である。
  paper への変換境界では、size が 0 の FX quote に限り fill モデル入力として nominal liquidity（`FX_NOMINAL_LIQUIDITY`、
  100万 unit）を代入する。これは市場データではなく「零售レベルの小さい unit 数は提示価格で約定する」という
  ペーパー約定モデルの明示的な入力であり、paper の結果は流動性面で楽観側に寄る。株では kabu が実板を返すため
  代入せず、size 0 は従来どおり空板/中止として untradeable にする。

legacy file feed は既存検証資産との互換のため残すが、market-bridge 経路の有効化後は新規 production input にしない。
削除は MT5/kabu 経路の soak 後に別レビューとする。

## 10. 実装分割

後続は独立 revert できるよう、少なくとも次の PR に分ける。

1. warmup 状態機械 PR
   - `MarketCorner` の warmup/deadline/hard failure 分離
   - boundary/turn 待機中の readiness probe hook
   - fake provider による再開禁止・deadline・切替前再検査テスト
   - market `enabled` は変更しない

2. consumer 結線 PR
   - published envelope reader、symbol 正規化、`feed="market-bridge"` の quote input
   - MarketCorner への read-only readiness provider 接続
   - subscriptions desired-state file の schema と provider 側の同期枠組み
   - 既存 file feed と enabled を変更しない

3. selector feature contract PR
   - ranking raw candidate schema、Linux feature builder、unknown spread/tradeable、cooldown diagnostics
   - additive-only registration budget の diagnostics
   - selector 有効化はしない

4. 番組演出 PR
   - dashboard の銘柄・ポジション・selector/feed 状態の可視化
   - 実況文を損益だけでなく、データ品質・選択銘柄・決済理由へ拡張
   - AI 実況を加える場合も deterministic fallback と入力 facts を固定し、実データ/orders 権限を与えない

5. deployment/inventory PR群（owner 承認待ち）
   - Windows inventory、実 client、installer、Tailscale、systemd unit、diagnostics、soak
   - これらは今回の Windows inventory 保留により着手しない

## 11. 変えないもの

- `config/market-paper.toml` の `stocks.enabled=false` / `fx.enabled=false`
- PAPER 限定、実注文経路なし、live promotion なし
- Windows 実機設定、Tailscale ACL/Serve、production unit、deploy、credential
- 既存の暗号通貨コーナー、配信 encoder、GameSwitch の責務分離
- API利用資格・市場データの公開配信/再配布権限の確認（技術接続とは別の有効化条件）
