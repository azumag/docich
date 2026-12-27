# AI文明観察日記 — MoYoGarden定点観察（企画・bounded入力契約段階）

## 2026-12-27 ドキュメンタリー番組化（オーナー依頼）

「何をやっているか分かりにくい」というオーナー指摘を受け、数値ダンプ中心の並びを
ドキュメンタリー番組の構成へ組み替えた。

- **エピソードタイトル**: `title` を `AI文明観察日記 第N回『タイトル』` にする。
  N は永続レコードへ保存する単調カウンタ `episodeNumber`（同一 tick の再観測では据え置き、
  観測 tick が進むと +1。旧レコードは `metricsHistory` と `journal` の長い方を種値にする）。
  タイトルは今回の topics の先頭 kind から決定論的に選ぶ
  （`_episode_title`。LLM 不要・トピックなしは「静かな観測窓」）。
- **前回のあらすじ**: 新セクション `previousEpisode` を先頭（start の次）に追加。
  前回レコードの `journal` 末尾エントリから「前回の観測（tick N）: 人口 M 体…」と
  直近トピック最大3件のバッジ付き見出しを再構成する。前回記録が無い場合は初回放送
  として明示する。読み上げは `previousEpisodeNarration`。
- **文明新報スタイルの見出し**: `topics` の各行を `title（kind）` から
  `◆バッジ title`（例 `◆誕生`・`◆移住`・`◆資源`）へ変更し、生の kind 文字列を
  画面に出さない（`_HEADLINE_BADGES`）。
- **今日の主役**: `individualSpotlights` の先頭の継続追跡個体を
  `★ 今日の主役:` として目立たせ、継続視聴のフックにする。
- **セクション順**: あらすじ → 前回からの変化 → 出来事 → 主役 → 地図 → 予測答え合わせ
  → 週次まとめ → 年表 → テレメトリー（currentMetrics/resourceCensus）→ 分析系、の
  物語経路に並べ替えた（`AI_CIVILIZATION_OBSERVER_SPEC`）。`previousEpisode` は
  `required_fields` に追加済みで、欠落時は fail-closed。

## 2026-12-27 全画面表示（オーナー依頼）

AI文明観察は配信ネイティブの情報画面として、`display.width/height`（本番 1280×720）が
既知なら映像を全画面 `(0, 0, width, height)` に提示し、コーナー中だけステータス枠・
通知枠を覆う（見聞・天気予報・AI探偵ミステリー等と同じ例外。`AGENTS.md` の
「配信ネイティブの情報画面」リストに追加済み）。実装は
`AiCivObserverProgramViewAdapter` が `NewCornerProgramViewAdapter` の
`fullscreen_display=True` を使うだけで、枠の位置・サイズの変更や復帰専用経路は追加しない。
ビューHTMLは `new_corner_view` 共通の 960×540 基準スケーリングで縦横比維持して拡大する。
`display.width/height` が無い環境では従来の `viewport` へ fallback する。

## 2026-12-24 全フレームの読み上げを自然な日本語解説へ変更

フレーム読み上げが画面表示用の生テキスト（sparkline のブロック文字、`tick` / `→` / `+2` などの記号、
`resource_depleted` 等のイベント種別、英語の技術用語、長い limitations）をそのまま読んでおり、
音声の内容が分かりにくかった。AI文明観察の全フレーム（start / 各セクション / end）に、
表示テキストとは独立した読み上げ用の自然な日本語 `*Narration` を用意し、
`progress_frames` が `summaryNarration` / `endNarration` も含めて `frame.narration` に載せる。
LLM narration がある場合は summary / whatChanged / whyItMatters / nextFocus の文章を優先し、
それ以外は決定論的な日本語要約を使う。表示用の metrics・sparkline・技術テキストは変更しない。
地図の読み上げも地域ID・tick・記号の説明を避け、中心と周辺の生存個体、注目イベントの位置を日本語で説明する。

## 2026-12-23 画像地図と音声解説つきシミュレーション表示

`worldMap` / `haloWorldMap` は従来のASCII文字列を互換用に残しつつ、同じ検証済みレイヤーから
bounded な構造化データ `worldMapVisual` / `haloWorldMapVisual`（最大64x32、地形・構造物・個体・
トピック位置）を生成する。ビューはこのデータを canvas 上の画像として描画し、地形・構造物・
生存個体・トピックを色分けして、観測スナップショットのシミュレーションとして常時表示する
（非リアルタイムの可視化である旨を地図上に明記する）。合成地図が利用できない場合は
`haloWorldMapVisual = null` とし、従来の説明へフォールバックする。

`audio_enabled = true` でフレームごとの音声解説を有効化した。地図フレームはASCII文字列を
読み上げず、日本語の `worldMapNarration` / `haloWorldMapNarration` を読み上げる。音声は
`new_corner_manager` の共通ナレーション経路で active frame と同期し、全フレームの読み上げ
完了時点（または既存の上限時間5分）でコーナーを終了して元の画面へ復帰する。

## 2026-12-15 実装状況（#1705 bounded production slice）

runtime だけでなく、GameSwitch/newcorner へ乗る bounded production slice を実装した。
現在の実装は `GET /api/meta` / `GET /api/health` / `GET /api/world/snapshot` のみを使う。
上流の `/api/events` は activity を記録し得るため **呼ばない**。snapshot には
`x-moyo-prefetch: 1` を付け、同じ公開イベント配列を前回 tick で local filter する。

