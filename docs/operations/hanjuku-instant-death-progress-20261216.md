# 半熟英雄: 即死候補を状態異常より上に評価し「いたずら書き」を使わせる（v2044）

## 事象

オーナー報告（2026-12-16）: 「半熟英雄で透明人間召喚してるけど、『いないいないばあ』
しかつかわなくて、『いたずら書き（イタズラがき）』をつかわないから進まない」。

とうめいにんげんの2技は skill1=`イタズラがき`（即死分類）、skill2=`イナイイナイバア`
（状態異常・対モ/対将とも威力0）。オーナー報告では状態異常ばかりが選ばれ
即死行が使われなかったが、報告の実機シナリオ（対将軍/対モンスター・敵兵士数の
実測有無・劣勢か）は未確定であり、下記「原因」は旧版コードからの推定である
（実機決定ログは未確認）。「常に」状態異常が選ばれたわけではない。

## 未確認事項（先に明記）

- **実機決定ログは未確認**。報告がどのシナリオ（対将軍か対モンスターか、
  敵兵士数が読めていたか、味方HPの変化）だったかは未確定である。
  下記の想定シナリオは合成メニュー駆動で固定したもので、実機再現の証明ではない。
- 反映後の確認項目（下記）で実機ログを照合するまでは「解消済み」とは扱わない。

## 原因

実機決定ログは未確認のため、以下は旧版コードからの推定である。「常に」
状態異常を選んだわけではなく、劣勢・経験学習・キャッシュ等の条件で
選ばれる技は変わり得た。

- **旧版で兵士未読の対将軍**: 即死行は 0.5 で、`monster_attack_policy` は
  即死行を選び得た（旧版も兵士未読 `multiple is None` では 0.5 を返して
  いた）。ただし `general_attack_lock=False` だったため、経験学習や
  停滞切替から状態異常行 skill2 へ逃げ得た。
- **旧版で敵兵士を実測して1人以上、または対モンスター/ボス**: 即死行は
  0点で両技0タイとなり policy が `None` になり、劣勢フォールバック
  （効果付き skill2）が状態異常を既定にした（劣勢でなければ既定 skill1）。
- 上記2経路に加え、状態異常技（笑）で味方HPが減らず attackless の
  `not_behind_keep` に入ると、skill2 を維持し得た。
- また `_monster_status_repeat_slots` は旧版「両技0」のメニューを対象外と
  していたため、即死+状態異常の4体では状態異常技の試行ラッチも立たなかった。

## 変更（v2044 `hanjuku-chart-v2044-instant-death-over-status`）

対象は通常版 `hanjuku-hero` のみ（`src/docich/hanjuku/`、`docs/`、
`ops/vm_actions/`、`tests/`）。speedrun の生成物は編集していない。

- `judgment/events.py`:
  - 定数 `INSTANT_DEATH_CANDIDATE_SCORE = 0.5` を追加。
  - `_score_monster_attack`: 即死行は、実測で将軍単独（`multiple is False`）の
    ときだけ 10**6。それ以外（兵士あり・未読 `multiple is None`・対モンスター/
    ボス）はすべて 0.5 とする。純0の状態異常行より上、正ダメージ行より下。
    自傷行の -1 判定は前段のまま維持する。
  - `_monster_status_repeat_slots`: 対象条件を「対モ威力0・非自傷・効果付き・
    非回復・相方が自分より高スコア」に変更（`scores[partner] > score`）。
    これで即死+状態異常の4体は状態異常側を1回試行でラッチし、正ダメージ
    相方を持つ既存ラッチ（デス等）は維持される。全121体で差分は4体のみ。
  - `_monster_attack_policy_default._decide`: 選ばれた即死行の相方が純0なら
    `instant_death_over_zero=True` とし、将軍戦では兵士>0/未読でも
    `general_attack_lock` を立てる。証拠に `instant_death_over_zero` を残し、
    `use_policy_while_behind` にも含める（新ruleは作らない。0.5 > 0 の
    既存の score 比較分岐で選ばれる）。
- `flows/battle_menus.py` `monster_menu_step`:
  - `general_lock` に加えて `policy_lock`（`instant_death_over_zero` の
    選択を経験学習で上書きしない）を導入し、action 選択を
    `default if policy_lock else experience.preferred(...)` とした。
  - 停滞時の blocked は従来どおり `general_lock` のときだけ
    `general_zero_slots` を渡す。対モンスターでは状態異常を1回試す余地を残す。
  - 新しい mem キーは作らない。`_monster_menu_attackless`、
    `MONSTER_ATTACKLESS_TURNS=1`、兵士数変化での stall 再作成、
    キャッシュ再決定条件、`MONSTER_MENU_TOTAL_CHOICES=40` は変更しない。

## 挙動表（合成駆動で固定。とうめいにんげん、敵HP不変）

