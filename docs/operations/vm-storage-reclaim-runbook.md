# 本番VM root filesystem 容量回収 runbook（Phase 1）

- 対象: `azumag/docich` 本番VM（`soren-prod-vnic`, Oracle Cloud aarch64, root `/dev/sda1` ext4 45 GiB）
- 調査日: 2026-09-14（read-only 調査の結果に基づく）
- 前提: 本 runbook は**手順書**であり、実行は operator の明示承認後に行う。記載のコマンドは実行前に対象を `du`/`ls` で必ず再確認する。
- 実行経路（AGENTS.md「Production deployment contract」準拠）: production への変更は ad-hoc SSH ではなく owner-only control plane を使う。本 runbook の Phase 1 は reviewed helper `ops/vm_actions/storage_reclaim.sh` として実装し、`.github/workflows/vm-operations.yml` の `operation=reclaim`（`target=production`, `ref=main`, `confirm=production`, `apply=false` で dry-run / `apply=true` で適用）から実行する。`exec` の任意コマンドは public repo では authorize により無効化されているため、固定 reviewed helper を main から送る本経路が正本。削減量は前後の read-only `status`（使用率・空き容量）で確認する。
- 実行順: まず `apply=false`（dry-run）で DEL 対象と見込み bytes を確認し、対象が想定どおりであることを確認してから `apply=true` を実行する。VOICEVOX アーカイブは helper 既定では対象外で、`--include-voicevox-archive` 相当の明示指定時のみ削除する（再取得手段の確保が前提）。

## 0. 安全条件（厳守）

- サービス再起動、worker kill、production drift の上書きはしない。
- 秘密情報（stream key / OAuth / API key / 秘密鍵）を表示しない。prompt/AI入出力/ブラウザ履歴を表示しない。
- 削除前に `du -sx -B1 <path>` と `ls` で対象を確認し、**想定サイズと一致してから**削除。
- 各 Step の前後で `df -B1 /` を記録し、削減量を実測する。
- `/swapfile`、`/var/lib/snapd/snaps` の hardlink 管理、`soren/tmp/soviet_local_chromium_profile`、`soren/tmp/debug/ai_dispatch`、稼働中サービスデータは触らない。

## 1. 現状（調査時の実測値）

| 項目 | 値 |
|---|---|
| total / used / avail | 45 GiB / 36 GiB (35.16 GiB) / 8.9 GiB |
| 使用率 | 80% |

主な寄与（非重複カテゴリ）:
- `/swapfile` 8.00 GiB（固定、触らない）
- `/usr` 6.44 GiB（固定）
- TTS（/opt/voicevox 3.74 + AivisSpeech-Engine 1.11）4.85 GiB
- Git (.git) 3.23 GiB
- `/var` 3.38 GiB
- `/home/ubuntu/soren` 2.93 GiB
- opencode DB+log 2.62 GiB
- browser cache 1.08 GiB
- `/tmp` 0.93 GiB
- gateway Git bundle 0.47 GiB（別Issue）

## 2. Phase 1（安全・即効、合計 ≈3.5–4.5 GiB）

> すべてサービス無停止。実行順は「効果が大きく安全なもの」から。

### Step 1: VOICEVOX 導入アーカイブの退避/削除（≈1.69 GiB）

対象: `/opt/voicevox/voicevox.7z.001`（1,810,684,257 B）

```bash
# 前提確認: 展開済みエンジンが存在し current がそれを指すこと
ls -la /opt/voicevox/
ls -la /opt/voicevox/linux-cpu-arm64/
# voicevox_engine の実起動確認（読み取りのみ。既存の起動経路で疎通確認）
# 再取得経路（配布URL or 手元バックアップ）を operator が確認
du -sx -B1 /opt/voicevox/voicevox.7z.001
```

- 再取得可能が確認できたら退避または削除。ローカルの soren 側から参照されていないことを `grep -R` で確認する。
- 注意: 削除は不可逆。必ず再取得手段を確保してから。

### Step 2: 定番回収（≈1.0 GiB）

```bash
apt-get clean                      # /var/cache/apt 0.34 GiB
journalctl --rotate --vacuum-size=200M  # /var/log/journal 0.43 GiB → 約0.2 GiB（active fileを先にarchive化）
```

snap の disabled revision 削除（≈0.23 GiB）:

