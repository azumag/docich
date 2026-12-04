# 暗号資産BOT：メイカー約定の再現・費用に勝つ値幅の強制・バックテスト（設計、2026-12-03）

前段：`docs/plans/2026-11-28-crypto-fill-realism.md`（PAPER の約定を板の実行価格に、流動性ゲート、昇格ルール v4）。

## 1. 背景（2026-11-28〜12-03 の本番の実測、オーナー提供の集計値）

- PAPER の v3 約定（板 VWAP＋テイカー手数料）は 295 件。戦略×銘柄 26 組のうち平均プラスは 2 組（各 1〜2 件）。
  決済 118 件の平均は 1 回あたり −0.385%。BTC/ETH（スプレッドほぼ 0）だけでも 48 件で −0.258%。
  BTC/ETH の往復費用はテイカー手数料 0.12%×2 ≒ 0.24% なので、**負けはほぼ手数料と同じで、売買判断そのものの損益（グロスのエッジ）はほぼ 0**。
- LIVE（11/20〜）は実現損益 −2,115 円、192 往復で勝ち 20（勝率 10.4%）。
- bitbank の手数料（公開 API `spot/pairs`、JPY 建てのほぼ全ペア）：メイカー −0.02%（受け取り）、テイカー 0.12%。

結論：費用を下げる（メイカー）と、費用より十分大きい値幅だけを狙う（制約）の 2 つが先。どちらも効果は PAPER で測ってから LIVE へ。

## 2. 方針と順序

1. **M1：PAPER の新規の買いをメイカー（板に並べて待つ指値）で再現する**。出口は今のテイカー（v3）のまま。LIVE は変えない。
2. **M2：AI の新しい案に「費用に勝つ値幅」を強制する**（作成時の検証で落とす）。
3. **M3：バックテスト**（このドキュメントでは概要だけ。M1・M2 の反映後に詳細設計）。

## 3. M1：PAPER のメイカー買い（`paper-cost-v4`）

### 3.1 振る舞い

- 新規の買い（`AllocationDecision` で side=buy、流動性ゲートを通ったもの）は即時に約定させず、**待ち注文（resting order）** を作る。
  - 指値 = 判断時の最良の買値（best bid）。板が無ければ待ち注文を作らずスキップ `maker_book_unavailable`。
  - 数量 = 決定の数量を指値で計算し直し、`reference_notional` 以内に切り下げる（v3 の `_cap_reduced_buy` と同じ考え方）。最小数量未満なら `below_min_amount`。
  - 1 銘柄につき待ち注文は 1 つまで。既にあればスキップ `resting_order_exists`。
- 毎サイクルの最初（エントリーの判断より前）に、全部の待ち注文を判定する：
  1. `now >= expires_at` → 取消（`expired`）。
  2. その注文の実験が変わった・新規を止めている → 取消（`experiment_changed`）。注文作成時の実験キー（共通スロット or 銘柄スロットの `experiment_key`）を保存しておき、今のものと比べる。
  3. 約定の判定（どちらかで約定）：
     - 作成時刻より後に確定した 5 分足の**終値が指値より厳密に低い**（`close < limit`）。
     - そのサイクルで取得した板の**最良の売値が指値より厳密に低い**（`ask < limit`）。
     - 「同じ値段」では約定させない（板の順番待ちで約定しない可能性を保守的に扱う）。
  4. 約定は指値ちょうど、手数料はメイカー：記録する価格 = `limit × (1 + MAKER_FEE_RATE)`、`MAKER_FEE_RATE = −0.0002`。
- 有効期限 `MAKER_TTL_S = 600`（5 分足 2 本分）。
- 資金：待ち注文の金額は予約として扱う。`available_jpy = capital − deployed_reference − 待ち買いの reference_notional 合計`、
  `allocate_opportunities` の `deployed_reference` にも予約分を足す（同じ資金を二重に割り当てない）。
- 出口（売り）は今のまま（板 VWAP＋テイカー、v3）。保有があって待ち注文もある銘柄は、出口の判断が出たら待ち注文を取消してから売る。
- 切り替え：`PAPER_ENTRY_EXECUTION = "maker"` を定数で持つ（`"taker"` に戻すと v3 の即時約定）。

### 3.2 記録

- 新テーブル `paper_resting_orders`（`PaperLedger` の `CREATE TABLE IF NOT EXISTS` で追加）：
  `order_id, opportunity_id, strategy_id, symbol, side, amount, limit_price, reference_notional, quote_notional,
  reason_code, experiment_key, signal_context, created_at, expires_at, status(open|filled|expired|cancelled), closed_at, close_reason`。
