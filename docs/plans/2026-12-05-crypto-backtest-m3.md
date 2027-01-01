# 暗号資産BOT：M3 バックテスト詳細設計（2026-12-05）

前段：`docs/plans/2026-11-28-crypto-fill-realism.md`（約定の現実化・流動性ゲート・昇格ルール v4）、
`docs/plans/2026-12-03-crypto-edge-and-maker.md`（PAPER のメイカー買い v4・費用に勝つ値幅の強制）。

## 0. 背景・目的・非目的

### 0.1 背景

- 2026-11-28 の設計で、PAPER の約定は板の実行価格（`paper-cost-v3`）へ直し、流動性の悪い銘柄の新規買いを止めた。
- 2026-12-03 の設計で、新規買いを待ち注文にする `paper-cost-v4` と、AI の案へ費用に勝つ値幅を要求する M2 を決めた。
- 残る問題は、AI が作った案を PAPER に入れるまで、実時間の検証に数日〜数週間かかること。短い前回結果だけで案を作り替えると、
  たまたま当たった期間へ過剰に合わせた案を繰り返し試す。

### 0.2 目的

- AI の新しい案を PAPER へ投入する前に、保存済みの 5 分足へ当て、**費用込みで過去に勝てていたか**をふるいに掛ける。
- PAPER で試す価値の無い案を早く落とし、PAPER の前向き検証と昇格ルール v4 の試行回数を減らす。
- 不合格理由を次の AI プロンプトへ丸めて返し、同じ失敗の繰り返しを減らす。

### 0.3 非目的

- バックテストの結果を、昇格ルール v4・LIVE 投入・LIVE 継続の根拠にしない。バックテストはあくまで PAPER 投入前のふるい。
  結果は `paper_backtest_results.json` に分離し、`paper_strategy_evaluation*.json` や `promotion_shadow` の入力へ混ぜない。
- LIVE の発注方法、資金配分、昇格ルール v4、M2 の値幅制約、既存実験の読み込み検証は変えない。
- 板の順番待ち、部分約定、資金割当、相関フィルター、複数ポジション同士の資金競合まで再現しない。
- walk-forward 最適化やパラメータ探索を自動実行しない。1 回の改善で AI が出した 1 案だけを検証する。

### 0.4 再利用と新規コードの境界

- 約定・損益の判定は、既存の PAPER 関数を再利用する：
  `scan_experiment_entries`、`scan_experiment_exits`、`exit_sell_execution_price`、`liquidity.active_bar_fraction`。
- 新規の中核は `src/docich/trading/ohlcv_store.py` と `src/docich/trading/backtest.py` に限定する。
  - `ohlcv_store.py`：sqlite への保存・取得・完全性判定・保持期間の削除だけを集約する。worker 状態・PAPER 台帳・実験ファイルには触れない。
  - `backtest.py`：ネットワーク・ファイルへ触れない純粋計算。入力の足・スプレッド・実験 spec から結果オブジェクトを返す。
- worker・改善ジョブ・CLI/systemd への接続は既存ファイルへ小さく足す。接続側では永続化とエラー処理だけを行い、判定ロジックを複製しない。

### 0.5 段階導入

1. **段階1：日次データ取得** — OHLCV と板スプレッド記録を始める。ゲートは掛けない。
2. **段階2：過去実験のオフライン突き合わせ** — 過去実験（最大 20 件）へバックテストを実行し、PAPER 実績との差・通過率を報告する。ゲートは掛けない。
3. **段階3：ゲート既定 ON** — 突き合わせで大きな符号反転や約定過多が無いことを確認した後、新規候補へ既定でゲートを掛ける。
   停止方法は `trading/backtest_gate.disabled` のみ。ゲート自体の ON/OFF で LIVE・worker・改善ジョブを再起動しない。

## 1. 5分足 OHLCV の取得・保存・保持

### 1.1 保存先

- `state_dir/trading/ohlcv/ohlcv_5m.sqlite` を使う。`state_dir` は非公開の状態ディレクトリであり、この sqlite も公開 Git・公開 status・配信画面へ出さない。
- 既存の `market_cache.json` や `timeframe_chart_cache` は流用しない。用途が worker の短時間窓・表示用であり、完全な日単位の履歴と完全性管理を保証しないため。