```bash
snap list --all      # disabled を確認: core22_2438 / core24_1644 / opencode_226 / snapd_27709
# 例: snap remove --revision 2438 core22 （disabled のみ。現行 revision は消さない）
```

### Step 3: soren/tmp の古い検証残骸（≈0.5–0.7 GiB）

対象（**mtime が古く、live でないもののみ**）:

```bash
du -sx -B1 /home/ubuntu/soren/tmp/direct_av_sync            # 114M, 2026-08-12
du -sx -B1 /home/ubuntu/soren/tmp/direct_stream_benchmark   # 145M, 2026-08-11
du -sx -B1 /home/ubuntu/soren/tmp/manual_challenge          # 53M, 2026-08
du -sx -B1 /home/ubuntu/soren/tmp/deploy-backups            # 178M, deploy毎backup（古い分のみ）
du -sx -B1 /home/ubuntu/soren/tmp/game-lifecycle-e2e        # 25M
du -sx -B1 /home/ubuntu/soren/tmp/soviet-iso-verify-*       # 3.3M x N
```

**触ってはいけない（live）**:
- `soren/tmp/soviet_local_chromium_profile`（601M, mtime=現在）
- `soren/tmp/debug/ai_dispatch`（63M, mtime=現在）
- `soren/tmp/state`（189M, 稼働中 state。`xdg_data/opencode/opencode.db` 含む）

### Step 4: soren ログの恒久ローテーション（再発防止）

現状 `soren_loop.log` = 165 MB 単一ファイル、`/etc/logrotate.d/soren` 無し。

```bash
# 例（設定は別途レビュー）。既存ログは切り詰めず、次回ローテーションから世代管理。
# /etc/logrotate.d/soren:
# /home/ubuntu/soren/logs/*.log {
#   weekly
#   rotate 4
#   size 100M
#   missingok
#   notifempty
#   copytruncate   # 追記中プロセスを止めない
# }
```

- `copytruncate` は追記中ファイルに対して使う（サービス停止不要）。
- 初回のみ既存 `soren_loop.log`(165M) のローテーションを検討（削除ではなく `.1` へ退避）。

### Step 4b: opencode.log の恒久ローテーション（#389）

`~/.local/share/opencode/log/opencode.log` は `soren/logs/*.log` の対象外で、2026-09-23 時点 102MB の単一ファイル・追記中で unbounded。`storage_reclaim.sh` の logrotate conf に専用 stanza を追加: `size 50M`・`rotate 3`・`copytruncate`（live 追記の inode を保つ）・`missingok`・`notifempty`。上限は live 50M＋世代3×50M の約200MB。

`opencode/tool-output/`（約102MB）は稼働中 opencode が参照するため age-gate 削除の対象外。reader（誰が読むか）の特定が先。helper が `tool-output` に触れないことは `test_tool_output_is_never_reclaimed` で固定。

## 3. 実施後の検証

```bash
df -B1 /                    # used が期待どおり減少
du -sx -B1 <削除した各パス> # 消えていること
# 稼働確認（再起動はしない）
systemctl is-active soren-runtime soren-shared-overlay 2>/dev/null
tmux ls 2>/dev/null
```

- 削減見込み: 1.69 + 1.0 + 0.6 ≒ **3.3 GiB** → used 約31.9 GiB（≈72%）。ログ対応含め整えば ≈68%。

## 4. やらないこと（今回のスコープ外）

- `/swapfile`（8 GiB）の縮小・再作成: mem 23 GiB / swap 使用 89 MB のためリスク大。逼迫時の最終手段。
- gateway `releases/docich` の submodule 履歴重複解消（≈2 GiB）: gateway 設計変更が必要。
- gateway `bundles/docich`（0.47 GiB）: **別Issue**（retention 設計対象）。
- opencode.db（2.32 GiB）: live DB。freelist=0 のため VACUUM 無効。保持期間付き削除/ローテーションを Issue A で設計してから。

## 5. 承認記録

