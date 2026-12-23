# handoff / ops_brief の正本と配布

運用正本は **非公開リポジトリ `azumag/notes` の `handoff/<repository>/<kind>/<date>.md`**
（2026-12-19〜。置き場所と読み書きの手順は `AGENTS.md` §1/§2）。内部運用記録を含むため
公開Gitのdocichへ追加しない。docichのcheckoutごとの複製やSorenサブモジュール・VM側への独立更新はしない。
旧単一ファイル `handoff.md` は旧正本で、新形式への内容移行は未実施。`DOCICH_HANDOFF_PATH` の絶対パス、
または `--handoff` で明示参照し、primary checkout・worktreeの位置から推測しない。
この文書で旧正本を参照するのは、`ops_brief.py` の旧artifact検証と `handoff_rotate.py` だけである。
既存のVM側handoffは自動では削除しないが、この生成・検証・配布経路では読まない。

**配信トピックの入力は handoff ではない。** 公開してよい小さな tracked
`ops/runtime_context/ops_brief_source.md` だけが投影元である。handoff は
非公開の作業ログ・引き継ぎであり、その編集がコミット対象の
`ops/runtime_context/ops_brief.json` を動かすことはない。この分離により、handoff を
有界化・アーカイブ・要約し直しても、並行PRが同じ数行で衝突しない。

## 入力からruntimeまで

1. 公開用トピックを tracked `ops/runtime_context/ops_brief_source.md` で管理する。
   先頭の `## ` 見出し3件は配信で使うため、見出しには機密情報や未確認の
   「本番反映済み」を書かない。変更は配信で触れる価値があるときだけ行う。
2. 親の `ops/vm_actions/ops_brief.py build` が日付・`Issue #123` / `docich#123` /
   `PR #899` 等の内部番号を取り除き、
   最大70文字の公開用topicとソース全体のSHA-256、生成markdownのSHA-256を
   `ops/runtime_context/ops_brief.json` に保存する。時刻・絶対パス・本文は含めない。
3. `check-source` はartifactの `source` が指すソースから再生成してJSON全体を比較する。
   既定はtracked sourceなので追加設定は不要で、checkoutに含まれるCIでも照合できる。
   旧 `handoff.md` を `source` に持つartifactは従来どおり `DOCICH_HANDOFF_PATH` /
   `--handoff` で検証する。artifactと別のソースを渡した場合は成功にしない。
4. JSONを**docichの作業ブランチだけ**でコミットしてレビューする。
   CIの `check-artifact` と `check-source` はschema・正規化・出力SHA・tracked sourceとの
   一致を検証し、回帰テストはソース変更・改変・欠落・rollbackを検証する。
5. 将来の承認済みmain統合時に、既存のowner-only `VM operations` が親コミットを
   bundleで送る。gatewayはそのコミットのJSONを検証してmarkdownを生成し、
   `/home/ubuntu/soren/prompts/ops_brief.md` にdescriptor-bound projectionで配布する。
   gitlink変更がなくても実行する。state確定失敗時は親HEAD・生成物をrollbackし、
   未知の同時変更があれば上書きせずrecovery_requiredとする。
6. stateは親SHA・handoffソースSHA・生成物のSHA/modeを記録し、以後の
   statusが改変・欠落を検出し、deployは改変内容を退避してから揃え直す。旧VM handoffの内容は一切根拠にしない。

Sorenの `games/soviet_now/prompts/ops_brief.md` tracked copyと
`tools/build_ops_brief.sh` はlegacy。親投影が有効なとき、Sorenのgitlink差分に
同ファイルが含まれていてもVMへ投影しない。毎回のSorenコミットは不要。
Sorenコードの変更は従来どおりSoren側PRと親gitlinkで扱う。

## ローカル操作

docichルートで実行する（生成・検証だけ。ネットワーク・VM操作はない）。

```bash
python3 ops/vm_actions/ops_brief.py build
python3 ops/vm_actions/ops_brief.py check-source
python3 ops/vm_actions/ops_brief.py check-artifact
```

