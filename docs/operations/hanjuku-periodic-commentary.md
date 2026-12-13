# 半熟英雄の定期実況（15分ごとの進行レポート）

半熟英雄のプレイ中、およそ15分に1回、進行・直近の決定・確認できた出来事を
LLMに整理させて読み上げる。チャットやSorenコメントは投稿しない。入力BOT
（`brains/hanjuku/bot.py`）は生成にも音声I/Oにも関与せず、cornerの観測ループが
スケジュールと材料収集だけを担当する。

## なぜBOTではないか

操作BOTは1.5秒ごとの判断に集中し、生成待ちや音声I/Oをしてはいけない。
定期実況は「試合の進行を俯瞰する」処理であり、判断材料でも入力でもないため、
`retro_corner._wait_hanjuku` から独立した一回workerとして起動する。
BOTが落ちても、BOTを再起動しても、定期実況の都合で入力が止まらない。

## 設定

`config/games/hanjuku-hero.toml`:

```toml
[hanjuku.periodic_commentary]
enabled = true
interval_s = 900          # 15分。300〜3600
retry_s = 300             # 生成失敗・重複時の再試行。60〜1800
generation_timeout_s = 300 # 1回のLLM呼出しの上限。5〜360
max_attempts = 1           # 1回の生成で2候補。失敗時は次の間隔で再試行
agents = "opencode-go:deepseek-v4.1-flash,..."  # 空なら従来の共通chain
persona = "ソ連の放送局の現場解説員。淡々とした「です・ます」調で戦況と戦略意図を解説し、乾いた官僚ジョークは自然にハマるときだけ一度添える。…"
```

`persona` は実況の語り口を固定する最大500文字の説明。事実を曲げる権限ではなく、
報道スタイルとユーモアの温度を揃えるためのもの。
既定は「ソ連の放送局の現場解説員」で、淡々とした「です・ます」調の報道スタイルのまま、
半熟ボットの戦況と戦略意図を視聴者にわかりやすく解説する。将軍を同志、城を人民の拠点、
兵站を五カ年計画と呼ぶ乾いた官僚ジョークは、戦況に自然にハマるときだけ文末や合間に
軽く1回添える。ソ連史の事実を毎回1つ重ねる強制ルールは持たない。
`config/games/hanjuku-hero.toml` の `persona` は既定値を上書きするため、運用中の
文面を変えるときは既定値と設定値の両方を揃える。

`enabled=false` で新しい要求を止める。workerは生成前・配送直前に実設定を
読み直すため、生成中の無効化は配送前に無音へ落ちる。音声queueや配信は
再起動しない。設定の変更は、次にcornerがdueを確認した時点で反映される。

## いつ話すか

- corner開始から `interval_s` 後が最初の期限。以後は最後に読み上げた時刻から
  `interval_s`。
- 期限に達しても `phase=battle` の間は最大 `DEFER_MAX_S=180` 秒まで待ち、
  30秒刻みで再確認する。戦闘が長引く場合は期限後180秒で話す。
- 生成・検証・配送の失敗は `retry_s` 後に再試行する。2回続けて失敗したら
  次の通常間隔まで待つ。
- 材料がない、ランが終了した、runtime identityが変わった場合は無音。
- 決まった時刻に必ず話す保証はない。LLMの失敗、queueの混雑、重複判定で
  間隔が空くことはある。

## 材料（whitelist）

`hanjuku_run.json`、`hanjuku_progress.json`、`hanjuku_bot.json` のpolicy、
`hanjuku_decisions.jsonl` の直近windowから、次の項目だけをboundする。

| 項目 | 内容 |
| --- | --- |
| `progress` | クリア済み章、現在章、年、月、chart edition |
| `window` | 経過分、window内の戦闘数・勝・敗・城の獲得・城の喪失・出撃数 |
| `events` | 直近の戦闘結果、城の所有変更、出撃、月次計画、購入、補充、chart調整など最大3件（プロンプトでは状況として最大3件） |
| `focus` | この15分の戦略判断を1件。切り札、出撃、防衛、経済、チャート、戦闘のいずれか。可能なら後続の `outcome`（出撃/戦闘結果）を付ける |
| `current` | focusに必要な現在戦闘・現在の狙い・経済だけ。通算成績は出さない |

