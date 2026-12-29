# Owner-only VM operations via GitHub Actions

`docich` を VM / 配信運用の唯一の control plane とする GitHub Actions 構成です。
main の本番反映、branch/commit の preview 反映、状態確認、owner command 実行、初回 baseline 登録を扱います。

## Repository boundary

- VM credential、Environment `vm-operations`、SSH gateway、production/preview workflow は **docich だけ**が所有します。
- `soviet_now` 側には VM 用 Environment / Secrets / workflow を置きません。`soviet_now` はゲーム・AI・ロジックの source repository として独立させます。
- 本番で使う `soviet_now` の版は、docich の `games/soviet_now` gitlink が固定します。`soviet_now` main の更新だけでは VM は変わりません。
- 運用handoffはdocichルートの非公開ローカル正本だけ。公開用の `ops/runtime_context/ops_brief.json` はdocichで追跡し、gatewayが同一deploy transaction内でruntime `prompts/ops_brief.md` を生成します。gitlink変更やSorenコミットは不要です。ソース照合・初回gateway導入・stale検出は [ops-brief.md](../../docs/operations/ops-brief.md) を参照してください。
- docich production deploy は親 commit を更新した後、allowlist 済み submodule を親 gitlink の commit へ同期します。現在の allowlist は `games/soviet_now` と `games/hanjuku-sfc-speedrun` です。
- 配信中の `/home/ubuntu/soren` への反映も **docich gatewayだけ**が担当します。Sorenコードは `games/soviet_now` の旧gitlink→新gitlinkで変更されたtracked fileを投影します。親管理の `prompts/ops_brief.md` は親生成物から別途投影します。変更対象のlive fileが既知の旧内容と一致しなければ上書きせず停止します。
- submodule URL、HEAD、tracked working tree、投影対象live file が期待値と違う場合は fail-closed します。

## Security boundary

- `.github/workflows/vm-operations.yml` は owner (`azumag`, actor ID `9018513`) と再実行者、`refs/heads/main`、protected ref を検証します。
- VM credential は GitHub Environment `vm-operations` にだけ置き、deployment branch/tag policy は main branch だけにします。
- main は branch protection/ruleset で保護し、VM workflow/control-plane の変更を owner review 対象にします。
- SSH host key は `VM_SSH_KNOWN_HOSTS` に固定し、workflow 内で `ssh-keyscan` はしません。
- Actions 専用秘密鍵は VM の forced command に固定し、通常 shell、PTY、port/agent/X11 forwarding を許しません。
- candidate branch のコードを trusted control job で import/source/test しません。candidate は Actions 上で実行せず、full-history Git bundle としてVMへ渡します。
- preview command は `bubblewrap` で network と production filesystem から分離した一時コピー上で実行します。
- production command の stdout/stderr は Actions log に返さず、VM private logへ mode 0600 で保存します。command input に token/password を直接書かないでください。staged storage maintenance は固定 enum evidence を bounded file に書き、read-only diagnostics collector が同じ closed vocabulary を再検証して公開します。workflow はさらに固定 grammar・最大32行・run id/attempt一致・960秒以内の鮮度で再検証し、`stage=<fixed> result=<ok|failed> reason=<fixed>` だけを step summary へ投影します。root-owned installed gateway が `output_enums` 対応へ更新済みなら exec response の同字段も併用しますが、通常 deploy だけでは installed copy は切り替わりません。path・生のコマンド出力・秘密情報は返しません。

## Owner-only PAPER issue command bridge（ChatGPT connector）

`.github/workflows/paper-corner-operator.yml` は `workflow_dispatch` に加えて、owner が作成した command Issue **#293** の body 編集（`issues: edited`）でも起動できます。GitHub connector が `workflow_dispatch` を直接叩けない場合に、Issue 編集を固定操作の入口にするための経路です。

### Command schema（完全一致）

body は次の3キーだけを持つ1個の JSON object です。余分なキーは拒否されます。

```json
{"operation":"start","confirm":"production","nonce":"20261018-example"}
```

- `operation`: `start` または `reload-worker` のみ。
- `confirm`: 完全一致で `production`。
- `nonce`: `[A-Za-z0-9._:-]{1,64}`。監査・相関用で、現在 replay の一意性検査はありません。
- `duration_minutes` は廃止済みで、`start` / `reload-worker` のどちらでも受け付けません。
- body は JSON として解析され、shell へは渡されません。token / password / 任意 command を書かないでください。

### 実行の性質と安全境界

- owner login + immutable actor ID `9018513`、`github.triggering_actor == azumag`、protected `main`、main 上の workflow copy、Issue #293、Issue 作者が owner であることを検証します。
- 操作前に production が配備済み reviewed baseline にあることを要求します（`status=configured`、かつ production HEAD が現在の protected main の SHA と完全一致、またはその reviewed ancestor。docich#2681 の `ops/vm_actions/check_operator_parity.py` が main 履歴との ancestor 証明を検証します。証明は public repository の anonymous git fetch と 50 commit の深さ上限に依存し、範囲外・fetch 失敗は fail-closed で deploy 要求になります）。
- **body の編集が実行トリガーです。** 編集後に別の確認ダイアログはありません。編集＝本番操作要求として扱ってください。
- `issues: edited` は Issue が closed でも配送され得ます。現在の workflow と authorizer は Issue が `open` のときだけ許可し、closed #293 の編集は skip / fail-closed します。bridge を使うときは #293 を再オープンしてください。
- VM 側は reviewed な固定 launcher のみを実行し、stdout/stderr は VM private log に留めます。

### body を安全に更新する手順

編集が本番実行になるため、次のいずれかを使います。通常は A を推奨します。

**A. workflow を一時停止して編集する（推奨）**

1. owner が workflow を無効化する:
   `gh workflow disable paper-corner-operator.yml --repo azumag/docich`
2. #293 の body を新しい JSON に更新する（`duration_minutes` を入れない）。
3. body が上記 schema と完全一致することを確認する。
4. workflow を有効化する:
   `gh workflow enable paper-corner-operator.yml --repo azumag/docich`
5. 有効化だけでは実行されません。実行するときは、準備ができた時点で nonce を変えるなど body をもう一度編集します。その `edited` がトリガーです。

**B. no-op の `validate` operation を追加する（将来の選択肢）**

- authorization と production SHA 一致だけを確認し、VM を変更しない `validate` operation を追加できれば、body を安全に試験できます。**本改訂では未実装**です。`validate` を allowlist / workflow に追加する reviewed PR が入るまで、この operation は使えません。

**C. bridge を新しい Issue に移行する**

- 新しい owner 作成 Issue を用意し、`ops/vm_actions/authorize_paper_corner.py` の `COMMAND_ISSUE` と `.github/workflows/paper-corner-operator.yml` の issue number guard を更新し、回帰テストを追加して main へ merge します。移行までは #293 だけが受け付けられます。

### #293 の現在の状態

#293 は 2026-10-17 に実装完了として close 済みです。body には旧 schema の `duration_minutes` が残っているため、そのまま編集すると authorization で fail-closed します。closed のままの編集は新しい guard で skip されます。bridge を使う場合は、#293 を再オープンし、上の A の手順で body を更新してください。closed 中に操作が必要な場合は、#293 を再オープンせず owner の `workflow_dispatch` を使ってください。

## Production deployment

`/home/ubuntu/docich` は既存 Git worktree を維持します。production payload は tar 上書きではなく Git bundle です。

初回 `bootstrap` では現在 HEAD と tracked clean state（owned submoduleを含む）を baseline にします。その後の deploy は、現在 HEAD と owned submodule の HEAD が前回記録と一致するか、レビュー済みの前進であるときだけ verified SHA へ進めます。未コミットの tracked 変更は退避してから進めます。

