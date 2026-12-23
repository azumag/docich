# ゲーム切替時の配信タイトル

ゲーム切替の確定後、既存のstream-category hookはTwitchカテゴリとタイトルを
同じ `update_stream_game.sh` 呼出しで更新する。Soren91の既存の直接同期経路も
同じ `viewer_title_args` を使う。

タイトルは現在ゲームの公開名と、進行・記録・挑戦内容を組み合わせる。
例: `[dayN] 半熟英雄 私が将軍と卵で城を攻略。次はどの城に赤い旗を立てるか`。
半熟英雄では現在のready runtimeとgame/runtime_id/generation/lease_idが一致し、
60秒以内のplaying観測がある場合だけ、その冒険の突破済み話数を使う。
停止・終局候補・曖昧な観測では現在進行とせず、検証済み過去記録、ゲーム固有の
挑戦文面の順にfallbackする。突破済みと次の目標を混同しない。
日数・日付の計算と140文字上限は既存Soren updaterが所有する。

文面は画面に出ている人格に合わせる。基本はチャンネル正本ペルソナ
(`src/docich/comment/prompts/comment_persona_main.md`、一人称「私」、ソ連愛と
西側への皮肉を短い一言に) で、説教にしない。soren91だけは画面のメリケンAI
(`src/docich/comment/prompts/comment_persona_soren91.md`、一人称「僕」) に
合わせ、別人格の声を重ねない。人格は語り口だけに効かせ、突破話数・記録・
次の目標という検証済みの事実は変えない。`--strategy` は40文字、クロス
プラットフォーム向けタイトルは100文字に収める。

`--activity` と `--strategy` は両方とも非空で明示し、運用見出し、PR番号、
チャート版、環境に残った戦略名を自動タイトルへ流さない。未知の追加ゲームは
検証済みgame IDだけを使う。カタログ追加時は公開表示名の回帰も更新する。

`config/games` に無いコーナー画面（`*-view`）は、`stream_category.VIEW_CATEGORIES`
（カテゴリ）、`VIEWER_GAME_NAMES`（公開名）、`stream_title_context.CHALLENGES`（文面）
の3つに登録する。登録が無いと更新がskipされ、前のゲームのタイトルがコーナー中
残る。画面を追加したときの登録漏れは `tests/test_stream_category.py` が検出する。

カテゴリ未設定ゲームのskip、ゲーム名検証、private log、独立transient unit、
既存lockによる非同時実行、API失敗でゲーム切替を巻き戻さない方針は維持する。
資格情報、配信エンコーダ、ゲーム入力、タイマー設定は変更しない。

配布済みファイルと常駐プロセスへのロード、Twitch公開表示の反映は別々に確認する。
反映のためにゲームを強制切替しない。次の自然な切替でタイトルとカテゴリを照合する。
手動タイトルや日次タイトル更新を恒久的に禁止する変更ではなく、次のゲーム切替で
上記の進行・挑戦タイトルに更新される。

## Record-aware title context

The switch hook can include bounded numeric evidence: Soren's durable best score,
or Hanjuku's recorded cleared-chapter count. A cleared chapter and the next
chapter goal are explicitly different. Current score, chapter-in-progress,
unadopted strategy proposals, private handoff text and generated prose are not
read as title claims. Missing, malformed, oversized or symlink evidence retains
the game-specific challenge fallback. An identity-matched ready generation selects one of three
reviewed wordings, stable for retries within that generation. Other game state
cannot select that wording. This is record-based variety, not proof of strategy
adoption or improved game performance. Strategy-feature metadata is still a
separate extension.

更新契機は既存のゲーム切替・コーナー復帰に加え、半熟英雄の**目標達成時**です。
半熟英雄だけは、ready runtimeの検証済み突破話数が増えたときに配信タイトルを
次の目標へ更新します（2026-11-09 オーナー判断）。カテゴリは変更せず
`--title-only` でタイトルだけを更新し、同じ突破話数では再送しません。
毎tickの常時更新ではなく、話数をまたいだときだけの有界な更新です。

## commit を伴わない復帰の再整合（#2673）

タイトルとカテゴリはゲーム切替の **commit 後の hook** だけが更新する。そのため、
commit を作らない経路では前のコーナーのメタデータが配信に残る。

- 復帰失敗（`rollback_failed`）後の手動 `failed -> idle` 遷移
- plane の外で再起動した背景 sorengame
- コーナー終了で復帰先が無く `idle` へ戻る stop（`previous_game` なし）

これを補うため、`corner_rotation.tick()` の先頭で
`stream_category.reconcile_stream_metadata()` を best-effort で呼ぶ。

- 意図するランタイム: `phase=ready` は commit 済みの `active.game`、`phase=idle` は
  状態ファイルを更新し続けている背景 sorengame（`game_state.json` が 120 秒以内）。
  それ以外の phase は遷移中なので何もしない。
- 直近の announce 記録（`run-soren-live/stream_metadata_last.json`）と同じ
  ランタイムなら再送しない。commit 経由の announce も同じ記録を更新する。
- 記録は game/status に加えて、半熟英雄だけ `generation:cleared` の
  突破話数マーカーを持つ。同じゲームでもマーカーが変わったときだけ
  `--title-only` で再送し、マーカーが読めない観測では再送しない。
- 送信失敗は記録して 300 秒 backoff。失敗が rotation の tick を止めない。
- 記録・判定は状態 enum・ゲーム名・検証済みの突破話数だけで、
  トークン・本文・応答bodyを残さない。

これは「配信中の常時更新」ではない。画面とメタデータが食い違ったままになる経路を
有界に自己修復するだけで、資格情報・エンコーダ・ゲーム入力・既存 lock の契約は変えない。
