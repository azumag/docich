# 外から調べた戦略を PAPER に登録する（paper_intake）

2026-12-11 追加。docich 内蔵の AI 戦略生成は 12/7 に廃止され、新しい候補は外部エージェントが作って登録する前提になった。ただし宣言型戦略の登録口は `paper_improve_slots` の内部関数しかなく、外から安全に入れる手順がなかった。[`paper_intake.py`](../../src/docich/trading/paper_intake.py) はその登録口で、**PAPER だけ**を対象にする。LIVE には触れない。

## 使い方（VM 上、trading dir を指定）

```sh
# 形と費用ルールだけ確認（バックテストも登録もしない、ログも残さない）
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.paper_intake \
    --trading-dir run-soren-live/trading submit candidate.json --dry-run

# 本登録（バックテストに通れば銘柄別 PAPER スロットに入る）
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.paper_intake \
    --trading-dir run-soren-live/trading submit candidate.json

# 直近の登録結果と、24時間以内のバックテスト回数
PYTHONPATH=src .venv-trading/bin/python -m docich.trading.paper_intake \
    --trading-dir run-soren-live/trading status
```

結果は JSON で標準出力に出る。`status` が `accepted` なら登録済み（`staged` が `activated` ならすぐ開始、`queued` なら建玉が無くなった時点で開始）。`rejected` のときは `reason` に理由が入る。

## 候補ファイルの形（schema 1）

```json
{
  "schema": 1,
  "symbol": "XYM/JPY",
  "experiment": {
    "name": "dip-momentum",
    "thesis": "…",
    "entry_rules": [ … ],
    "exit_rules": [ … ],
    "max_pair_correlation": "0.85"
  },
  "research": {"source": "どこで見つけた考えか", "summary": "要約"}
}
```

`experiment` の中身は既存の宣言型戦略（`strategy_lab.experiment_from_mapping`）と同じ。`experiment_id` は書かない（登録口が `xym_YYMMDD` 形式で振る）。未知のキーは拒否する。

condition の `op` は `>=` / `<=` / `>` / `<` / `between`。`between` は両端を含む範囲で、`threshold` を下限、`threshold_upper` を上限として1条件に書く（例: `{"feature":"volatility_bps","lookback":12,"op":"between","threshold":20,"threshold_upper":100}`）。範囲の下限・上限を別々の条件へ分ける必要はない。

`exit_rules` で `pnl_bps` を `between` にする場合、正の範囲は利確として下限を、負の範囲は損切りとして上限を費用基準と比較する。ゼロをまたぐ損益範囲は小さな損益で決済しうるため拒否する。`hold_minutes` の `between` も下限を費用審査に使うが、上限を過ぎると発火しなくなるため、必ず発火する時間手じまいの代替にはならない。

## 登録までの関門（最初に落ちたところで止まる）

| 順 | 関門 | 落ちたときの `reason` |
| --- | --- | --- |
| 1 | 形が正しい（既知のキーだけ、ルールが読める） | `spec_invalid:…` |
| 2 | 費用ルール M2（利確 ≥100bps、損切り ≤−80bps、時間手じまい ≥60分）。時間手じまいが無ければ追加する | `edge_below_cost:…` |
| 3 | PAPER が扱う銘柄で、そのスロットに待機中の候補が無い | `symbol_not_traded` / `pending_exists` |
| 4 | バックテストは 24 時間で 10 回まで | `daily_limit` |
| 5 | 保存済み 5 分足でのオフラインバックテストが **accepted**（記録のみフラグに関係なく必須） | `backtest_rejected` など |
| 6 | 銘柄別スロットへ登録 | `stage:…` |

4 の回数制限は多重検定対策。バックテスト 1 回ごとに試行として数えられ、昇格ルール v5 の割引にも効くので、当たるまで投げ続ける使い方はできない。

## 記録

本登録（dry-run 以外）はすべて `trading/paper_intake_log.jsonl`（権限 0600）に追記する。合否、バックテスト結果、`research` の出典と要約が残る。秘密情報は書かない。

## LIVE との関係

この登録口から LIVE に直接入る道はない。PAPER で実績を積んだ候補だけが、通常の昇格ルール（[live-promotion.md](live-promotion.md)）で LIVE に進む。