実装済み: passive GET client、差分選定、決定論的な観察日記 record、generic overlay payload、
manual-only production catalog、shared GameSwitch lifecycle、公開後の差分保存、bounded direct-API narration。
narration は非空の `narration_agents` direct API chain だけを使い、入力は決定論 diff/topic/health に限定する（空なら決定論日記のみ）。
LLM が書き換えられるのは summary / whatChanged / whyItMatters / nextFocus の文章だけで、metrics、topic選定、
provenance、citation、caveat は決定論側が所有する。生成失敗・課金ゲート未設定・不正出力では決定論日記へ fallback し、
record の `production.narrationStatus` に結果を残す。
2026-12-15 追記: 人口の bounded 時系列を `metricsHistory`（最大24点）として保存し、観測 record の主要指標へ
直近最大12点のコンパクトな text graph（sparkline）を出す。LLM narration にも同じ順序付き人口履歴だけを入力する。
同日追記2: snapshot の tiles / structures / living agents から bounded ASCII 地図（最大64x32）を決定論的に描画し、
`worldMap` frame として表示する。地形を基底、構造物、living agent の順に重ね、座標不正や tile 欠損では fail-closed。
同日追記3: 位置を持つ今回の topic event を `1`-`3` で同じ地図へ重ね、topics frame の順序と対応づける。position のない event は描画しない。
同日追記4: 前回観測の machine-readable な注目条件を最大3件 `predictionSeeds` として保存し、次回観測で
新規個体の残存、消失個体の再出現、人口変化、event kind の続報件数を deterministic に答え合わせする。
個体追跡 seed の ID は種類ごと最大100件。LLM が文章化する `nextFocus` とは別に、観測条件そのものを facts として保持する。
同日追記5: 観測ごとの bounded journal（最大24件）を保存し、直近7日に入る観測だけから人口変化、
集計可能な新規/消失、主要 topic を deterministic な `weeklySummary` frame に表示する。暦週の完全な記録ではなく、
その時点の保存済み観測に基づく直近7日分の総集編である。legacy record からは既存の tick / observedAt /
population / topicSeeds だけを使って先頭 entry を導出する。窓内の新規/消失集計は、表示された最初の entry を基線とし、
それより後の観測区間だけを対象にする（基線 entry 自身の差分は週窓の外へ遡り得るため）。
同日追記6: 上流 `Agent` の optional demographic/lineage fields（`birthTick` / `lifeStage` / `reproductiveRole` /
`parents` / `lineage` / `pregnancy` / `lastBirthTick` / `heritableTraits`）から、個体名や親 ID を出さない bounded な集計だけを導出する。
`metrics.lineage` には系譜 record 数、両親記録数、最大世代深度、父母ペア数、最大兄弟グループ、妊娠件数、
固定4区分の年齢構成を保持し、主要指標へ2行表示する。 malformed な optional field は捨てず fail-closed とし、
LLM narration へも同じ集計値だけを渡す（個体名・家族名を捏造させない）。
同日追記7: journal entry を ISO week ごとの bounded `chronicle`（最大12週）へ折り畳み、
週ごとの観測件数・人口開始/終了・集計可能な新規/消失・代表 topic を `longTermChronicle` frame へ表示する。
これは永続的な無限年表ではなく、fail-closed storage の範囲で保持する直近12週の圧縮年表である。
週内最初の観測を baseline とし、その観測自身が持つ前週からの birth/death は週内集計へ混入させない。
同一tickの再観測では観測数や既存 topic の件数を増やさず、その run で新たに紹介した topic だけを畳み込む。
同日追記8: 上流 `factions` / living agents / structures から bounded な勢力 census を導出し、
`metrics.factions` に faction ごとの観測内人口・稼働/建設中構造物・利用可能なら resources/credits を保持する。
前回と今回の両方に複数 faction census がある場合は、勢力間の再配分・観測内からの消失・0からの再入を
`faction_growth` / `faction_decline` topic として選出する。既存 faction の一方的な増減だけなら人口 topic と重複するため追加しない。単一 faction でも差分 topic は作らない。
同日追記9: 集合差分の新規/消失件数は人口整合の正本として残しつつ、補助的な `demographicFlow` で
出生・流入・死亡確認・流出または未観測死亡を切り分ける。窓内 `birthTick` を持つ newcomer だけを出生、窓内 `agent_died` event で確認できる消失だけを死亡確認とし、利用可能な upstream `data.cause` も固定 enum の集計ラベルで示す。証拠が無い移動を移住と断定しない。集計 topic に畳み込んだ `agent_died` event は `seenEventIds` にも記録し、後続観測で未紹介の単独 event として二重紹介しない。窓内にだけ生まれて消えた個体など、集合差分に現れない death event は単独 topic として残す。
同日追記10: `metricsHistory` の各点に分類済みの観測窓内訳（出生・流入・死亡確認・原因不明）を bounded に保持し、
人口 sparkline へ出生・流入・死亡確認・未確認消失の compact な推移を添えて表示する。各系列は観測窓ごとの件数であって率ではなく、
sparkline は全系列共通の zero-based 件数スケールで最大値を併記する。legacy entry から内訳を捏造せず、分類が保存された観測から表示を始める。
同日追記11: 上流 `Agent` の transient な `settlementMigrationOriginRegionId` / `settlementFamilyTargetRegionId` を
現在進行中の移住・開拓 census として bounded に集計し、人口行へ開拓 marker・家族移動 target を持つ個体数と対象個体数を表示する。
これらは経路上の一時 marker であり、完了した移住や方向・目的地の良し悪しの証拠としては扱わない。LLM narration にも同じ集計値だけを渡す。
同日追記12: 公開 `Agent.id` / `name` / faction / optional demographic fields から、最大3体の注目個体を bounded に継続追跡する。
選択は前回注目個体2枠までの継続を優先し、残りを今回 topic actor・新規個体・最も古く観測できる居住者の順で deterministic に埋める。
`focusAgentTracks` には観測回数・最初/最後の観測 tick・表示名・faction・あれば lifeStage/generation/birthTick だけを保持し、
親 ID・祖父母 ID・social memory・座標履歴は保存しない。追跡中の個体が living 集合から消えた場合は死亡と断定せず、
1回だけ「現在は観測外」として表示して次の観測 tick で落とす。同じ tick の再観測では観測回数を増やさない。
注目個体の名前は LLM narration 入力へ渡さず、表示は deterministic 側だけが所有する。
同日追記13: `parents` を持つ living child から、父母ペアごとの bounded な sibling group を最大2件追跡する。
`focusFamilyTracks` は raw parent ID を保存せず、pair から deterministic に導出した短い digest key、観測回数、最初/最後の観測 tick、
現在の living child 数、観測できる場合だけ最大世代、最初に観測した子の表示名だけを保持する。digest は内部の継続キーであり、表示・narration input へは出さない。
家系の表示名は親ではなく初回の代表子を使い、親 ID・祖父母 ID・social memory は保存しない。対象は現在リージョンで観測できる living child だけなので、
追跡中の child が全員いなくなった場合は家系消滅と断定せず、1回だけ「観測内で子孫不明」として表示して次の観測 tick で落とす。
同日追記14: 公開 `/api/meta` の `world.regionTopology` が示す隣接リージョン（最大6件）についても、個別の `GET /api/world/snapshot` へ
`x-moyo-prefetch: 1` を付けて passive census を行う。`/api/world/window` は upstream で center region の activity を記録し得るため使わない。
`metrics.halo` には隣接 region ごとの tick・living 人口・active/building 構造物数・中心との重複件数・移住 marker census だけを保持し、
neighbor の座標履歴は永続化しない。これらの snapshot は独立した非原子的な tick なので、跨リージョン移住の厳密な
到着証明や厳密な同時刻地図には使わない。集計行と、座標整合を検証できた場合の概略合成地図に限定し、neighbor の生 census は LLM narration input へ渡さない。
中心 region の tick/living set が同じでも、隣接 census が変化した場合は次回比較の正本を古いまま残さず record を更新する。
同日追記15: 隣接 census の比較基線として、neighbor ごとの完全な living agent id 集合を `haloAgentIds` に bounded 保存する
（region 数最大6、id 総数上限 `OBSERVER_MAX_HALO_TRACKED_AGENT_IDS = 5000`）。id は overlay へ出さず、LLM narration input にも渡さない。
前回 neighbor・現在 center・現在 neighbor の集合が完全に一致する場合だけ、center への流入 / center からの流出を conservative な
移住示唆として数える。非原子的 snapshot で同じ id が neighbor に残る場合、複数 region に見える場合、比較 region が欠ける場合は数えない。
したがって件数は移住の証明や全量ではなく下限的な証拠であり、人口整合の births/deaths 件数そのものは変えない。
`cross_region_migration` topic では集合一致から示唆される流入/流出件数だけを示し、個体 id は出さない。
同日追記16: 前回・今回の両方に同じ region/direction がある隣接 census だけを比較し、周辺リージョン人口の観測間変化を
`halo_population_shift` topic と deterministic な集計行へ出す。neighbor tick は非原子的なので小さな差は snapshot 順序のノイズになりうる。
このため報告対象は絶対値5以上または大きい側の人口に対して10%以上の変化に限定し、topology から外れた region の増減は捏造しない。
この値は移住量そのものではなく、出生・死亡・移住を分離しない周辺人口変化である。
同日追記17: 公開 meta の `globalCellOrigin` から center+halo だけの bounded `worldLayout` を観測内へ付加し、
active axial hex tile を共有 global cell lattice へ投影した粗い `haloWorldMap` frame を表示する。矩形 storage envelope は重なりうるため、
地形は active hex 内だけを合成し、living agent/構造物も active hex 内にあることを検証する。active hex 外の positional topic marker は合成地図へ重ねない。direction と origin の差分が
hex lattice の期待値と一致しない場合、active cell が重複する場合、region 集合が観測対象と一致しない場合は fail-closed。
合成結果は最大64x32へ deterministic に集約する粗い概略であり、非原子的な snapshot を同時刻の証明としては使わない。
中心 agent は `A`、周辺 agent は `a` で示す。`worldLayout` は合成地図用の観測メタデータであり、record へ永続化しない。
同日追記18: `metrics.halo` の現在 census から、neighbor ごとの bounded rolling 人口履歴 `haloPopulationHistory`（region 最大6、各最大24点）を保存する。
各点は neighbor 固有の tick・観測時刻・living 人口だけであり、neighbor 間の時系列は非原子的な snapshot の観測順であって厳密な同時系列ではない。
同じ neighbor tick の再観測は冪等に扱い、人口が変わる場合や tick が後退する場合は矛盾データとして fail-closed とする。topology から外れた region は履歴を延長せず落とす。
legacy record では既存の最新 census から先頭1点だけを導出し、過去を捏造しない。表示は deterministic な `周辺人口推移` sparkline（最大3地域、直近最大12点）で、
この推移は移住量の証明ではなく出生・死亡・移住を分離しない周辺人口履歴である。raw な neighbor census/history は LLM narration input へ渡さない。
同日追記19: conservative な跨リージョン移住示唆の件数を、`metricsHistory` の観測点へ `crossRegionArrivals` / `crossRegionDepartures` として bounded に保持する。
これらは完全一致した個体集合から数えた下限的証拠であり、移住の全量や厳密な証明ではない。人口整合の正本である `births` / `deaths` は変えず、
跨地域流入が window births、跨地域流出が window deaths を超える保存状態は fail-closed とする。legacy entry から件数を捏造せず、完全一致の分類が得られた観測から表示を始める。
表示は既存の人口推移行にある demographic-flow sparkline と同じ zero-based 件数スケールへ `跨地域流入` / `跨地域流出` を追加し、個体 id や neighbor の生 census は表示・LLM narration input に出さない。
同日追記20: center region の tiles / faction resources / living agent inventory+energy から bounded な `metrics.resources` census を導出し、
`resourceCensus` frame へ食料・木材/石材・携帯食0/エネルギー0の個体数を表示する。tile の `resource` 欠損は実際の0として扱うが、agent/faction の optional fields が無い場合は0と混同せず未観測と表示する。
`energyZeroAgents` は飢餓確定診断ではなく、その観測時点で energy がちょうど0だった living agent 数の exact な観測値である。raw inventory、agent id、個別位置は保存・表示・LLM narration input に出さない。
前回・今回の両方で agent inventory+energy が比較できる場合だけ、energy0個体の増加・解消を exact な `resource_pressure` topic として選出する。携帯食0件数は画面では示すが、通常の食行動で短時間に変わりうるため現時点では topic 化しない。
同日追記21: `metricsHistory` の観測点へ食料関連の aggregate census を bounded に保持する。tile food/capacity は常に記録し、faction resources や agent inventory+energy が観測できる場合だけ stored/carried/携帯食0/energy0 を記録する。
legacy entry から値を捏造せず、一部だけの agent/tile/stored fields、tile food > capacity、人口を超える個体件数、前回 census と一致しない最新点、同じ tick で変化する resource 値は fail-closed とする。表示は `resourceCensus` frame 内の zero-based sparkline で、食料量系列と個体件数系列を別々の最大値付きスケールに分ける。raw inventory・agent id・neighbor census は表示・LLM narration input に出さない。
同日追記22: 公開イベント末尾に見える `agent_conversation` / `trade_completed` / `trade_failed` を、前回 tick より後・今回 tick までの厳密な観測窓で aggregate 件数だけ数え、`metricsHistory` の `agentConversationEvents` / `tradeCompletedEvents` / `tradeFailedEvents` に保持する。これは会話・交易活動の下限的な観測値であり、イベント末尾から溢れた活動やイベント化されない協調・争いを全量とは断定しない。件数は3キー一体、1観測の公開イベント上限までに bounded とし、legacy entry からは捏造しない。表示は前回比行の観測窓件数と主要指標の zero-based sparkline に限り、message 本文や agent id は保存・表示・LLM narration input に出さない。
同日追記23: 視聴者指定の注目対象を bounded command として受け付ける。Twitch チャット mirror は本文を raw log として保存せず、
`!civ focus <個体ID/個体名/地域>`・`!civ watch <対象>`・`!文明注目 <対象>` の最新1件だけを `<state_dir>/ai_civ_viewer_focus.json` へ atomic に保持し、
`!civ clear` / `!文明解除` で解除する。指定は active game に依存せず次回 preflight で解決され、中心リージョンの living agent へ一意一致した場合は注目個体の先頭へ置く。
地域は中心リージョン ID・`中心`、または halo の region ID・方向 (`east/northEast/northWest/west/southWest/southEast`・東/北東/北西/西/南西/南東) を指定でき、一致地域の passive census 行を spotlight へ出す。
複数一致・未一致は固定の未適用表示に留め、地域を観測 center へ切り替えたり、upstream へ追加fetch / mutation / command を送ったりしない。query は80字までの表示用データで、LLM narration input には渡さない。
同日追記24: living agent の `hp` から、個別値や agent id を残さない bounded な `metrics.vitals` census を導出する。
保持するのは観測個体数・HP総量・最小/最大・`1-19` / `20-69` / `70-99` / `100` の固定 bucket 件数だけで、raw な個別 HP は保存・表示・LLM narration input に出さない。
`metricsHistory` にも同じ aggregate を point-in-time 値として保持し、bucket 合計と人口、HP総量と最小/最大の整合が取れない保存状態や同じ tick で変化する census は fail-closed とする。
前回・今回で living agent id 集合が完全一致する場合だけ、HP総量と HP20未満件数の exact な増減を比較し、低下・HP20未満増加・上昇を `health_pressure` topic として選出する。
これは同じ居住者集合の HP 観測値の変化であり、原因を戦闘・飢餓・病気へ断定しない。表示は `resourceCensus` frame の HP 行と bounded な HP総量/HP20未満の推移に限定する。
同日追記25: living agent の `role`（上流 `AGENT_ROLES` の fixed enum: builder/woodcutter/miner/forager/scout/trader）から、個体 ID・名前・goal・位置を出さない bounded な `metrics.roles` census を導出する。
保持するのは role field を観測できた living agent 数と、役割ごとの aggregate 件数だけである。role が無い legacy/minimal resident は未観測の分母外として扱い、present な malformed/未知 role は fail-closed とする。
前回・今回の両方で role coverage が living population と完全一致する場合だけ、構成比が3ポイント以上変わった役割を exact な aggregate 差分として `role_shift` topic に選出する。これは出生・死亡・移住・個々の役割変更のどれ由来かを区別しない構成比変化であり、誰が転職したかは断定しない。表示は人口行の compact な役割件数に限定し、LLM narration input にも同じ aggregate だけを渡す。
同日追記26: snapshot の `structures`（上流 `STRUCTURE_TYPES` fixed enum: camp/storehouse/market/workshop、status は active/building）から、structure id・faction id・位置・storage・個別 progress を出さない bounded な `metrics.structures` census を導出する。
保持するのは全体・active/building・type/status ごとの aggregate 件数だけで、type/status の合計と総数が一致しない保存状態や未知 type/status は fail-closed とする。前回・今回の census がある場合は type/status ごとの exact な差分を比較し、直接の construction_started/completed event が未紹介 topic として見えない場合だけ `structure_shift` topic に選出する。これは個別構造物の同一性や位置を追うものではない。表示は `resourceCensus` frame の compact な1行に限定し、LLM narration input にも同じ aggregate だけを渡す。
同日追記27: `metricsHistory` にも構造物 census の fixed keys（全体・active/building・type/status ごとの件数）を point-in-time 値として保持する。type ごとの合計と全体が一致しない点、一部だけの key、同じ tick で変化する census は fail-closed とする。構造物は必須 snapshot field なので、同じ tick の pre-structure-history legacy point にだけ exact な census を一度backfillし、欠損した新規 point を0で捏造しない。表示は `resourceCensus` の構造物行末尾へ、全体と建設中件数の zero-based sparkline を compact に添えるだけで、type ごとの履歴や個別構造物は表示しない。
同日追記28: living agent の `autonomy` / `status` から、個体 ID・名前・goal・位置・raw status を出さない bounded な `metrics.agentActivity` census を導出する。上流 `status` は free-form で target id や座標を含み得るため、保存・表示・LLM narration input には観測側の fixed categories（gathering・gathering_wood/gathering_stone/gathering_food・hauling/construction/trading/moving/recovery/waiting/resource_shortage/other）の aggregate 件数と autonomy enabled/disabled 件数だけを使う。両 field が無い legacy/minimal resident は未観測の分母外とし、片方だけの欠損、malformed な autonomy/status、件数不整合は fail-closed とする。これは現在時点の活動分布であり、個々の状態遷移や raw status の内容を証明しない。表示は人口行末尾の compact な行動・自律件数に限定し、LLM narration input にも同じ aggregate だけを渡す。
同日追記29: 視聴者注目状態の永続化を補強する。`ai_civ_viewer_focus.lock` の advisory lock で duplicate 判定・latest-wins state 保存・seen 追記/compaction を直列化し、state を durable に保存できた後だけ Twitch message id を seen へ記録する。state/seen は symlink 拒否・通常ファイル・サイズ上限付きで読み、seen 追記は `O_NOFOLLOW`、compaction は一意な一時ファイルと atomic replace にする。state 保存前に seen へ記録して再送を永久に無視することはしない。
同日追記30: living agent の optional `heritableTraits`（`vitality` / `carryingCapacity`）から、個体 ID・名前・親子関係・個別 ratio を出さない bounded な `metrics.traits` census を導出する。
保持するのは field を観測できた living agent 数と、2つの固定 trait ごとの milli-ratio 平均・最小・最大だけである。legacy founder など field を持たない個体は未観測の分母外として扱い、present な malformed/不完全/非 finite/0.9〜1.1 の upstream bounded ratio 外の値は fail-closed とする。
これは現在時点のaggregate分布で、個体の適性・淘汰・進化方向を断定しない。表示は系譜行末尾の compact な観測分母と平均・範囲に限定し、LLM narration input にも同じ aggregate だけを渡す。
同日追記31: `metricsHistory` にも遺伝形質 census の fixed keys（観測個体数と2 trait の平均 milli-ratio）を point-in-time 値として保持する。field を持たない観測点は0ではなく未観測の分母外だが、history point では `traitObservedAgents=0` と平均0を一体で記録して pre-history legacy point と区別する。一部だけの key、人口を超える分母、0分母で非0平均、0.9〜1.1 の upstream bounded ratio 外の平均、同じ tick で変化する census は fail-closed とする。同じ tick の pre-trait-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を0で捏造しない。表示は系譜行末尾へ直近最大8観測の平均 sparkline と端点だけを compact に添える。平均推移は個体の適性・淘汰・進化方向を証明せず、LLM narration input には現在時点の census だけを渡す。
同日追記32: `metrics.lineage` の optional reproductive fields（`reproductiveRole` / `lastBirthTick`）も bounded aggregate census へ具体化する。
保持するのは role field を観測できた living agent 数、fixed enum `gestational` / `partner` の件数、`lastBirthTick` を持つ living agent 数、および現行 upstream の postpartum cooldown（5 compressed population days = 43200 ticks）内にある件数だけである。
legacy resident など field を持たない個体は0ではなく未観測の分母外とし、living agent に present な malformed role や未来の `lastBirthTick` は fail-closed とし、死んだ agent は集計しない。個体 ID、親子関係、妊娠相手、raw tick は保存・表示・LLM input に出さない。
`gestational` / `partner` は生殖 mechanics の役割であって sex/gender identity ではなく、`postpartumCooldownAgents` は妊娠 eligibility や関係成立の証明ではない。表示は人口行末尾の compact な観測分母・役割件数・出産経験・産後待機件数に限定し、LLM narration input にも同じ aggregate だけを渡す。
同日追記33: `metricsHistory` にも reproductive census の fixed keys（観測分母、2役割件数、出産経験、産後待機）を point-in-time 値として保持する。field を持たない観測点は0ではなく未観測の分母外だが、history point では5 keys の0を一体で記録して pre-history legacy point と区別する。一部だけの key、人口を超える分母/出産経験、`gestational + partner != reproductiveRoleObservedAgents`、産後待機が出産経験を超える点、同じ tick で変化する census は fail-closed とする。同じ tick の pre-reproductive-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を0で捏造しない。表示は人口行末尾へ直近最大8観測の観測分母・出産経験・産後待機の zero-based sparkline と端点だけを compact に添える。これは役割観測 coverage と集計件数の推移であり、個体の妊娠適性・関係成立・sex/gender identity を証明しない。LLM narration input には現在時点の census だけを渡し、推移は渡さない。
同日追記34: optional `socialMemory` の `lastInteractionTick` から、個体 ID・edge・raw tick を出さない bounded な `metrics.socialRecency` census を導出する。年齢 `currentTick - lastInteractionTick` が96以下を `active`、97〜960を `recent`、961以上を `dormant` とする固定3 bucket で、保持するのは directed memory 件数と各 bucket 件数だけである。3 bucket の合計は memory 件数および `metrics.social.socialMemoryEntries` と exact に一致しなければならず、field 未提供時は0キー群として保持する。`metricsHistory` には4キー一体で保持し、同じ tick の pre-recency legacy point にだけ exact な census を一度backfillする。表示は関係推移へ `96内` / `97-960` / `休眠` の zero-based sparkline と現在値だけを compact に添える。これは交流頻度・関係の強さ・特定個体の行動を証明せず、LLM narration input には渡さない。
同日追記35: `metrics.resources` の wood/stone aggregate も `metricsHistory` へ保持する。tile wood/stone は tile census と一体で常に記録し、faction resources が観測できる場合だけ stored wood/stone、agent inventory が観測できる場合だけ carried wood/stone を記録する。一部だけの material key、対応する base resource group を欠く点、前回 census と一致しない最新点、同じ tick で変化する値は fail-closed とする。同じ tick の pre-material-history legacy point にだけ exact な census を一度backfillし、過去点を捏造しない。表示は bounded frame を増やさないよう食料推移と同じ行へ、wood+stone を合計した携帯/備蓄/地表の zero-based sparklineだけを添える。個別 inventory・tile 座標・faction ID・deposit 単位の値は保存・表示・LLM narration input に出さない。
同日追記36: 公開 `agent_conversation` event の `data.topic` を、upstream の固定enum（`warning` / `resource_report` / `construction` / `logistics` / `trade` / `supply_shortage` / `goal`）だけで観測窓内 aggregate 件数へ分類する。`metricsHistory` には分類できた会話数と7 topic 件数を固定キー群として保持し、合計不一致・base activity group 欠落・会話数超過は fail-closed とする。`data` 自体が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data/topic が malformed または未知enumなら fail-closed とする。これらは窓内増分なので、同じ tick の pre-topic legacy point へ0や現在値をbackfillしない。表示は現在窓の非0 topic と未分類数だけ、推移は資需（warning+resource_report+supply_shortage）/建搬/交易/目標へ畳んだ zero-based sparklineに限定する。会話本文・agent id・対象名・座標・resource target・relay元は保存・表示・LLM narration input に出さない。
同日追記37: 公開 `trade_completed` event の `data.offer` / `data.request` を、fixed wood/stone/food の数量だけ観測窓内 aggregate 合計へ分類する。`metricsHistory` には分類できた成立交易数と offer/request 各3種の合計を固定キー群として保持し、base activity group 欠落・成立交易数超過・分類済み件数に対する容量上限超過は fail-closed とする。`data` 自体が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data/offer/request が malformed、resource key が fixed 3種と一致しない、数量が非負整数でない場合は fail-closed とする。これらは窓内増分なので、同じ tick の pre-volume legacy point へ0や現在値をbackfillしない。表示は現在窓の非0の供給/要求合計と未分類件数だけ、推移は食料・資材推移と同じ行へ offer+request の総量 sparkline と端点だけを添える。agent id・対象名・座標・個別取引内容・成立しなかった提案は保存・表示・LLM narration input に出さない。
同日追記38: tile `resource` object を fixed wood/stone/food ごとの positive/depleted tile 件数だけへ集計する。これは resource object を持つ tile のうち amount が正のものと0のものの件数であり、tile 座標・個別 amount/maxAmount・地形・採取者は保存・表示・LLM narration input に出さない。`metrics.resources` では legacy record との互換のため optional な2 triple 群とし、一部だけの欠落、bounded count 逸脱、positive件数0と aggregate amount 0 の不一致は fail-closed とする。`metricsHistory` には6キー一体で保持し、base tile fields と tile material fields を必須依存とする。point-in-time census なので、同じ tick の pre-availability legacy point にだけ exact な census を一度backfillし、過去点を捏造しない。表示は木材/石材行へ `地表タイル: 木positive/total・石positive/total・食positive/total` を追加し、推移は食料・資材推移と同じ行へ3種合計の depleted tile 数 zero-based sparkline と端点だけを添える。positive/total は採取可能量や再生速度そのものではなく、その観測時点の resource object 状態である。
同日追記39: 公開 `resource_gathered` / `resource_depleted` / `resources_deposited` event を、fixed wood/stone/food ごとの観測窓内 aggregate へ分類する。保持するのは event type ごとの総件数・data を分類できた件数、採取量、枯渇 tile 件数、保管量だけである。`metricsHistory` には15キー一体で保持し、分類済み件数が総件数を超える点、採取/保管量が分類済み件数×個体容量上限を超える点、分類済みなのに量が0の点、枯渇 kind 件数合計と分類済み件数の不一致、公開イベント上限超過は fail-closed とする。`data` 自体が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data、resource kind、deposited triple、正の採取量、非空かつ容量内の保管量が malformed なら fail-closed とする。これらは窓内増分なので、同じ tick の pre-flow legacy point へ0や現在値をbackfillしない。表示は木材/石材行へ非0の採取・保管・枯渇と未分類件数だけを compact に添え、推移は食料・資材推移と同じ行へ3種合計の採取量/保管量 sparkline と枯渇発生件数の zero-based sparklineだけを添える。event id・agent id・対象名・座標・構造物 id・raw message・個別 event の対応関係は保存・表示・LLM narration input に出さない。これは公開イベント尾部分の流量であり、世界全体の採取/再生/保管収支や在庫変化の因果を証明しない。
同日追記40: 公開 `construction_started` / `construction_progress` / `construction_completed` event を、観測窓内の bounded aggregate へ分類する。保持するのは event type ごとの総件数、started/completed で data を分類できた件数、および fixed structure type（camp/storehouse/market/workshop）ごとの started/completed 件数だけである。`construction_progress` は upstream data が structure type を持たず、structure id による個別対応付けを保存しない方針と両立しないため、type へ分解せず総件数だけを保持する。`metricsHistory` には13キー一体で保持し、分類済み件数が総件数を超える点、type 件数合計と分類済み件数の不一致、公開イベント上限超過は fail-closed とする。`data` 自体が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data、structure type、progress が malformed または未知enumなら fail-closed とする。これらは窓内増分なので、同じ tick の pre-construction legacy point へ0や現在値をbackfillしない。表示は交流・交易行へ非0の開始・進行・完成件数とtype内訳/種不明だけを compact に添え、推移は構造物行へ3系列の zero-based sparklineだけを添える。event id・agent id・対象名・座標・構造物 id・raw message・個別 event の対応関係は保存・表示・LLM narration input に出さない。これは公開イベント尾部分の建設活動であり、世界全体の着工率・完工率・建設滞留の因果や網羅性を証明しない。
同日追記41: 公開 `agent_died` event を、観測窓内の bounded aggregate へ分類する。保持するのは総件数、cause を分類できた件数、fixed cause（natural_lifespan/basal_food_deficit/starvation）ごとの件数、life stage を分類できた件数、fixed stage（infant/juvenile/adult/elder）ごとの件数だけである。`metricsHistory` には11キー一体で保持し、分類済み件数が総件数を超える点、cause/stage 件数合計と分類済み件数の不一致、他の公開イベント集計との合計上限超過は fail-closed とする。`data` 自体または cause/lifeStage が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data、cause、lifeStage が malformed または未知enumなら fail-closed とする。これらは観測窓の増分なので、同じ tick の pre-mortality legacy point へ0や現在値をbackfillしない。表示は前回比行へ非0の総件数と cause/stage 内訳だけを compact に添え、推移は人口推移行へ総数と fixed cause の zero-based sparklineだけを添える。agent id・対象名・座標・raw message・event id・死亡個体と出入り集合の個別対応関係は保存・表示・LLM narration input に出さない。この総件数は公開イベント尾部分に現れた死亡イベント数であり、前回 living 集合からの消失確認数や世界全体の死亡率・網羅性を証明しない。
同日追記42: 公開 `pregnancy_lost` event を、観測窓内の bounded aggregate へ分類する。保持するのは総件数、outcome を分類できた件数、fixed outcome（gestational_parent_died）件数、parent death cause を分類できた件数、fixed cause（natural_lifespan/basal_food_deficit/starvation）ごとの件数だけである。`metricsHistory` には7キー一体で保持し、分類済み件数が総件数を超える点、outcome/cause 件数合計と分類済み件数の不一致、他の公開イベント集計との合計上限超過は fail-closed とする。`data` 自体または outcome/parentDeathCause が無い legacy/synthetic event は0と混同せず未分類として扱い、present な data、outcome、parentDeathCause が malformed または未知enumなら fail-closed とする。これらは観測窓の増分なので、同じ tick の pre-pregnancy-loss legacy point へ0や現在値をbackfillしない。表示は前回比行へ非0の総件数と outcome 内訳だけを compact に添え、推移は人口推移行へ総数の zero-based sparklineと端点だけを添える。parent id・partner id・対象名・座標・raw message・event id・conceived/due/death tick・妊娠と死亡個体の個別対応関係は保存・表示・LLM narration input に出さない。この総件数は公開イベント尾部分に現れた妊娠喪失イベント数であり、妊娠全体に対する喪失率・因果網羅性を証明しない。
同日追記43: 既存の lineage/demographic census を `metricsHistory` の point-in-time 値へ追加する。保持するのは lineage record 件数、parents を持つ個体数、最大世代深度、父母ペア数、最大兄弟グループ、妊娠件数、fixed life stage（infant/juvenile/adult/elder）ごとの個体数の aggregate だけである。`metricsHistory` には10キー一体で保持し、life stage 件数合計はその点の人口と一致し、family 件数が parented 個体数を超える点、record 0なのに最大世代深度が非0の点は fail-closed とする。これらは census なので、同じ tick の pre-history legacy point にだけ exact な値を一度backfillし、欠損した過去点を捏造しない。表示は人口行へ、系列に変化がある場合だけ直近最大8観測の固定 stage と妊娠件数 zero-based sparklineを添える。agent id・parents・partner id・家系key・名前・位置・個別 generation は保存・表示・LLM narration input に出さない。lifeStage 未提供の legacy resident は既存 census と同じく adult fallback で数えるため、この分布は biological age そのものではなく upstream optional field を含む観測上の区分である。
同日追記44: 既存の `metrics.agentActivity` census を `metricsHistory` の point-in-time 値へ追加する。保持するのは観測分母、autonomy enabled/disabled 件数、fixed activity category12件の aggregate だけである。`metricsHistory` には refined point を15キー一体で保持し（resource refinement 前の legacy point は base 12キー群を許容する）、観測分母はその点の人口を超えず、autonomy 件数合計と category 件数合計はどちらも観測分母と一致しなければならない。これらは census なので、同じ tick の pre-history legacy point にだけ exact な値を一度backfillし、欠損した過去点を捏造しない。推移表示は交流・関係の bounded 行へ、系列に変化がある場合だけ autonomy と最大3件の fixed category zero-based sparklineを添える。raw status・goal・agent id・名前・位置は保存・表示・LLM narration input に出さない。この分布はその観測時点の free-form status と active task の観測側分類であり、個々の状態遷移・意図・原因を証明しない。
同日追記45: 既存の `metrics.migration` census を `metricsHistory` の point-in-time 値へ追加する。保持するのは開拓 marker を持つ個体数、家族移動 target を持つ個体数、その和集合の対象個体数の aggregate count だけである。`metricsHistory` には3キー一体で保持し、対象個体数はその点の人口を超えず、`max(開拓,家族移動) <= 対象 <= 開拓+家族移動` を満たさなければならない。これらは census なので、同じ tick の pre-history legacy point にだけ exact な値を一度backfillし、欠損した過去点を捏造しない。推移表示は人口推移行へ、系列に変化がある場合だけ zero-based sparklineを添える。region id・agent id・位置・移動経路は保存・表示・LLM narration input に出さない。これらは transient な経路 marker の件数であり、完了した移住・方向・目的地の良し悪しを証明しない。
同日追記46: 既存の `metrics.roles` census を `metricsHistory` の point-in-time 値へ追加する。保持するのは role field を観測できた個体数と fixed role（builder/woodcutter/miner/forager/scout/trader）ごとの aggregate count だけである。`metricsHistory` には7キー一体で保持し、観測分母はその点の人口を超えず、role 件数合計は観測分母と一致しなければならない。role が無い legacy/minimal resident は0ではなく分母外なので、観測分母は人口より小さくてよい。これらは census なので、同じ tick の pre-history legacy point にだけ exact な値を一度backfillし、欠損した過去点を捏造しない。推移表示は人口推移行へ、系列に変化がある場合だけ変化幅の大きい最大2役割の zero-based sparklineを添える。agent id・名前・goal・位置・個別の役割変更は保存・表示・LLM narration input に出さない。この推移は人口増減・移住・再配置のいずれとも区別しない労働構成の変化であり、個人が転職した証明ではない。
同日追記47: 公開 `autonomy_changed` / `goal_changed` event を、観測窓内の bounded aggregate へ分類する。保持するのは自律変更の総件数、enabled bool を分類できた件数、有効化・無効化件数、目標変更の総件数だけである。`metricsHistory` には5キー一体で保持し、分類済み自律変更が総件数を超える点、有効化+無効化と分類済み件数の不一致、他の公開イベント集計との合計上限超過は fail-closed とする。`data` 自体が無い legacy/synthetic autonomy event は未分類として扱い、present な data が object でない、または `enabled` bool を持たない場合は fail-closed とする。これらは観測窓の増分なので、同じ tick の pre-intervention legacy point へ0や現在値をbackfillしない。表示は前回比行へ非0の総件数と自律有効/無効内訳だけを compact に添え、推移は人口推移行へ自律変更・目標変更総数の zero-based sparklineだけを添える。agent id・対象名・座標・raw message・goal本文・event id・command idは保存・表示・LLM narration input に出さない。この件数は公開イベント尾部分に現れた外部指示イベント数であり、操作者の意図・特定個体への指示・世界全体の指示網羅性を証明しない。
同日追記48: `metrics.agentActivity` の採取区分を fixed resource kind へ細分化する。active `task.type="gather"` の `task.resource` が fixed wood/stone/food のとき、または status 文言が既知の採取対象を示すときだけ `gathering_wood` / `gathering_stone` / `gathering_food` へ分類し、未特定の採取は後方互換の `gathering` に残す。採取対象の分類に task source は使わず、task target・座標・structure id・counterparty id・issued tick は保存・表示・LLM narration input に出さない。present な task が object でない、未知 type、gather task の resource が fixed enum 外なら fail-closed とする。`metricsHistory` の category key 群も fixed 12区分15キー一体へ拡張し、同じ tick の pre-refinement point にだけ exact な census を一度backfillする。これは採取意図の個別対象や採取成功を証明せず、観測時点の aggregate な対象資源分布だけを示す。
同日追記49: living agent の active task を fixed type×source の `metrics.agentTaskAssignments` census へ集計する。fixed type は move/gather/build/deposit/trade、source は autonomy/external で、task を持たない living agent は未観測ではなく `unassigned` として数える。保持するのは観測分母と11区分の aggregate 件数だけであり、target・座標・structure id・counterparty id・offer/request 内訳・route・issued/expiry tick・agent id・名前・位置は保存・表示・LLM narration input に出さない。present な task は upstream schema を fail-closed に検証するが、永続化するのは fixed enum 件数だけである。`metricsHistory` には観測分母+11区分の12キー一体を point-in-time 値として保持し、分母はその点の人口と一致し、区分合計は分母と一致しなければならない。同じ tick の pre-task-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。表示は人口行末尾の compact な任務分布と外部任務件数、推移は交流・関係の bounded 行へ変化のある最大3系列だけを添える。これは観測時点の task 割当分布であり、個々の意図・目的地・取引相手や task 完了を証明しない。
同日追記50: living agent の active task 年齢を固定 bucket の `metrics.agentTaskAge` census へ集計する。bucket は fresh（96tick以内）/ongoing（960tick以内）/stale（それ以上）の3区分で、分母は task を持つ living agent だけであり、task を持たない agent は含めない。保持するのは観測分母と3区分の aggregate 件数だけであり、raw な issued/expiry tick・target・座標・agent id・名前・位置は保存・表示・LLM narration input に出さない。`metricsHistory` には観測分母+3区分の4キー一体を point-in-time 値として保持し、区分合計は分母と一致し、分母は同じ点の task assignment census の task 保有件数（観測分母-未割当）と一致しなければならない。同じ tick の pre-age-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。表示は停滞任務があるときだけ人口行末尾へ compact な件数を添え、推移は交流・関係の bounded 行へ変化のある停滞系列だけを添える。これは観測時点の task 年齢分布であり、停滞は年齢の厳密な観測であって、task が詰まっている理由・完了不能・個々の意図を証明しない。
未実装/残件: production manual slot での実表示/復帰観測、跨リージョン移住の厳密な証明、視聴者指定の本番チャット経路での受入観測。manual slot の本番受入までは
`manual_only` を維持する。