`current.economy.captured` は現在の所有観測が `own` の城だけを使い、過去の喪失listを
そのまま現在の保持城として出さない。
raw OCR、`reason`、`decision_id`、runtime identity、path、自由文の内部判断は
材料に入れない。出来事は決定ログのwhitelist済みfieldだけを使い、計画
（`order_start`など）と確認済み結果（`battle_result`、`castle_*_observed`、
支払い済み補充）を区別する。

## LLMに考えさせる

1回の要求で、3〜4文・180〜280文字（検証は150〜320文字）の候補を2つ作らせる。
事実の列挙ではなく、次の構成で「ボットの戦略意図」を解説する（解説8：キャラ2）。

1. 1文目（戦況の結論）: この15分で一番大きな動きや流れ（攻勢・防衛・停滞・準備など）
2. 2〜3文目（戦略意図）: `focus` と `current` をもとに、なぜその判断（出撃見送り、
   増築優先、防衛固め、進軍など）を選んだのかを戦略の言葉で噛み砕く
3. 結び: 次に注目すべきポイント。`current.order` がある場合だけ「次は〜」と言及し、
   最後に放送局らしい乾いた一言を添える

`focus` の将軍・城・札は2文目までに一度名指しする。名前（将軍・城・札）はfocusと
背景を合わせて最大4つ、数字は戦況が伝わる主要な1〜2個に絞る。HPに触れる場合だけ
「開戦時」「終了時」を明記する。細かい数値の羅列、装飾語の重ね掛け、同じ語の反復は避ける。

全文を「です・ます」調で統一し、同じ文末を連続させない。「〜でしょう」のような丁寧な
語尾は許可する。一般的なカタカナ語（ボス、ピンチ、ペース、ラインなど）は自然な日本語と
して使ってよい。絵文字・Markdown・URLは使わない。

「まだ分からない」「確認できていません」などの留保や、「切り分けられません」
「答え合わせ」などの分析口調は書かせない。観測できた事実とボットの意図だけを述べる。
「評価したいのは」「課題は」「見どころです」などの評論定型や、「指示を配ってから」の
ような手順の前置きも使わない。

`focus` は決定ログから、切り札・出撃・防衛・経済・チャート・戦闘の6カテゴリを
対象に1件選ぶ。後続の `order_launched` / `battle_result` が同じ将軍・城・敵に
紐づく場合は `focus.outcome` として付け、判断と結果を一つの話にする。
直近12回の `focus_history` で使ったカテゴリを避け、最も古いカテゴリを優先する。
同じカテゴリ内では `outcome` のある候補を優先する。候補がない場合は
`current.order` を「次の狙い」として使う。
`focus.humor` にはカテゴリ別のソ連ネタの方向（計画経済の配分、五カ年計画の輸送、
冬将軍と赤旗、集団農場の配給、ペレストロイカ、政治局の前線指揮）を付けるが、
毎回入れる必須項目ではなく、自然にハマるときだけ参考にする。
これにより、毎回同じ機能の解説になることを抑える。
`focus_clear` は、具体的な将軍・城・札があるfocusで、その名前が最初の2文に
ない候補を拒否する。言及する固有名詞が4個を超える候補も拒否する。
直近の読み上げから10分未満の再試行では生成せず、最低10分の材料が貯まるまで
待つ。「この4分」のような短すぎる振り返りを避ける。
`current` はfocusに必要な項目だけを残す（戦闘focusならbattle、出撃/chartなら
order、経済focusならeconomy）。通算成績は材料から外す。

プロンプトには `persona`、直近8件の読み上げ済み本文、whitelist済みの状況、
そして構成と温度感を示すOK例2本（準備・戦略判断／戦闘・押し込まれ時）を渡す。
どの候補も「状況」にない将軍名・城名・札名・数値・勝敗・城の出入りを使えない。

## 毎回同じ文にしない保証

配送済み本文はruntime内の `hanjuku_periodic.json` に最大24件保存する。
候補はNFKC正規化して空白・句読点を除き、次のいずれかで「似すぎている」と
判定したら採用しない。

- 150文字未満の短い実況では先頭8文字が同じ
- 4文字shingleのJaccard類似度が0.35以上
- 4文字shingleのcontainmentが0.65以上
- 最長共通部分文字列が `max(12, 短い方の12%)` 文字以上

長い実況では章・年月・将軍名などの事実句が共通するため、先頭8文字だけで
即棄却せず、全体のshingle重複と長い共通部分列で判定する。

