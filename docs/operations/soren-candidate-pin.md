# Soren candidate experiment pin automation

`Soren candidate pin automation` workflow は、`azumag/soviet_now` protected main に入った実験登録を docich の `games/soviet_now` gitlink pin PR へ変換するだけの配線である。VM には接続せず、main へ直接 push せず、GitHub Actions 側で自動マージもしない。

## 許可範囲

自動 pin PR が作られるのは、現在の docich pin から upstream main までの差分が次だけの場合である。

- `candidates/*.py`（実行ビット付きでも通常ファイルだけ）
- `experiments/*.json`

`core/`、`strategy/`、`tools/`、`tests/`、docs、workflow など runtime 配線を含む差分は fail-closed で `blocked` になる。初回の scanner/runtime bootstrap を含む pin 更新は、この自動経路ではなく通常のレビュー済み pin PR で行う。

## 検証

workflow は次を満たした場合だけ固定ブランチ `automation/soren-candidate-pin` を更新する。

- upstream `refs/heads/main` の SHA を `ls-remote` で固定する
- 現在 pin が新 head の ancestor である forward-only 関係を確認する
- diff path と file mode が allowlist に一致する
- symlink、gitlink、rename/type change を拒否する
- exact head を checkout し、upstream `tools/ab_repo_queue.py` の scanner/semantic lint が automation manifest を受理する
- gitlink 1行だけの commit を作る

scanner は upstream の実装を使うが、candidate Python を実行しない。候補は compile/AST 検査に留まり、実際の戦略実行は従来どおり production VM の game-boundary AB gate だけが行う。

## merge/deploy 境界

この workflow は PR 作成までであり、merge は行わない。machine-generated pin PR は、branch、title、non-draft、base `main`、CI成功、diff が gitlink 1件だけであることを再検証したうえで、既存の Devin 経路だけが squash merge する。merge actor は `devin-ai-integration[bot]` なので、既存 `vm-operations` の owner/Devin 境界を広げる必要はない。

`github-actions[bot]` の merge を deploy trusted actor へ追加しない。Actions 側 auto-merge も使わない。

## blocked の意味

schedule log に `blocked: non_allowlisted_path:...` が出た場合、upstream main に runtime 変更が入っている。その後の candidate-only 変更も、先に runtime 変更を通常レビューで pin しない限り自動反映されない。これは安全性上の意図した停止である。
