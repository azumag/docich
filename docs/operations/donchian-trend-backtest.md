# 日足ドンチャン・トレンドのバックテスト（研究用、読み取りのみ）

2026-12-15 追加。12/15の戦略リサーチで挙がった「日足のドンチャン・ブレイクアウトを複数の期間で組み合わせ、ボラティリティで建玉を決める」案を、bitbank の日足で費用込みで確かめるスクリプト [`donchian_trend_backtest.py`](../../src/docich/trading/donchian_trend_backtest.py)。PAPER・LIVE の設定や売買コードには触れず、docich の state にも何も書かない。日足は bitbank の公開API（`https://public.bitbank.cc/<pair>/candlestick/1day/<年>`）から取り、メモリ上か、`--cache` で指定した JSON にだけ置く。

出典: Zarattini, Pagani, Barbon "Catching Crypto Trends"（Swiss Finance Institute Research Paper 25-80, 2025、査読前のワーキングペーパー。論文の数字はここでは検証していない）。現物・買いのみに簡略化している。

## 実行（VM、リポジトリ直下、public.bitbank.cc へ HTTPS が出られること）

```sh
# 初回は全JPY現物ペアの日足を取得（数分）。--cache で2回目以降は取得を省く
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.donchian_trend_backtest \
    --cache ~/donchian_daily.json
# BTC/ETH だけ、JSON で
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.donchian_trend_backtest \
    --symbols BTC/JPY ETH/JPY --cache ~/donchian_daily_btc_eth.json --json
```

日足が1本も取れないと終了コード 2。年ごとの取得失敗は標準エラーに件数を出し、取れた分で計算する。

## 何を見ているか

- 期間 n（5・10・20・30・60・90・150・250・360日）ごとに、終値が直近 n 日の最高終値になったら買い。保有中は「直近 n 日の最高終値と最安終値の中間」を下げないトレーリングストップにし、終値がそれを割ったら手じまい。
- 銘柄の建玉 = 9 期間のうち買い中の割合 × 25% ÷ 直近90日の年率ボラ（1倍まで）。全銘柄の合計が100%を超えたら比例して縮める（現物なのでレバレッジ・空売りなし）。毎日終値で組み直し、次の終値まで持つ（先読みなし）。
- 対象: 最初の足から365日以上、90日分のリターン、直近30日の売買代金（終値×出来高）の中央値が1,000万円以上（`--min-value-jpy`）。どれも当日までのデータだけで判定。
- 費用は組み直しのたびに片道ずつ: `gross`（なし）、`taker`（買い・売りとも0.12% = 往復0.24%）、`maker_buy`（買い −0.02%・売り 0.12% = 往復0.10%）。
- 期間は最初に固定し選び直さない。`--split`（既定 2023-01-01）で一度だけ検証前（in_sample）と検証後（out_of_sample）に分ける。
- 出力: `btc_eth`（BTC/ETHのみ）と `all`（取得した全銘柄）、比較用に BTC 持ちっぱなし。区間ごとに年率リターン（CAGR）、年率ボラ、シャープ（日次平均÷標準偏差×√365、無リスク金利なし）、最大ドローダウン、年間回転（建玉変化の絶対値の合計）、平均建玉。

## 読み方

見るのは `out_of_sample` の `taker` の行。BTC 持ちっぱなしより最大ドローダウンが浅く、シャープが上で、費用後も年率プラスなら次の段階（自由戦略の層で PAPER）を検討する価値がある。`all` は銘柄数が多いとほぼ常に満額建てになり、実際のアルトは値動きが強く連動するので、見かけほど分散は効かない。良い結果でも LIVE に直接使う根拠にはしない。今の宣言型ルールは5分足で最長2時間しか見られないので、日足のトレンドを使うなら自由戦略（Python）の層になる。