2候補のうち、直近24件のどれともこの基準を超えないものだけを採用し、
複数あれば最も類似度が低いものを選ぶ。全滅ならその回は無音（`duplicate`）にし、
次の通常間隔で新しい状況から作り直す（`max_attempts=1` の運用設定）。
したがって「読み上げた定期実況どうしが基準以上に似ている」状態は作らない。
文章の意味的な同一性を数学的に保証するものではなく、文字列レベルの
反復を決定的に防ぐ契約である。

## 事実検証

LLM出力はJSON `{"texts":["...","..."]}` に限定し、各候補を次で検証する。

- 文字数は150〜320文字（生成の目標は180〜280文字）。3文以上あり、
  箇条書き・番号付き列挙を含む候補は拒否する。文章の深さや因果の有無は
  プロンプトで求め、語彙の機械判定では落とさない。
- 将軍名・札名として使うカタカナ語は、材料の名前に一致する場合だけ許可する。
  一般的なカタカナ語（ボス、ピンチ、ペース、ライン等）は自然な日本語として許可する。
  城名は「〜城」の直前の名前を材料に一致させる。
- focusの具体名（将軍・城・札）が最初の2文にあり、言及する固有名詞が4個以下である。
- ソ連・共産主義のマーカー（同志、人民、五カ年計画、赤旗、ペレストロイカ等）は
  0〜3回、異なる語は2種類まで。ジョークは任意であり、0回でも拒否しない。
  4回以上または3種類以上はネタ過多として拒否する。
- 歴史用語（大粛清、飢餓、収容所、チェルノブイリ等）は、モデルが自分から持ち出した
  場合に限り、「史実」「歴史」「当時」「ソ連」「19xx年」などの歴史的文脈を伴うときだけ
  許可する。ゲームの将軍・城に帰属する形や、事実の否認・美化・犠牲者の嘲笑は
  `history_ok` で拒否する。プロンプトは史実の引用を強制しない。
- `style_ok`: 「評価したい」「課題は」「見どころ」「楽しみです」「応援しましょう」
  などの評論定型が2回以上、留保・分析口調（「確認できていません」「切り分け」
  「答え合わせ」等）、装飾的な比喩が3回以上ある候補は拒否する。
  120文字を超える文がある候補も拒否する。「〜でしょう」は許可する。

候補選別は **strict → focus → persona → grounded** の順で行う。

1. strict: grounding + focus + persona + style をすべて満たす
2. focus: grounding + focus + style（ペルソナ表現が薄い候補）
3. persona: grounding + persona + style（焦点が最初の2文にない候補）
4. grounded: groundingだけ満たす

strictが全滅しても、groundingを満たす生成文が1件でもあれば読み上げる。
無音になるのは、groundedも全滅した場合、生成失敗、重複だけである。
ペルソナや焦点の厳密さより「読み上げが止まらないこと」を優先するフォールバックで、
どのtierを採用したかは `hanjuku_periodic_commentary.jsonl` の
`validation_fallback` に残す。固定文へのfallbackは行わない。

- 「〜城」の直前の名前、`将軍`・`札`・`カード` の直前のカタカナ名も材料に一致させる。
- 数字はまず項目別のcontextで照合し、通らない場合もsnapshot内の整数値・
  list件数と一致すれば受理する。章クリアだけは `cleared` と厳密に照合する。
  材料にない数字は拒否する。
- 勝敗は `battle_result` の対象・勝者・敗者と一致する場合だけ許可する。
  window集計の「3勝1敗」はwindowの数値と照合し、省略された集計表現は集計一致を
  条件に許可する。
- 城の占領・奪還・喪失は `castle_*_observed` と一致する場合だけ許可する。
  「占領も喪失もありません」はゼロ主張として扱う。未来の「奪還へ」は
  目標表現として所有claimから外す。
- 死亡・戦死・全滅・撃破・ゲームオーバーの断定は拒否する。
- HPは将軍名と「HP」または「体力」を伴い、「開戦時」「終了時」が観測時点に
  対応する場合だけ許可する。

この検証は自然文の真偽を完全に証明するものではない。材料の範囲と短い出力に
限定して、誤った断定・名前・数値の混入を抑えるための契約である。

## 配送