以下は当初の企画・入力契約メモである。`/api/events` を許可する記述は、現在の実装では
passive 要件を満たさないため採用していない。

## この作業の範囲

本カードは Issue #1705 の **企画・入力契約整理** に限る。
runtime実装、LLM日記生成、overlay表示、corner開始/終了、配備/有効化は未実施であり、後続カードで分離して進める。

- 実装開始/全体完了としては扱わない。
- 既存completed / 明示保留は維持。
- 観測経路は MoYoGarden に対して **read-only / passive**。simulation activity を一切発生させない。
- 実世界書き込み、simulation起動、配備/有効化を行わない。

対象リポジトリ HEAD at planning: `azumag/docich` `origin/main` `a4eeecfc45131a437bbd67c812d5129ab6f6d1dc`。
参照した MoYoGarden 上流 HEAD: `azumag/MoYoGarden` `main` `4a4481764b458bd2e0f146954fa54420fc937370`。

## ねらい

MoYoGarden の AI エージェント社会を定点観測し、前回との差分から重要な変化を数件選び、
「AI文明の観測番組」として紹介する継続コーナーの **bounded な入力契約** を固定する。

## 観測ソースの安全境界

- 許可する通信は MoYoGarden の **読み取り GET のみ**。
- 許可するエンドポイント:
  - `GET /api/meta`
  - `GET /api/health`
  - `GET /api/world/snapshot`
  - `GET /api/events?afterTick=<lastTick>&limit=<n>`
