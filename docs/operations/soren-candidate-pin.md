# Soren candidate experiment pin automation

Soren の実験登録は、狭い Devin Automation が `azumag/soviet_now` protected main から docich の `games/soviet_now` gitlink pin PR へ変換する。GitHub Actions から pin PR を作成しない。これは、`GITHUB_TOKEN` 由来の push/PR では通常の pull_request CI が始まらず、必須 `ci-required` を安全に満たせないためである。

## 許可範囲

自動 pin PR が作られるのは、現在の docich pin から upstream main までの差分が次だけの場合である。

- `candidates/*.py`（実行ビット付きでも通常ファイルだけ）
- `experiments/*.json`

`core/`、`strategy/`、`tools/`、`tests/`、docs、workflow など runtime 配線を含む差分は fail-closed で停止する。初回の scanner/runtime bootstrap を含む pin 更新は、この自動経路ではなく通常のレビュー済み pin PR で行う。

## 検証

repo 側の正本は `.github/scripts/soren_candidate_pin.py` である。Automation session は次を満たした場合だけ固定ブランチ `automation/soren-candidate-pin` を更新する。

- upstream `refs/heads/main` の SHA を `ls-remote` で固定する
- 現在 pin が新 head の ancestor である forward-only 関係を確認する
- diff path と file mode が allowlist に一致する
- symlink、gitlink、rename/type change を拒否する
- exact head を checkout し、upstream `tools/ab_repo_queue.py` の scanner/semantic lint が automation manifest を受理する
- gitlink 1行だけの commit を作る

scanner は upstream の実装を使うが、candidate Python を実行しない。候補は compile/AST 検査に留まり、実際の戦略実行は従来どおり production VM の game-boundary AB gate だけが行う。

## merge 境界

`.github/scripts/soren_candidate_pin_merge_preflight.py` は read-only poll である。共有 egress IP の unauthenticated REST rate limit に依存しないよう Git transport だけを使い、upstream/pin/固定branchの有無と shallow diff path を見る。次のどちらかがあるときだけ Automation session を起こす。

- upstream diff path が shallow には candidate/experiment only で、pin PR作成が必要そうである
- pin が upstream より古い間に固定branchが存在し、merge/update/cleanup のいずれかが必要そうである

preflight は mergeability、PR shape、CI、review state を判定しない。session は preflight の結果を信用せず、branch、title、`devin-ai-integration[bot]` author、non-draft、base `main`、diff が gitlink 1件だけ、upstream diff allowlist、file mode、CI成功、reviewer の blocking状態なしを再検証する。条件を1つでも満たさなければ merge しない。merge actor は `devin-ai-integration[bot]` なので、既存 `vm-operations` の owner/Devin 境界を広げる必要はない。

`github-actions[bot]` の merge を deploy trusted actor へ追加しない。GitHub Actions 側 auto-merge も使わない。

## blocked の意味

preflight log に `upstream_diff_not_candidate_only` が出た場合、upstream main に runtime 変更が入っている。その後の candidate-only 変更も、先に runtime 変更を通常レビューで pin しない限り自動反映されない。これは安全性上の意図した停止である。