既定のソースは tracked `ops/runtime_context/ops_brief_source.md` で、環境設定は要らない。
非公開 `handoff.md` を入力にしたい場合だけ `--source`（別名 `--handoff`）で絶対パスの
`handoff.md` を渡す。`DOCICH_HANDOFF_PATH` は `--source` が無いときの既定として使われる。
checkoutルートからの暗黙fallbackはしない。正本のコピーは作らない。
`materialize` は非公開ソースや参照設定を必要としない。
markdownのローカル照合が必要なら `materialize --output run/ops_brief.md` を使う。
共有サブモジュール内のtracked fileへ出力しない。コマンドは成功/失敗だけ表示する。

公開投影 `ops/runtime_context/ops_brief.json` を変更するときは、tracked sourceを編集して
最終commit・push直前に `build` → `check-source` を実行し、生成物をコミットする。
`check-source` は `--source` 無しでartifactの `source` を解決するため、追加設定は要らない。
旧 `handoff.md` 由来のartifactを検証する場合だけ共通正本を参照する。参照できない場合は
既存投影を維持し、未読・更新未実施をPRへ残す。ソース欠落や照合失敗を成功扱いしない。

## handoff の有界化とアーカイブ（旧単一ファイル正本）

2026-12-19〜の置き場所（`azumag/notes` の日付ごとのファイル）は日付で分かれて自然に有界なので、
この節の `rotate` は不要である。以下は旧単一ファイル正本を整理・検証する場合の手順で、
`handoff_rotate.py` とそのテストは旧正本のために残している。

非公開 `handoff.md` は更新のたびに先頭へ節が増えるだけで、放置すると際限なく育つ。
セッション開始時に全体を読むコストが見合わなくなるため、正本は **最新30節** に保つ。

```bash
python3 ops/local/handoff_rotate.py check    # 回転が必要なら exit 1（読み取りのみ）
python3 ops/local/handoff_rotate.py rotate   # あふれた節を退避（既定 --keep 30）
python3 ops/local/handoff_rotate.py verify   # 記録した節がアーカイブに残っているか
```

- ソースは `--handoff`、次に `DOCICH_HANDOFF_PATH`。絶対パスの `handoff.md` のみ。
  checkoutからの暗黙fallbackをしない（`ops_brief.py` と同じ契約）。
- あふれた節は正本の隣の `handoff-archive/YYYY-MM.md` へ **バイトそのまま** 追記する。
  アーカイブがGit管理下に入る場合は書き込みを拒否する。checkout外か、ignore済みの
  パスを `--archive-dir` で指定する。
- 追記は一時ファイル + `os.replace` で行い、アーカイブを検証してから正本を書き換える。
  書き換え直前に正本を読み直し、他エージェントの追記を検出したら何も書かずに中止する。
- 各節のSHA-256を `handoff-archive/INDEX.jsonl` に記録する。`verify` は記録した節が
  アーカイブに残っているかを再確認する。過去の節を探すときはアーカイブをgrepする。
- 運用: 引き継ぎ更新の区切りで `rotate` を一度実行し、`check` が通る状態を保つ。
  再開時は正本の先頭から読み、必要ならアーカイブを検索する。

## 共通正本への移行の境界

2026-12-19 に、正本の置き場所はオーナー指示で `azumag/notes` の
`handoff/<repository>/<kind>/<date>.md` に確定した。旧単一ファイル正本の内容は新形式へ未移行であり、
移行済みとは書かない。以下は確定前の整理で、旧正本を扱う場合に読む。

参照方法の整備と、非公開正本の移行は別の作業である。既存の承認済み共有場所・アクセス方法が
確認できない環境では、正本の参照設定・移行は未完了と記録する。作業用workspace内の共有ディレクトリを
全環境で永続共有される正本とみなさない。新しい共有権限・資格情報を設定したり、公開Git/Issueへ
私的運用記録を移したりせず、承認済みの共通参照を利用する。参照が未設定でも通常の開発を止めない。

ローカルファイルの変更だけではGitHub Actionsは起動しない。公開用JSONの親PRを
統合した時点で既存push deployが起動する。非公開handoffの自動アップロード、
GitHub上の自動コミット、常駐watcherは導入しない（これはops_brief配布経路の話で、
エージェントが区切りで `azumag/notes` へ節を書く手順は `AGENTS.md` §2）。

## 初回移行と検証の境界