- 隣接リージョンの census は `/api/world/window` ではなく、公開 meta が示す region ごとの passive `GET /api/world/snapshot` で行う。
  `/api/world/window` は upstream 実装で center region の activity を記録し得るため、passive observer では使わない。
- 禁止:
  - `POST /api/admin/*` を含む全 mutation
  - `/api/agents/:id/commands`
  - WebSocket による tick 購読（MVP では polling GET のみ; 接続を持続しない）
  - 観測を契機とした simulation tick / Alarm 起動
- 観測ターゲットは **center 1 region + passive halo 最大6 regions / 1 observation** を上限とする。center の詳細 diff は単一 region のまま。
- region は `AI_CIV_REGION_ID`（未設定時は `/api/meta` の `defaultRegion`）を使用。
- Base URL は設定値のみ使用。defaults で本番 URL を埋め込まない。

## 入力契約（bounded）

### 取得対象

1. `/api/meta`: 利用可能領域・既定領域・version・region topology / `globalCellOrigin` の確認。
2. `/api/health`: tick / paused / tickMode / catch-up 観測（`virtualTicksDue` / `simulationLagMs` / `lastSimulatedAt`）の観測。mutation しない。`alarm` フィールドは上流に存在しない。
3. `/api/world/snapshot`: 完全 WorldState。観測・差分計算に使う。
4. 公開 meta が示す隣接 region ごとの `/api/world/snapshot`: 人口・構造物・移住 marker の census にだけ使う。
5. `/api/events?afterTick=<lastObservedTick>&limit=<cap>`: 当初案。現在の passive production implementation では呼ばず、snapshot 内 events を local filter する。