### 1.2 スキーマ

数値は `Decimal` へ正確に復元できるよう文字列で保存する。時刻は UTC ミリ秒整数とする。

```sql
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume TEXT NOT NULL,
    utc_date TEXT NOT NULL,          -- YYYY-MM-DD（UTC）
    PRIMARY KEY (symbol, ts_ms)
);

CREATE TABLE IF NOT EXISTS days (
    symbol TEXT NOT NULL,
    utc_date TEXT NOT NULL,          -- YYYY-MM-DD（UTC）
    bar_count INTEGER NOT NULL,
    complete INTEGER NOT NULL,       -- 0/1
    fetched_at REAL NOT NULL,
    PRIMARY KEY (symbol, utc_date)
);

CREATE TABLE IF NOT EXISTS book_top_5m (
    symbol TEXT NOT NULL,
    ts_ms INTEGER NOT NULL,          -- 5分足の開始時刻
    spread_bps_median TEXT NOT NULL,
    spread_bps_max TEXT NOT NULL,
    samples INTEGER NOT NULL,
    PRIMARY KEY (symbol, ts_ms)
);
```

### 1.3 日次取得

- worker とは別の systemd timer を 1 日 1 回、**09:15 JST / 00:15 UTC** に動かす。対象は前日 UTC の 1 日分。
- 公開 API のみ使い、`BitbankPublicGateway` / ccxt `fetch_ohlcv` で 5 分足を取得する。bitbank の `fetch_ohlcv` は `since` の属する UTC 日を返すため、
  日次取得は UTC 日の開始ミリ秒を `since` にして 1 日ずつ行う。
- 取得対象銘柄は、次の和集合：
  1. 現在の `status.json` の `eligible_symbols`
  2. 過去実験に出た銘柄（`paper_strategy_evaluation_history.json`、銘柄スロット状態、`paper_fills` のうち実装時に確実に読めるもの。最大 20 件の過去実験突き合わせ対象を優先）
- 初回のみ最大 90 日バックフィルする。以後は前日分と欠損日の再取得だけを行う。
- 365 日保持する。`utc_date < T-365日` の `bars`・`days`・`book_top_5m` を日次ジョブで削除する。

### 1.4 完全性

- 1 日 288 本（24時間 × 12本）あり、全行が `low <= open <= high` かつ `low <= close <= high` を満たし、`close > 0`、`volume >= 0`、時刻が 5 分間隔で連続する日だけ `complete=1`。
- 上記を満たさない日は `complete=0` として `bar_count` と取得時刻を残し、次回の日次ジョブで再取得する。
- バックテストは `complete=1` の日だけを使う。欠損日を前後の足で補間しない。
- 取引所メンテナンス等で 288 本そろわない日は、取引停止の事実を推測で補わず `complete=0` のまま扱う。

### 1.5 過去スプレッド補完データ

- OHLCV だけでは過去の板が分からないため、worker は各サイクルで取引のために取得済みの板に加え、取引シグナルへ条件付けられない rotating sample からも `book_top_5m` を記録する。
- 記録は 5 分足の開始時刻 `ts_ms` へ集約し、その足内に観測した最良気配スプレッドの `median` / `max` / `samples` を保存する。板全体は保存しない。
- 既存 worker の取得間隔では 1 足 1 観測になりうる。その場合でも `samples=1` で記録し、精度が低いことは代用スプレッド側の保守性で扱う。
- `book_top_5m` はゲート有効化前から継続して溜める。過去データは遡れないため、記録開始前は 1.6 のフォールバックを使う。

### 1.6 銘柄別代用スプレッド

過去の板が無い期間のスプレッドは、銘柄ごとに次の優先順位で決める：

1. `book_top_5m` の直近 30 日の `spread_bps_median` の 75 パーセンタイル
2. `paper_fills.cost_context.spread_bps` の 75 パーセンタイル（v3/v4 の記録にあるものだけ）
3. 固定 20bps