| 日付 | Step | 実施者 | 前 used | 後 used | 備考 |
|---|---|---|---|---|---|
| 2026-09-23 | Phase 1 apply（reclaim, allowlist + system + logrotate） | owner 承認・Astra 実行（VM operations run 35769050373, exit 0） | 86% / avail 7,091,830,784 B | 84% / avail 約7.6GB | dry-run run 35766163981 先行。before status run 35766046429 / after status run 35769216493・diagnostics run 35769274262。soren_logs 114,114,560 → 108,208,128 B (count 72→85, logrotate 初回ローテート)。soren_tmp は live 増加で相殺のため +12MB。実測削減は約+0.5GB（見込み1〜1.5GBとの差は stale 残骸が調査時より小さいため）。 |
| 2026-09-23 | Phase 2 apply（PR #1000: snapd cache 7日超・/tmp の古い docich clone・dangling docker 168h・`manual_challenge*`） | owner 承認（マージ→dry-run→apply 一括）・Astra 実行（dry-run run 35782642940 / apply run 35782692590、いずれも exit 0） | 84% / avail 8,016,740,352 B | **80% / avail 9,611,694,080 B（+1,594,953,728 B ≒ +1.49GB）** | production は `configured @ 9c4bb60a`（main push deploy run 35782514283 success 後に実行）。対象実測（apply 後 read-only SSH）: snapd cache 1.75 → **0.05GB**（7日超残 0、残り1件は7日以内で KEEP＝age gate 正常）/ `/tmp/opencode/docich-sync` **削除済** / `manual_challenge_20260824_meriken` **削除済** / docker Images 9→8・Build Cache 93→89 entries・Containers 0・**Local Volumes 0 維持**（`until=168h` gate により 5〜6日前の dangling 7個は保護＝設計どおり）。protected 3件（state/debug/chromium profile）生存。diagnostics: `required_down=[]`・`required_stale=[]`・zombies/duplicates/stale_locks 全 0・tracked drift 全 0・`game_switch` ready。`soren_loop`/`improve_daemon` の paused は `pause_owner=lifecycle_owned`（コーナー稼働時の通常 pause、helper に kill/systemctl 系コマンドは0件）。並行増加分: `/var/lib/snapd/snaps` 0.09 → 1.40GB（同時刻の snap refresh が新 revision を獲得、差分の約1.3GB を相殺）、bundle 1.40 → 1.42GB、journal 172.8 → 180.8M。**削除対象合計 ≈2.9GB に対し df 差分が +1.49GB なのはこの並行増加による**（top-level du で /var 3.67→3.23・/tmp 2.32→1.27・/home 13.73→13.44 を確認）。opencode.db 1.21 → 1.14GB（#389 の retention が動いた模様、引き続き観測）。 |
| 2026-09-23 | Phase 2b apply（PR #1005+#1007: Tier1 leftovers・`soren-src`・Aivis opt-in 実装、`aivis_engine=false`） | owner 承認（Tier1+Aivis+soren-src+Tier3 着手）・Astra 実行（dry-run run 35788326768 / apply run 35788459828、いずれも exit 0） | 80% / avail 9,525,788,672 B | **79% / avail 9,983,737,856 B（+457,949,184 B ≒ +437MB）** | production は `configured @ 487db5fe`（PR #1007 merge 後 deploy run 35788286349 success）。**途中障害**: PR #1005 直後の初回 dry-run（run 35787826037）が `operation_rejected` — helper 16,919B が gateway stdin 上限 16,384B を超過。**dry-run 時点の拒否で production 変更はゼロ**（fail-closed 正常）、PR #1007 でコメント整理し15,920B（余裕415B）＋サイズ回帰テスト（hard 16384 / 警告16000）を追加。対象実測（read-only SSH）: home 残骸7件（mkv 75.3MB・soren91-r97 22MB・docich-soren91 7MB・soren91-corner-verify 5MB・docich-paper-strategy-315 5MB・phase1 tar/tgz 2件）**全 gone** / `/tmp/soren91-phase1-rx.ts` 119MB + `issue303_*_recv.ts` 5個 117MB **全 gone** / `soren/tmp/deploy` 75.7MB・`radio_quarantine` 10.7MB・`manual_challenge_20260824` 18MB **全 gone**。**KEEP（gate 正常）**: `/tmp/s91test` 181MB（9/25 に7日到達で次回対象化）、`/home/ubuntu/soren-src` 1.05GB（.git mtime 9/23＝read-only probe の index.lock 作成で更新、9/30 頃に自動対象化）。**AivisSpeech-Engine 1.11GB は opt-in false で alive**（削除は再取得手段確認後）。protected 3件＋**配信 ffmpeg（pid 2250958, 18時間稼働）** 生存。diagnostics（run 35788594838）: `required_down=[]`・`required_stale=[]`・zombies・stale_locks・drift 全0、`game_switch` ready（sorengame gen300）、soren_loop/radio_worker alive。削除合計 ≈437MB は df 差分と一致（KEEP 2件を除く）。 |
| 2026-09-30 | 緊急 reclaim apply ×2（age-gate 対象のみ、VOICEVOX/Aivis opt-in なし） | owner 承認・Astra 実行（VM operations run 36779853854, 21:30Z, `APPLY=true` `apply=1` sha `12cb0e8d` / run 36788098631, 22:53Z, `APPLY=true` `apply=1` sha `8cb955e7`、いずれも success） | 91% / avail 4,394,831,872 B（status run 36779974998, 21:31Z） | 92% / avail 4,047,011,840 B（status run 36788537420, 22:58Z） | 途中の run 36787626583（22:48Z）は `confirm=production` 欠落で **failure ＝ fail-closed、production 変更ゼロ**（正常動作）。前後の status で空きの跳増なし＝9/23 Phase 2b/2c で主要対象が回収済みのため **削除対象ゼロ（age gate 未到達、設計どおり）**。21:31Z→22:58Z の空き −347,820,032 B は並行する opencode.db の増加（約 −4MB/分）による純減で、この時刻に db = 10,400,141,312 B / available = 3,978,801,152 B（00:39Z retention 実行前後）まで増加が継続。真空き回復は opencode retention（bounded catch-up、#1466 系）とその後の compact に依存する。 |
| 2026-10-30 | Phase 2d（VOICEVOX 導入アーカイブ `voicevox.7z.001` 削除。#390、DSH 判断記録 #6521455366 に基づく） | 記録上の dispatcher 未確認（triggering_actor=azumag、Claude は dispatch していない）。VM operations run 41050536121（11:46:53Z、`apply=1` `voicevox_archive=1` `aivis_engine=0`、sha `8ce48471`）。dry-run 41048745204（11:31Z, exit 0）は先行 | 97% 未満の前段 status run 41048853568（11:32Z）で 96% / avail 1,911,930,880 B | status run 41085430131（後続）で 97% / avail 1,515,134,976 B。**空きは減少**（アーカイブ 1.69GiB 分の増加が見えない）。staged step は exit 0、main reclaim step は **exit 1**（11:47:11Z）。出力は VM-private のため DEL 行・失敗原因は未確認。#2780 で `voicevox_archive_bytes=0 / count=0` を確認（11:58Z）。TTS 疎通（エンジンプロセス・`.say_queue` 新規実績）は未確認のため **#390 は open 維持**。経路外の疑いは現時点で無いが、dispatcher と exit 1 の原因は要確認。 |
| 2026-10-30 | Phase 2d-2（DSH 結論 2026-10-30 18:06Z 以降の apply、#390） | DSH 直接指示（スレッド・#390 の GitHub 記録）。VM operations run 41105318279（18:15Z、`apply=1` `voicevox_archive=1` `aivis_engine=0`、sha `85c9c2ee`）。事前 status run 41104572376 | 99% / avail 547,053,568 B | status run 41105405750（後続）で 99% / avail 695,177,216 B（**+148,123,648 B ≒ +141MiB**、1.5GiB 閾値未満）。diagnostics run 41105489791 exit 0。`voicevox_archive` は `present:false`・bytes 0、`required_down=[]`・`required_stale=[]`・drift 0・zombies 空。staged step exit 0、main reclaim step **exit 1**（18:15:37Z、Phase 2d と同じ失敗パターン、出力 VM-private）。アーカイブは削除前に既に不在だった可能性が高いが、DEL 行・失敗原因は未確認。TTS 疎通（エンジンプロセス・`.say_queue` 新規実績）は未確認のため **#390 は open 維持**。 |
| 2026-09-23 | Phase 2c apply（**AivisSpeech opt-in 削除**、PR #1005 実装の `aivis_engine=true`） | owner 確認「再取得可能」・Astra 実行（dry-run run 35789915210 / apply run **35789981809**、いずれも `aivis_engine=1`・exit 0） | 80% / avail 9,855,180,800 B（status run 35789862552, `configured @ 8b2c97a1`） | **77% / avail 11,160,809,472 B（+1,305,628,672 B ≒ +1.22GB）**（status run 35790046805） | 対象実測（read-only SSH）: **`AivisSpeech-Engine` 1.11GB gone OK** / **VOICEVOX engine binary OK + 稼働中プロセス確認**（`/opt/voicevox/current/run --host 127.0.0.1 --port 50021`）/ **TTS 経路動作実測**: `.say_queue` に5分以内の新規3件（playlist concat 含む）＝削除で読み上げが止まっていない / gate KEEP 継続: `s91test`・`soren-src` / protected 3件＋**配信 ffmpeg（pid 2250958, 18:50 稼働）** 生存 / diagnostics（run 35790152742）: `game_switch` ready、audio_worker/chat_worker/soren_loop 全 alive。**事故と対応**: ①直後の並行セッション `configure_jev` run（35790001942, failure, confirm 欠落）を自前 apply と取り違えて報告した → run log の `INPUT_OPERATION` で誤りを自己発見、自前は 35789981809 exit 0 で確定。②main push `988a895d`（#1008）の deploy run 35789988996 が **cancelled のまま main↔VM が1コミット乖離**（`cancel-in-progress: false` なので自動キャンセルではなく明示キャンセル）→ rerun で success、status run 35790460821 で **`configured @ 988a895d` = origin/main 完全一致**を確認して同期復元。最終: 77% / avail 11,129,397,248 B。 |