| シナリオ | 条件 | 選択列 |
|---|---|---|
| A 対将軍 | 兵士5固定、味方HP 44→31→21 | `skill1, retreat, retreat` |
| B 対将軍 | 兵士10→9→8→7→6、味方HP減少 | `skill1 × 5`（兵士数変化で stall 再作成） |
| C 対将軍 | 兵士5固定、両HP固定 | `skill1` 継続（`zero_blocked`/`not_behind_keep`）、`skill2` は一度も選ばない |
| D 対モンスター | 両HP固定、キャッシュ維持でA送信まで駆動 | `skill1, skill1, skill2, skill1, skill1, skill1`。skill2送信は厳密に1回だけ（そのA送信時に `status_tried` ラッチ記録）。次ターン以降は `repeat_slots` で skill1 復帰・維持。JSON往復後も同じ |
| D' 対モンスター | 味方HP 44→31→21 | `skill1, skill2, retreat` |
| 経験学習 | skill1敗北5回学習・skill2推奨 | 将軍(兵士5)・モンスターとも `skill1` を維持（`policy_lock`） |
| ダークエルフ未読 | 対将軍・兵士数未読 | `general_attack_lock is True`、`general_zero_slots == ['skill2']`、状態異常を送らない |
| バリゾーゴン | 純粋な両技0・非即死（ばらす/わるぐち） | 従来どおり attackless 各1回→劣勢帰還 `['skill2','skill1','retreat']`、ラッチなし、repeat_slots は `()` |

想定シナリオ: 報告の実機は、A（対将軍・兵士あり）または D/D'（対モンスター）の
いずれかで状態異常ばかり選んでいたと推定されるが、決定ログ未確認のため未確定。

## 正ダメージ相方の変更（意図した挙動変更）

デス、モーグリ、エッグベビー、クレクレ、バッティングマン、ユニコーンは、
対将軍で兵士>0のとき即死行が0.5になるため `general_zero_slots` から外れる。
正ダメージ技が2ターン停滞したら停滞切替で即死行へ移れる（兵士未読時の
既存挙動と一致）。テストでは6体すべて `[dmg, dmg, instant]` の切替と
`general_zero_slots == []` を固定する。

2026-12-28 のオーナー指示で、エクスカリバーだけはこの例外から外れた。
`エクスカリバる` は実測した将軍単体に限り、兵士あり・未読・敵モンスター/
ボス・敵名や敵パネルが未確認の相手では `マサムネる` を維持し、停滞切替でも
即死行へ移らない（v2431）。

## fail-closed

技名の部分読み、行順違い、敵側メニュー、未知の召喚獣/技名では
policy・ラッチ対象列挙・attackless とも新規則が発火しない。
即死+自傷相方では自傷行が -1 のまま、回復相方を持つモンスターは
ラッチ対象外のまま（既存の表を維持）。

## 反映後の確認項目

実機決定ログの `monster_attack_policy` で次を確認する:

- `opponent_kind` / `enemy_soldiers` / `enemy_soldiers_source` / `score1` /
  `score2` / `rule` / `general_attack_lock` / `instant_death_over_zero` と、
  経験学習の結果（`experience.preferred` が skill2 を推しても skill1 を維持）。
- 将軍相手で兵士>=1 のときに `イタズラがき`（skill1）が選択され、
  状態異常技が一度も送られていないこと。
- 次ターンに `enemy_soldiers` が減少していること（即死/ダメージが
  実際に兵士線へ効いた証拠。減少しなければ停滞側の確認項目へ）。
- `monster_attack_policy` が `None` でないこと（技名の部分読み・HP未読で
  fail-closed になり、旧来の既定選択へ落ちていないこと）。

## 残るリスク

- 兵士数OCRの未読/cached/stale: 兵士数が読めない間は即死0.5+ロックで進むが、
  保持値が stale なまま固定される可能性は従来どおり未検証
  （`enemy_soldiers_source` の `frame`/`cached` で切り分ける）。
- 兵士数の±1揺れで stall が再作成され、attackless の帰還が遅れる
  （シナリオBの挙動。意図した既存仕様だが、揺れが続くと帰還しない）。
- 総選択上限40で有界に終わることはテストで固定したが、上限到達時は
  召喚獣を戻すだけであり、戦闘自体の勝敗は保証しない。
- 実機の報告シナリオが想定と異なる場合（例: 敵所有メニューや別モンスター）、
  本変更では解消しない。上記確認項目で切り分ける。

## テスト一覧

- `tests/test_hanjuku_monster_attack_scoring.py`: `multiple is True` の即死を
  `INSTANT_DEATH_CANDIDATE_SCORE`(0.5)へ更新。対モンスター0.5（状態異常0より上・
  正ダメージより下）と自傷 -1 の優先を追加。
- `tests/test_hanjuku_monster_vs_general_policy.py`: 全数検査を
  `soldiers == 0 or (instant_death_over_zero and other_score == 0)` 相当へ
  厳密化し、兵士6で即死ロックされるのが4体のみであることを維持。
  ダークエルフ未読の lock を True に更新。
- `tests/test_hanjuku_monster_status_repeat.py`: ケース6の代表をバリゾーゴンへ
  移し `['skill2','skill1','retreat']`・ラッチなしを維持。4体・デス・エッグベビーの
  ラッチ列挙、バリゾーゴン `()`、未知の召喚獣 `()` を明示。
- `tests/test_hanjuku_instant_death_progress.py`（新規）: シナリオA/B/C/D/D'、
  総上限40、4体の相手×兵士数×劣勢/優勢の表、正ダメージ相方6体の
  `zero_slots` と停滞切替、エクスカリバーの将軍単体限定・経験学習/
  no_damage・cached choice・敵未確認の fail-closed、
  ダークエルフ未読ロック、経験学習ロック（将軍/モンスター）、
  バリゾーゴン、fail-closed（部分読み・行順違い・敵側・未知・自傷/回復相方）。
- `ops/vm_actions/tests/test_collect_diagnostics.py`: v2040 の既存検証を残し、
  v2044 normal+speedrun の投影テストを追加。