- `gateway.py` はVM上のroot-owned installed copyで動く。通常のコード配備だけでは
  更新されない。installed gateway対象ファイルを変えるPRには `gateway-install-required` ラベルを付け、
  意図しない巻き込みは差分を戻す。互換判定はSHA完全一致ではなく `GATEWAY_CONTRACT_VERSION` /
  `MIN_GATEWAY_CONTRACT_VERSION` で行い、要求バージョンを上げるのは新しい特権プリミティブや
  破壊的なforced-command/schema変更のときだけに限る。deploy/rebaseline対象commitはbundle staged前は
  production objectへ存在しないことがあるため、これらの回復primitiveだけはcheckout比較を遅延し、
  staged直後・live mutation前に完全な契約検証を行う。承認済みownerの導入手順で
  **gateway.py、ops_brief.py、projection_io.pyをセット**でinstallする必要がある。
  本変更の実装作業ではinstall/VM操作を行っていない。
- tracked source対応は2段階で導入する。旧gatewayは旧artifactしか `validate` できないため、
  配備順序を守る。
  1. **互換導入**: `ops_brief.py` がtracked source identityも受け付け、
     `ops_brief.CAPABILITY_TRACKED_SOURCE`（`parent_ops_brief_tracked_source_v1`）を
     広告する。artifactは旧 `handoff.md` のままで挙動は変わらない。
  2. **切替**: artifactの `source` をtracked sourceへ切り替え、workflowが配布前に
     新capabilityを必須確認する。ownerが手順1のgatewayを導入していない場合、
     deployはupload前に拒否され、中途半端な投影は作られない。
- schema 1 の `output_sha256` は見出しを含むバイト列の契約です。tracked source への切替でも既存の見出しを維持します。見出し中の `handoff.md` は互換表記で、実際の入力は artifact の `source` と `source_sha256` で検証します。見出し変更は別schemaの移行として扱い、既存gatewayのcapabilityだけで互換と判断しません。
- workflowは配布前にstatusの `capabilities` に `parent_ops_brief_v1`、
  `parent_ops_brief_tracked_source_v1`、`projection_no_clobber_v1` があることを
  必須確認する。古いgatewayが生成物を無視してdeploy成功を返すケースを防ぐ。
- 初回はVM生成物が旧gitlinkのtracked blobとバイト/mode一致する場合だけ移行する。
  古い別版・手動編集・未知の差分はfail-closed。原因を調べて既存のreviewed recovery
  契約で解消し、無条件copy/resetやbootstrap/rebaselineで成功に見せない。
- 親投影開始後にJSONを削除して旧submodule版へ戻すdeployも拒否する。
- status/diagnosticsの `ops_brief_projection.status` は
  `matched` / `drift` / `unmanaged` / `unknown` のみ。本文・パス・ソースhashを公開しない。
  `drift` と `unknown` はdiagnostics全体を少なくともwarnにする。
  mapping欠落時はcollectorを動かさず、`collection.status=unavailable` を併記する。
  `unmanaged` は親投影未移行であり、生成物同期成功ではない。
- 日付タイトル更新 `update_stream_title_day.sh`、ゲーム切替タイトル更新
  `update_stream_game.sh`、コメント返しは従来の `prompts/ops_brief.md` を読む。
  箇条書き形式を維持するためconsumer変更やworker再起動は不要。
  配布はタイトルAPIを即時発火しない。次の通常更新での実タイトル反映は別のE2E確認。

## 同時更新と保全

- planningでprojection rootと既存の親ディレクトリを `O_DIRECTORY|O_NOFOLLOW` で
  開き、apply/verify/rollback終了までfdを保持する。以後の作成・rename・公開は
  `dir_fd` 相対で行う。パスのsymlink差し替えを辿らず、名前と保持fdのidentityが
  変わったらfail-closed。新規ディレクトリも同じrootから一段ずつ開く。
- POSIXの `rename` は内容比較付きの置換ではない。従来の検証→`os.replace` を
  廃止し、旧inodeを同じ親のmode 0700の `.vmops-projection-*` 内の `before` へ
  退避してから検証する。競合内容・mode変更・削除を検出したら新内容を公開しない。
- 新内容と復元は、宛先が存在すれば失敗する `linkat` 相当の `os.link(dir_fd=...)`
  で公開する。競合して作られたファイルを置換しない。削除も旧inodeの退避で行い、
  live pathの無条件unlinkは行わない。失敗時は空いている名前にだけ退避inodeを戻す。