### 上限

- `OBSERVATION_MAX_BYTES = 524288`（1 応答 512 KiB。2026-12-15 実測では garden-1 の full snapshot が約 304 KiB で、当初の 256 KiB では本番 snapshot を受理できなかった。なお固定上限を超えた場合は引き続き fail-closed）
- `OBSERVATION_MAX_EVENTS_PER_PAGE = 200`（上流 contract は既定 100 / 上限 200: `src/worker.ts` の `parseBoundedInteger(limit, 100, 1, 200)`。MVP は上流上限 200 を使う）
- `OBSERVATION_MAX_EVENTS_PER_RUN = 1000`（1 回の観測で fold する公開イベントの総上限）
- `OBSERVATION_MAX_TOTAL_BYTES = 4718592`（center・最大6 halo snapshots・event tail を含む observation 全体の serialized bound。per-response 512 KiB は変えない）
- `OBSERVER_MAX_HALO_REGIONS = 6` / `OBSERVER_HALO_RADIUS = 1`（passive halo census）
- `OBSERVATION_HTTP_TIMEOUT_S = 4`（socket timeout、weather precedent; wall-clock 厳密上限ではないことを明記）
- `OBSERVATION_TOTAL_FETCH_BUDGET_S = 45`（全 GET の合計上限）
- `OBSERVATION_SNAPSHOT_STALE_AFTER_S = 900` 以降の snapshot は再取得が必要
- `OBSERVER_MAP_MAX_WIDTH = 64` / `OBSERVER_MAP_MAX_HEIGHT = 32`（ASCII map frame の入力・合成地図の表示上限。tile は `width * height` を exact cover し、座標は重複なし）
- `OBSERVER_WORLD_LAYOUT_COORDINATE_LIMIT = 10000`（公開 `globalCellOrigin` の bounded 座標上限）
- `OBSERVER_PREDICTION_SEED_CAP = 3` / `OBSERVER_PREDICTION_AGENT_CAP = 100`（次回答え合わせ用 seed の永続上限）
- `OBSERVER_JOURNAL_CAP = 24` / `OBSERVER_JOURNAL_TOPIC_CAP = 6` / `OBSERVER_WEEKLY_WINDOW_S = 604800`（週次総集編の rolling journal と表示窓）
- `OBSERVER_CHRONICLE_CAP = 12` / `OBSERVER_CHRONICLE_TOPIC_CAP = 6` / `OBSERVER_CHRONICLE_OBSERVATION_CAP = 5000`（直近12週の圧縮年表）
- `OBSERVER_FACTION_CAP = 8` / `OBSERVER_FACTION_NAME_MAX_CHARS = 80` / `OBSERVER_FACTION_COUNT_MAX = 1000000`（勢力 census）
- redirect は拒否、固定 host/region allowlist を使う。

### 入力の正規化（MVP が依存する上流フィールド）

MoYoGarden の `WorldState`（`src/protocol.ts:202`）には living/births/deaths 等の人口カウンタは **存在しない**。
WorldState から抽出するのは以下のみで、それ以外は保存しない。

- `tick`: int, `>= 0`（上流 `WorldState.tick`）
- `regionId`: bounded string（上流 `WorldState.regionId`）
- `population.living`: **観測側で導出**。`agents.filter(a => a.hp > 0).length`。上流 precedent: `src/settlement-migration.ts:646` が同式を使用。
- `births`: **観測側で導出**。前回観測との agent-id 集合差分で、今回に新規出現した agent id の数（migration による流入も含まれる window 増分）。上流に累積カウンタはないため「観測窓ごとの増分」であり、前回 stored 値との累積解釈はしない。補助的には、窓内 `birthTick` を持つ newcomer を出生、それ以外の newcomer を流入として topic/draft に内訳表示するが、人口整合の births 件数そのものは変えない。
- `deaths`: **観測側で導出**。前回観測の agent-id 集合に含まれ今回欠落、または `hp <= 0` になった agent の数（window 増分）。補助的には、窓内 `agent_died` event で確認できる消失だけを死亡確認とし、present な `data.cause` は固定 enum（寿命・食料不足・飢餓）として集計表示する。残りは流出または event log 欠損による未観測として扱う。証拠が無い流出を移住と断定せず、人口整合の deaths 件数そのものは変えない。
- `metrics.lineage`: 上流 `Agent` の optional demographic/lineage fields から観測側で導出する。`lineage.generation` の最大値を `maxGeneration`、同一 `parents` pair を共有する living agent 群から `familyGroups` / `largestSiblingGroup`、living agent の `pregnancy` 件数、固定 enum の `lifeStage` 分布を集計する。reproductive census は `reproductiveRole` を観測できた living agent 数と fixed enum ごとの件数、`lastBirthTick` を持つ living agent 数、現行 upstream cooldown 43200 ticks 内の件数だけを保持し、`gestational + partner = reproductiveRoleObservedAgents`、`postpartumCooldownAgents <= birthExperiencedAgents` が必須である。個体名、親 ID、祖父母 ID、生殖相手、raw tick、social memory は保存・表示しない。optional field が無い場合は未観測として扱い、存在する場合は型・bounded 上限・必須関係を検証して不正なら fail-closed とする。reproductive roles は sex/gender identity ではなく、cooldown 件数も妊娠 eligibility や関係成立の証明ではない。lifeStage 未提供の resident は adult fallback の観測区分であり、biological age そのものではない。
- `metrics.traits`: living agent の optional `heritableTraits` から観測側で導出する遺伝形質 census。field を持つ living agent 数と、`vitality` / `carryingCapacity` の milli-ratio 平均・最小・最大だけを保持する。legacy founder など field を持たない個体は0ではなく分母外とし、present な object が2キー一体でない、非 finite、0.9〜1.1 の upstream bounded ratio 外の場合は fail-closed とする。agent id・家族参照・個別 ratio は保存・表示しない。
- `metrics.factions`: 上流 `factions` と living agent / structure の `factionId` から観測側で導出する。faction ごとの観測内人口、active/building 構造物数、利用可能なら `resources` / `credits` を bounded に保持する。living agent や構造物が未知 faction を参照する場合、faction id/name が不正な場合、present な resources/credits/status が malformed な場合は fail-closed とする。`factions` が空なら勢力情報は未観測であり、空 census から勢力 topic を捏造しない。
- `metrics.migration`: living agent の `settlementMigrationOriginRegionId` / `settlementFamilyTargetRegionId` から観測側で導出する現在進行中の移住・開拓 census。開拓 marker を持つ個体数、家族移動 target を持つ個体数、およびその和集合の対象個体数だけを保持する。これらは transient な経路 marker であり、完了した移住・方向・目的地の良し悪しを証明しない。present な値が空・非文字列・制御文字を含む場合は fail-closed とし、保存済み census でも件数整合と living id 集合の上限を検証する。`metricsHistory` の migration fields はこの census の point-in-time 値で3キー一体とし、対象個体数はその点の人口を超えず、`max(開拓,家族移動) <= 対象 <= 開拓+家族移動` が必須である。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-migration-history legacy point にだけ exact な census を一度backfillする。
- `metrics.roles`: living agent の `role` から観測側で導出する労働役割 census。role field を持つ living agent 数 `observedAgents` と、役割ごとの aggregate 件数だけを保持する。role は上流 `AGENT_ROLES` の fixed enum（builder/woodcutter/miner/forager/scout/trader）に限り、present な malformed/未知 role は fail-closed とする。role が無い legacy/minimal resident は0ではなく未観測の分母外とする。agent id・name・goal・position は保存しない。`metricsHistory` の role fields はこの census の point-in-time 値で7キー一体とし、観測分母はその点の人口を超えず、role 件数合計は観測分母と一致しなければならない。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-role-history legacy point にだけ exact な census を一度backfillする。
- `metrics.structures`: snapshot `structures` から観測側で導出する構造物 census。全体・active/building・type/status ごとの aggregate 件数だけを保持する。type は上流 `STRUCTURE_TYPES` fixed enum（camp/storehouse/market/workshop）、status は active/building に限り、未知値は fail-closed とする。structure id・faction id・position・storage・個別 progress は保存しない。
- `regionPopulation`: center region について `{<observed regionId>: living}` の **単一 entry のみ**。center の人口差分・living id 追跡は単一 region のまま。
- `metrics.halo`: 公開 meta が示す隣接 region の passive snapshot から観測側で導出する現在時点 census。region ごとの tick、living 人口、active/building 構造物数、center との living-id 重複件数、移住 marker census を保持する。neighbor の完全な living id 集合・座標履歴・個体名は永続化しない。独立した非原子的な tick なので、重複件数は同時存在の証明ではなく跨リージョン移住の厳密な到着証明にも使わない。malformed な region/direction/tick/count/migration census は fail-closed とする。
- `worldLayout`: 公開 meta の `globalCellOrigin` から client が観測対象 center+halo だけへ絞り込む合成地図用メタデータ。region 集合は観測対象と完全一致し、origin は整数かつ bounded。direction ごとの origin 差分は active hex radius から計算した lattice offset と一致しなければならない。地形合成には active axial hex 内の tile だけを使い、矩形 storage envelope の inactive corner による重複を防ぐ。独立した非原子的な snapshot なので、表示は粗い概略であり厳密な同時刻地図ではない。
- `events`: **上流 `WorldState.events`（`WorldEvent[]`）を正規化**。上流の実フィールドは `id` / `tick` / `kind` / `message` / `agentId?` / `factionId?` / `position?` / `data?`。ローカル storage にも上流名をそのまま使う（`type`/`summary`/`actorId`/`location` という別名は使わない）。`recentEvents` は WorldState のフィールドではなく、`/api/agents/:id/perception` 応答のフィールドであるため MVP 入力には使わない（perception 全 agent fan-out は bounded 範囲外）。
- 上流 `EventKind` には出生 event kind は無い一方、`agent_died` / `pregnancy_lost` は存在する。出生は agent 集合差分と `birthTick` から導出する。死亡も event だけでは event log truncation と移住を区別できないため、人口整合の件数は agent 集合差分を正本とし、`agent_died` は死亡確認と二重紹介防止の補助証拠に使う。