## 6. Phase 2（2026-09-23 read-only 全体帰属に基づく追加対象）

Phase 1 後に承認済み read-only SSH（補助経路）で root fs 37GB を `du` / `docker system df` で切り分け、**tar と docker は合計0.13GBで圧迫要因ではない**ことを確認した。真因は swapfile 8.00 + OS 6.44 + TTS 3.17 の固定費、同一 repo checkout の重複5箇所 約8.3GB、snapd cache 1.75GB、`/tmp/opencode/docich-sync` 1.05GB、opencode.db 1.36GB。以下は helper の allowlist へ追加した対象（すべて age gate 付き、固定 path、dry-run 既定）。

| 対象 | 実測 | 安全条件 |
|---|---|---|
| `/var/lib/snapd/cache` の7日超 blob | 1.75GB / 17ファイル（最古 8/24） | 固定 path・`-maxdepth 1`・type f・7日超のみ。root 0700 のため `sudo -n` で list/stat/rm。cache のみで snap 本体は触らない |
| `/tmp/opencode/docich-sync` | 1.05GB（`.git` 1,054MB、docich HEAD `292a937` = 2026-09-16、`ps`/`/proc` 参照0） | 固定 allowlist。origin が `azumag/docich` のみ・dir/`.git`/`objects` と全ファイルが7日超・参照プロセス0 のみ削除。いずれか不確かなら KEEP/SKIP |
| docker dangling image + build cache | `docker system df` 上の再取得可能分 約113MB（Images 25.12 + Build Cache 88.18）。**ただし `until=168h` gate のため即時分は7日超の部分のみ**（現行 dangling は5〜6日前が中心なので初回は小さく、日を経て対象化する） | `docker image prune -f --filter until=168h`（dangling 強制・作成が7日超のものだけ）+ `docker builder prune -f --filter until=168h`（`unused-for` の同義語＝7日間使用されていない cache だけ。最近使った cache は日付に関係なく残る）。tagged image・container・`volume prune` は一切なし（PAPER sandbox は volume 不使用契約） |
| `manual_challenge*` 日付付き兄弟 | 18MB（8/24） | pattern を完全一致から前方一致へ。age gate（21日）は個別判定、本体は mtime 次第で KEEP |