代用スプレッドは `max(上記の値, 2bps)` とする。`MAX_ENTRY_SPREAD_BPS`（40bps）を超える銘柄は、バックテスト内でも新規買いを抑止する。
これは実運用の流動性ゲートと同じ方向へ保守的にするためで、売りは抑止しない。

2026-12-27 追補：`book_top_5m` は連続 sampler ではなく opportunistic evidence なので、直近30日の行数が200行未満なら少数観測だけで流動性があるとは扱わない。1〜199行では `max(book_top_5m の75パーセンタイル, 固定20bps, replay期間内 paper fill の75パーセンタイル)` を `book_top_5m_sparse` として使い、広いbook観測をpaper fillで隠さない。paper fillは `filled_at` が銘柄ごとの最終完全bar確定時刻より前のものだけを使い、固定されたreplay期間の後に起きた約定で過去窓の判定を動かさない。200行以上なら従来どおりbookの75パーセンタイルを使い、bookが無い場合だけpaper fillへfallbackする。

2027-01-01 追補：通常PAPER worker は wall-clock分ごと最大1回だけ、1銘柄を巡回する小さな top-of-book sampler を持つ。43銘柄・60秒周期では約43分に1観測のペースで、waiting-candidate やentry停止中の銘柄にも取引へ条件付けられない時系列を足す。遅いcycleで飛んだwall-clock分は追いかけないため、長時間の均等性は厳密ではない。samplerの結果はstatusの `worker_summary.book_top_rotation` に `sampled` / `unavailable` / `record_error` / `not_persisted` / `throttled` 等で残し、取引判断・error_codesへ影響させない。`book_top_5m` 自体は opportunistic evidence と rotation evidence を provenanceなしで混ぜるため、厳密に無偏な時系列ではない。導入前の記録は opportunistic evidence のままで、上記の sparse 判定は引き続き必要である。

## 2. 対象期間と検証用期間（IS / OOS）

### 2.1 判定基準 T

- 判定基準 `T` は、**最後に `complete=1` となった UTC 日の終わり**とする。実行当日の未完成な足は使わない。
- 対象銘柄ごとに `complete=1` の日だけを連結する。IS/OOS の日付境界は UTC 日で切る。

### 2.2 IS（in-sample）

- IS は `[T-74日, T-14日)` の 60 日。
- AI へ要約を返すのは IS のみ。個別取引や日次推移は返さない。
- 初期のデータ不足時は、OOS 14 日を確保したうえで IS が 30 日以上（すなわち `complete=1` の完全日が合計 44 日以上）あれば IS を短縮して判定する。完全日が 44 日未満（IS 30 日未満）では判定しない。

### 2.3 OOS（out-of-sample）

- OOS は `[T-14日, T)` の 14 日。
- AI には OOS の合否と理由コードだけを返し、OOS の損益・件数・勝率などの数値は見せない。
- 運用者・レビュー用の結果ファイルには OOS 数値を残してよいが、プロンプトの facts には入れない。

### 2.4 walk-forward の扱い

- バックテスト内で別途 walk-forward を立てない。データは日々ローリングで更新され、PAPER と昇格ルール v4 が前向き検証を担う。
- OOS を何度も見て調整すると検証用期間が汚れるため、OOS へ判定を掛けた回数は `backtest_trials.json` に記録する。
  14 日で 30 回を超えたら status 警告を出す。自動停止はしない（オーナー決定事項）。

## 3. 過剰最適化（overfitting）の防止

- **OOS 数値の非開示**：AI は OOS を直接最適化できないようにする。
- **IS 要約の丸め**：bps は 5 単位、率は 0.05 単位に丸めて返す。細かい差を根拠に過剰適合させない。
- **1 回 1 案の維持**：複数候補を裏で試して最良だけを残す選択をしない。現行どおり、AI が返した 1 案だけを評価する。
- **日ブロックのブートストラップ**：個別取引ではなく決済日を単位に 2000 回リサンプリングする。seed は `experiment_id` から決定的に作り、同じ入力では同じ結果にする。
- **最良 1 日除外**：1 日の幸運だけで勝っている案を通さない。
- **スプレッド 2 倍ストレス**：代用スプレッドの見積もり誤差に耐えるかを見る。
- **試行回数記録**：OOS 試行回数を `backtest_trials.json` に記録し、多重検定を見える化する。
- **複雑さ上限の維持**：既存の `MAX_RULES=8`、`MAX_CONDITIONS=4`、`MAX_LOOKBACK=24` と M2 の費用に勝つ値幅制約を緩めない。