親 commit の `games/soviet_now` gitlinkが変わった場合、docich gateway がその固定commitへ submodule を更新し、旧commit→新commitで差分になったregular tracked fileだけを `/home/ubuntu/soren` へ原子的に投影します。無関係なruntime fileや、source側で変更されていない `strategy.py` 等は触りません。source側で変更されたpathがlive側で旧commitまたは新commitのどちらにも一致しない場合はdriftとみなし、live側の内容を退避してから新commitの内容へ揃えます（下記「driftの退避と収束」）。live側が新commitのbytes+modeと完全一致しているpathはowner-only bounded repair等で先行反映済みのreviewed postimageとして再書込みせず採用します。以下のattestationは、deploy自体が別の理由で失敗したときに走る pre-synced reconcile だけに関係します。reviewed commit が squash merge で main 履歴から落ち、旧gitlink→新gitlink の reachable history に現れない場合に限り、`ops/vm_actions/reviewed_lineage_attestations.json` へその old/new gitlink pair と同path blob の sha256+mode を明示登録できます。push-triggered reconcile は登録済みblobだけを渡し、liveのbytesとmodeが完全一致したときに限り旧baselineへ収束させます。未登録のbytesは一般許可しません。複数fileの途中失敗時は、それまでの投影とdocich親HEADを旧状態へ戻します。

driftの退避と収束（2026-12-24 owner 決定: driftでdeployを止めない）: deploy は、live投影先のdrift（内容・mode・欠落）、ops briefのdrift、本番checkoutとowned submoduleの未コミットのtracked変更を見つけても止まりません。上書き前の内容を `~/.local/state/github-vm-ops/drift-preserved/<id>/`（`manifest.json` と連番の `.bin`、0600、成功deploy時に新しい50件だけ残す）へ保存し、レビュー済みcommitの内容へ揃えます。deploy出力の `drift_preserved` に件数とpathが出て、Actionsにwarningが付きます。戻す必要がある内容は、退避ファイルを元にPRを作ります。退避に失敗したときは何も書かずに拒否します。引き続き拒否するのは、未レビューcommitがHEADにある、owned submoduleのHEADが違う、symlinkや通常ファイル以外、投影中の同時書込み、pending repairのdriftです。bootstrap / rebaseline は従来どおりdriftを拒否します。

A/B 実験とデプロイの分離（2026-12-20 owner 決定）: かつて gateway は A/B 実行中に Soren ゲーム本体・戦略・評価系パスの投影を保留し、非依存パスだけを部分投影していました（#4412 / docich#6588）。この deploy hold は撤廃され、**A/B 実験の有無にかかわらず deploy は常に gitlink 差分の全範囲を投影します**。実験世代の分離は soviet_now 側の責務になり、`strategy/ab_integrity.sh` が戦略コア（policy bundle）の drift を検出して実験を retire / rebase で仕切り直します（soviet_now #1084）。配信系とゲームコアを PR 単位で分ける運用ルールは、実験のリセットを避ける意味ではなくなりましたが、レビューしやすさのため引き続き推奨です。

互換性: 部分投影時代の state（`projection_base` / `projection_deferred` / `projection_advanced`）を残した VM でも、新版 gateway は台帳を読んで正しく収束し、最初の成功 deploy でそれらのキーを消します。ただし台帳を読まない version-1 gateway へは戻せないため、`GATEWAY_CONTRACT_VERSION` / `MIN_GATEWAY_CONTRACT_VERSION` を 2 に上げて管理者経路の再導入を必須にしています。state は手で編集しません。gateway の反映には `install_vm_gateway.sh` による手動導入が必要で、main への merge だけでは有効になりません。

これにより `soviet_now` 自身はVM資格情報や配信運用を知る必要がなく、`soviet_now main` の更新だけでは本番は変わりません。docichのgitlink bumpをレビューしてmainへ入れた時だけlive Sorenへの投影対象になります。

### Production checkout の Git remote / ad-hoc reset 禁止

`/home/ubuntu/docich` は canonical control plane だけが更新する対象で、**fetchable な Git remote（`origin` 等）を持ちません**。deploy は uploaded bundle を `git fetch <bundle>`、pre-synced reconcile は production root から reviewed URL を明示 fetch するだけで、`git fetch origin` / `git reset --hard origin/main` のような ad-hoc な remote 同期は使いません。

2026-09-15、production checkout が手動 `git reset --hard origin/main` で out-of-band に進み、recorded baseline と乖離して canonical deploy が `tracked_vm_drift` / baseline 不一致で失敗する事象がありました（Issue #412）。復旧は owner-only `rebaseline`（tracked-clean かつ HEAD が requested commit の ancestor のときだけ現在 HEAD を baseline に採用）→ canonical `deploy` のみを使います。

- production checkout へ remote を追加して `git pull` / `git reset --hard origin/main` をしない。更新は docich main への merge → `VM operations` deploy のみ。
- `/home/ubuntu/docich` 上で `gh pr merge`、branch switch、開発・merge 作業をしない。**commit / branch の作成を含む一切の Git 作業を production checkout で行わない。** VM 上での開発・検証・使い捨てブランチは `/home/ubuntu/worktrees/` 配下の worktree で行う。PR merge は checkout を変えない GitHub API/UI または別 worktree から行い、merge 後に必要なら承認手順で production checkout を `main` へ正規化する。
- 2026-11-30（docich#6010、#6003 と同根で同日2度目）: production checkout 上の直接ブランチ作業で HEAD が pre-squash commit に置き去りとなり、squash merge で main 履歴から到達不能になって deploy の全経路が fail-closed になった。再発防止として `VM operations` の bundle 作成 step に runner-side preflight を追加し、status が返す live HEAD が要求 SHA の祖先でない場合は bundle 作成前に中断する（docich#6014）。
- out-of-band な HEAD/baseline 移動は hourly `vm-storage-monitor` の `[VM deploy] production baseline alert` が検知する。`git_clean(root)==false` は `[VM deploy] tracked drift alert` が検知する。
- 監査は `/home/ubuntu/docich` の `git reflog` を read-only で確認する。

ゲスト OS 自体が無応答（SSH banner exchange タイムアウト + WebUI 無応答）のときは、この
gateway を含む全 operation が使えない。復旧は
`docs/operations/vm-guest-unresponsive-recovery.md` の帯域外通常再起動だけを使う
（オーナー明示承認が前提。自動再起動・権限新設はしない）。

### turn-based 戦略を人手の PR で上書き反映する手順

turn-based の `strategy.py` / `strategy_helpers/` / `best_score.txt` などは改善ループ（`eloop_improve.sh` → `strategy/persist.sh`）が**実機で書き**、管理 clone `/home/ubuntu/soren-persist` 経由で **専用 candidate branch `runtime/eloop-improve` を更新し、`soviet_now main` への PR を作成**します（**main へは直接 push しません**）。採用戦略は PR + CI + review を通ったものだけが main に入ります。

> 2026-09-15、runtime が `origin/main` へ直接 push した採用戦略（`636d12e`）が reviewed main の `merge_opportunity_alternatives` まで削除し `Merge opportunity regression` を failure にしたため、main 直 push を廃止して上記の PR gate に変更しました（soviet_now #343）。`soviet_now` 側 main の ruleset / branch protection を active に戻すのは別の防御層として必要です。

`/home/ubuntu/soren` は投影先で、投影は live が **旧 gitlink と一致**するときだけ新内容で上書きし、**第三状態では fail-closed（`projection drift`）**で拒否します。runtime candidate PR を merge した場合はその内容が live と一致するため投影は採用します。一方、**live と異なる戦略を人手で上書き**したい場合は次の順で行います。

前提（これが崩れると fail-closed になる）: 上書きを反映する時点で **live == docich の現 gitlink（= 投影の old）** であること。