### Phase 2b（2026-09-23 追加承認: Tier 1 leftovers + AivisSpeech + soren-src）

オーナーが追加承認した3系統（すべて read-only で絶対パス参照ゼロを確認、`ps`/`/proc` 参照検査は helper 内で apply 時にも再実行）。

| 対象 | 実測 | 安全条件 |
|---|---|---|
| HOME 直下の検証残骸: `2026-08-11 05-35-22.mkv`(75.3MB)・`soren91-r97`(22MB)・`docich-soren91`(7MB)・`soren91-corner-verify`(5MB)・`docich-paper-strategy-315`(5MB)・`soren-phase1-*`(約0.4MB) | ≈115MB | `stale_paths` 固定 allowlist（絶対パス・glob なし）・7日 gate・参照プロセス0 のみ削除 |
| system `/tmp` の古い成果物: `s91test`(181MB, 9/18)・`soren91-phase1-rx.ts`(119MB, 9/13)・`issue303_*_recv.ts` 5個(約117MB, 9/13) | ≈417MB | 同上（`--sys-tmp` はテスト専用、production は `/tmp` 固定） |
| `soren/tmp/deploy`(75.7MB, 8/16)・`radio_quarantine`(10.7MB, 8/12) | ≈86MB | 既存 `stale_patterns` へ追加、21日 gate |
| `AivisSpeech-Engine` | **1.11GB** | **opt-in のみ**（`aivis_engine` 入力 / `AIVIS_ENGINE`）。VOICEVOX engine（稼働中のTTS）が intact なときだけ削除。全域 grep で参照ゼロ・process 0・8/13以降更新なしを実測 |
| `/home/ubuntu/soren-src`（soviet_now clone 2本目） | **1.05GB** | `stale_clones` に `path\|origin` 形式で追加。origin=`azumag/soviet_now` 一致・**dirty なら KEEP**・7日 gate・参照0 のみ削除 |