## 4. 過去スプレッド代用と v3/v4 約定再現

### 4.1 MarketFrame の作り方

- `backtest.py` は 1 銘柄の連続する 5 分足から、その時点までの窓を切り出して `MarketFrame` を作る。
- `MarketFrame` は終値 `closes`・出来高 `volumes`・時刻 `timestamps` をそのまま持ち、高値・安値は既存フレームへ追加しない。
- `frame_from_ohlcv` の stale 判定は現在時刻基準なので、過去再生ではその足の時刻を `now` として注入する。
  未来データを混ぜないよう、各判定ではその時点以前の足だけを渡す。
- `active_bar_fraction` は過去足の出来高で再現する。直近 24 本の出来高 > 0 の割合が 0.5 未満なら新規買いをしない。

### 4.2 v4（主）の買い再現

対象は現在の PAPER 投入形である `paper-cost-v4`。

1. エントリー条件が成立した足の終値を `close`、その時点の代用スプレッドを `spread` とする。
2. 指値は `limit = close * (1 - spread/2)`。
3. TTL は `MAKER_TTL_S = 600`（次の 2 本）とする。
4. 次の 2 本のいずれかで `close < limit` なら、その足の終了時刻に `limit * (1 - 0.0002)` で約定したことにする。
   `-0.0002` はメイカー手数料（リベート）なので取得原価は指値より少し低い。
5. `close` が指値と同じ場合は約定しない。`low < limit` は板の順番待ちを無視して楽観的になりすぎるため約定根拠にせず、参考値としてだけ記録する。
6. 2 本で約定しなければ失効し、資金を占有しない。

現行 PAPER には板の最良売値が指値を割った場合の `ask_through` があるが、過去の板が無いため再現しない。
この分だけバックテストの v4 約定は保守的（実際より約定しにくい）になる。

### 4.3 v3（比較用）と売りの再現

（以下、`spread = spread_bps / 10000`、`5bps = 0.0005` とする。）

- v3 の比較用買いは、板 VWAP の詳細を再現できないため、
  `buy_price = close * (1 + max(spread/2, 0.0005)) * (1 + 0.0012)` とする。
  ここで 5bps（0.0005）は既存の保守的な最小すべり、0.0012 はテイカー手数料 0.12%。深さ不足による追加すべりは再現しない。
- 売りは v4/v3 どちらの入口でも現行どおりテイカーとし、
  `sell_price = close * (1 - max(spread/2, 0.0005)) * (1 - 0.0012)` とする。
- 出口条件の判定は既存の `scan_experiment_exits` と `exit_sell_execution_price` の考え方に合わせ、費用込みの `pnl_bps` を使う。
  過去板が無い部分は上記の代用スプレッドで `exit_sell_execution_price` に相当する価格を作る。
- 期間末に未決済が残った場合は、最終終値へテイカー費用を掛けて強制決済し、集計へ含める。
  取引結果には `forced_close` を付け、通常の決済と区別できるようにする。

### 4.4 再現しないもの

- 資金割当（`allocate_opportunities` の同時選択、利用可能資金、待ち注文の予約金）は再現しない。1 銘柄 1 ポジションとして入口・出口の質を見る。
- 相関フィルター `max_pair_correlation` は再現しない。共通スロットの集計では、過剰な銘柄集中を別途 G1 の利益集中度で見る。
- 板の順番待ち、部分約定、板の深さ、気配の瞬間的な変化は再現しない。
- 実際の PAPER と完全に同じ約定列を作ることは目標にしない。入口ルールが過去の費用込みで有利だったかを保守的にふるうことが目標。

### 4.5 ゲート有効化前の PAPER 実測突き合わせ

段階2では、過去実験（最大 20 件）について次を比較する：

