# 既設PAPER専用サービスの環境（AI環境ファイルとnew-cornerゲート）

関連: [#2083](https://github.com/azumag/docich/issues/2083)。

`docich-paper-corner.service` の古い手置き定義には、現行テンプレートの
`EnvironmentFile=-%h/.config/docich/paper-ai.env` がない場合がある。
rotation経由だけでなく専用timer経由でも同じ任意のcapability fileを参照できるよう、
正規deployの `ops/vm_actions/ensure_corner_rotation_timer.sh` で設定を補う。
PAPERの実実行経路をこの文書だけから確定したとは扱わない。

## rotation tickを回すunitは同じゲート環境を持つ（2026-12-23）

専用PAPER serviceは `paper-corner tick` から `CornerRotationManager.tick()` を呼び、
`docich-corner-rotation.service` と同じ全corner rotationを毎分判定する。毎分のlockを先に
取った方がそのtickでcornerを実際に走らせるため、dispatch元は2つのunitのどちらにもなる
（2026-12-23の本番journalで、meriken・jiji-news・tsuitate・ai-civ等は専用PAPER service側の
tickが実行していた）。

`DOCICH_NEW_CORNER_ENABLED=1` は `docich-corner-rotation.service` と `docich-webui.service` にだけあり、
専用PAPER serviceには無かった。このゲートが無いtickでは `kenbun` の `eligible()` だけが偽になる
（本番コードで変数あり/なしを実測。他の17 cornerは同じ）。固定一周の消化
（`_consume_timetable_choice`）は不適格なentryを台帳に何も残さず捨てる。2026-12-23 12:43に確定した
一周は先頭がkenbunだったが、13:13には専用PAPER service側のtickがdispatchしてmerikenが走り、
一周の残りにkenbunは無かった。捨てられた記録そのものは台帳に残らないため、これは上の実測と
journal・台帳の突き合わせによる推定である（修正後の本番実走で確認する）。

対策として、別のmanaged drop-in `docich-paper-corner.service.d/55-docich-rotation-env.conf` を
deployで補う。

```ini
[Service]
Environment=DOCICH_NEW_CORNER_ENABLED=1
```

- `50-docich-paper-ai.conf` は内容を変えない（本番に既存のファイルが byte 一致検査で止まらないよう、
  別ファイルにした）。
- 契約・拒否条件・原子的配置・再配置しない条件は50番と同じ。
- テンプレート `scripts/systemd/docich-paper-corner.service` にも同じ行を持たせ、
  `test_paper_corner_environment.py` が「rotation tickを回すunitは全て同じ行を持つ」ことを検査する。
  新しいunitがrotation tickを回すようになったら、同じゲートを持たせる。

## 配置契約

既設のregular file `docich-paper-corner.service` に対してのみ、user unit directoryの
`docich-paper-corner.service.d/50-docich-paper-ai.conf` を原子的に配置する。
内容は次の2行で、capability file自体を読んだり作ったりはしない。

```ini
[Service]
EnvironmentFile=-%h/.config/docich/paper-ai.env
```

- service本体、他のdrop-in、timerの定義・enable状態・mask、ユーザーの休止stateは変更しない。
  専用serviceが未配置なら何も追加せず、`/dev/null` へのmaskも保持する。
- managed drop-inの既存内容が同じなら再配置しない。内容の不一致、想定外のsymlink、
  不正なファイル種別はexit 42で拒否し、未知のローカル設定を上書きしない。
- 既存のrotation deploy処理による `daemon-reload` で設定が読み直される。
  専用PAPERのstart/restart/enable/unmaskは実行しない。進行中のtickの環境は変更せず、
  設定が使われるのは次の起動から。共通配信・音声の再起動も追加しない。
- unit directoryは既存hookどおり `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user`。
  capability fileの場所は既存テンプレートどおり `%h/.config/docich/paper-ai.env` である。
  ファイルがない場合はoptional指定により従来経路を維持し、AIを有効化しない。

## 本番での受入（コードの単体テストとは別）

レビュー・CI・main統合後の正規Actions/gateway経路で配備する。手動でこのhookを流す
手順へ置き換えない。専用serviceが稼働中でも、この修正だけを理由に再起動しない。

承認済みの読み取り経路から、既設の専用PAPER unitとrotationの現行名・legacy名について
`FragmentPath` / `DropInPaths` / `EnvironmentFiles` を確認する。
`paper-ai.env` の本文や `Environment` の全値をログやIssueへ出さない。
別のdrop-inが後から設定をリセットしていないこと、実際の次回tickがどのunitを経由したかは
本番の読み取り記録で別途照合する。mask/未配置を「AI環境反映済み」と扱わない。

その照合後、既存の承認済み `paper_ai_canary` → `paper_ai_enable` の手順へ進む。
このコード変更やCI成功だけで、canary成功・AI有効化・本番での利用を主張しない。
コミットのrevertだけでは既設drop-inは削除されない。撤去が必要なら、managedファイルの
一致を確認する限定的な変更を別途レビューし、任意のdrop-inをまとめて削除しない。

## 回帰検証

`python3 -m unittest discover -s ops/vm_actions/tests -p 'test_paper_corner_environment.py' -v`

実際のdeploy hookを隔離したHOME/設定ディレクトリで実行し、strictなsystemctl stubで
専用PAPERへの操作を拒否する。旧rotation、移行後、epoch分岐、再実行、未配置、mask、
リンク、設定衝突、原子的配置の失敗、reload失敗、XDG設定を検証する。
rotationのtemplateとmigration helperはこのテストではfixtureであり、移行本体の検証は
既存 `test_corner_rotation_migration.py` に委ねる。systemdが利用可能なら静的verifyも行う。
本番のプロセス継続や実効環境を実測するテストではない。