`hanjuku_narration.deliver_periodic` が既存の `_deliver` と同じfence
（game/runtime/generation/lease/期限、終了・世代不一致の拒否）を通し、
Sorenの既存 `enqueue_audio_text` に `context=hanjuku_commentary` で渡す。
チャット投稿、Sorenコメント、配信の再起動は行わない。読み上げ開始済みの音声を
途中で切らない。

## runtime内のファイル

| ファイル | 所有者 | 内容 |
| --- | --- | --- |
| `hanjuku_periodic.json` | corner | 次回時刻、seq、pending、直近本文、失敗回数 |
| `hanjuku_periodic_request.json` | corner | 1回分のidentity・期限・状況・直近本文 |
| `hanjuku_periodic_result.json` | worker | status、text（enqueued時のみ）、試行数 |
| `hanjuku_periodic.lock` | worker | 同時起動を1つに限定するflock |
| `hanjuku_periodic_worker.err` | worker | 起動直後の失敗tracebackだけ |
| `hanjuku_periodic_commentary.jsonl` | worker | requested / generated / applied / delivered の固定event |

診断では、同じruntime identityの `hanjuku_periodic.json` の
`last_attempt_at`・`pending_seq`・`last_result_seq`・`next_at`・
`recent_texts` の件数と、`hanjuku_periodic_result.json` のstatusを見る。
本文・prompt・provider出力は診断へ出さない。

## 生成経路

`scripts/hanjuku_scene_generate.sh` を既存のまま使う。Sorenの
`eloop_lib.sh`、`ai_generate_list 'RADIO:hanjuku-commentary'`、
`BATCH_COMMENTARY_AGENTS` → `RADIO_AGENTS` → `AI_COMMON_AGENTS` の
実効設定を再利用し、モデル・provider・queue・backoffを新設しない。
生成は `OwnedSceneProcess` のsubreaper配下で設定上限（既定90秒、運用設定は300秒）に制限し、timeout後は
今回の子孫だけを終了する。入力processは待たない。

## 配備後の確認

1. corner再起動後、`[hanjuku.periodic_commentary] enabled=true` を読み込む。
2. 15分後に `hanjuku_periodic_request.json` のseqと
   `hanjuku_periodic_commentary.jsonl` の `requested` を確認する。
3. workerの `generate_started`、`generate_succeeded`、`deliver_enqueued` と
   `hanjuku_periodic_result.json` のstatusを順に確認する。
4. `hanjuku_narration.jsonl` の `context=hanjuku_commentary` と
   Soren側の `narration_playback` started/completedを照合する。
5. 連続2回の本文を比較し、Jaccard・containment・LCSが基準未満であることを
   確認する（重複時は `duplicate` で無音になっていること）。
6. 各回が事実の列挙ではなく、「戦況の結論→ボットの戦略意図→次の見どころ」の
   構成になっていることを聴取で確認する。

`deliver_enqueued` は共有queueへの投入成功であり、実際に聞こえたことや
Soren側の再生完了を意味しない。本文の事実性・聞こえ方は実測で別に確認する。

## スピードラン側のコピー

`src/docich/hanjuku_speedrun/hanjuku_periodic.py` と
`config/games/hanjuku-speedrun.toml` は `tools/hanjuku_speedrun_fork.py` が
`src/docich/hanjuku_speedrun/FORK.json` の `source_commit` から生成するコピーで、
手で編集しない（凍結前の生成物契約）。現時点のコピーは作成時の
`source_commit` に固定されているため、この節の実況仕様の変更は、
次にスピードラン側を再生成したとき（凍結時の同期を含む）に反映される。
再生成は元コーナーの変更をまとめて取り込むので、実況だけを反映する目的では
`generate` を単独実行せず、`FORK.json` の更新として扱う。

## 制約

- LLMのprovider chainが使えない環境では無音。固定文へのfallbackはない。
- 15分ごとに必ず話す保証はない。重複・材料不足・queue混雑で間隔が空く。
- 直近24件との文字列類似だけを保証し、意味的な新規性は保証しない。
- 一般的なカタカナ語を許可したため、`将軍`・`札`・`カード` を伴わない架空の
  カタカナ人名は文字列検証だけでは防げない。プロンプトの事実厳守と
  `focus_clear` の焦点名検証で抑える。
- 実装はcornerプロセスの再起動で読み込まれる。生成workerは毎回新しいprocess。
- 本文は音声のみで、配信のチャット欄やSorenコメントには出ない。
