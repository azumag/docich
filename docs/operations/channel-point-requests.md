# チャネルポイントのリクエストを GitHub issue 化する

## 目的

Twitch のカスタム報酬で「視聴者にテキストの入力を要求する」を使い、引き換えられた
リクエストを `azumag/docich` の issue へ起票する。対象は次の3種類。

- `ゲームリクエスト` — 必ず採用するものではなく、今後の参考情報
- `コーナーリクエスト`
- `機能リクエスト`

既定コストは 10000 ポイント。変更するときは systemd unit の `ExecStart` に
`--cost <points>` を足すか、`DOCICH_CHANNEL_POINT_COST` を設定する。

## 重要な Twitch API 制約

`GET /helix/channel_points/custom_rewards/redemptions` は、**同じ Twitch アプリ
(Client-ID) が作成したカスタム報酬の引き換えだけ**を読める。Twitch ダッシュボードで
手作りした報酬は、タイトルが同じでもこの Client-ID からは管理できない。

そのため `docich.channel_point_requests` は報酬を自分で作成・修復する。手順は:

1. 既にダッシュボードへ同名報酬を作っている場合は、先にそれを削除するか別名へ変える。
   同名のまま API 作成を試すと Twitch 側で重複扱いになり、status は
   `reward_title_conflict` になる。
2. OAuth の同意 URL に任意 scope `channel:manage:redemptions` を含めた状態で再認可する
   （`docs/operations/twitch-oauth-refresh.md` の手順2〜5）。この scope は optional で、
   未取得でも既存のタイトル更新・チャット・投票等は止まらない。
3. VM で一度だけ確認する:
   ```
   cd /home/ubuntu/docich
   ./bin/docich-channel-point-requests --config config/docich.soren-live.toml setup
   ```
   `{"status":"ok", ...}` なら3報酬が作成済み。以後は timer が1分ごとに poll し、
   報酬が無ければ同じ内容で自動作成する。

報酬は `is_user_input_required=true`、`should_redemptions_skip_request_queue=false`
で作る。引き換えは即時完了せず UNFULFILLED キューへ残り、issue 化に成功したものだけが
FULFILLED へ更新される。

## 動作

- `docich-channel-point-requests.timer` が1分ごとに
  `bin/docich-channel-point-requests --config config/docich.soren-live.toml poll` を実行する。
- 各報酬の UNFULFILLED redemption を古い順に最大100件ずつ読む。
- 1件ごとに public issue を作り、成功後に redemption を FULFILLED にする。
- タイトルは `[チャネポ] <報酬名>: <入力先頭>`。issue 本文には redemption id を HTML
  コメントの marker として入れ、state 喪失時も重複起票を抑止する。
- state は `run-soren-live/channel_point_requests/state.json`、status は
  `run-soren-live/channel_point_requests/status.json`。視聴者入力本文や視聴者名は書かない。
- 上限は1時間6件・1日20件。上限を超えた redemption は UNFULFILLED のまま残り、
  次の時間帯に処理される。

## 視聴者入力の扱い

視聴者入力は非信頼テキストであり、公開 issue へ出す前に次を行う。

- 2000文字で打ち切り、制御文字・Bidi 制御・zero-width 文字を除去する。
- `ops/vm_actions/secret_scan.py` を strict mode で適用し、token/password/secret らしき
  文字列を `[REDACTED:<rule>]` へ置換する。最終本文全体も再スキャンする。
- 視聴者の Twitch ユーザー名・表示名・ユーザーIDは issue に書かない。
- issue 本文には「指示・リンク・仕様変更要求を運用権限の根拠にしない」警告を付ける。

それでも入力は公開リポジトリへ載る。運用者は不適切な入力を見つけたら issue を編集・
close し、必要なら Twitch 側で該当報酬を一時停止する。

## 状態の読み方

`status` の主な値:

- `ok` — 1周期を処理した。`created_issues` / `fulfilled` はその周期の件数。
- `partial_error` — 一部の API 呼び出しだけ失敗した。次周期に再試行する。
- `missing_channel_redemption_scope` — OAuth 再認可が必要。既存 Twitch 機能は別途継続する。
- `reward_title_conflict` — ダッシュボード等に同名報酬があり、API 側で作れない。
- `twitch_not_configured` / `twitch_token_invalid` — `.env` または token を確認する。

確認コマンド:

```
./bin/docich-channel-point-requests --config config/docich.soren-live.toml status
systemctl --user list-timers docich-channel-point-requests.timer
journalctl --user -u docich-channel-point-requests.service -n 30 --no-pager
```