1. バックテストで再現した約定時刻・方向・決済理由と、実際の `paper_fills` / `paper_resting_orders` の差。
2. 費用込み平均損益の符号、取引数、決済日数、強制決済の有無。
3. `close < limit` で約定した件数と `low < limit` だったが未約定扱いになった件数。
4. スプレッド代用値が固定 20bps に倒れている銘柄の割合。

大きな差が出た場合はゲートを有効化せず、差の原因をコードの誤り・過去板不足・資金割当差・相関フィルター差に分けて報告する。

## 5. PAPER 投入ゲート条件（G1〜G6）と組み込み位置

### 5.1 共通の集計

- IS/OOS それぞれで、費用込みの 1 往復損益 `net_bps`、グロス損益 `gross_bps`、費用 `cost_bps`、取引数、決済日数を集計する。
- 共通スロットでは銘柄を横断して集計し、1 銘柄の利益集中が IS 総利益の 60% を超える場合は G1 として不合格とする。
  総利益が 0 以下なら集中度は判定せず、G2 以降で落ちる。
- 銘柄スロットではその銘柄だけを集計する。

### 5.2 ゲート条件

| ID | 条件 | 不合格時の理由コード |
|---|---|---|
| G1 | IS の取引数・決済日数が、共通スロットで 30 件・10 日以上、銘柄スロットで 12 件・8 日以上。共通スロットではさらに 1 銘柄利益集中 <= 60% | `backtest_reject:G1` |
| G2 | IS の費用込み平均 `net_mean_bps >= +10bps` | `backtest_reject:G2` |
| G3 | 日ブロック・ブートストラップ 2000 回の片側 80% 下限 > 0 | `backtest_reject:G3` |
| G4 | 最良 1 日を除いた IS の平均 >= 0 | `backtest_reject:G4` |
| G5 | スプレッド 2 倍で再計算した IS の平均 >= 0 | `backtest_reject:G5` |
| G6 | OOS が 5 件以上なら OOS 平均 > 0。5 件未満なら `oos_insufficient` として不合格 | `backtest_reject:G6` |

- 全て満たした候補だけを PAPER へ保存する。順序は G1→G6 とし、最初に失敗した理由コードを代表として返す。
- 集計には強制決済を含める。強制決済を外すと、期間末に有利な未決済だけ残して成績を良く見せられるため。

### 5.3 組み込み位置

- 共通スロット：`parse_experiment_candidate`（内部の `edge_constraint_violation` を含む）および `experiment_id` 検証の後、`stage_candidate` の前。
  候補の形式と M2 制約を先に確定し、同じ spec をバックテストへ渡す。
- 銘柄スロット：`parse_symbol_candidates` の後、`_stage` の前。銘柄ごとの候補を個別に判定し、合格したものだけ `_stage` へ進める。
- 不合格理由は `backtest_reject:<G番号>`。従来の `candidate-invalid` や `edge_below_cost:*` と区別する。

### 5.4 ゲートを掛けない例外

- `complete=1` の完全日が 44 日未満（IS 30 日＋OOS 14 日を満たさない）、または必要な足が読めない：`backtest_unavailable` としてゲートを掛けず通す。
- 1 案のバックテストが 120 秒を超えた：`backtest_timeout` としてゲートを掛けず通す。タイムアウトは必ずプロセス・計算を止め、結果を部分採用しない。
- `backtest_timeout` または `backtest_unavailable` が 2 日連続したら status 警告を出す。警告は改善結果の `reason_code` と `state_dir/trading/status.json`（`worker_summary.backtest_warning` 等）に残し、自動停止はしない。
- `trading/backtest_gate.disabled` がある間は、バックテストを実行して結果だけ残し、合否では落とさない。

## 6. AI への次のプロンプトへの渡し方

### 6.1 facts の形

共通スロット・銘柄スロットの双方で、`facts["backtest"]` に直近 6 件の丸め済み要約だけを入れる。例：