取得に失敗または validation 失敗した observation は **部分公開しない**。前回公開 snapshot は再表示しない（weather と同様の fail-closed）。

## 前回差分の保存契約

保存先: `<state_dir>/ai_civ_observer_last.json`（atomically write）。
1 region につき 1 本。schema:

```json
{
  "schemaVersion": 1,
  "observedAt": "<ISO8601 JST>",
  "sourceBaseUrl": "<configured base URL>",
  "regionId": "<region>",
  "tick": 123,
  "metrics": {
    "populationLiving": 100,
    "births": 4,
    "deaths": 1,
    "regionPopulation": {"garden-1": 100},
    "lineage": {
      "demographicsPresent": true,
      "lineageRecords": 12,
      "parented": 12,
      "maxGeneration": 2,
      "familyGroups": 5,
      "largestSiblingGroup": 3,
      "pregnancies": 1,
      "reproductiveRoleObservedAgents": 92,
      "gestationalAgents": 46,
      "partnerAgents": 46,
      "birthExperiencedAgents": 20,
      "postpartumCooldownAgents": 4,
      "lifeStages": {"infant": 2, "juvenile": 4, "adult": 90, "elder": 4}
    },
    "traits": {
      "traitsPresent": true,
      "observedAgents": 96,
      "vitalityAverageMilli": 1004,
      "vitalityMinMilli": 912,
      "vitalityMaxMilli": 1088,
      "carryingCapacityAverageMilli": 998,
      "carryingCapacityMinMilli": 905,
      "carryingCapacityMaxMilli": 1094
    },
    "factions": {
      "factionsPresent": true,
      "factions": [
        {
          "id": "faction-a",
          "name": "A",
          "population": 100,
          "activeStructures": 3,
          "buildingStructures": 1,
          "resources": {"wood": 20, "stone": 4, "food": 30},
          "credits": 120
        }
      ]
    },
    "migration": {"pioneerAgents": 2, "familyFollowers": 3, "agentsInvolved": 4},
    "roles": {
      "rolesPresent": true,
      "observedAgents": 100,
      "counts": {"builder": 12, "forager": 88}
    },
    "agentActivity": {
      "activityPresent": true,
      "observedAgents": 100,
      "autonomyEnabled": 97,
      "autonomyDisabled": 3,
      "counts": {"gathering_food": 55, "hauling": 30, "construction": 10, "waiting": 5}
    },
    "structures": {
      "observedStructures": 4,
      "active": 3,
      "building": 1,
      "counts": {
        "camp": {"active": 2, "building": 0},
        "storehouse": {"active": 1, "building": 0},
        "workshop": {"active": 0, "building": 1}
      }
    },
    "vitals": {
      "hpObservedAgents": 100,
      "hpTotal": 8120,
      "hpMin": 4,
      "hpMax": 100,
      "hpUnder20Agents": 7,
      "hp20To69Agents": 41,
      "hp70To99Agents": 50,
      "hp100Agents": 2
    },
    "resources": {
      "agentFieldsPresent": true,
      "carried": {"wood": 4, "stone": 1, "food": 23},
      "noCarriedFoodAgents": 7,
      "energyZeroAgents": 0,
      "factionResourcesPresent": true,
      "stored": {"wood": 20, "stone": 4, "food": 30},
      "tile": {"wood": 80, "stone": 35, "food": 12},
      "tileCapacity": {"wood": 120, "stone": 60, "food": 40}
    },
    "halo": {
      "haloPresent": true,
      "radius": 1,
      "regions": [
        {
          "regionId": "garden-2",
          "direction": "east",
          "tick": 122,
          "populationLiving": 65,
          "activeStructures": 31,
          "buildingStructures": 0,
          "sharedWithCenter": 0,
          "migration": {"pioneerAgents": 0, "familyFollowers": 0, "agentsInvolved": 0}
        }
      ]
    }
  },
  "metricsHistory": [
    {"tick": 122, "observedAt": "<ISO8601 JST>", "populationLiving": 97},
    {
      "tick": 123, "observedAt": "<ISO8601 JST>", "populationLiving": 100,
      "births": 4, "deaths": 1,
      "newborns": 3, "arrivals": 1,
      "confirmedDeaths": 1, "unattributedDepartures": 0,
      "tileFood": 12, "tileFoodCapacity": 40,
      "tileWood": 18, "tileStone": 9,
      "storedFood": 30, "storedWood": 80, "storedStone": 65,
      "carriedFood": 23, "carriedWood": 12, "carriedStone": 8,
      "agentConversationEvents": 4, "tradeCompletedEvents": 1, "tradeFailedEvents": 0,
      "conversationTopicClassifiedEvents": 3,
      "conversationWarningEvents": 1, "conversationResourceReportEvents": 1,
      "conversationConstructionEvents": 0, "conversationLogisticsEvents": 0,
      "conversationTradeEvents": 0, "conversationSupplyShortageEvents": 1,
      "conversationGoalEvents": 0,
      "noCarriedFoodAgents": 7, "energyZeroAgents": 0,
      "hpTotal": 8120, "hpMin": 4, "hpMax": 100,
      "hpUnder20Agents": 7, "hp20To69Agents": 41,
      "hp70To99Agents": 50, "hp100Agents": 2,
      "traitObservedAgents": 96,
      "traitVitalityAverageMilli": 1004,
      "traitCarryingCapacityAverageMilli": 998,
      "reproductiveRoleObservedAgents": 92,
      "gestationalAgents": 46,
      "partnerAgents": 46,
      "birthExperiencedAgents": 20,
      "postpartumCooldownAgents": 4,
      "observedStructures": 4, "activeStructures": 3, "buildingStructures": 1,
      "campActiveStructures": 2, "campBuildingStructures": 0,
      "storehouseActiveStructures": 1, "storehouseBuildingStructures": 0,
      "marketActiveStructures": 0, "marketBuildingStructures": 0,
      "workshopActiveStructures": 0, "workshopBuildingStructures": 1
    }
  ],
  "journal": [
    {
      "tick": 123,
      "observedAt": "<ISO8601 JST>",
      "populationLiving": 100,
      "populationDelta": 4,
      "births": 4,
      "deaths": 1,
      "topics": [{"kind": "births", "title": "観測窓で4体出現（出生4・流入0）"}]
    }
  ],
  "chronicle": [
    {
      "week": "2026-W51",
      "firstTick": 120,
      "lastTick": 123,
      "observations": 3,
      "populationStart": 96,
      "populationEnd": 100,
      "births": 5,
      "deaths": 1,
      "topics": [{"kind": "births", "title": "観測窓で4体出現（出生4・流入0）", "count": 1}]
    }
  ],
  "focusAgentTracks": [
    {
      "id": "agent-...",
      "status": "living",
      "firstSeenTick": 120,
      "lastSeenTick": 123,
      "observations": 3,
      "displayName": "Azure 35",
      "factionId": "faction-a",
      "lifeStage": "juvenile",
      "generation": 1,
      "birthTick": 119
    }
  ],
  "focusFamilyTracks": [
    {
      "key": "0123456789abcdef",
      "status": "active",
      "firstSeenTick": 120,
      "lastSeenTick": 123,
      "observations": 3,
      "childCount": 3,
      "maxGeneration": 2,
      "label": "Azure 35"
    }
  ],
  "livingAgentIds": ["agent-..."],
  "haloAgentIds": [
    {"regionId": "garden-2", "direction": "east", "agentIds": ["agent-..."]}
  ],
  "topicSeeds": [
    {"eventId": "evt-...", "kind": "agent_conversation", "title": "食料不足を起点に西部から大規模な移住", "firstSeenTick": 123}
  ],
  "predictionSeeds": [
    {"kind": "births", "tick": 123, "agentIds": ["agent-..."]}
  ],
  "seenEventIds": ["evt-..."]
}
```