- 退避と公開の間には短時間の名前欠落がある。既存ファイルを切れ目なく置換する保証と、
  非協調writerの同時更新を無条件に上書きしない保証はPOSIX renameだけでは両立しない。
  本経路では後者を優先する。consumerの既存の欠落時fallbackは維持する。
- `before` / `after` / `record.json` は成功・失敗とも自動削除しない。旧fdを保持した
  writerの遅延書き込みも退避inodeに残る。commit前後の検証で観測した競合は失敗にし、
  安全にrollbackできなければ `recovery_required`。処理終了後のwriter活動を未来まで
  検知する保証はなく、退避を保持することで内容の消失を防ぐ。
- 同時変更で元の名前へ復元できなければ、liveの競合ファイルと退避の両方を保全する。
  backupの位置・旧新hashはprivateな `record.json` に記録し、Actionsへ出さない。
  保全ファイルは容量を使う。既存fdのwriter終了と復旧不要をownerが確認するまで
  自動GCしない。変更不要のファイルでは退避を作らない。

APIの根拠: [linkatのno-clobber契約](https://man7.org/linux/man-pages/man2/link.2.html)、
[openatとO_NOFOLLOW](https://man7.org/linux/man-pages/man2/open.2.html)。

## この実装の引き継ぎ

PR #902の独立レビュー修正は既存 `codex/handoff-single-source` の作業ツリーで実施。
本番VM、共有main、Sorenのgitlinkと既存ユーザー差分は変更しない。共有handoffを
更新する権限を広げず、この文書に設計と導入残件を残す。修正差分のコミットとpush、
artifactの最終再生成・コミットは親担当が行う。今回のレビュー修正ではバナー/音声、
main統合、gateway install、配布、実タイトル確認は未実施。
この設計変更を本番反映済みと記載するものではない。

ローカル検証（2026-09-22、macOS / Python 3.14）:

- focused: `python3 -m unittest ops.vm_actions.tests.test_projection_io
  ops.vm_actions.tests.test_ops_brief ops.vm_actions.tests.test_deploy_state_transaction
  ops.vm_actions.tests.test_stage_repair ops.vm_actions.tests.test_pending_repairs
  ops.vm_actions.tests.test_diagnostics -q`: 82件成功。
- `python3 -m unittest ops.vm_actions.tests.test_ops_brief.BriefGenerationTests -q`:
  日本語に隣接する `PR #899等` の除去を含め、最終修正後の7件成功。
- `python3 -m unittest discover -s ops/vm_actions/tests -q`: 617件中613成功、
  3失敗、1skip。失敗は変更前と同一のMoomoo preflight 2件（GNU `stat -c`）と
  radio restart 1件（Linux `/proc` 必須）。対象の既存コード・テストに差分なし。
- この実装時点のsource照合結果を最新性の保証に使わない。現行の直前照合対象は上記の公開投影更新作業に限る。
- `check-artifact`、Python構文確認、installerの `bash -n`、`git diff --check` は
  レビュー修正時のローカル実行で成功。artifactの対private source鮮度を保証しない。
- PR #902の独立レビュー指摘に対応したが、修正後の独立再レビュー・GitHub CIは
  親担当へ引き継ぐ。Linuxでの全体CIと、将来の承認済みgateway導入・VM projection・
  実タイトル確認は別の確認段階とする。

## tracked source 切替の引き継ぎ（未完了）

`ops/runtime_context/ops_brief_source.md` を投影元に切り替え、handoff の有界化ツールを
追加した作業の現状。実装は docich の作業ブランチ上で、**main統合・gateway install・
VM配布・実タイトル確認は未実施**。

- 配備順序は上記「初回移行と検証の境界」の2段階。ownerが手順1のgateway
  （`ops/vm_actions/install_vm_gateway.sh`）を導入するまで、手順2のartifact切替を
  mainへ統合しない。統合しても新capability不足でdeployはupload前に拒否される。
- 旧 `handoff.md` を `source` に持つartifactの検証経路は残してある。共通正本の
  参照が未設定の環境では、tracked sourceの `check-source` だけを実行する。
- 有界化は非公開正本のみを対象とし、公開Gitの内容は変えない。アーカイブは
  checkout外の非公開領域へ置く。