- 約定は今の `paper_fills` に記録。`cost_context` = `{"model": "paper-cost-v4", "price_source": "maker_limit", "limit": …,
  "fill_trigger": "close_through" | "ask_through", "fee_rate": "-0.0002", "fee_source": "maker_constant", "placed_at": …}`（数値は文字列）。
- `cell_metrics`：model ≥ 2 は手数料込み、≥ 3 は昇格ルール v4 の対象。v4 もそのまま数えられることをテストで固定する。
- `status.json` の worker_summary に `resting_order_count` と、そのサイクルの `maker_filled` / `maker_expired` / `maker_cancelled` の件数を出す。

### 3.3 既知の限界（docs に書く）

- 5 分足は終値しか持っていない（`MarketFrame` に安値が無い）ので、足の途中で指値を割って戻った場合は約定と見なさない（保守的）。
- 約定は「相場が自分の値段を割ったとき」だけ起きるので、不利な方向に動く時ほど約定する（逆選択）。これは再現される（意図）。
- 板の順番待ちは再現しない（同値は約定させないことで代える）。

## 4. M2：費用に勝つ値幅の強制（AI の案の検証）

- 対象：共通スロットの改善（`paper_improve.parse_experiment_candidate` の後）と銘柄スロットの改善（`paper_improve_slots` の候補検証）。
  既存の実験・LIVE の方針の読み込み（`experiment_from_mapping` / `strict_experiment`）には掛けない（既に動いているものを壊さない）。
- 新関数 `strategy_lab.edge_constraint_violation(spec) -> str | None`：
  - 出口に `pnl_bps >= T` の条件（利確）が 1 つ以上あり、**全ての利確の T ≥ `MIN_TAKE_PROFIT_BPS = 100`**。
  - `pnl_bps <= S` の条件（損切り）があるなら **S ≤ −`MIN_STOP_LOSS_BPS = 80`**（細かすぎる損切りで往復を増やさない）。
  - `hold_minutes >= H` の条件があるなら **H ≥ `MIN_HOLD_MINUTES = 60`**。
  - 違反は理由コード `edge_below_cost:<どの条件か>` で候補を落とす。共通スロットでは検証失敗の理由として記録され、銘柄スロットではその銘柄の rejected 理由になる。改善ジョブは不合格の候補を作り直さない（validation retry は実装していない）。
- プロンプト：費用モデルの説明に「往復の費用はテイカーで約 0.24%、メイカーの買いでも出口がテイカーなら約 0.10%。利確は 1%（100bps）以上、損切りは −0.8% 以下、時間での手じまいは 60 分以上にする。満たさない案は採用しない」を足す。
- 銘柄スロットの、保有時間だけで手じまいする条件を自動で足す処理（`hold_minutes >= 360`）は今のまま（60 以上なので通る）。

## 5. M3：バックテスト（概要のみ）

- 公開の 5 分足（OHLCV、安値・高値つき）を日ごとに取得して保存し、AI の案を過去に当てて、v3/v4 の費用モデル（板が無い過去はスプレッドを
  記録済みの値か保守的な固定値で代用）で往復の純リターンを出す。
- 案は PAPER に入れる前に「過去 N 日で費用込みの期待値が正」を満たすものだけにし、結果を AI への次のプロンプトに渡す。
- 詳細（データの保存先・期間・過剰最適化の防止・検証用に取っておく期間）は M1・M2 の反映後に別の設計書で決める。

## 6. テスト

- M1：買いが待ち注文になる／次のサイクルで終値が指値を下回ると指値×(1−0.0002) で約定／同値では約定しない／板の売値が指値を下回ると約定／
  期限で取消／実験が変わると取消／予約分が資金の割当から引かれる／1 銘柄 1 注文／出口の判断で待ち注文が取消される／`"taker"` に戻すと v3 と同じ。
- M2：利確 60bps の案は落ちる、100bps は通る、損切り −50bps は落ちる、hold 30 分は落ちる、既存の実験の読み込みは影響を受けない、
  検証エラーの理由が作り直しのプロンプトに入る。
- 既存テストで「買いは即時に約定」を前提にしたものは、意味の変わるものだけ直し、どれをなぜ直したかを報告する（消さない・skip しない）。

## 7. 反映・運用

- LIVE は変えない（オーナーに LIVE を shadow へ切り替えることを推奨済み）。
- PAPER の約定件数は減る（約定しない待ち注文が出る）。その分、1 往復の費用は約 0.14% 下がる見込み。効果は v4 の約定の成績で測る。
- runtime checklist：新しい worker・queue なし。PAPER 台帳にテーブル 1 つ追加（後方互換）。
