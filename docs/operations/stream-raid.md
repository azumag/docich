# 配信貼り直し前の Twitch レイド

## 目的

Twitch の 48 時間強制切断、または日次 JST 12:00 の位相監査
（`games/soviet_now/workers/stream_noon_audit.sh`）で配信を張り直す 10 分前〜2 分前に、
フォロワーのうち配信中のチャンネルを 1 つ選んで Twitch レイドする。過去にこちらへ
レイドしてくれた人を保存し、その回数だけ優先する。

## 仕組み

- `docich-stream-raid.timer`（user unit、毎分）が
  `bin/docich-stream-raid tick --config config/docich.soren-live.toml` を実行する。
- `src/docich/stream_raid.py` は次を注入可能に持つ（HTTP・時計・乱数・出力関数）。
  1. `flock` で多重起動を防ぎ、`.env` の `STREAM_RAID_ENABLED`（既定は無効、
     1/true/yes/on のときだけ有効）と停止マーカー `tmp/state/docich_stream.paused` を確認する。
  2. `GET /helix/streams?user_id=<broadcaster>` で配信中のセッション ID と開始時刻を取る。
  3. 貼り直し時刻を計算する。48 時間切断は開始 + 48h。監査が有効
     （`STREAM_NOON_AUDIT_ENABLED=1` かつ `tmp/state/stream_noon_audit.paused` が無い）で、
     開始時刻の JST 正午からの循環差の絶対値が `STREAM_NOON_AUDIT_TOLERANCE_SEC`
     （既定 600）を超え、次の正午が 48h 切断より前なら正午を選ぶ。
  4. `planned-600 <= now < planned-120` の窓の内側だけで動く。外側ではフォロワー取得等を呼ばない。
  5. イベントキーは `<stream_id>:twitch_48h` または `<stream_id>:noon_audit:<予定時刻>`。`raided` / `unknown` / `starting` が保存済みなら
     何もしない。それ以外の失敗は窓が閉じるまで次の tick で再試行する。
  6. OAuth トークンを validate し、`channel:manage:raids` / `moderator:read:followers` が
     欠けていれば `scope_missing` でレイドしない。
  7. 候補は、まずクレジット（受信レイドの一意 ID 数 − 消費数）が 1 以上の人から配信中の人を
     ランダム順に探す。いない、または全員に拒否されたときはフォロワー一覧を cursor で最大 100 ページ取得し、
     配信中のフォロワーをランダム順にする。自分と重複は除く。優先者で成立したら
     フォロワー取得はしない。
  8. `POST /helix/raids` の送信前に状態へ `starting` を原子的保存する。200 で成功、
     401/429 はその tick を中止、その他の 4xx は次の候補へ（優先者・フォロワーそれぞれ最大 10 候補）、
     ネットワーク断・タイムアウト・5xx は成否不明として `unknown` で確定し二重送信しない。
  9. 200 のときは告知より前に、`raided`・相手・時刻と、クレジットがある相手なら
     `consumed + 1` を 1 回の原子的書き込みで保存する。
 10. チャット（`enqueue_chat`）と音声（`enqueue_audio_text`）へ告知を積む。必須語句
     「配信を張り直すためレイド致します」を含め、チャットは Twitch URL と必須語句を残して
     430 UTF-8 バイト以内に収める。音声は URL を読まず、取得できれば `GET /helix/users` の
     自己紹介を 80 字以内で足す。片方の失敗でも他方を試し、結果コードを状態に残す。

## 受信レイドの記録

Twitch IRC の `msg-id=raid` イベントを次のコマンドで追記する（先頭 `@` なしの
IRCv3 タグ文字列を標準入力から 1 件）。通常は `twitch_chat_daemon.sh`（soviet_now）が呼ぶ:

```sh
printf '%s' 'msg-id=raid;id=...;user-id=123;login=someone;display-name=Someone;msg-param-viewerCount=5;tmi-sent-ts=...' \
  | ./bin/docich-stream-raid record --root /home/ubuntu/soren
```

追記先は `<soren_root>/tmp/state/twitch_raids/received.jsonl`（追記専用の正本、
ディレクトリ 0700・ファイル 0600、`flock` + `fsync`）。壊れた行は読み飛ばす。

## 状態ファイル

`<state_dir>/stream_raid/state.json`（本番 `run-soren-live/stream_raid/state.json`、0600）。
トークンや HTTP 応答本文は保存しない。内容は `status` / `updated_at` / `consumed`
（user_id ごとの消費数）/ `events`（イベントキーごとの状態・相手・告知結果）/
`history`（直近 20 件）。JSON が壊れているときは `consumed` を 0 に戻さず
`state_invalid` で止まり、ファイルを上書きしない。

## 確認方法

```sh
./bin/docich-stream-raid status --config config/docich.soren-live.toml
systemctl --user list-timers docich-stream-raid.timer
journalctl --user -u docich-stream-raid.service -n 20 --no-pager
```

`status` は保存済み状態に、受信記録と `consumed` から計算した `credits` を足して表示する。

## 有効化

既定は無効。本番 Soren の `.env` に `STREAM_RAID_ENABLED=1` を書くまでレイドも告知もしない
（受信レイドの記録だけは常に行う）。timer は毎分 `.env` を読み直すので再起動は不要。
下の再認可も必要。

## 停止方法

- 恒久的に止める: `systemctl --user disable --now docich-stream-raid.timer`
- 一時停止（配信停止と同じ扱い）: `tmp/state/docich_stream.paused` を置く
- 正午監査だけ無効化: `.env` の `STREAM_NOON_AUDIT_ENABLED=0`（`1` 以外は無効）または
  `tmp/state/stream_noon_audit.paused` を置く
- 全体無効（既定）: `.env` の `STREAM_RAID_ENABLED` を消すか `0` にする

## 再認可手順

レイドには `channel:manage:raids` と `moderator:read:followers` の任意 scope が必要。
既存トークンに無い場合は `status` に `missing_optional_scopes` が並び、レイドは
`scope_missing` で止まる。`docs/operations/twitch-oauth-refresh.md` の
「初回設定・再認可の手順」に従って再認可すると、同意 URL に必要 scope と任意 scope が
まとめて含まれる。再認可後は `status.json` の `missing_optional_scopes` が空になったことを確認する。