```json
{
  "schema_version": 1,
  "entries": [
    {
      "experiment_id": "btc_261205a",
      "symbol": "BTC/JPY",
      "scope": "symbol",
      "decision": "rejected",
      "reason_code": "backtest_reject:G2",
      "is_days": 60,
      "rounded": {
        "trades": 30,
        "settled_days": 10,
        "gross_mean_bps": 25,
        "cost_mean_bps": 20,
        "net_mean_bps": 5,
        "bootstrap_ok": true,
        "best_day_removed_ok": true,
        "spread_2x_ok": true
      },
      "oos": {
        "decision": "pass",
        "reason_code": null
      }
    }
  ]
}
```

- bps は 5 単位、率は 0.05 単位へ丸める。`trades` / `settled_days` / `is_days` は整数のまま。
- AI に渡す OOS は `pass`（`reason_code: null`）／`fail`（`reason_code: "backtest_reject:G6"`）／`oos_insufficient`（`reason_code: "oos_insufficient"`）と理由コードだけ。OOS の損益・件数・勝率・日次推移は渡さない。
- 個別取引、約定時刻列、日次推移、最良日の日付、銘柄別の詳細な損益分解は渡さない。
- プロンプトには次の注意を足す：
  「バックテスト結果は過去の IS 期間の丸めた要約。OOS の数値は示していない。表示された差は小さな改善を意味しないため、
  同じ条件の微調整ではなく、費用に勝てる明確な仮説を 1 案だけ作ること。」

### 6.2 永続化

- ゲート結果は `paper_backtest_results.json` に永続化する。最新 20 件までとし、少なくとも次を残す：
  `experiment_id`、`scope`（common/symbol）、`symbol`、`spec_hash`、入力データの IS/OOS 範囲、ゲート判定、理由コード、丸め前の内部値、
  丸め後の facts 用値、`forced_close` 件数、スプレッド代用の出所、実行時刻、バックテスト版数。
- `backtest_trials.json` には、OOS 判定を行った日・experiment_id・scope を追記する。14 日で 30 回超なら status 警告する。
- 現行の `paper_improve.py` / `paper_improve_slots.py` は、不合格理由の永続化と次回 facts への投入が弱い。
  そのため `paper_backtest_results.json` を正本にし、プロンプト構築時に allowlist 経由で必要なキーだけを `facts["backtest"]` へ移す。
- allowlist に無いキーはプロンプトへ出さない。内部値・OOS 数値・個別取引が将来増えても漏れないようにする。

## 7. 結果ファイルの配置と公開範囲

- `paper_backtest_results.json`・`backtest_trials.json`・`ohlcv_5m.sqlite` は `state_dir/trading` 配下の非公開状態であり、公開 Git・配信画面へ直接出さない。
- 公開できるのは、運用上必要な件数と理由コードだけ（例：直近の `backtest_reject:G2` の発生回数、データ欠損警告）。
  損益数値や候補 spec の詳細は公開しない。
- AI プロンプトは非公開の運用入力だが、外部モデルへ渡る可能性があるため、公開範囲と同じく最小化する。

## 8. 既知の限界

- 過去の板・深さが無いため、v3 の板 VWAP と深さ不足は近似。薄い銘柄では実際より有利になりやすい。
- v4 は `close < limit` だけで判定するため、足の途中で指値を割って終値が戻った約定を取りこぼす。逆に `ask_through` を再現できない分もあるが、方向としては保守的。
- 板の順番待ちを再現しない。同値を約定させないことで一部だけ補う。
- OHLCV の欠損日を除くため、連続した市場環境ではなく完全日だけの抜粋になる。
- 資金割当と相関フィルターを再現しないため、PAPER 実績とは取引数がずれる。ゲートは再現精度ではなく、入口ルールの費用込み優位性を見るものと割り切る。
- スプレッド記録開始前は固定 20bps や過去 fills へのフォールバックが多く、薄い銘柄では実測より楽観的または悲観的に偏る。
- バックテストを通過しても、PAPER の前向き検証で負ける案はある。これはゲートの失敗ではなく、前向き検証が残る理由でもある。

## 9. テスト観点

