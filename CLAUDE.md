# CLAUDE.md

このリポジトリのエージェント向けルールは `AGENTS.md` に一本化している。作業を始める前に
`AGENTS.md` を読み、特に以下を必ず守ること:

1. 作業再開時は、非公開リポジトリ `azumag/notes`（clone は既定 `~/work/notes`、読む前に `pull --rebase`）の `handoff/<repository>/<kind>/<date>.md` を読む。このリポジトリは `<repository>`=`docich`、`<kind>` は暫定で `ops`。読めなければ未読と記録し、通常の開発を進めてよい（`AGENTS.md` §1）。
2. 区切りでは同じ `handoff/<repository>/<kind>/<date>.md` の先頭へ節を追加し、対象パスだけを commit・push する（`AGENTS.md` §2）。日付ごとのファイルなので `handoff_rotate.py` による有界化は不要（旧単一ファイル `handoff.md` 用）。notes に書けなくても通常の commit・push は止めない。公開投影の更新時は tracked `ops/runtime_context/ops_brief_source.md` を編集して `build` / `check-source` を行う（§2）。
3. 機密情報（ストリームキー・API キー・秘密鍵等）は notes の `handoff/` を含め、どのファイルにも書かない。
4. notes の `handoff/` とメモリは適宜棚卸し（整理・要約・訂正）する。
5. VM への本番反映とリポジトリへのコミット・push は同時に行う。
6. `soviet_now` の `config.sh` 既定値変更は worker 完全再起動で反映する。
7. 作業中は `codex_work_indicator.sh start/stop`（または webui 作業中バナー）で粒度細かく進捗を報告する。
8. 障害時は復旧を最優先し、原因究明・恒久対応は follow-up Issue で後追いにする。
9. ローカルでは変更に関係するテストファイルだけを実行し、フルスイートは CI に任せる（§13）。

詳細・理由は [`AGENTS.md`](./AGENTS.md) を参照。

Code Modernization の導入・小さな範囲での初回評価は
[`docs/code-modernization.md`](./docs/code-modernization.md) を参照。