1. **改善を止めて live を固定する**
   - webui「予想・改善ワーカーの停止 / 開始」で `improve_daemon` を停止（`/home/ubuntu/soren/tmp/state/improve_daemon.paused` マーカー）。`soren_loop.sh` はこのマーカー中は改善を起動しません。
2. **gitlink を live に同期させる（必要なときだけ）**
   - docich の gitlink が `soviet_now main` より遅れている場合は、まず **現 main へ bump する PR** を作って deploy（live == new の採用で `status=configured`）。これで docich の gitlink == live になります。
   - 同期確認: `/home/ubuntu/soren-persist` で `git fetch origin main && diff <(git show origin/main:strategy.py) /home/ubuntu/soren/strategy.py` が空。
3. **上書き PR を作る**
   - `soviet_now` の **現在の main から** branch を切り、対象ファイルを編集して PR。runtime の candidate branch `runtime/eloop-improve` と食い違う場合は GitHub が `CONFLICTING` を出すので、rebase して必ず明示的に解消する（無視してマージしない）。
4. **反映する**
   - 上書き PR を `soviet_now main` へ merge → docich の `games/soviet_now` gitlink bump PR → merge → `VM operations` deploy。投影は live==old を確認して新内容で live を上書きします。
5. **改善を再開する**
   - マーカーを削除（webui start）。以降の改善は上書き後の戦略を起点にします。

注意:
- 改善を止めずに bump すると live が既に先へ進んでおり、`projection drift` で deploy が**拒否**されます（安全側の失敗で live は壊れません）。その場合は無理に進めず、1〜2 に戻って同期してから行います。
- runtime の永続化は candidate branch `runtime/eloop-improve` を `--force-with-lease` で更新するだけで、`main` への push は行いません（main に入るのは review/merge されたものだけ）。
- `ops/vm_actions/stage_repair.py`（bounded repair）の `ALLOWED_FILES` は overlay/audio 限定で **`strategy.py` は対象外**です。strategy を repair で扱うには reviewed control plane の変更（`ALLOWED_FILES` 追加＋`repair_policies` 登録＋root での再install）が必要です。
- 手動 `git reset` / `git fetch origin` で live を書き換えない（out-of-band 操作は禁止。#412 / 上記「ad-hoc reset 禁止」）。

## One-time setup

1. docich の main protection/ruleset を設定します。
2. docich に Environment `vm-operations` を作り、deployment branch を main のみに限定します。
3. VM に `git` と `bubblewrap`（`/usr/bin/bwrap`）があることを確認します。Ubuntu 24.04 では
   `apparmor_parser` も必要です（installer が preview 用の限定 AppArmor profile を読み込むため。
   詳細は「Operational notes」の unprivileged userns 節）。