- **除外（実測で判明）**: `/home/ubuntu/build`（**配信 ffmpeg x11grab が18時間稼働中**、mtime が古くても live）、`/home/ubuntu/soren-persist`（`strategy/persist.sh` 参照）、`.cache/ms-playwright`（chromium 22プロセスが実使用中）。
- dirty check は `git --no-optional-locks status` で実行（通常の `git status` は `.git/index.lock` 作成で `.git` dir mtime を更新し、直後の freshness gate が自己矛盾するため。順序も freshness → origin → dirty に変更）。

- 実行順: merge 後に `reclaim / apply=false` で DEL/CMD 一覧を VM private log で確認 → `apply=true` → 前後の `status`（使用率・空き）と read-only `du` で削減を実測して本表へ追記。
- **実施済み（2026-09-23）**: PR #1000 merge → dry-run → apply を実行し、削減と保護パス生存を §5 承認記録へ実測追記した（84% → 80%、+1.49GB）。`until=168h` gate の効き目で docker の 5〜6日前 dangling は保護され次回以降に対象化するため、以後の定期 reclaim で漸減する。
- スコープ外（参照未検証のため次回以降）: `/tmp/s91test` 181MB、`soren/tmp/deploy` 75MB、`radio_quarantine` 10MB、home 直下の mkv 75.3MB・`build/` 38MB・`soren91-r97/` 22MB。opencode.db(#389) / strategy archive(#392) / Git 履歴重複 / bundle retention(#365,#394) は設計 Issue のまま。

## Staged general maintenance diagnostics (#2769)

`emergency-storage-reclaim.yml` は既存の general maintenance step（`storage_reclaim.sh`）を不変のまま残し、直後に別 step で `storage_reclaim_staged.sh` を gateway exec します。各 stage は独立実行され、失敗しても後続 stage は継続します。

出力は固定 enum のみです：

`stage=journal_vacuum|apt_clean|snap_disabled|snapd_cache|docker_prune|logrotate_install|logrotate_run|sys_tmp_test_artifacts result=ok|failed reason=none|sudo_denied|command_failed|not_present|skipped`

production exec の raw stdout/stderr は従来どおり VM private log に留めます。staged helper は各 stage 完了時に fixed enum だけの bounded evidence（`/tmp/docich-storage-reclaim-staged.json`、mode 0600）を書き、直後の read-only `diagnostics` が `storage_reclaim_staged` として返します。workflow は現在の GitHub run id/attempt と一致し、960 秒以内の evidence だけを受け付け、stage/result/reason の固定 grammar と最大32行を再検証してから step summary へ書きます。root-owned installed gateway が更新済みの環境では private log 末尾64KiBから抽出した bounded `output_enums` も併用しますが、通常 deploy では installed copy が切り替わらないため diagnostics evidence が active path です。固定 enum に合わない行、path、コマンド文字列、削減量、秘密情報は Actions へ返しません。summary の `staged_evidence_lines=0` は evidence 未到達または鮮度不足を意味し、stage 成功とは解釈しません。

`sys_tmp_test_artifacts` は `/tmp` 直下のテスト生成物 prefix（`vmops-gw-*` / `vmops-config-*` / `playwright_chromiumdev_profile-*`）と mkdtemp 6文字 suffix つき reviewed Node test 生成物と tempfile 8文字 suffix つき reviewed Python golden-export 生成物（exact prefix は companion scanner が正本）、固定 shape の `/tmp/devin-overflows-*/*/content.txt` を持つ overflow child directory、再取得可能な一時環境・checkout の固定 shape（`sudachi-venv`、`pytest-*venv*`、`docich-pr<number>-inspect`）、および固定 shape の再取得可能 cache file（`feat<N>_cache.pkl` / `ohlcv<N>_cache.pkl` / `bitbank_jpy_<interval>_<days>.json` / `free_strategy_*ohlcv_cache.json`）だけを対象にします。所有者が実行ユーザーである実ディレクトリまたは実ファイル、実行中プロセスの argv・cwd・fd 参照ゼロをすべて満たし、cache file は hardlink なしの場合だけ APPLY で削除し、判断できないものは保持します。通常 artifact は root と全 entry が1日停止、再取得可能な一時環境・checkout・cache file は7日停止が必要です。companion scanner `ops/vm_actions/scan_sys_tmp_test_artifacts.py` が entry 数上限つきで候補を列挙し、argv/cwd/fd を一括検査して ownership・非symlink・idle を出力直前に再検査します。helper は返された固定 shape だけを再検証し、APPLY 時は128件ずつ `rm` を batch 実行します。scanner 不在、scan 上限超過、参照検査不能、shape 不正は fail-closed で削除しません。scanner は production checkout の companion file なので、初回導入時は deploy 完了後に reclaim を実行します。`pytest-of-*` は共有親であり新しい session が途中で作られうるため、この stage では削除せず pytest 自身の保持処理へ任せます。overflow parent root、`worktree-rescue-*`、対象外の分析 JSON・証拠・汎用 venv はこの stage では削除しません。

staged helper は production gateway の `bash -e` 入力でも stage 単位の継続を保つため、先頭で errexit を外して各 command を explicit に判定します。旧 helper の exit 1 の中断 stage は、この staged enum 行から特定します（raw output / path は公開しません）。

## Hourly automatic sys_tmp artifact retention

`docich-agent-state-retention.timer` の固定 wrapper は、T3/Devin state retention に続いて `ops/vm_actions/sys_tmp_artifact_reclaim.py` も実行します。対象 shape・ownership・idle window・argv/cwd/fd 参照検査は `sys_tmp_test_artifacts` stage と同じ companion scanner が正本で、helper は scanner の scan-ready 出力を固定 shape へ再検証してからだけ削除または gzip 圧縮します。scanner 不在、scan 上限超過、参照検査不能、contract 外 path が1件でも出力された場合は fail-closed でその回の mutation を行いません。

自動化側の追加上限は1回500件、gzip入力256MiBです。圧縮は `gzip -1` で CPU burst を抑え、上限を超えた分は次回以降へ送ります。削除は symlink を辿らず、overflow parent root、`worktree-rescue-*`、固定 shape に合わない分析ファイル・汎用 venv・`pytest-of-*` は従来どおり対象外です。どちらの helper が失敗してももう一方は独立実行し、wrapper は最後に nonzero を返します。raw output と candidate path は VM private log だけに留め、JSON summary には固定 section・件数・byte だけを出します。

### ついたて将棋の検証データ（`/tmp/tsuitate*`）

`/tmp` 直下の名前が `tsuitate` で始まるファイル・フォルダは、**中身を含めて3日間更新が無ければ毎時の回収で削除**します（オーナー決定 2026-12-23）。圧縮せずに消し、元には戻せません。残したい結果は PR・Issue・リポジトリなど `/tmp` の外へ保存してください。

次のものは残します: 3日以内に更新された entry を含むフォルダ、実行中プロセスが開いている・引数に持つもの、`.git` を持つ作業フォルダ、symlink、hardlink のあるファイル、他ユーザー所有、1フォルダ1万 entry 超。`tsuitate-exp` など継続利用する評価フォルダの大きな出力は、従来どおり1日で gzip 圧縮します。
