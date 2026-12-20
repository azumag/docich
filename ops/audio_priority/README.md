# 配信音声経路の優先度維持 (docich#1811)

本番VM(4コア)はCPU圧力(PSI)が約70%に達し、ゲーム音を出すRetroArchのメインスレッドが実行時間の2倍以上CPU待ちになって、
PulseAudioへ届く音に数十〜百数十msの無音欠落(ぷつぷつ)が入っていた。エンコーダ入力(`soren_null.monitor`)を録音して
測った(変更前 92秒に7回、RetroArchのnice -10後は 8→0→3回で欠落も短い)。

## cgroup v2 cpu.weight (2026-12-21 追加)

nice だけでは scope/cgroup をまたぐCPUの取り合いを制御できない。カーネルは root cpu cgroup 以外に
いるタスクの autogroup を参照せず(`kernel/sched/autogroup.c` の `task_wants_autogroup`)、cgroup v2 では
cpu.weight の階層積だけが取り分を決める。実機の対照実験で、nice -10 の RetroArch は全飽和下で
実行時間が半減し(976ms/20s)、autogroup nice -15 は全く効かず、tmux scope の cpu.weight=1000 で
自然需要のほぼ全量(2017ms/20s)を確保できることを確認した。したがって優先度維持は2層で行う:

1. `priority.py` が RetroArch の属する tmux-spawn scope の cpu.weight を 1000 に保つ
   (scope 名は transient なので走査で発見して追随。上げる方向にだけ作用し、パスは所有者UIDの
   tmux-spawn scope だけに厳密検証で限定し、readback で検証する)。
2. systemd drop-in で固定的なweight配分(インストールは `ops/vm_actions/install_audio_cpu_weight.sh`):
   - `soren-runtime.service` = 20(AIバースト源は譲る)
   - `docich-stream.service` = 1000(配信エンコーダ)
   - `user@<uid>.service` = 1000(ユーザーマネージャ全体をSSHセッションより優先)

unit の `ProtectControlGroups=yes` は weight 書き込みに cgroupfs への書き込みが要るため外してある。
書き込み先はカーネルの所有権チェックと priority.py 側の二重の限定で、ubuntu 所有の委譲済み
tmux-spawn scope の cpu.weight だけに制限される。

`priority.py` は5秒ごとに次のプロセスの全スレッドを nice -10 に保つ。優先度を上げる方向にだけ作用し、所有者・comm・引数が一致したものだけを触る。

| 分類 | 条件 |
|---|---|
| retroarch | comm=`retroarch` |
| pulseaudio | comm=`pulseaudio` |
| encoder-ffmpeg | comm=`ffmpeg` かつ引数に `x11grab` と `flv`(短命のPNGキャプチャは対象外) |
| twica-feeder | python の実行モジュールが `docich.twica_encoder` / `docich.twica_ffmpeg` と完全一致（`-c`やスクリプトへの単なる引数は除外） |

コーナー切替でRetroArchが作り直されても、次の周期で追随する(それまでの数秒はnice 0)。

## 権限
`User=ubuntu` に `CAP_SYS_NICE` だけを付ける(rootでは動かさない)。スクリプトはrootが所有し、ubuntuが書き換えられない場所に置く。
対象UIDは起動時に `ubuntu` のユーザー情報から解決し、環境ごとのUIDの違いに追随する。
unitの `[Install]` / `WantedBy=multi-user.target` により、`enable` 後はVM起動時にも開始する。

適用直前にもプロセスの所有者・名前・引数・開始時刻、スレッドの所属・所有者・開始時刻と現在niceを確認する。
走査後に終了・再利用された対象や、既に高い優先度へ変更された対象はスキップする。
これらの読み取りと `setpriority` は原子的ではないため、最後の確認直後の終了・再利用・同時変更まで完全には防げない。

## インストール(root)
正規手順はレビュー済みの固定スクリプト(2026-12-21 以降。drop-in と keeper を一括で入れ、全writeをreadback検証する):
```bash
sudo bash /home/ubuntu/docich/ops/vm_actions/install_audio_cpu_weight.sh
```
参考・個別に入れる場合の手順:
```bash
install -d -m 0755 -o root -g root /usr/local/libexec/azumag-vm-ops /usr/local/libexec/azumag-vm-ops/audio_priority
install -m 0755 -o root -g root ops/audio_priority/priority.py /usr/local/libexec/azumag-vm-ops/audio_priority/priority.py
install -m 0644 -o root -g root ops/audio_priority/docich-audio-priority.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now docich-audio-priority.service
python3 /usr/local/libexec/azumag-vm-ops/audio_priority/priority.py --once --dry-run   # 何をするかの確認
```

## 戻し方
`systemctl disable --now docich-audio-priority.service`。既に上がったnice値は対象プロセスの再起動で元に戻る(即時に戻すなら `renice -n 0 -p <tid>`)。
cpu.weight の配分を戻す場合は `/etc/systemd/system/soren-runtime.service.d/cpu-weight.conf`、`/etc/systemd/system/docich-stream.service.d/cpu-weight.conf`、`/etc/systemd/system/user@<uid>.service.d/cpu-weight.conf` を削除して `systemctl daemon-reload`。keeper が scope に書いた weight は scope の終了とともに消える。

## 確認
- 稼働: `journalctl -u docich-audio-priority -f` に `reniced pid=... kind=...` が(変更があるときだけ)出る。
- 起動時に解決したUID・nice・周期を記録する。終了済み対象は無視し、`EPERM` / `EACCES` などは `warning` として記録する。
  同じ操作・errnoの警告は初回と60秒ごとまでに抑える。警告には引数や配信先を含めない。`--once` はこれらのエラーがある場合に終了コード1を返す。
- 効果: `parec -d soren_null.monitor --rate=48000 --channels=2 --format=s16le --raw` を録り、前後が鳴っている無音(2ms〜300ms)を数える。
  PulseAudioの `q overrun` ログ件数は間引かれ、音の欠落とも限らないので指標にしない。
- 正規の観測経路(§10): read-only `diagnostics` の `audio_priority` セクションが、root所有コピーと配備ツリーのSHA-256一致、
  service の enabled/active、keeper プロセス、対象スレッドのnice、journal要約(24hの reniced/warning件数)、
  半熟ミラーの実効 framerate を返す。`audio_gaps` セクションは固定ヘルパーによる92秒測定の投影を返す。
- `targets.<kind>` は `present` / `processes` / `threads` / `max_nice` / `at_target` に加えて `cgroup`
  （その kind で最初に見つかったプロセスの unified cgroup パス。`/` 始まり・256文字上限・
  `[A-Za-z0-9/@._:-]` のみ。それ以外は `null`）を返す(#2008)。目的は、共有 PulseAudio が
  `soren-bgm.service` または `docich-bgm.service` の cgroup 内に居るか（=その unit の再起動で
  巻き添えに kill される配置か）を **再起動前に read-only で判定できる**ようにすること。
  PulseAudio がいずれかの BGM unit cgroup に居る場合は、固定 enum の `bgm_cgroup_owner`
  （`soren` / `docich`）も返す。2026-10-11 05:55/08:05 の音声喪失はこの配置が原因だった。
  `cgroup` は所有配置の事実だけを示し、音声が正しく鳴っていることの証明ではない。
- 92秒測定の実行: owner-only workflow「VM operations」の `operation=audio_gap_measure`, `target=production` が
  `ops/vm_actions/run_audio_gap_measure_once.sh` を実行し、collector の `audio_gaps` 投影だけを返す
  (生録音やコマンド出力はVM外に出ない。モニターに音が流れていない場合は0件ではなく測定失敗になる)。