- 前回 diff は `observedAt` / `tick` / `metrics` / `livingAgentIds` / `seenEventIds` を使う。`births` / `deaths` はこの保存レコードの `livingAgentIds` と今回 snapshot の `agents[]` から観測側で導出する（前回 id 集合を持てない場合は `births`/`deaths` を計算できない旨を明記して MVP 対象外とする）。LLM 文言は保存しない。
- `metricsHistory` は人口時系列と、計算可能な窓の新規/消失・分類済み内訳を保持する bounded rolling log で、上限 `OBSERVER_METRICS_HISTORY_CAP = 24`、古い順、tick 重複なし。内訳を持つ entry では `births = newborns + arrivals`、`deaths = confirmedDeaths + unattributedDepartures` が必須で、一部だけの内訳や不一致は fail-closed とする。食料関連の resource fields も aggregate だけを任意キーとして保持し、tile fields は一体、agent fields は `carriedFood` / `noCarriedFoodAgents` / `energyZeroAgents` が一体、stored/agent fields は tile fields を必要とする。wood/stone の material fields も tile/carried/stored ごとの2キー一体で、対応する base resource group を必要とする。tile resource availability fields は wood/stone/food ごとの positive/depleted tile 件数6キー一体で、base tile fields と tile material fields を必要とし、positive件数0と aggregate amount 0 の一致を検証する。tile food が capacity を超える場合、個体件数がその点の人口を超える場合、同じ tick で保存済み resource 値が変わる場合は fail-closed とする。交流・交易の activity fields も窓内イベント件数だけを任意キーとして保持し、`agentConversationEvents` / `tradeCompletedEvents` / `tradeFailedEvents` は3キー一体、合計が1観測のイベント上限を超えない。会話 topic fields は `conversationTopicClassifiedEvents` と固定7 topic 件数が一体で、topic 合計が分類済み会話数と一致し、分類済み会話数が `agentConversationEvents` を超えないことを必須とする。交易 resource fields も `tradeResourceClassifiedEvents` と fixed wood/stone/food の offer/request 合計が一体で、分類済み交易数が `tradeCompletedEvents` を超えず、resource 合計が分類済み件数×個体容量上限を超えないことを必須とする。resource flow fields も `resource_gathered` / `resource_depleted` / `resources_deposited` の総件数・分類済み件数・fixed kind ごとの量/件数15キー一体で、分類済み件数が総件数を超えず、量が容量上限と整合し、枯渇 kind 件数合計が分類済み件数と一致することを必須とする。construction event fields も `construction_started` / `construction_progress` / `construction_completed` の総件数、started/completed の分類済み件数、fixed structure type ごとの started/completed 件数13キー一体で、分類済み件数が総件数を超えず、type 件数合計が分類済み件数と一致することを必須とする。mortality event fields も `agent_died` の総件数、cause/life stage ごとの分類済み件数、fixed cause3件・fixed life stage4件の11キー一体で、分類済み件数が総件数を超えず、各内訳合計が対応する分類済み件数と一致することを必須とする。pregnancy loss event fields も `pregnancy_lost` の総件数、outcome/parent death cause ごとの分類済み件数、fixed outcome1件・fixed cause3件の7キー一体で、分類済み件数が総件数を超えず、各内訳合計が対応する分類済み件数と一致することを必須とする。intervention event fields も `autonomy_changed` の総件数・分類済み件数・有効/無効件数と `goal_changed` の総件数5キー一体で、分類済み自律変更が総件数を超えず、有効/無効件数合計が分類済み件数と一致することを必須とする。これらは観測窓の増分なので、同じ tick の再観測で0へ変わっても保存済み点を上書きしない。既存の legacy record に履歴が無い場合は、その record の `observedAt` / `tick` / `populationLiving` から最初の1点を導出する。同じ tick の再観測では点を複製せず、tick が履歴より後退した場合は時系列を捏造できないため fail-closed とする。
- `journal` は週次総集編用の bounded rolling log で、上限 `OBSERVER_JOURNAL_CAP = 24`、古い順、tick 重複なし。各 entry はその観測時の人口・前回比・新規/消失（計算可能な場合）と紹介 topic（最大 `OBSERVER_JOURNAL_TOPIC_CAP = 6`）を持つ。legacy record に journal が無い場合は、その record の `tick` / `observedAt` / `populationLiving` / `topicSeeds` から先頭 entry だけを導出する。同じ tick の再観測では entry を複製せず、新たに紹介した topic だけを bounded に merge する。`observedAt` は timezone 付き ISO8601、tick/時刻が後退する保存状態では fail-closed とする。
- `chronicle` は長期年表用の bounded rolling log で、上限 `OBSERVER_CHRONICLE_CAP = 12` の ISO week 圧縮 entry を古い順に持つ。各 entry は週内最初の観測を `populationStart` の baseline とし、後続観測の人口終端、観測件数、集計可能な新規/消失、代表 topic（最大 `OBSERVER_CHRONICLE_TOPIC_CAP = 6`）を保持する。週内最初の観測が持つ前週からの birth/death は週内集計へ入れない。同じ tick の再観測では観測数を増やさず、その run で新たに紹介した topic だけを畳み込む。week/tick/人口整合が後退・重複・矛盾する保存状態では fail-closed とする。legacy record に `chronicle` が無い場合は過去 journal から年表を捏造せず、現在観測から蓄積を始める。
- `metrics.factions` は現在観測時点の bounded な勢力 census で、古い順の履歴ではない。前回 record にも同じ schema の census があり、少なくとも一方を含め観測内に複数 faction が見える場合だけ、faction ごとの観測内人口差分を `factionDeltas` へ導出する。一方の減少と他方の増加を伴う再配分、観測内人口が0になる消失、0からの再入は勢力交代として topic 化しうる。既存 faction の一方的な増減だけ、または単一 faction だけの差分は全体人口 topic の重複なので作らない。保存済み census は一意な faction id、件数上限、living id 集合との人口一致を検証し、矛盾なら fail-closed とする。legacy record に census が無い場合は過去の勢力差分を捏造せず、現在観測の census 保存後から比較を始める。
- `metrics.resources` は現在観測時点の bounded な center region の資源 census で、履歴ではない。wood/stone/food の carried/stored/tile/tileCapacity、携帯食0の living agent 数、energy0の living agent 数を集計だけで保持する。agent inventory+energy や faction resources が legacy/minimal snapshot に無い場合は presence flag で未観測と0を区別し、一部だけ欠ける場合や malformed な present field は fail-closed とする。tile amount は capacity を超えず、agent 件数は前回 living id 集合を超えない。`energyZeroAgents` は飢餓の確定診断ではなく exact な状態観測値である。
- `metrics.roles` は現在観測時点の bounded な労働役割 census で、履歴ではない。`counts` の合計は `observedAgents` と一致し、`observedAgents` は前回 living id 集合を超えない。前回・今回の両方で `observedAgents` が living population と一致する場合だけ構成比差分を比較し、3ポイント以上の変化を `role_shift` topic に選出する。単なる人口増減に比例した count 増減や、一部の role が観測できない census からは転職・労働再配分を捏造しない。構成比変化は出生・死亡・移住・役割変更を区別しない。
- `metrics.agentActivity` は現在観測時点の bounded な活動・自律 census である。fixed category `counts` の合計と `autonomyEnabled + autonomyDisabled` は `observedAgents` と一致し、`observedAgents` は前回 living id 集合を超えない。`status` / `goal` / agent id / position は保存せず、category は upstream free-form status と active task の fixed type/resource から観測側で決定的に分類する。未知の文言は `other` とし、 malformed な現存 field や一部だけ欠ける field は fail-closed とする。`metricsHistory` の agent activity fields はこの census の point-in-time 値で refined point 15キー一体とし（resource refinement 前の legacy point は base 12キー群を許容する）、観測分母はその点の人口を超えず、autonomy 件数合計と category 件数合計はどちらも観測分母と一致しなければならない。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-activity-history legacy point にだけ exact な census を一度backfillする。この分布から個々の agent の行動や状態遷移を主張しない。
- `metrics.agentTaskAssignments` は現在観測時点の bounded な active task census である。living agent を fixed type×source（move/gather/build/deposit/trade × autonomy/external）または `unassigned` の11区分へちょうど1回だけ数え、`counts` の合計は `observedAgents`、その値は前回 living id 集合の件数と一致しなければならない。task を持たない living agent は未観測ではなく `unassigned` とする。upstream task schema の malformed な present field は fail-closed とするが、永続化するのは fixed enum 件数だけであり、target・座標・structure id・counterparty id・offer/request 内訳・route・issued/expiry tick・agent id・名前・位置は保存しない。`metricsHistory` の task assignment fields はこの census の point-in-time 値で観測分母+11区分の12キー一体とし、分母はその点の人口と一致し、区分合計は分母と一致しなければならない。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-task-history legacy point にだけ exact な census を一度backfillする。この分布から個々の agent の意図・目的地・取引相手や task 完了を主張しない。
- `metrics.agentTaskAge` は現在観測時点の bounded な active task 年齢 census である。task を持つ living agent を固定 bucket（fresh/ongoing/stale）へちょうど1回だけ数え、`counts` の合計は `observedAgents` と一致し、その値は task assignment census の task 保有件数（観測分母-未割当）と一致しなければならない。raw な issued/expiry tick・target・座標・agent id・名前・位置は保存しない。`metricsHistory` の task age fields はこの census の point-in-time 値で観測分母+3区分の4キー一体とし、同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-age-history legacy point にだけ exact な census を一度backfillする。この分布から個々の task が詰まっている理由・完了不能・意図を主張しない。
- `metrics.structures` は現在観測時点の bounded な構造物 census で、履歴ではない。active/building 総数と type/status ごとの件数が `observedStructures` と一致しなければならない。前回・今回の両方に census がある場合だけ type/status ごとの exact な差分を比較する。直接の construction_started/completed event が未紹介 topic として見える場合は event を優先して `structure_shift` を出さず、イベント窓で見逃した変化だけを census topic の fallback にする。差分は aggregate の増減であり、個別構造物の位置・所属・同一性を証明しない。`metricsHistory` の構造物 keys はこの census の point-in-time 値で11キー一体、type/status 合計と全体の整合が取れない場合は fail-closed とし、同じ tick の再観測で同じ census が変わる場合も fail-closed とする。構造物は必須 snapshot field なので、同じ tick の pre-structure-history legacy point にだけ exact な census を一度backfillし、欠損した新規 point を0で捏造しない。
- `metrics.vitals` は現在観測時点の bounded な living-agent HP census で、観測個体数・HP総量・最小/最大・固定 bucket（1-19 / 20-69 / 70-99 / 100）の件数だけを保持する。agent id と個別 HP は保存しない。bucket 合計は living id 集合の件数と一致し、生存個体がいる場合は 1 <= min <= max <= 100、HP総量は min/max の範囲と整合しなければならない。`metricsHistory` の HP fields はこの census の point-in-time 値で7キー一体、同じ tick の再観測で同じ census が変わる場合は fail-closed とする。HP は必須 snapshot field なので、同じ tick の pre-vitals legacy point にだけ exact な census を一度backfillし、欠損した新規 point を0で捏造しない。前回・今回で living id 集合が完全一致する場合だけ HP総量と HP20未満件数の exact な差分を `vitalsDeltas` へ導出する。これは健康状態の変化量であり、原因や戦闘の発生を証明しない。
- `metrics.traits` は現在観測時点の bounded な遺伝形質 census で、履歴そのものではない。`metricsHistory` の trait fields はこの census の point-in-time 値で `traitObservedAgents` / `traitVitalityAverageMilli` / `traitCarryingCapacityAverageMilli` の3キー一体とする。分母はその点の人口を超えず、0分母では平均も0、観測がある点では平均は0.9〜1.1の bounded ratio 内でなければならない。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-trait-history legacy point にだけ exact な census を一度backfillする。min/max は現在時点の表示用で、history には平均と分母だけを保持する。
- `metricsHistory` の reproductive fields は `metrics.lineage` の reproductive census の point-in-time 値で `reproductiveRoleObservedAgents` / `gestationalAgents` / `partnerAgents` / `birthExperiencedAgents` / `postpartumCooldownAgents` の5キー一体とする。観測分母と出産経験はその点の人口を超えず、2役割件数の合計は観測分母と一致し、産後待機は出産経験を超えない。同じ tick の再観測で同じ census が変わる場合は fail-closed とし、pre-reproductive-history legacy point にだけ exact な census を一度backfillする。lineage/demographic census も `lineageRecords` / `lineageParentedAgents` / `lineageMaxGeneration` / `lineageFamilyGroups` / `lineageLargestSiblingGroup` / `lineagePregnancies` / fixed life stage4件の10キー一体で保持し、life stage 合計はその点の人口と一致し、family 件数は parented 個体数を超えず、record 0では最大世代深度も0である。history は aggregate count の推移であり、raw tick・個体 ID・関係相手・家系keyを保持しない。
- `metrics.social` は現在観測時点の bounded な社会関係 census で、上流 optional `socialMemory` を公開している living agent だけを `socialObservedAgents` の分母とする。legacy resident が field を持たず一部だけ提供される混合状態は valid で、未提供を0とみなさない。保持するのは field を持つ個体数、1件以上の memory を持つ個体数、directed memory 件数、現在 region 内で双方が観測できた reciprocal pair 数、上流 per-agent cap8 に達した個体数の aggregate だけであり、agent id、edge、familiarity、interaction tick は保存・表示・LLM入力へ出さない。1人最大8件、familiarity は0..32、interaction tick は現在 tick 以下、同一 owner 内の target 重複・self target・malformed entry は fail-closed とする。`metricsHistory` の social fields はこの census の point-in-time 値で5キー一体、件数・分母・population との整合が取れない場合は fail-closed とし、同じ tick の再観測で同じ census が変わる場合も fail-closed とする。これは地域外・未提供者を含む全関係や敵対関係の全量ではない。
- `metrics.socialRecency` は現在観測時点の bounded な交流鮮度 census で、同じ `socialMemory` の directed entry だけを `lastInteractionTick` から固定3 bucket（`active` は96 tick以内、`recent` は97〜960 tick、`dormant` は960 tick超）へ集計する。保持するのは memory edge 件数と bucket 件数だけで、agent id、edge、raw interaction tick、familiarity は保存・表示・LLM入力へ出さない。3 bucket の合計は memory edge 件数と一致し、presence・件数は `metrics.social` の census と一致しなければならない。`metricsHistory` には `socialRecencyMemoryEdges` / `socialRecencyActiveEdges` / `socialRecencyRecentEdges` / `socialRecencyDormantEdges` の4キー一体を point-in-time 値として保持し、social census と一体でなければならない。同じ tick の pre-recency-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。推移表示は直近最大8観測の3 bucket zero-based sparkline と現在値だけで、raw tick・個体・関係相手は履歴へ出さない。bucket 件数はその観測時点の交流鮮度分布であり、交流頻度・関係の強さ・特定個体の行動原因の証明ではない。
- `metrics.inventoryCapacity` は現在観測時点の bounded な携行容量 census で、living agent の `capacity` と `inventory` が両方そろう個体だけを `observedAgents` の分母とする。一部だけ field を欠く混合状態は valid とせず fail-closed とする。保持するのは分母・容量合計・携行合計・満載個体数・容量 min/max の aggregate だけであり、個体別容量、inventory 内訳、ID、位置は保存・表示・LLM入力へ出さない。capacity は 1..1024 の整数、個体の inventory 合計が capacity を超える入力、totalLoad > totalCapacity、fullAgents > observedAgents、min/max/total の整合不全は fail-closed とする。表示は資源 census に `携行容量: load/capacity・満載full/observed体（min〜max）` を1行だけ添える。`metricsHistory` には `inventoryCapacityObservedAgents` / `inventoryCapacityTotal` / `inventoryLoadTotal` / `inventoryFullAgents` の4キー一体を point-in-time 値として保持し、field 未提供の観測点は0キー群として記録して pre-history legacy point と区別する。分母は0またはその点の人口と一致し、0分母では他キーも0、容量合計は分母×1..1024の範囲、携行合計は容量合計以下、満載数は分母以下でなければならない。同じ tick の pre-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。推移表示は直近最大8観測の満載数 zero-based sparkline と利用率端点だけで、min/max・個体値・inventory内訳は履歴へ出さない。満載はその観測時点の状態であり、停滞や倉庫不足の原因証明ではない。
- `metrics.inventoryComposition` は現在観測時点の bounded な携行構成 census で、`inventory` field を持つ living agent だけを `observedAgents` の分母とする。一部だけ field を欠く混合状態は fail-closed とする。保持するのは分母と、inventory が空・食料のみ・資材のみ・食料と資材の混在である個体数の固定4区分だけであり、agent ID・位置・個別 inventory・資源量の内訳は保存・表示・LLM入力へ出さない。4区分の合計は分母と一致しなければならない。表示は資源 census に `携行構成: 空empty・食のみfoodOnly・資材のみmaterialOnly・混在mixed` を1行だけ添える。`metricsHistory` には `inventoryCompositionObservedAgents` / `inventoryEmptyAgents` / `inventoryFoodOnlyAgents` / `inventoryMaterialOnlyAgents` / `inventoryMixedAgents` の5キー一体を point-in-time 値として保持し、分母は0またはその点の人口と一致し、4区分の合計は分母と一致しなければならない。同じ tick の pre-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。推移表示は直近最大8観測の空・混在件数 zero-based sparkline と端点だけで、個体値や inventory 内訳は履歴へ出さない。各区分はその観測時点の携行形状であり、意図・役割・行動原因の証明ではない。
- `metrics.structureStorage` は現在観測時点の bounded な active 構造物 storage census で、`storage` field を持つ active 構造物だけを `observedStructures` の分母とする。building 構造物は capacity を提供しないため分母に入れず、active の一部だけ field を欠く混合状態は fail-closed とする。保持するのは分母・容量合計・wood/stone/food ごとの保管合計・満杯件数・food positive 件数の aggregate だけであり、構造物 ID・位置・所属 faction・個別 storage は保存・表示・LLM入力へ出さない。type ごとの nominal capacity は camp120/storehouse500/market250/workshop200。上流 snapshot は capacity を超えた保管量を invalid とはみなさないため、超過時も exact な aggregate として保持し、満杯件数は nominal capacity 以上の構造物数とする。全 active 構造物が観測できる census では容量合計が type 別 active 件数から exact に一致しなければならない。表示は資源 census に保管内訳・利用率・満杯件数を1行だけ添える。`metricsHistory` には `structureStorageObservedStructures` / `structureStorageCapacityTotal` / `structureStorageStoredWood` / `structureStorageStoredStone` / `structureStorageStoredFood` / `structureStorageFullStructures` / `structureStorageFoodPositiveStructures` の7キー一体を point-in-time 値として保持し、構造物 census と一体でなければならない。同じ tick の pre-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。推移表示は直近最大8観測の利用率端点と food 保管量 zero-based sparkline だけで、位置・所属・個別 storage は履歴へ出さない。満杯や food positive はその観測時点の状態であり、物流停滞・倉庫不足・永続的な利用可能性の証明ではない。利用率が100%を超える場合は nominal capacity 超過の exact な観測値であり、入力 malformed として0へ丸めない。
- `metrics.energyVitals` は現在観測時点の bounded な living-agent エネルギー census で、`energy` field を持つ living agent だけを `observedAgents` の分母とする。一部だけ field を欠く混合状態は fail-closed とする。保持するのは分母・エネルギー総量・min/max・固定数値帯（0 / 1-24 / 25-74 / 75-100）の件数だけであり、agent ID・位置・個別値は保存・表示・LLM入力へ出さない。energy は 0..100 の整数、bucket 合計は分母と一致し、生存観測がある点では総量が min/max の範囲と整合しなければならない。表示は資源 census に平均・範囲・0件数・1-24件数・75以上件数だけを1行で添える。`metricsHistory` には `energyObservedAgents` / `energyTotal` / `energyExhaustedAgents` / `energyLowAgents` / `energyMidAgents` / `energyHighAgents` の6キー一体を point-in-time 値として保持し、field 未提供の観測点は0キー群として記録して pre-history legacy point と区別する。分母は0またはその点の人口と一致し、0分母では他キーも0、bucket 合計は分母と一致し、総量は分母×100以下でなければならない。同じ tick の pre-history legacy point にだけ exact な census を一度backfillし、欠損した過去点を捏造しない。min/max は現在時点の表示用で、推移表示は総量と0件数だけを使う。0または低い数値帯はその観測時点の状態であり、飢餓・疲労・行動不能やその原因の証明ではない。
- `metrics.halo` は現在観測時点の bounded な隣接 region census で、古い順の履歴ではない。一意な region id/direction、最大6件、非負 tick/count、件数整合を検証し、矛盾なら fail-closed とする。中心 region が同一 tick でも halo census が変化した場合は record を更新し、古い census を次回比較の正本にしない。
- `haloAgentIds` は neighbor ごとの完全な living agent id 集合で、`metrics.halo` の region/population census と完全一致しなければならない。id 総数上限 `OBSERVER_MAX_HALO_TRACKED_AGENT_IDS = 5000`、region/direction は一意。跨リージョン snapshot は非原子的なので id が複数 region に重複することは許容するが、その id は移住推定から外す。center に新しく現れた id が前回ちょうど1つの neighbor にあり現在の全 neighbor に無い場合だけ流入示唆、center から消えた id が現在ちょうど1つの neighbor にあり前回の全 neighbor に無かった場合だけ流出示唆として数える。これは下限的な証拠であり、人口整合の births/deaths 件数を変更しない。
- `worldLayout` が present なら schemaVersion1・`global-grid`・一意な region・bounded integer origin を検証し、region 集合が観測 center+halo と一致しない場合は fail-closed とする。合成時は全 snapshot の矩形 extent が一致すること、neighbor の origin 差分が direction の hex lattice offset と一致すること、active hex tile が共有 lattice 上で重複しないこと、living agent/構造物が active hex 内にあることを検証する。表示は最大64x32への集約で、agent/構造物/topic marker は terrain より優先する。
- 周辺リージョン人口変化は、前回・今回の両方に同じ region/direction がある census だけを比較する。neighbor tick が非原子的なので、絶対値5未満かつ大きい側の10%未満の差は snapshot 順序ノイズとして topic にしない。これは出生・死亡・移住を分離しない観測間変化であり、移住量や厳密な増減率の証明ではない。
- `focusAgentTracks` は注目個体表示用の bounded state で、living 最大3件と直近1観測だけの departed notice を含む最大4件。id は一意、観測回数・tick 順・living/departed と前回 living 集合の整合を検証し、矛盾なら fail-closed とする。living でも注目枠から外れた個体は departed 扱いせず静かに追跡を終える。departed は死亡確認ではなく、観測外・移出・死亡の区別が付かない表示である。
- `focusFamilyTracks` は注目家系表示用の bounded state で、active 最大2件と直近1観測だけの unobserved notice を含む最大3件。digest key は一意、観測回数・tick順・active なら現在リージョン living 数を超えないことを検証し、矛盾なら fail-closed とする。注目枠から外れたが観測内に残る家系は unobserved 扱いせず追跡を終える。unobserved は親や子孫の死亡・家系消滅の確認ではない。
- 保存契約では `livingAgentIds`（前回観測時の完全な living agent id 集合）を保持する。上限 `OBSERVER_MAX_TRACKED_AGENT_IDS`（MVP では 10000）以内の完全な集合がある場合に限り、`births = |currentAlive \\ previousLivingAgentIds|`、`deaths = |previousLivingAgentIds \\ currentAlive|` を same run で再計算できる。上限超過で完全な前回集合を保持できない場合は、前項の fallback に従い `births` / `deaths` は計算不能として MVP 対象外とする。ID を FIFO で削除した不完全な集合から正確な差分を報告しない。
- 保存失敗時は observation を `draft` にとどめ、公開しない。
- 同一 tick の再観測でも `observedAt` を更新しない（idempotent）。差分が 0 なら「変化なし」として topic 0 件で終端。

