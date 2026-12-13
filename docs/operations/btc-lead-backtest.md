# BTC先行シグナルのバックテスト（研究用、読み取りのみ）

2026-12-13 追加。12/13の戦略リサーチで挙がった「BTCが直前に上げたときだけアルトを買う」案を、保存済みの5分足で費用込みで確かめるスクリプト [`btc_lead_backtest.py`](../../src/docich/trading/btc_lead_backtest.py)。PAPER・LIVE の設定や売買コードには触れない。OHLCV ストアは `mode=ro` で開き、何も書かない。

## 実行（VM、リポジトリ直下）

```sh
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.btc_lead_backtest --state-dir run-soren-live
# 期間や銘柄を変える場合
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.btc_lead_backtest --state-dir run-soren-live \
    --since 2026-12-05 --symbols XYM/JPY OAS/JPY --json
```

BTC/JPY の足がストアに無いと `has no stored bars` で終了コード 1（BTC は PAPER の対象銘柄でないと取り込まれない）。

## 何を見ているか

- 足 `t` の終値で、BTC の直近 L 分（15・30）のリターンが閾値（0・20・50bps）を超えたら、アルトを `t+1` の始値で買い、H 分後（30・60）の終値で売ったことにする。先読みなし、同じアルトの取引は重ならない、欠けた足を含む窓は使わない。
- `net` は往復手数料 24bps（テイカー 0.12%×2）を引いた平均、`net+spr` はさらに保存済みスプレッドの中央値を引いた値、`base` は条件なしの同じ保有期間の平均（`gross - base` が BTC フィルタの上乗せ分）。
- 12 通りを同時に試すので、`beats_cost` はプールした `net > 0`、t ≥ 3、30 回以上をすべて満たしたときだけ YES。

## 読み方

YES が出ても、すぐ LIVE に使う根拠にはしない。宣言型ルールは自分の銘柄の値動きしか見られないので、使うなら自由戦略の層で PAPER から試す。