4. Actions 専用 ed25519 鍵を作ります。

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github-vm-ops -C github-vm-ops-actions
```

5. 公開鍵と `ops/vm_actions/` を既存の信頼済みVM接続経路で置き、gatewayをroot所有で導入します。installerはdocich Git worktreeに加え、投影先 `/home/ubuntu/soren` の存在も確認し、root-owned configにだけ projection mapping を保存します。

```bash
sudo bash ops/vm_actions/install_vm_gateway.sh ~/.ssh/github-vm-ops.pub ubuntu
```

6. docich Environment に以下の secrets を設定します。

- `VM_SSH_HOST`
- `VM_SSH_USER`
- `VM_SSH_PORT`
- `VM_SSH_PRIVATE_KEY`
- `VM_SSH_KNOWN_HOSTS`
- `TYPESAFE_API_KEY`（Jevコメント分類器を有効化するときだけ。値はチャット、Issue、workflow input、ログへ貼らない）

7. 初回だけ Actions → **VM operations** で `bootstrap / production / ref=main / confirm=production` を実行します。bootstrap は本番コードを変更しません。

## Daily use

- **docich main merge → production**: main push で最新mainを本番へ反映します。
- **soviet_now更新を本番へ出す**: soviet_now側変更をmainへ入れた後、docichで `games/soviet_now` gitlinkをそのcommitへ更新してPR → docich mainへマージします。docich gatewayがgitlink差分をlive Sorenへ安全に投影します。親管理のops_briefはdocich生成物が配布元で、gitlink更新とは独立して同期します。
- **branch/commitをVM test areaへ**: `deploy / preview / ref=<branch-or-sha>`。成功時は展開済みpreviewを現在要求されたSHAを含む最大2世代へGCします（dirty/drift releaseは削除しません）。Git bundle は別の bounded retention で安全にローテーションします。
- **preview command**: 同じrefで `exec / preview`。本番filesystem/networkから隔離されます。
- **production command**: `exec / production / ref=main / confirm=production`。stdout/stderr本文はVM private logだけに保存します。
- **status**: `status / production` または `status / preview`。production status は総容量・利用可能bytes・使用率だけを返し、pathやログ本文は返しません。
- **GitHub CLI認証の確認**: 正規SSH forced-command gatewayへ直接 `github_auth_diagnostics docich production <current-main-sha>` を送る、on-demandのread-only operationです。production checkoutと固定owned submoduleのHEAD/clean preflightは固定git argv、allowlist環境変数、`core.hooksPath=/dev/null`・`core.fsmonitor=false`で総計8秒deadlineを設け、timeoutは固定理由コードで拒否します（GH_TOKEN/GITHUB_TOKEN等の実行環境は継承しません）。gatewayを実行するOS userの `gh auth status`、固定GitHub API `GET /user`、GitHub API到達性だけを確認し、結果はhost label・実行user・gh有無・固定状態enum・API account login・GitHubが返すOAuth scopeだけに絞ります。stdout/stderr、API body、credential store、Git remoteは返しません。token/key/credentialやremote認証URLは読み出して公開せず、診断結果はprivateです。このoperationをGitHub Actionsから呼ぶとpublic logへ結果を出す可能性があるため、Actionsのoperation選択肢へは追加せず、承認済みforced-command SSHからだけ使います。root-owned installed gatewayの更新は通常deployでは反映されないため、`docs/operations/ops-brief.md` の管理者更新手順が必要です。
- **reclaim**: `reclaim / production / ref=main / confirm=production` + `apply`（false=dry-run 既定 / true=適用）+ `voicevox_archive`・`aivis_engine`（いずれも opt-in）。reviewed helper `ops/vm_actions/storage_reclaim.sh` の固定 allowlist だけを対象にします: `soren/tmp` の21日超 stale 検証残骸・deploy-backups（`manual_challenge*`・`deploy`・`radio_quarantine` 含む）、HOME 直下と system `/tmp` の7日超 leftovers（絶対パス固定 allowlist＋参照プロセス0、live encoder の `build/` は除外）、origin/dirty/7日 gate を通った `/tmp` の古い clone と `soren-src`、7日超の snapd download cache、dangling image と7日超 build cache の docker prune（`until=168h`。tagged image・container・volume は绝不）、apt clean / journal vacuum / snap disabled revision / `/etc/logrotate.d/soren`（`soren/logs/*.log` に加え live 追記の `opencode/log/opencode.log` を size 50M×3世代・copytruncate で頭打ち。`tool-output` は稼働中 opencode が参照するため age-gate 削除の対象外）。opt-in の `aivis_engine` は未使用の第二TTS `AivisSpeech-Engine`（1.11GB）を **VOICEVOX engine が intact なときだけ**削除。legacy helper の詳細出力は VM private log のみで workflow には終了コードだけが現れます。staged helper については固定 stage enum だけが diagnostics evidence（installed gateway 更新後は bounded `output_enums` も併用）経由で step summary へ投影されます。`sys_tmp_test_artifacts` は companion scanner `scan_sys_tmp_test_artifacts.py` で候補列挙と argv/cwd/fd 参照検査を batch 化し、scanner 不在・scan 上限超過・参照検査不能時は fail-closed です。対象は固定 shape の test artifact（reviewed Node test の mkdtemp 6文字 suffix付きdirと reviewed Python golden-export の tempfile 8文字 suffix付きdirを含む）/ Devin overflow child に加え、1日停止したpytest一時環境（`pytest-*venv*`）、7日停止した再取得可能な環境・checkout（`sudachi-venv`、`docich-pr<number>-inspect`）と、同じく7日停止した固定shapeの再取得可能cache file（`feat<N>_cache.pkl` / `ohlcv<N>_cache.pkl` / `bitbank_jpy_<interval>_<days>.json` / `free_strategy_*ohlcv_cache.json`）だけです。固定shapeの評価JSON/pklは1日停止後にgzip圧縮し、runtime evidence/logは従来どおり3日停止後にgzip圧縮します。同じ reviewed shape は hourly agent state retention timer でも `ops/vm_actions/sys_tmp_artifact_reclaim.py` が自動処理します。自動処理は scanner の scan-ready 出力だけを固定shapeで再検証し、contract外出力が1件でもあれば fail-closed、1回500件・gzip入力256MiBまでに有界化します。安全条件と実測は `docs/operations/vm-storage-reclaim-runbook.md` を参照。
- **paper_ai_canary**: `paper_ai_canary / production / ref=main / confirm=production`。PAPERを起動せず、一時BTC/JPY状態でCloudflare Web Search→検証済み本文→固定Workers AI directを1回だけ通す固定canaryです。`run_paper_ai_canary.sh`だけをproduction execへ送り、deployed SHA一致・tracked clean・固定`/home/ubuntu/soren/.env`を再確認します。音声/overlay/ledger/strategy/orderを変更せず、モデル本文はActionsへ返しません。credentialの作成・更新やproduction feature flagの変更も行いません。
- **paper_ai_enable**: `paper_ai_enable / production / ref=main / confirm=production`。同一deployed SHA・24時間以内の成功canary receiptを必須にし、固定`/home/ubuntu/soren/.env`からCloudflare capabilityだけを検証・抽出して `$HOME/.config/docich/paper-ai.env` (0600) をatomic作成します。rotation/PAPER unitはこの専用fileをoptionalに読むため、実行中cornerや配信は再起動せず、次回oneshotからWeb Search＋direct台本＋direct改善を使います。任意path/model/commandは受けません。
- **paper_ai_disable**: `paper_ai_disable / production / ref=main / confirm=production`。固定`paper-ai.env`だけを削除し、symlink/非regularは拒否します。実行中cornerは止めず、以後の起動をlegacy RSS/Wikipedia＋既存OpenCode chainへ戻します。
- **market_paper**: `market_paper / production / ref=main / confirm=production` + `market_paper_action`(install/enable/disable/restart) + `market_paper_market`(stocks/fx)。opt-inのstocks/FXペーパートレードworker(`docich-market-worker@<market>.service` 等、`scripts/systemd/docich-market-*`)を `systemctl --user` だけで install/enable/disable/restart します。root/sudoは使いません。`config/market-paper.toml` は変更しません（enabled/mode切り替えは通常のcode reviewを通るdeployで行う）。結果は本操作自体では返らず(exec同様output withheld)、後続の `diagnostics` の `market_paper.{stocks,fx}` セクション(unit_active/health_status/feed_unavailable等)で確認します。
- **Jevコメント分類器の有効化**: 先に Environment `vm-operations` へ `TYPESAFE_API_KEY` を登録し、`configure_jev / production / ref=main / confirm=production` を実行します。キーはstdinで固定gatewayへ渡され、呼び出し元のshellや任意commandは実行されません。VMの`.env`をatomic更新し、chat workerだけを完全再起動して、backend=`jev`・モデル・キー存在を実効環境で確認します。配信encoder、radio worker、共通基盤は再起動しません。
- **Jevコメント分類器の無効化**: `disable_jev / production / ref=main / confirm=production` を実行します。`COMMENT_CLASSIFIER_BACKEND=`を明示し、Jev設定とキーを`.env`から除去してchat workerだけを完全再起動します。どちらの操作も直前の`.env`をVM内のmode 0600バックアップへ保存し、キー値はworkflow出力へ返しません。
- **resident chat worker の再起動（chat/kick）**: `restart_chat_kick_workers / production / ref=main / confirm=production`。`chat_worker` / `kick_worker` は起動時に `broadcast/comment.sh` を source して常駐するため、投影済みの Soren runtime 変更（本文ベースのコメント重複判定など）はこの2プロセスを入れ替えるまで本番では有効になりません（Issue #262）。手動 operation 自体は push deploy では発火しない dispatch 専用ですが、同じ trusted main の固定スクリプト `ops/vm_actions/restart_chat_kick_workers.sh` を、chat/comment runtime の投影が検証できた push deploy hook、canonical `kick_chat.sh` / `kick_chat_daemon.mjs` / `scripts/kick/kick_worker.sh` の変更時、`ops/vm_actions/chat_worker_restart_epoch` 更新時にも送ります。`/home/ubuntu/soren/tmp/state/{chat_worker,kick_worker}.pid` の PID が生きていて `/proc/<pid>/cmdline` が `workers/<name>.sh` のときだけ TERM し、supervisor `start_all.sh` が起動した **新しい** 生きた同 worker を確認して初めて成功とします（fail-closed）。配信エンコーダ・Soren・audio・radio・その他の worker は再起動しません。pause マーカー `tmp/state/<name>.paused` がある worker は operator の停止意思として触りません。root/sudo は使わず任意コマンド入力も受け取りません。出力は VM private log に留まり step に現れるのは終了コードのみ: `0` 両方入れ替え済み（または pause 中）/ `10` chat_worker が生きた reviewed worker ではない / `11` TERM 後も生存 / `12` 置換が現れない / `20`〜`22` 同じ意味で kick_worker。arbitrary exec が無効な public repo でもこの operation は使えます。
- **条件付きコメント画面参照のprobe/有効化/停止**: `probe_image_model`（5種類の合成数字JPEGから毎回3問を無作為に選び、全問を指定形式で正答した時だけ画像対応と判定し、`/home/ubuntu/soren/tmp/state/comment_screen_probe.json` に固定結果を記録。OpenRouter候補は固定プローブ内だけで `~/soren/.env` の許可済み設定を読む）、`configure_comment_screen`（`image_agent` は `opencode-go-api:muse-ember-1.1` / `openrouter-api:openai/gpt-4.1-nano` のみ。実効Jevルートの認証・プロバイダ設定を確認し、選択モデルを実効Directチェーンへ追加した `DOCICH_COMMENT_SCREEN_AGENTS` を書き、Pillow/X11/scene preflight 後に `.env` をバックアップ付き更新し chat_worker を再起動・実効env検証）、`disable_comment_screen`（画面参照フラグを0へ戻して chat_worker 再起動）。いずれも `production / ref=main / confirm=production` のowner-only固定操作で、入力コマンドは実行しません。結果は read-only diagnostics の `comment_screen` section で確認します。
- **常駐 poll worker の再起動（#970 / epoch 連動）**: `audio_worker` / `youtube_worker` / `poll_worker` / `prediction_worker` / `stream_noon_audit` / `goal_worker` は起動時に Soren runtime を読み込んで常駐するため、投影済みの変更はプロセスを入れ替えるまで本番では有効になりません。push deploy の「Restart resident poll workers after reviewed runtime epoch」step が `ops/vm_actions/restart_poll_workers_epoch` の更新、または canonical `youtube_chat.sh` / `scripts/youtube/youtube_worker.sh` の変更を検出したときだけ、trusted main の固定スクリプト `ops/vm_actions/restart_poll_workers.sh` を送ります。`tmp/state/<name>.pid` の PID が生きていて `/proc/<pid>/cmdline` が `workers/<name>.sh` のときだけ TERM し、supervisor `start_all.sh` が起動した **新しい** 生きた同 worker を確認して初めて成功とします。pause マーカーがある worker と pid file の無い worker（未起動・config で無効）は触らず skip します。`audio_worker` は再生/queue の子プロセス中は TERM を保留するため他より長く待ちますが、bound を超えても step は失敗させず "TERM delivered / still winding down" として skip します(TERM は届いており、前景の処理が終わり次第 supervisor が入れ替える。deploy 全体を止める方が有害なため)。配信エンコーダ・音声・radio・Soren・webui は再起動しません。任意入力は受け取らず、出力は VM private log、step に現れるのは終了コードのみ: `0` 入れ替え/skip 完了 / `10`〜`12` audio_worker / `20`〜`22` youtube_worker / `30`〜`32` poll_worker / `40`〜`42` prediction_worker / `50`〜`52` stream_noon_audit / `60`〜`62` goal_worker。
- **status overlay watcher の再起動（Soren投影/epoch連動）**: `generate_*_overlay.sh watch` は表示用の常駐プロセスなので、Soren投影または `ops/vm_actions/soren_overlay_watcher_restart_epoch` の変更時だけ trusted main の固定スクリプト `ops/vm_actions/restart_soren_overlay_watchers.sh` を送ります。recorded PID が生きた reviewed watcher であることだけを確認して TERM し、旧PIDの終了・supervisor による新しい reviewed watcher・期待markerを含む新規renderを確認して初めて成功とします。TERM後のgraceful終了を待つため、速い supervisor respawn を旧プロセス残存と誤判定しません。出力は VM private log、step に現れるのは終了コードのみ: `0` 成功/inert / `11`〜`15` unified watcher / `21`〜`25` legacy status watcher / `31`〜`35` legacy ops watcher。末尾1桁は `1` identity不一致、`2` TERM失敗、`3` 置換未出現、`4` 旧PID残存、`5` 新規render未確認です。複数失敗時も両watcherを試し、最初の失敗コードを返します。
- **常駐 soviet_watchdog の再起動（#970 / 同じ epoch 連動）**: 起動時に読み込んだ `lib/poll_wait.sh` を入れ替えるための固定 helper `ops/vm_actions/restart_soviet_watchdog.sh`。watchdog は pid file ではなく `tmp/state/.soviet_watchdog.lock/owner` で singleton を所有します。既存 `restart_poll_workers_epoch` 更新時だけ push deploy から送信し、Python 本体を payload 内に含めて配備世代の混在を防ぎます。
  - lock owner を同じ UID・Bash executable・固定 root の cwd・正確な script operand・Bash の script fd まで照合します。データ引数の文字列一致、別 root、`bash -c` は拒否します。投影前の古い script fd（同じ固定パスの deleted inode）も置換対象として許容します。
  - proc directory と Linux pidfd を保持し、lock owner・起動世代を再照合して **pidfd だけ**に TERM を送ります。終了待ちも pidfd を使い、PID 再利用で別プロセスへ signal したり、その生存を旧プロセスの生存と誤認したりしません。pidfd が使えない場合は拒否します。
  - lifecycle 判定には、固定 `tmp/state/start_all.pid` の reviewed supervisor が**実際の親**であることを確認した watchdog の exec 時環境から `GAME_LIFECYCLE_ENABLED` / `SOREN_GAME_LIFECYCLE_DIR` の2値だけを取得します。`start_all.sh` の `set -a` による起動時設定の継承を契約とし、値が空なら同じ既定値、相対 directory は同じ root 基準で解決します。gateway の限定環境や起動後に編集された `.env` は使わず、`.env` / lifecycle shell を source・実行しません。環境やパスの値は出力しません。adopted/orphan watchdog、読取不能・不正設定は契約未確認として拒否します。park 記録の不在・不正JSONは既存の非parked条件を維持しますが、permission・不明I/O・symlink/非regular/サイズ上限拒否は `13` でsignalなしに停止します。
  - operator pause（dangling marker 含む）、`tmp/stop`、実効設定での lifecycle parked は保存して skip。新しい lock owner の正確な identity・起動世代・同じ supervisor・設定・生存を確認して初めて置換成功にします。同じ数値 PID でも別の起動世代なら新 owner として照合できます。
  - step に現れるのは終了コードのみ（固定理由は VM private log）: `0` 置換/意図的 pause/park/未起動、`10` identity/handle 拒否、`11` TERM/旧プロセス終了未確認、`12` reviewed 置換未確認、`13` supervisor の実効 lifecycle 契約未確認。新しい worker・queue・registry・権限は追加しません。
- **webui のコード更新を反映**: `restart_webui / production / ref=main / confirm=production`。初回のresource loader導入と `src/docich/webui.py` 等のbackend Python変更には再起動が必要です。導入後の画面・モデル候補/defaultは `src/docich/webui_resources/` のHTML・JSON・manifestが揃うと次のGETで更新されます（[resource更新手順](../../README.md#webuiの画面候補更新)）。保存済み.env・paused・overrideは変更しません。この operation は trusted main の固定スクリプト `ops/vm_actions/restart_webui.sh` だけを送り、`systemctl --user restart docich-webui.service` → 5秒以内に active を確認 → active 後はポート到達を0.2秒間隔・最大6秒で上限付きに待ち、到達後に **ローカルポートに配信されている HTML がデプロイ済みresource `index.html`（manifestハッシュ照合済み、旧配布では `INDEX_HTML`）とバイト一致するまで成功にしない**（fail-closed。`Type=simple` は bind 完了前に active になるため、待たずに1回だけ取得すると起動直後に誤って `13` になる）。ユニットが active でも別プロセスがポートを掴んで旧 UI を配信し続けるケースを検出します。root/sudo は使わず、unit 名も固定で任意コマンド入力は受け取りません。出力は VM private log に留まり、step に現れるのは終了コードのみ: `0` 成功 / `10` restart 失敗 / `11` active にならない / `12` ExecStart が配備 root 以外（または resource HTML読込不能）/ `13` ローカル webui 到達不能 / `14` 配信 HTML が古い（別プロセスがポート保持 or restart 未反映）。arbitrary exec が無効な public repo でもこの operation は使えます。

## Preview release / Git bundle retention and storage alert

preview deploy の成功後、gateway は `state/releases/docich` の展開済みreleaseを世代GCします。現在要求されたSHAを必ず保護し、それを含めて最大2世代を残します。古いreleaseでもHEAD不一致、tracked drift、symlink等がある場合は証拠保全を優先して削除しません。

Git bundle は `ops/vm_actions/prune_bundles.py` と `.github/workflows/vm-bundle-retention.yml` で別途ローテーションします。current production / previous HEAD / retained preview / active pending repair から参照されるbundleは常に保護します。未参照bundleは経過日数に関係なく新しい方から2件を残します（既定 `min_age_seconds=0` / `keep_unreferenced=2`）。参照中のbundleは件数制限の対象外です。deployment recovery中、非active repair、production tracked/submodule drift、scan不完全、未知entry/symlink、またはscan後の候補変化がある場合は1件も削除しません。mutationは既存owner-only production `exec` を使うため、gatewayの `vm-operations.lock` 内でupload/deploy/previewと直列化されます。詳細は `BUNDLE_RETENTION.md` を参照してください。

`.github/workflows/vm-storage-monitor.yml` は毎時17分・47分にproduction `status` だけをforced-command gateway経由で読み、80%でWARN、90%でCRITICALのGitHub Issueを1件だけ作ります。同一severityのopen Issueがあれば最新snapshotへ更新し、severity変化時は旧Issueを閉じて新しいseverityを作成し、80%未満へ戻るとopen alertを閉じます。通知には使用率・空き容量・総容量・workflow URLだけを載せ、VMログ、filesystem path、資格情報、command outputは載せません。手動確認は workflow_dispatch でも実行できます。デプロイ等がVMロックを保持中で `gateway_busy` と拒否されたときだけ、最大12回（待機は合計255秒まで）再試行します。それでも読めない場合と他の拒否理由では、固定理由コードを出してrunを失敗させます。

インストール済みgatewayは `/usr/local/libexec/azumag-vm-ops/gateway.py` を実行するため、gateway sourceを更新したmainをproductionへdeployしただけでは実行ファイルは切り替わりません。既存のowner-only運用経路でroot-owned installed copyを明示更新し、repo sourceとの一致とproduction statusの新フィールドを確認してから反映済みと扱います。

## OpenCode / runtime reclaim helpers（#3109 / #3122 / #3140）

いずれも **dry-run 既定**です。apply は reviewed plan の sha256（`--expect-plan` / `EXPECT_PLAN`）が一致したときだけ実行し、唯一の例外は `opencode_session_file_reclaim.py` の `--auto-apply`（既定 OFF・2-pass 連続性の機械検証）です。VM への適用は owner 確認後の別作業です。

- `opencode_session_file_reclaim.py`（#3140 / ADR 0006）: `~/.local/share/opencode/` の `snapshot/<session>/` と `storage/session_diff/*.json` のうち cutoff（既定 24h）超のものだけを plan します。`tool-output/`・`log/`・`repos/`・`shell/`・`auth.json`・`storage/migration`・`opencode.db*` は対象外、symlink/非 regular は fail-closed。hourly `docich-opencode-retention.service` の DB pass 直後に owner 承認（#3140 comment 6635080145）を受けて **auto-apply** 配線済みで、`--state-file`（mode 0600、store 外）に plan を保存し、`--manifest-file` に削除監査を追記します。`--auto-apply` は「前 pass の plan に載り、全 stamp が不変で、今回も cutoff 超」のエントリだけを削除する continuity モードです。削減効果は `opencode_default_{snapshot,storage,tool_output,log,other}` の allocated bytes で観測します（`other` は未知サブパスの検知用）。
- `runtime_bulky_reclaim.py`（#3109）: 完了済み runtime 世代の `hanjuku_commentary.jsonl` / `hanjuku_narration.jsonl` だけを対象にします。`RUN_ID`・canonical state（active/retiring 除外）・`terminal_identity` のゲートを通し、世代ディレクトリ自体、ログ、frames は削除しません。
- `runtime_browser_profile_reclaim.py`（#3122）: 完了済み世代の `*-browser-profile` のみを対象にします。完了判定は hanjuku の `terminal_identity` 記録 **または** game-switch が teardown 確認後に書く共通 retire マーカー `retired.json`（`src/docich/retire_marker.py`、schema 1・`kind=runtime_retired`・runtime_id/generation 一致が必須）のいずれかです。run record が存在するのに terminal 検証に落ちる世代は `not_completed` として fail-closed skip し、marker でも救済しません。symlink/hardlink/oversize など unreadable な run record は `unsafe_run_record` として同じく fail-closed skip し、marker へ fallback しません。最新 `--keep-recent` 世代と `--min-age-hours`（既定 24h）未満の profile は残し、hanjuku ログと frames は削除しません。marker 導入前に retire 済みの旧世代（proof なし）は既定では `no_completion_evidence` で skip し、移行レビュー用の opt-in `--include-legacy`（wrapper は Phase 1 で `INCLUDE_LEGACY=1`）でのみ `legacy_no_evidence` タグ付きで列挙します。この opt-in は **dry-run 専用**で、`--apply` と併用すると `include_legacy_dry_run_only` で拒否します。`browser_profile_reclaim_now.sh` が owner 同意の 2 段階（dry-run → `EXPECT_PLAN` 指定 apply）wrapper です。
- `agent_state_reclaim.py`: T3/Devin の固定ログ root（`~/.t3/userdata/logs` / `~/.local/share/devin/cli/logs`）の48時間超ファイル、`~/.t3/scratch` の newest entry が48時間超の top-level directory、未使用の旧ツール版（実行中プロセス・user systemd unit・`current` symlink 参照を保護）、固定 `/root/.debug` cache だけを dry-run 既定で計画します。`statev2.sqlite` / `sessions.db`、secrets、symlink 境界は対象外です。hourly `docich-agent-state-retention.timer` から `agent_state_reclaim_now.sh --scheduled` で auto-apply し、owner-only `reclaim` operation からも同じ wrapper を実行できます。

別系統として、game-switch の retire housekeeping（`src/docich/browser_profile_retention.py`、#6092）は `retired.json` 済み世代の `browser-profile` / `*-browser-profile` cache を、最新 3 世代を残して自動削除します。canonical の active/candidate/previous/retiring と marker 未確認の世代は対象外で、`hanjuku_frames` などの証拠は削除しません。storage monitor は `docich_run_soren_live_profiles_{bytes,count,complete}` でこの増加を追跡します。

## Operational notes

### Ubuntu 24.04 の unprivileged user namespace 制限（preview sandbox）

Ubuntu 24.04 は AppArmor の `apparmor_restrict_unprivileged_userns` により unprivileged user
namespace を既定で制限します。この状態で素の `bwrap --unshare-all` を使うと、preview の
`exec` が `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted` で失敗します。

対処（installer が実施済み・host 全体設定は変更しない）:

- host-wide の `apparmor_restrict_unprivileged_userns` は `1`（制限）のまま維持します。
- network 隔離を弱める `--share-net` は使いません。gateway は `--unshare-all` を維持します。
- installer が `/usr/bin/bwrap` を `/usr/local/bin/bwrap` に **root 所有・operator group 限定
  （mode 0750）** で複製し、その実体にだけ `userns` を許す AppArmor profile
  `/etc/apparmor.d/usr.local.bin.bwrap` を読み込みます。
- gateway は固定 PATH（`/usr/local/bin:/usr/bin:/bin`）先頭の `/usr/local/bin/bwrap` を先に解決
  するため、profile が付いた複製だけが使われます。一般ユーザーからは 0750 で実行できません。
- `apparmor_parser` が無い環境で userns 制限が有効な場合、installer は fail-closed で停止します。

検証: `aa-status | grep bwrap` に `/usr/local/bin/bwrap` が出ること、`stat -c '%U:%G %a'
/usr/local/bin/bwrap` が `root:<operator-group> 750` であること、preview の
`exec / preview` が正常終了すること。

### 同一 commit の Git bundle 再 upload（idempotent）

同じ commit SHA を production と preview の両方で使うと、GitHub Actions が生成し直した
bundle のバイト列が一致しないことがあります。旧 gateway はこれを弾いていました。

現在の `upload` は次の順で処理し、同じ SHA の再 upload は **idempotent** です:

1. incoming bundle を state 配下の temp file へ書く。
2. `git bundle list-heads` で要求 SHA が advertise されていることを確認する。
3. `git bundle verify` で bundle 自体の整合を確認する。
4. 検証が通ったときだけ、既存 bundle を atomic replace する。

このため、壊れた既存 bundle も有効な再 upload で自己回復します。検証に失敗した incoming は
temp file ごと破棄し、既存 bundle は触りません。

## Current migration note

`recover_soren_game / production / ref=main / confirm=production` は、active が
`sorengame` で、60秒以上変化しない非建国 `STOP` と一致する試合runnerだけに
`SIGTERM` を送ります。`draining` 中は一致する lifecycle request の cancelled ack が必要です。
runner の割り込み終了により試合loopが終了し、既存supervisorがゲーム専用プロセスを
再起動する場合があります。配信・共通workerには直接触れません。実行後は `diagnostics` の
`corners.soren_game` で新しい試合と runner の進行を別途確認します。

### `recover_soren_round`（静止した Soren 試合を退避し、ゲーム木だけを再生成）

引数なしの owner 専用固定操作です。既存 supervisor を維持したまま、盤面・履歴・建国 marker
を退避し、ゲームの root と子孫をまとめて SIGKILL して、新しい試合の進行を確認します。
`ready` と期限前を含む `draining` が対象です。rotation/retro の timeout 確定は要求しません。
本番実行・ゲーム再読込・merge は実装 PR とは別承認です。

**実行固定コマンド（実行にはオーナーの別承認が必要）**

```sh
cd /home/ubuntu/docich
bash ops/vm_actions/recover_soren_round.sh
```

Actions の固定入力は `operation=recover_soren_round / target=production / ref=main /
confirm=production` です。public repository では gateway の arbitrary `exec` が無効なので、
Actions は固定理由で拒否します。authorize の成功だけで実行可能とは扱いません。
上のローカル固定コマンドは、オーナーが別承認した既存の補助経路から実行します。
public guard を弱めたり、任意 command/argument を受けたりしません。

**変更前の拒否条件**

- canonical が sole active `sorengame`/`soren` の `ready` または `draining` でない、stop 操作中、
  または coordinator lock が使用中。
- `game_state.json` が `STOP`/`GAMEOVER`/回復可能な `MOVE` のいずれでもない、最終盤面変更からの静止時間不足、または未来のmtime。
  `MOVE` は、schema 1 の新鮮な画面観測が `GAMEOVER` を示す場合は600秒、
  その観測がない場合は1800秒以上の静止で対象にする。保存後と最初のSIGKILL直前にも
  盤面・root・本人gateを再照合し、盤面/対象が変化したらkillせず拒否する。
  退避中の再書込/盤面再作成も検出し、退避した名前を空いている元の場所へ戻す。
- ゲーム root（`bash soren_loop.sh`、`bash soviet_watchdog.sh`、`node soviet_local.mjs`、
  `python3 -u strategy_runner.py`）をcwdとargvで各1つに特定できない。
  同じroleの祖先を持つbash forkは子孫扱い。tmuxのbridgeは独立root扱い。
- ゲーム木に共通workerが混入、profile付きブラウザが帰属不明、既存 supervisor を1つに特定できない。
  ppid=1のcrashpadは、その専用profileのexact path optionが一致する場合だけ対象。
  cwd不可の子孫はppidで帰属し、cwd不可のrootは推測しない。短命な子の消滅は許容。
- 本人の `soren_loop`/`soviet_watchdog` pause、`tmp/stop`、`tmp/improve.lock` が存在する。
  これらは解除しない。
- Linux pidfdがない、必須の盤面/履歴が欠落、保存対象がsymlink/非regular/16MiB超、
  または保存中に盤面が変化した。

**実行は3段階**

1. `run-soren-live/soren-round-recovery/<UTC>-<random>/` に盤面・履歴・建国marker・
   runner marker/出力・observation・commandsをprivate保存し、SHA-256 receiptを残す。
2. 終了直前のゲーム木を再取得して全targetをpidfdに束縛。保存済みの旧局ファイルを
   同archiveの `retired/` へ退避してからSIGKILLする。旧局のTERM/EXIT trapによる
   `cleanup_all` を回避する。kill後のファイル削除はせず、新writerのファイルを消さない。
3. 既存supervisorによるloop/watchdog、watchdogによるbridgeの自然再生成を最大120秒待つ。
   4rootの新PID/起動時刻、旧target終了、新runnerとmarkerのpid/起動時刻一致、
   `game_state.json` の更新と進行状態、score>0または連続観測でのpieces変化を内部照合する。
   既存supervisorのidentity維持を確認し、共通workerの自然なidentity変化は件数のみ報告する。

coordinator/rotation/retroの状態・receipt・予約、lifecycleのrequest/ack/control/resource、
共通worker・配信・本人pause/stopは変更しません。freeze・専用pause・段階journalはありません。
coordinator lockは事前確認・保存・killまでの短い区間だけ保持し、成功/失敗/プロセス終了で解放します。
最大120秒の進行確認pollは排他外で行い、既存draining driverのwriter再取得と境界ACK処理を妨げません。
既存の `soren_round_recovery.json` も切替を止める条件から除去しました。
完了後に新たな恒久holdを作りません。drainingは既存requestの境界ACK処理へ続きます。
既存timeout予約をこの操作が再dispatch/recoverすることはありません。

**途中失敗と復元不能境界**: 保存失敗では旧ファイルを動かさずkillしません。退避途中の例外は
まだkillしていないため、退避した名前を空いている元の場所へ戻します。
最初のSIGKILL以降は盤面を復元できません。保存物は証拠で、Unity盤面の復元手段ではありません。
kill以降の失敗・120秒timeoutでも専用pause/holdは残らず、supervisorの再生成を継続します。
再実行は新たな事前条件検査から始まります。既に動いている新試合を再度killしません。
自動的な段階再開・本番再実行は行いません。

出力は固定の結果/拒否理由と共通worker変化の件数のみで、PID・argv・request_idを含みません。
本番での受入は別承認後、read-only diagnosticsと進行の実測で確認します。

### `recover_bgm_mute`（所有済みBGM再生streamのmute解除と記憶更新・#1518）

引数なしの owner 専用固定操作です。#968 の無音（bridge/BGM `ffplay` は生存・
`soren_null` 接続・volume 正常なのに sink-input だけ `Mute: yes` で、
`module-stream-restore` が同一キーの新規 stream に mute を再適用する）に対し、
所有権を証明できた1件だけを `pactl set-sink-input-mute <index> 0` の固定 argv で
解除し、同一キーの記憶が残っていないことを無音の短命 probe stream の生成で検証します。
caller の shell は実行しません。index は daemon 出力を再検証してから単一 argv 要素で渡します。

**実行固定コマンド（実行にはオーナーの別承認が必要）**

```sh
cd /home/ubuntu/docich
bash ops/vm_actions/recover_bgm_mute.sh
```

Actions の固定入力は `operation=recover_bgm_mute / target=production / ref=main /
confirm=production` です。public repository では gateway の arbitrary `exec` が無効なので、
この固定 operation 名だけが許可されます。authorize の成功だけで実行可能とは扱いません。
public guard を弱めたり、任意 command/argument を受けたりしません。

**変更前の拒否条件**

- sink-input 以外（capture/monitor の source-output）は列挙しません。構造的に対象外です。
- sink 名が `list short sinks` で `soren_null` に解決できない。解決できない stream には触りません。
- `Mute: yes` でない。所有済みで全て unmuted なら no-op 成功（`already_unmuted`）で probe を出しません。
- 所有権を証明できない。`application.process.id` が生きた `ffplay` で、かつ固定 worker タグ
  （`soren-bgm-loop`）を持つか、固定 owner（`bgm_worker.sh`、`soviet_local.mjs`、
  `soren_loop.sh`、`soviet_watchdog.sh`）の子孫でない。application 名だけでは所有とみなしません。
- 所有済み muted が0件（所有情報なしは `ownership_unproven`、他者の stream だけは `no_target`）、
  2件以上（`multiple_targets`）、または corked（`target_corked`）。
- probe 用の `ffplay` がない。検証なしの解除報告はしないため、変更前に拒否します。

**実行は2段階**

1. 対象を unmute し、直後に同一 (index, pid) が `Mute: no` であることを再照合します。
   daemon がこの変更を同キーの stream-restore 記憶へ書き戻します。
2. 固定 argv の無音 probe（同 player・同 sink・`-volume 0`・数秒）を出し、
   新規 stream が unmuted で生まれることを確認します。muted で生まれたら1度だけ解除して再検証し、
   記憶が残っている場合は拒否します。probe は必ず終了させ、最後に対象が再 mute されていないことも
   照合します（再 mute されていたら `remuted` で拒否し、回復成功とは報告しません）。

配信・共通音声・共有 sink・他ゲーム・読み上げの stream は数えて報告するだけで変更しません。
出力は固定の status/reason/index・検証真偽・件数のみで、生プロパティ・command line・path・PID を出しません。

既存VMの `/home/ubuntu/docich` に tracked差分またはowned submodule差分がある場合、bootstrapは拒否します。VMとrepositoryのどちらを正とするか確認して差分を整理してからbaselineを登録してください。`/home/ubuntu/soren` はbootstrap時に丸ごとsourceへ戻しません。以後、gitlink変更時に変更対象pathだけ旧sourceとの一致を検証して投影するため、既存runtime stateは保持されます。driftを無視して上書きする経路は用意しません。

### `Audio worker speak`（任意の一文を audio-worker に喋らせる owner-only の口）

`.github/workflows/audio-worker-speak.yml`（`workflow_dispatch`）。Actions タブ、または `gh workflow run audio-worker-speak.yml -f text='こんにちは' -f confirm=production` で実行する。

- 入力は `text`（1行・240字以内）と `confirm=production` だけ。owner（`azumag`/9018513）・`refs/heads/main`・protected・workflow path の完全一致で認可し、それ以外は fail-closed（`authorize_audio_speak.py`）。
- 本文は認可スクリプトが検証・正規化（改行は空白に畳む、制御/不可視文字は拒否）し、base64 で VM へ渡す。シェル式・コマンド・パスには一切展開されない。VM 側 `speak_audio_worker.sh` が再検証し、`lib/outbound_queue.sh` の `enqueue_audio_text`（source=`owner_speak.<実行ごとの16桁hex nonce>`、重複抑制TTL=0）でキューへ積む。nonce によりキューファイル名が公開前に確定するので、worker が enqueue 直後に claim しても項目を見失わない。
- 稼働中の `audio_worker` が無ければ exit 66 で何も積まない。enqueue 自体の失敗は exit 1（何も積まれていないので再実行可）。積んだ後は最大90秒、worker の `tmp/.say_queue/debug.log` にその項目名で記録される結果を待つ: `再生完了` で exit 0、`再生失敗`／`重複スキップ`（同じ文が直近50件の再生済みハッシュにある）／`破棄`（mode不一致）で exit 3、記録なしは exit 2（未claim・再生中・記録なし消失を区別してstderrに出す）。**exit 2/3 は積み済みなので、再実行すると二重に読まれうる。キューファイルの消失だけでは成功扱いしない。exit 0 は say_enqueue への受け渡し成功であり、配信ミックスでの可聴は別途確認が必要。**
- 本文は**配信で読み上げられ、かつ workflow run の入力として公開リポジトリ上に残る**。秘密情報は入れない。実行出力は gateway が VM private log に退避する（Actions には出ない）。
- 話者は audio_worker 既定。変更したい場合は別 PR で固定の許可リスト入力を追加する。

### `PR merge audio report`（main への merge を audio-worker で報告する owner-only workflow）

`.github/workflows/pr-merge-audio-report.yml`。protected `main` への push のうち、owner が pull request を main へマージしたときに、変更内容を平易な日本語1文（240字以内）にして `report_pr_merge_audio.sh` 経由で audio_worker に積みます（enqueue 成功で終了し、再生完了は待たない）。文面は PR本文の `## 音声サマリー` → owner設定のOpenAI互換APIによる自動要約 → 本文の `概要` → タイトルの順に選び、AI失敗時も fallback して通知を失いません。AIは既定で無効で、`PR_MERGE_AUDIO_LLM_*` の変数/secretがある場合だけランナー上で呼び、VM gatewayのロックを保持しません。`authorize_pr_merge_audio.py` が owner / protected main / workflow path / push payload を完全一致で検証し、`pr_merge_audio_report.py` が merged PR の選択・sanitize・base64 化を行います。PR が無い push は VM に接続せず skip します。deploy と競合した `gateway_busy` と、deploy操作間で merge commit 未stagedの `exec` が返す `checkout_source_unavailable` だけを上限付きで再試行し、共有 concurrency group は置かずに連続 merge の取りこぼしを防ぎます。本文・AI応答は Actions log に出さず、失敗しても merge / deploy は止めません。詳細は [docs/operations/pr-merge-audio-report.md](../../docs/operations/pr-merge-audio-report.md)。

### program admission の読取専用投影

`diagnostics.program_admission_evidence` は、通常の `pending` が `dispatched`
になってから owner が作られるまでの観測を補います。固定catalog対応の owner と
`selected_at == queue.requested_at` の一致、registry の `owner_free`、FIFO の
先行待機、prediction worker とローカル ACTIVE/LOCKED・要求後の確定境界、
既存 audio queue の queued/playing/quiet/readable を別々に返します。queue には
request UUID がないため、一致は同一リクエストの所有証明ではありません。

- program lock は変更も取得もせず、存在だけを観測します。state は常に `unknown`。
- FIFO は waiting/waiting_turn の厳密な先行時刻だけを数え、同時刻や
  waiting_boundary を先行扱いしません。抽選用の3時間cutoffは適用しません。
- 欠損・未知schema・読取失敗・不完全走査・読取中の更新は依存する値を null にします。
  前後再照合は atomic snapshot/lease ではなく、観測後の変化も防ぎません。
- audio は既存collectorと同じqueue解決を再利用します。Soren `.env` や稼働workerの
  環境は読みません。`source_basis:collector_env_or_default` で観測したqueueのcountsと
  quietだけを返し、`runtime_source_verified:false` は常に固定です。`quiet:true` 単独では
  実runtime queueの静止を証明しません。
- request/corner/runtime識別子、PID、パス、自由文、audio本文を返しません。
  `recovery_authority:false` は固定です。復旧許可や aggregate ready 判定を追加しません。
- collector 内だけの変更なので、現行gateway契約では通常のreview済みmain配布で
  読まれます。新しいroot-owned installer/helper/allowlist更新は不要です。
  実機gateway版・稼働collectorとの一致や配布済みであることは別途確認が必要です。

既存の診断budget削減順序は変えず、latest NetHack履歴より前にCPU/audio詳細を
削減する方針を保ちます。新投影がある場合も同じ順序を回帰テストします。

失敗時も `observation:rechecked_non_atomic` は観測方式の固定語彙です。
`recheck_completed:true` が全sourceの再照合完了を示し、unknown/早期returnではfalseです。
`failure_stage` と `failure_code` は固定enumだけを返し、安全path拒否、非regular、
64KiB超過、JSON/schema不正、走査上限、途中更新、読取失敗を区別します。
例外本文、filename/path、request値を返さず、失敗時の依存値は従来どおりnullです。
これらはcollectorの読取失敗分類であり、runtimeの待機理由や復旧許可を表しません。

audio scanの対象は固定名 `comment_*.txt` / `comment_*.playing` のみです。
通常writerが作る `audio_dedup` / `.weather_audio_receipts` など対象外のentryは、
名前一覧には保持しますがstat・内容読取・symlink追跡・子directoryへの降下はしません。
全entryの128件上限、親dirの前後fingerprint、名前一覧再照合は維持します。
対象音声はno-follow statとregular必須、metadata fingerprint再照合を維持し、
symlink/非regularはnullへ倒します。FIFOのscanは全entry regular-onlyのままです。
current_predictionの公開writerにstatusがない形式も、local_active/waitingを
推測せずnullに保つ回帰で扱います。