## 重複イベント識別契約

- イベント識別子は `(regionId, tick, kind, agentId?, position?)`（上流 `WorldEvent` のフィールド名に合わせる）。上流が `id` を返す場合はそれを優先。
- `seenEventIds` に含まれるイベントは「紹介済み」とし、再度 topic に選出しない。
- `seenEventIds` の上限 `OBSERVER_SEEN_EVENT_CAP = 500`。上限超過時は最古から削除（FIFO）。
- topic 選定は importance score 降順、同点は tick 昇順 → eventId 昇順で deterministic。
- topic は `OBSERVER_TOPIC_COUNT = 3` を上限とし、最低 0 件（変化なし）を許す。
- topic 化したイベントは same run で `seenEventIds` に追加。

## 非本番受入条件（固定 fixture）

固定 fixture を `tests/fixtures/ai_civilization_observer/observation_v1.json` に置き、
fixture の `snapshot` は上流 `WorldState` の **bounded サンプル（raw upstream layer）** であり、
`population` / `regionPopulation` など観測側で導出する値は含めない。
観測側の正規化済み記録は `previous`（保存スキーマ doc:89-94）が担う層であることを
`source` / `scenario` と合わせて識別できるようにする。
オフラインの schema / bounds テスト（`tests/test_ai_civilization_observer_contract.py`）で
以下を検証する（CI/本番接続なし）。

1. schema validation: 必須キー・型・上限が満たされる。
2. 入力 bound: `events` 配列長 <= 1000、snapshot の JSON bytes <= 512 KiB。
3. 重複排除契約: fixture の event id が unique（same run での topic 再選出を防ぐ前提）。
4. MoYoGarden activity: administer tick counter は変化しない（fixture で N/A、実測は後続）。

read-only 性（HTTP mutation が発生しない）は、このテストファイルおよび fixture 経路に HTTP 呼び出し/
POST が存在しないことをコードレビューで確認する（静的検査テストは任意）。

fixture には個人を特定しうる raw BOT データを含めない。集計値と合成 id のみ。
`births` / `deaths` は各 window の増分であり、前回 `metrics.births` / `metrics.deaths` との累積和は要求しない。
同じ前回観測の `populationLiving` / 単一 region の人口は、完全な `livingAgentIds` の件数と一致する。
完全な前回集合がある場合は `今回 living = 前回 living + 今回 births - 今回 deaths` を満たす。
migration による流入・流出も集合差分に含むため、この件数整合の例外にはならない。

## 後続カード

- production manual slot での実表示・復帰観測と auto rotation 移行判断

これは follow-up task として分離する。

## 検証記録（計画段階）

- 対象 repo clone は kanban scratch に作成。
- 分岐元 `origin/main` (SHA `a4eeecfc...`)。`git log --oneline origin/main..HEAD` は空。
- `gh issue view 1705` で本文・comments=0 を確認。
- MoYoGarden 上流 `src/protocol.ts` / `src/worker.ts` / `src/halo-region.ts` を読み、入力契約のフィールド名・上限を照合した。
- schema/bounds のオフラインテストを `tests/test_ai_civilization_observer_contract.py` に追加し、`pytest` で green を確認。
- 本番接続・deploy・activation は未実施。