- `ohlcv_store`：スキーマ作成、同一 `(symbol, ts_ms)` の冪等 upsert、288 本で `complete=1`、欠損・不正な高安・非連続時刻で `complete=0`、365 日超の削除。
- `frame` 再生：過去時刻を `now` に注入できる、未来の足を混ぜない、`active_bar_fraction` が過去出来高で計算される。
- v4：指値計算、`close < limit` で `limit*(1-0.0002)`、同値不成立、2 本で失効、`low < limit` が参考値扱い、強制決済に `forced_close` が付く。
- v3/売り：`max(spread/2, 5bps)` と 0.12% の符号が買いで不利・売りで不利になっている。
- ゲート：G1〜G6 の境界値、共通スロットの 1 銘柄利益集中 60%、G6 の 5 件未満、`backtest_unavailable` / `backtest_timeout` で通す、停止スイッチで落とさない。
- ブートストラップ：同じ `experiment_id` と入力で同じ seed・同じ結果、異なる experiment で同じ乱数列を使い回さない。
- facts：bps が 5 単位・率が 0.05 単位、OOS 数値と個別取引がプロンプトへ出ない、allowlist 外キーが落ちる。
- 組み込み：共通は `edge_constraint_violation` 通過後・`stage_candidate` 前、銘柄は `parse_symbol_candidates` 後・`_stage` 前にだけ呼ばれる。
- 既存テストで「ゲート無しですぐ stage される」を前提にしたものは、意味の変わるものだけ直し、削除・skip で緑にしない。

## 10. 実装単位

1. **PR1：データ基盤** — `ohlcv_store.py`、日次取得 CLI、systemd unit/timer、初回バックフィル、365 日削除、`book_top_5m` の worker 記録。ゲートなし。
2. **PR2：純粋バックテスト** — `backtest.py`、v3/v4 再現、IS/OOS 集計、ブートストラップ、スプレッド 2 倍、強制決済。まだ改善ジョブへは繋がない。
3. **PR3：オフライン突き合わせ** — 過去実験最大 20 件を読み、PAPER 実績との差分レポートをローカル/CI アーティファクトまたは非公開状態へ出す。ゲートなし。
4. **PR4：ゲート配線（既定 OFF）** — `paper_improve.py` / `paper_improve_slots.py` へ挿入、`paper_backtest_results.json` / `backtest_trials.json` 永続化、facts allowlist。既定は記録のみ。
5. **PR5：既定 ON** — 突き合わせ結果を確認した後だけ既定 ON。停止スイッチ `trading/backtest_gate.disabled` と status 警告を確認する。

## 11. 未確認事項

- bitbank/ccxt の過去 90 日分の 5 分足が、全対象銘柄で安定して 288 本/日取得できるか。銘柄によって上場日・欠損が異なる可能性がある。
- rotating sampler導入後の `book_top_5m` で、75 パーセンタイルの代用スプレッドが実スプレッドをどの程度代表できるか。
- 過去実験最大 20 件について、実験 spec・銘柄・有効期間を現在の状態ファイルだけから完全に再構成できるか。
- `paper_fills.cost_context.spread_bps` がどの程度の件数・期間に存在するか。v4 の maker fill では入口買いに v3 ほどの spread 情報が無い可能性がある。
- 1 案 120 秒の上限が、銘柄数の多い共通スロット 74 日分で十分か。実測後にボトルネックをプロファイルする。

## 12. オーナー決定事項

実装前または段階3の前に確認する。

1. G2 のしきい値を IS 費用込み平均 `+10bps` でよいか。
2. G1 の件数を共通 30 件・10 日、銘柄スロット 12 件・8 日でよいか。
3. IS 60 日 / OOS 14 日でよいか。初期のデータ不足時に IS 30 日まで短縮してよいか。
4. `backtest_unavailable` / `backtest_timeout` の候補を、現行どおりゲートを掛けずに通してよいか。厳しくする場合は新規候補を止める運用になる。
5. OOS 試行回数が 14 日で 30 回超のとき、警告だけでよいか。基準引き上げや一時停止を自動化するか。
6. 1 銘柄利益集中 60% を共通スロットの必須条件にしてよいか。
7. v3 比較用の買いを `max(spread/2, 5bps)+0.12%` 近似でよいか。実測板が無い期間の深さ不足を別途保守項として足すか。
