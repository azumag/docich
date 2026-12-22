"""Gameplay reference tables from gamecentergx / original charts (gcgx).

Static facts only: card damage tables, egg-drop rule, AI patterns, half-raw
level thresholds, event tables and summoned-monster skill names used by
tests, commentary and independent judgment. No network, no model calls.
Sources:

- https://gcgx.games/hanjuku/ (cards, bosses, castles, events, levels)
- games/hanjuku-sfc-speedrun/data/egg-drop-table.md (local transcription)
- https://wikiwiki.jp/hjksfc/エッグモンスター/攻撃データ (skill names, effects;
  transcribed once, matched by folded kana because the tile reader can drop a
  dakuten mark)
"""
from __future__ import annotations

from docich.hanjuku_egg_reference import general_max_hp, general_debut_chapter

# 切り札 basic stats: the whole gcgx kirihuda.html table (decimal ID 0..31).
# Owner 2026-10-03: 「全ての将軍と切り札のデータをちゃんと内部でデータとして持って」
# → 全32札を保持し、gcgx kirihuda.html と https://wikiwiki.jp/hjksfc/切り札
# （両出典は全列一致を確認）に統一する。旧 general_damage の未使用10件は正典値へ置換。
#   general_damage / monster_damage / boss_damage / soldier_damage
#       = 将軍・エッグモンスター・ボスへのダメージ、自軍兵士1人あたりのダメージ増加量
#   egg_drop = 卵落。`卵落 > 敵・味方将軍の最大HP合計 mod 16` で敵が卵を落とし、
#              以後その敵は召喚を使えない (egg_drop_threshold / can_drop_egg)
#   price     = 既存の実測価格はそのまま。未収録分は gcgx「入手場所(価格)」の先頭の
#              購入価格。None は G での購入先が無い（イベント・宝箱のみ）
#   effect    = gcgx「効果」列（空文字は効果なし）
# 敵卵の開幕判定に使う ID は CARD_IDS / ALL_CARD_IDS (合計 >= 48)。
CARDS: dict[str, dict] = {
    'イッテツーン': {'id': 0, 'general_damage': 10, 'monster_damage': 32, 'boss_damage': 16,
                     'soldier_damage': 0, 'egg_drop': 8, 'price': 1, 'effect': ''},
    'ダイチスイム': {'id': 1, 'general_damage': 6, 'monster_damage': 22, 'boss_damage': 8,
                     'soldier_damage': 3, 'egg_drop': 1, 'price': 2, 'effect': ''},
    'ブラッキー': {'id': 2, 'general_damage': 22, 'monster_damage': 50, 'boss_damage': 20,
                   'soldier_damage': 0, 'egg_drop': 3, 'price': None, 'effect': ''},
    'フットバース': {'id': 3, 'general_damage': 6, 'monster_damage': 48, 'boss_damage': 2,
                     'soldier_damage': 3, 'egg_drop': 5, 'price': None,
                     'effect': 'エグモン、ボスの防御力半減'},
    'ダンスライン': {'id': 4, 'general_damage': 16, 'monster_damage': 5, 'boss_damage': 1,
                     'soldier_damage': 3, 'egg_drop': 1, 'price': 5, 'effect': ''},
    'グリンボー': {'id': 5, 'general_damage': 32, 'monster_damage': 46, 'boss_damage': 18,
                   'soldier_damage': 1, 'egg_drop': 4, 'price': 6, 'effect': ''},
    'カルゲンジー': {'id': 6, 'general_damage': 12, 'monster_damage': 6, 'boss_damage': 1,
                     'soldier_damage': 5, 'egg_drop': 1, 'price': 8,
                     'effect': 'エグモン、ボスの攻撃力半減'},
    'ピッグローラー': {'id': 7, 'general_damage': 5, 'monster_damage': 38, 'boss_damage': 4,
                       'soldier_damage': 5, 'egg_drop': 2, 'price': None, 'effect': ''},
    'ラピニアール': {'id': 8, 'general_damage': 20, 'monster_damage': 48, 'boss_damage': 16,
                     'soldier_damage': 3, 'egg_drop': 1, 'price': 12,
                     'effect': 'エグモン、ボスの攻撃力半減'},
    'カンケリン': {'id': 9, 'general_damage': 10, 'monster_damage': 50, 'boss_damage': 24,
                   'soldier_damage': 1, 'egg_drop': 1, 'price': None, 'effect': ''},
    'デッドガン': {'id': 10, 'general_damage': 0, 'monster_damage': 0, 'boss_damage': 0,
                   'soldier_damage': 0, 'egg_drop': 0, 'price': 16,
                   'effect': '両軍全滅。城内戦で使用すると城Lvが1になる'},
    'ノリウツール': {'id': 11, 'general_damage': 0, 'monster_damage': 8, 'boss_damage': 8,
                     'soldier_damage': 0, 'egg_drop': 0, 'price': 18,
                     'effect': '使用者の現在HPの半分ダメージ。めをまわしてる！の追加効果'},
    'ブレイコウ': {'id': 12, 'general_damage': 0, 'monster_damage': 0, 'boss_damage': 0,
                   'soldier_damage': 0, 'egg_drop': 0, 'price': None,
                   'effect': 'てれている！！の追加効果'},
    'クースカン': {'id': 13, 'general_damage': 0, 'monster_damage': 56, 'boss_damage': 20,
                   'soldier_damage': 1, 'egg_drop': 0, 'price': 24,
                   'effect': '敵軍の将軍、兵士のHP半減。きぜつしてる！！の追加効果'},
    'ブンシーン': {'id': 14, 'general_damage': 7, 'monster_damage': 52, 'boss_damage': 32,
                   'soldier_damage': 7, 'egg_drop': 3, 'price': None, 'effect': ''},
    'ゼンマイン': {'id': 15, 'general_damage': 32, 'monster_damage': 96, 'boss_damage': 50,
                   'soldier_damage': 0, 'egg_drop': 3, 'price': 32, 'effect': ''},
    'バルムンク': {'id': 16, 'general_damage': 16, 'monster_damage': 255, 'boss_damage': 250,
                   'soldier_damage': 0, 'egg_drop': 5, 'price': None,
                   'effect': 'エッグモンスター即死'},
    'ミックミー': {'id': 17, 'general_damage': 64, 'monster_damage': 7, 'boss_damage': 32,
                   'soldier_damage': 0, 'egg_drop': 2, 'price': 40, 'effect': ''},
    'ファイアーボイス': {'id': 18, 'general_damage': 16, 'monster_damage': 16, 'boss_damage': 7,
                         'soldier_damage': 0, 'egg_drop': 4, 'price': 44,
                         'effect': '敵兵士全滅'},
    'グルミー': {'id': 19, 'general_damage': 68, 'monster_damage': 96, 'boss_damage': 100,
                 'soldier_damage': 4, 'egg_drop': 15, 'price': None,
                 'effect': 'エグモン、ボスの攻撃力半減'},
    'ブラックホール': {'id': 20, 'general_damage': 0, 'monster_damage': 0, 'boss_damage': 1,
                       'soldier_damage': 0, 'egg_drop': 0, 'price': 52,
                       'effect': '両軍の兵士全滅'},
    'シュプレボイス': {'id': 21, 'general_damage': 0, 'monster_damage': 0, 'boss_damage': 0,
                       'soldier_damage': 0, 'egg_drop': 0, 'price': None,
                       'effect': '敵を退却させる'},
    'エンジェリン': {'id': 22, 'general_damage': 0, 'monster_damage': 0, 'boss_damage': 0,
                     'soldier_damage': 0, 'egg_drop': 0, 'price': 32,
                     'effect': '将軍のHP全回復、エッグの残り使用回数を5回にする、兵士の回復・復活'},
    'ころぼぐんだん': {'id': 23, 'general_damage': 1, 'monster_damage': 1, 'boss_damage': 1,
                       'soldier_damage': 1, 'egg_drop': 12, 'price': 5, 'effect': ''},
    'バグストーム': {'id': 24, 'general_damage': 0, 'monster_damage': 100, 'boss_damage': 50,
                     'soldier_damage': 0, 'egg_drop': 0, 'price': None,
                     'effect': '両軍の将軍、兵士のHP半減'},
    'リューキーシ': {'id': 25, 'general_damage': 24, 'monster_damage': 96, 'boss_damage': 60,
                     'soldier_damage': 12, 'egg_drop': 4, 'price': 68, 'effect': ''},
    'ドデカヘー': {'id': 26, 'general_damage': 18, 'monster_damage': 18, 'boss_damage': 70,
                   'soldier_damage': 18, 'egg_drop': 2, 'price': 72,
                   'effect': 'エグモン、ボスの防御力半減'},
    'マグネガキン': {'id': 27, 'general_damage': 48, 'monster_damage': 48, 'boss_damage': 80,
                     'soldier_damage': 4, 'egg_drop': 8, 'price': 34,
                     'effect': 'エグモン、ボスの攻撃力半減'},
    'キャトルミュー': {'id': 28, 'general_damage': 224, 'monster_damage': 224, 'boss_damage': 90,
                       'soldier_damage': 0, 'egg_drop': 0, 'price': None,
                       'effect': 'せきかしてる！！の追加効果'},
    'ビッグウェイブ': {'id': 29, 'general_damage': 64, 'monster_damage': 32, 'boss_damage': 100,
                       'soldier_damage': 14, 'egg_drop': 0, 'price': 88, 'effect': ''},
    'ハリケーン': {'id': 30, 'general_damage': 10, 'monster_damage': 240, 'boss_damage': 100,
                   'soldier_damage': 10, 'egg_drop': 0, 'price': 38,
                   'effect': 'めをまわしてる！の追加効果'},
    'ファバード': {'id': 31, 'general_damage': 240, 'monster_damage': 240, 'boss_damage': 100,
                   'soldier_damage': 20, 'egg_drop': 0, 'price': 40,
                   'effect': 'もえている！！の追加効果。自軍の将軍、兵士のHP半減'},
}

# 召喚獣（エッグモンスター）の素の5能力。owner 2026-11-26: 選べるエッグの三択は
# 「強いモンスター」を選ぶ。出典: https://gcgx.games/hanjuku/egg_all.html
# (2026-11-26 取得, HP / 攻撃 / 防御 / 命中 / 速さ)。既知でない名前は順位付けしない
# （先頭候補）。owner 2026-12-11: 合計（ほぼHP）だけでは しろまどうし などの無力な
# 召喚獣を選ぶため、強さは egg_monster_strength (無力でない方が先、その中は
# HP × 攻撃 × 技威力) で決める。同点は先頭の候補を残す。
EGG_MONSTER_STATS: dict[str, tuple[int, int, int, int, int]] = {
    'エッグマン': (1, 1, 1, 1, 4),
    'エッグスライム': (15, 7, 3, 14, 2),
    'コロボックル': (29, 2, 1, 1, 15),
    'バリゾーゴン': (40, 6, 4, 12, 1),
    'ライトきょうだい': (129, 8, 3, 13, 2),
    'モザイクマン': (114, 7, 3, 15, 1),
    'ケロベロス': (119, 9, 4, 13, 2),
    'ランプキン': (100, 8, 7, 13, 6),
    'ウッドボール': (233, 9, 4, 13, 4),
    'セクシーボンバー': (190, 10, 3, 11, 2),
    'おーでーん': (233, 11, 3, 12, 1),
    'バルーンフィンチ': (192, 10, 1, 15, 3),
    'ボルシチ': (270, 11, 5, 10, 0),
    'くちびるナイト': (340, 12, 4, 12, 2),
    'てつじん８ごう': (481, 12, 6, 12, 1),
    'はんぎょじん': (300, 13, 3, 15, 3),
    'グランドパパ': (541, 10, 4, 15, 0),
    'ガートルード': (479, 14, 2, 14, 4),
    'デス': (502, 14, 4, 15, 3),
    'さすらいマンボー': (555, 13, 4, 15, 3),
    'しろまどうし': (786, 8, 6, 10, 1),
    'ワラワラ': (689, 15, 1, 15, 1),
    'ピスクピグプレム': (892, 13, 3, 10, 2),
    'ムーンマッスル': (908, 14, 5, 15, 0),
    'スカイプリンセス': (922, 13, 4, 11, 2),
    'ハデデス': (666, 15, 3, 15, 0),
    'おやすみメリー': (45, 8, 4, 14, 3),
    'さんようちゅう': (34, 6, 1, 15, 8),
    'ムンクゴースト': (60, 6, 1, 15, 4),
    'メイジュース': (129, 9, 3, 12, 3),
    'ファイナルゼリー': (151, 10, 2, 15, 1),
    'やよい': (141, 10, 4, 14, 2),
    'オイジュース': (234, 11, 4, 13, 1),
    'カメレオンマン': (213, 11, 3, 15, 1),
    'ダークエルフ': (240, 10, 3, 13, 2),
    'ウゴカザル': (120, 8, 0, 12, 0),
    'プチデビル': (267, 10, 3, 13, 3),
    'キャンドロー': (289, 12, 2, 15, 2),
    'なめくじおとこ': (373, 14, 2, 15, 1),
    'キノコやろう': (409, 15, 1, 12, 2),
    'ゲーラス': (375, 11, 3, 10, 2),
    'クレクレ': (521, 11, 4, 14, 1),
    'とうめいにんげん': (44, 12, 15, 13, 15),
    'ラビットサタン': (513, 12, 4, 12, 3),
    'スモーキーガスト': (602, 12, 2, 14, 1),
    'フランソワーズ': (929, 13, 2, 13, 2),
    'アモン': (699, 14, 4, 13, 2),
    'デビルウーマン': (889, 13, 2, 14, 6),
    'ルキュフェル': (899, 15, 1, 13, 4),
    'バブリー': (999, 14, 1, 11, 1),
    'バール': (1207, 13, 4, 13, 1),
    'フラフラ': (40, 7, 3, 14, 1),
    'ゾンビ': (177, 15, 3, 15, 0),
    'ニンフ': (100, 11, 4, 14, 1),
    'エルフドラゴン': (147, 9, 2, 15, 7),
    'ドラゴンたろう': (116, 10, 3, 14, 3),
    'ベビーモス': (136, 10, 5, 15, 2),
    'モーグリ': (215, 10, 2, 10, 5),
    'ハーフドラゴン': (270, 11, 1, 13, 0),
    'コマイヌ': (246, 12, 5, 12, 1),
    'ドラゴンフライ': (263, 12, 2, 15, 3),
    'ローラーキラー': (348, 11, 2, 14, 1),
    'タマゴキャリー': (323, 12, 4, 13, 1),
    'ぼーぼーどり': (371, 12, 1, 13, 5),
    'マシンナイト': (496, 12, 6, 13, 1),
    'ダディ': (577, 13, 1, 14, 3),
    'ドラゴンパピー': (322, 11, 6, 14, 2),
    'ヘビーモス': (557, 13, 4, 13, 1),
    'テュポーン': (564, 12, 3, 15, 2),
    'ハニワゴーレム': (648, 14, 8, 10, 1),
    'あ　た　し　☆': (770, 15, 2, 10, 2),
    'ぞうさんだいおう': (835, 15, 2, 11, 3),
    'サイクロプス': (1034, 13, 3, 12, 2),
    'にんげんライダー': (889, 13, 4, 11, 2),
    'てんりゅう': (1216, 15, 1, 12, 6),
    'ちきゅうちゃん': (9999, 15, 1, 12, 1),
    'コロコロムシ': (18, 7, 13, 15, 5),
    'あいのししゃ': (40, 9, 1, 15, 1),
    'マミー': (71, 7, 2, 14, 4),
    'メトロノーム': (115, 8, 4, 14, 2),
    'フリージボーイ': (144, 10, 1, 14, 3),
    'ニンニクマン': (140, 10, 3, 13, 2),
    'バッティングマン': (165, 11, 3, 14, 2),
    'エルフ': (175, 10, 3, 15, 9),
    'サンドワーム': (202, 11, 5, 11, 1),
    'コーヒービート': (261, 13, 3, 12, 3),
    'なると': (330, 8, 0, 15, 0),
    'エクスカリバー': (299, 15, 4, 14, 1),
    'ヒュドラ': (396, 12, 3, 13, 4),
    'ユニコーン': (429, 12, 4, 15, 5),
    'ガーコイル': (217, 13, 9, 15, 6),
    'スロウケンタ': (495, 13, 4, 14, 1),
    'メデューサ': (497, 14, 4, 14, 2),
    'たまごまじん': (561, 12, 3, 14, 3),
    'アマゾン': (647, 10, 2, 14, 5),
    'シカルドラゴン': (707, 14, 2, 15, 4),
    'フロストベビー': (682, 13, 5, 11, 1),
    'アレス': (677, 14, 5, 13, 1),
    'レッドドラゴン': (912, 15, 3, 12, 3),
    'カバドラゴン': (1255, 15, 7, 13, 1),
    'ハデス': (6666, 15, 3, 15, 1),
    'スプリミリョーネ': (544, 13, 6, 12, 1),
    'フォーリシア': (483, 12, 5, 12, 6),
    'ウイナッツォ': (537, 13, 8, 13, 1),
    'サマカンテ': (614, 14, 3, 13, 5),
    'エッグママ': (2345, 12, 7, 14, 1),
    'ノブナーガ': (1582, 11, 7, 9, 1),
    'ランパイア': (426, 12, 8, 12, 1),
    'だいとうりょう': (2301, 15, 9, 14, 1),
    'だいまおう': (1218, 13, 6, 13, 1),
    'ハードマン': (500, 1, 1, 13, 1),
    'ハードロボ': (1688, 13, 6, 11, 1),
    'グランドパパ(怒)': (501, 15, 2, 12, 3),
    'サナギボイルド': (250, 15, 1, 13, 1),
    'クーモン': (1600, 15, 7, 15, 2),
    'スーモン': (1620, 12, 7, 15, 7),
    'シリアスボイルド': (1999, 15, 9, 13, 0),
    'ハイパーボイルド': (1999, 15, 11, 14, 0),
    'エッグマンナイト': (2, 10, 4, 2, 4),
    'キングエッグマン': (999, 15, 4, 4, 2),
    'あけまつ': (256, 1, 1, 1, 15),
    'しんエッグマン': (3, 4, 15, 4, 2),
    'おめでとり': (1000, 1, 1, 1, 1),
    'エッグベビー': (1, 5, 15, 15, 15),
}


# 卵ごとの出現モンスター表。出典: https://gcgx.games/hanjuku/egg と
# colorful_egg.html / evil_egg.html / wonder_egg.html / super_egg.html /
# egg_sp.html / egg_other.html (2026-12-16 取得)。主表の列は残使用回数1..5。
# ゲーム内の季節は info.html どおり 春=3-5月, 夏=6-8月, 秋=9-11月,
# 冬=12/1/2月。補正後レベルは 0..15 に clamp する。gcgx には 16/17 の特別
# 処理もあるが、配信投影が必要とするのは現行レベル表なのでここでは入力を
# そのまま 0..15 へ収め、16/17 の特別分岐を推測では示さない。
MAIN_EGG_APPEARANCE_TABLES: dict[str, dict[int, tuple[str, str, str, str, str]]] = {'イビル': {0: ('おやすみメリー', 'ファイナルゼリー', 'カメレオンマン', 'ウゴカザル', 'クレクレ'),
         1: ('おやすみメリー', 'ファイナルゼリー', 'ダークエルフ', 'プチデビル', 'とうめいにんげん'),
         2: ('おやすみメリー', 'やよい', 'ダークエルフ', 'キャンドロー', 'ラビットサタン'),
         3: ('さんようちゅう', 'やよい', 'ウゴカザル', 'なめくじおとこ', 'スモーキーガスト'),
         4: ('さんようちゅう', 'オイジュース', 'ウゴカザル', 'キノコやろう', 'フランソワーズ'),
         5: ('さんようちゅう', 'オイジュース', 'プチデビル', 'ゲーラス', 'アモン'),
         6: ('ムンクゴースト', 'カメレオンマン', 'プチデビル', 'クレクレ', 'アモン'),
         7: ('ムンクゴースト', 'カメレオンマン', 'キャンドロー', 'とうめいにんげん', 'デビルウーマン'),
         8: ('ムンクゴースト', 'ダークエルフ', 'なめくじおとこ', 'ラビットサタン', 'デビルウーマン'),
         9: ('メイジュース', 'ダークエルフ', 'キノコやろう', 'スモーキーガスト', 'ルキュフェル'),
         10: ('メイジュース', 'ウゴカザル', 'ゲーラス', 'フランソワーズ', 'ルキュフェル'),
         11: ('メイジュース', 'ウゴカザル', 'クレクレ', 'アモン', 'バブリー'),
         12: ('ファイナルゼリー', 'プチデビル', 'とうめいにんげん', 'デビルウーマン', 'バブリー'),
         13: ('ファイナルゼリー', 'キャンドロー', 'ラビットサタン', 'ルキュフェル', 'バール'),
         14: ('やよい', 'なめくじおとこ', 'スモーキーガスト', 'バブリー', 'バール'),
         15: ('スプリミリョーネ', 'フォーリシア', 'ウイナッツォ', 'サマカンテ', 'バール')},
 'カラフル': {0: ('エッグスライム', 'モザイクマン', 'ウッドボール', 'おーでーん', 'グランドパパ'),
          1: ('エッグスライム', 'モザイクマン', 'セクシーボンバー', 'バルーンフィンチ', 'ガートルード'),
          2: ('エッグスライム', 'ケロベロス', 'セクシーボンバー', 'ボルシチ', 'デス'),
          3: ('コロボックル', 'ケロベロス', 'おーでーん', 'くちびるナイト', 'さすらいマンボー'),
          4: ('コロボックル', 'ランプキン', 'おーでーん', 'てつじん８ごう', 'しろまどうし'),
          5: ('コロボックル', 'ランプキン', 'バルーンフィンチ', 'はんぎょじん', 'ワラワラ'),
          6: ('バリゾーゴン', 'ウッドボール', 'バルーンフィンチ', 'グランドパパ', 'ワラワラ'),
          7: ('バリゾーゴン', 'ウッドボール', 'ボルシチ', 'ガートルード', 'ピスクピグプレム'),
          8: ('バリゾーゴン', 'セクシーボンバー', 'くちびるナイト', 'デス', 'ピスクピグプレム'),
          9: ('ライトきょうだい', 'セクシーボンバー', 'てつじん８ごう', 'さすらいマンボー', 'ムーンマッスル'),
          10: ('ライトきょうだい', 'おーでーん', 'はんぎょじん', 'しろまどうし', 'ムーンマッスル'),
          11: ('ライトきょうだい', 'おーでーん', 'グランドパパ', 'ワラワラ', 'スカイプリンセス'),
          12: ('モザイクマン', 'バルーンフィンチ', 'ガートルード', 'ピスクピグプレム', 'スカイプリンセス'),
          13: ('モザイクマン', 'ボルシチ', 'デス', 'ムーンマッスル', 'ハデデス'),
          14: ('ケロベロス', 'くちびるナイト', 'さすらいマンボー', 'スカイプリンセス', 'ハデデス'),
          15: ('しんエッグマン', 'エッグベビー', 'おめでとり', 'あけまつ', 'キングエッグマン')},
 'スーパー': {0: ('コロコロムシ', 'フリージボーイ', 'エルフ', 'サンドワーム', 'ヒュドラ'),
          1: ('コロコロムシ', 'フリージボーイ', 'サンドワーム', 'コーヒービート', 'ユニコーン'),
          2: ('コロコロムシ', 'ニンニクマン', 'サンドワーム', 'なると', 'ガーコイル'),
          3: ('あいのししゃ', 'ニンニクマン', 'コーヒービート', 'エクスカリバー', 'スロウケンタ'),
          4: ('あいのししゃ', 'バッティングマン', 'コーヒービート', 'ヒュドラ', 'メデューサ'),
          5: ('あいのししゃ', 'バッティングマン', 'なると', 'ユニコーン', 'たまごまじん'),
          6: ('マミー', 'エルフ', 'なると', 'ガーコイル', 'アマゾン'),
          7: ('マミー', 'エルフ', 'エクスカリバー', 'スロウケンタ', 'シカルドラゴン'),
          8: ('マミー', 'サンドワーム', 'ヒュドラ', 'メデューサ', 'フロストベビー'),
          9: ('メトロノーム', 'サンドワーム', 'ユニコーン', 'たまごまじん', 'フロストベビー'),
          10: ('メトロノーム', 'コーヒービート', 'ガーコイル', 'アマゾン', 'アレス'),
          11: ('メトロノーム', 'なると', 'スロウケンタ', 'シカルドラゴン', 'アレス'),
          12: ('フリージボーイ', 'なると', 'メデューサ', 'フロストベビー', 'レッドドラゴン'),
          13: ('なると', 'エクスカリバー', 'たまごまじん', 'アレス', 'レッドドラゴン'),
          14: ('なると', 'ヒュドラ', 'アマゾン', 'レッドドラゴン', 'カバドラゴン'),
          15: ('なると', 'にんげんライダー', 'フロストベビー', 'レッドドラゴン', 'カバドラゴン')},
 'ワンダー': {0: ('フラフラ', 'ドラゴンたろう', 'ハーフドラゴン', 'ドラゴンフライ', 'あ\u3000た\u3000し\u3000☆'),
          1: ('フラフラ', 'ドラゴンたろう', 'コマイヌ', 'ローラーキラー', 'あ\u3000た\u3000し\u3000☆'),
          2: ('フラフラ', 'ベビーモス', 'コマイヌ', 'タマゴキャリー', 'あ\u3000た\u3000し\u3000☆'),
          3: ('ゾンビ', 'ベビーモス', 'ドラゴンフライ', 'ぼーぼーどり', 'あ\u3000た\u3000し\u3000☆'),
          4: ('ゾンビ', 'モーグリ', 'ドラゴンフライ', 'マシンナイト', 'あ\u3000た\u3000し\u3000☆'),
          5: ('ゾンビ', 'モーグリ', 'ローラーキラー', 'ダディ', 'あ\u3000た\u3000し\u3000☆'),
          6: ('ニンフ', 'ハーフドラゴン', 'ローラーキラー', 'ドラゴンパピー', 'あ\u3000た\u3000し\u3000☆'),
          7: ('ニンフ', 'ハーフドラゴン', 'タマゴキャリー', 'ヘビーモス', 'あ\u3000た\u3000し\u3000☆'),
          8: ('ニンフ', 'コマイヌ', 'ぼーぼーどり', 'テュポーン', 'あ\u3000た\u3000し\u3000☆'),
          9: ('エルフドラゴン', 'コマイヌ', 'マシンナイト', 'ハニワゴーレム', 'あ\u3000た\u3000し\u3000☆'),
          10: ('エルフドラゴン', 'ドラゴンフライ', 'ダディ', 'ぞうさんだいおう', 'あ\u3000た\u3000し\u3000☆'),
          11: ('エルフドラゴン', 'ドラゴンフライ', 'ドラゴンパピー', 'サイクロプス', 'あ\u3000た\u3000し\u3000☆'),
          12: ('ドラゴンたろう', 'ローラーキラー', 'ヘビーモス', 'にんげんライダー', 'あ\u3000た\u3000し\u3000☆'),
          13: ('ベビーモス', 'ローラーキラー', 'テュポーン', 'てんりゅう', 'あ\u3000た\u3000し\u3000☆'),
          14: ('モーグリ', 'タマゴキャリー', 'ハニワゴーレム', 'ちきゅうちゃん', 'タマゴキャリー'),
          15: ('マシンナイト', 'ダディ', 'てんりゅう', 'ちきゅうちゃん', 'タマゴキャリー')}}

# いっぱつエッグ: egg_sp.html の「半熟レベル + 乱数(0..3)*25 + 10」表。
# 乱数列ごとの候補であり、どの列が出るかは画面だけからは決まらない。
IPPATSU_EGG_APPEARANCE_TABLE: dict[int, tuple[str, str, str, str]] = {0: ('おーでーん', 'ウゴカザル', 'ドラゴンフライ', 'コーヒービート'),
 1: ('バルーンフィンチ', 'プチデビル', 'ローラーキラー', 'なると'),
 2: ('ボルシチ', 'キャンドロー', 'タマゴキャリー', 'エクスカリバー'),
 3: ('くちびるナイト', 'なめくじおとこ', 'ぼーぼーどり', 'ヒュドラ'),
 4: ('てつじん８ごう', 'キノコやろう', 'マシンナイト', 'ユニコーン'),
 5: ('はんぎょじん', 'ゲーラス', 'ダディ', 'ガーコイル'),
 6: ('グランドパパ', 'クレクレ', 'ドラゴンパピー', 'スロウケンタ'),
 7: ('ガートルード', 'とうめいにんげん', 'ヘビーモス', 'メデューサ'),
 8: ('デス', 'ラビットサタン', 'テュポーン', 'たまごまじん'),
 9: ('さすらいマンボー', 'スモーキーガスト', 'ハニワゴーレム', 'アマゾン'),
 10: ('しろまどうし', 'フランソワーズ', 'あ\u3000た\u3000し\u3000♥', 'シカルドラゴン'),
 11: ('ワラワラ', 'アモン', 'ぞうさんだいおう', 'フロストベビー'),
 12: ('ピスクピグプレム', 'デビルウーマン', 'サイクロプス', 'アレス'),
 13: ('ムーンマッスル', 'ルキュフェル', 'にんげんライダー', 'レッドドラゴン'),
 14: ('スカイプリンセス', 'バブリー', 'てんりゅう', 'カバドラゴン'),
 15: ('ハデデス', 'バール', 'ちきゅうちゃん', 'ハデス')}

# エラベルエッグ: egg_sp.html の No1..25 表。列はカラフル/イビル/ワンダー/
# スーパーの基本卵に対応する。三択は乱数条件で絞られるため、予測不能な
# ところを単一モンスターと表示しないための候補データである。
ERABEL_EGG_COLUMNS: tuple[str, str, str, str] = ('カラフル', 'イビル', 'ワンダー', 'スーパー')
ERABEL_EGG_APPEARANCE_TABLE: dict[int, tuple[str, str, str, str]] = {1: ('エッグスライム', 'おやすみメリー', 'フラフラ', 'コロコロムシ'),
 2: ('コロボックル', 'さんようちゅう', 'ゾンビ', 'あいのししゃ'),
 3: ('バリゾーゴン', 'ムンクゴースト', 'ニンフ', 'マミー'),
 4: ('ライトきょうだい', 'メイジュース', 'エルフドラゴン', 'メトロノーム'),
 5: ('モザイクマン', 'ファイナルゼリー', 'ドラゴンたろう', 'フリージボーイ'),
 6: ('ケロベロス', 'やよい', 'ベビーモス', 'ニンニクマン'),
 7: ('ランプキン', 'オイジュース', 'モーグリ', 'バッティングマン'),
 8: ('ウッドボール', 'カメレオンマン', 'ハーフドラゴン', 'エルフ'),
 9: ('セクシーボンバー', 'ダークエルフ', 'コマイヌ', 'サンドワーム'),
 10: ('おーでーん', 'ウゴカザル', 'ドラゴンフライ', 'コーヒービート'),
 11: ('バルーンフィンチ', 'プチデビル', 'ローラーキラー', 'なると'),
 12: ('ボルシチ', 'キャンドロー', 'タマゴキャリー', 'エクスカリバー'),
 13: ('くちびるナイト', 'なめくじおとこ', 'ぼーぼーどり', 'ヒュドラ'),
 14: ('てつじん８ごう', 'キノコやろう', 'マシンナイト', 'ユニコーン'),
 15: ('はんぎょじん', 'ゲーラス', 'ダディ', 'ガーコイル'),
 16: ('グランドパパ', 'クレクレ', 'ドラゴンパピー', 'スロウケンタ'),
 17: ('ガートルード', 'とうめいにんげん', 'ヘビーモス', 'メデューサ'),
 18: ('デス', 'ラビットサタン', 'テュポーン', 'たまごまじん'),
 19: ('さすらいマンボー', 'スモーキーガスト', 'ハニワゴーレム', 'アマゾン'),
 20: ('しろまどうし', 'フランソワーズ', 'あ\u3000た\u3000し\u3000☆', 'シカルドラゴン'),
 21: ('ワラワラ', 'アモン', 'ぞうさんだいおう', 'フロストベビー'),
 22: ('ピスクピグプレム', 'デビルウーマン', 'サイクロプス', 'アレス'),
 23: ('ムーンマッスル', 'ルキュフェル', 'にんげんライダー', 'レッドドラゴン'),
 24: ('スカイプリンセス', 'バブリー', 'てんりゅう', 'カバドラゴン'),
 25: ('ハデデス', 'バール', 'ちきゅうちゃん', 'ハデス')}

# 卵の基本仕様。initial_uses は初期残回数、max_uses は天使の泉を含む上限。
# まねっこ/スロットは相手や乱数依存なので deterministic な出現表を持たない。
EGG_TYPE_RULES: dict[str, dict] = {
    'カラフル': {'display': 'カラフルエッグ', 'kind': 'level_table', 'initial_uses': 4, 'max_uses': 5},
    'イビル': {'display': 'イビルエッグ', 'kind': 'level_table', 'initial_uses': 4, 'max_uses': 5},
    'ワンダー': {'display': 'ワンダーエッグ', 'kind': 'level_table', 'initial_uses': 4, 'max_uses': 5},
    'スーパー': {'display': 'スーパーエッグ', 'kind': 'level_table', 'initial_uses': 4, 'max_uses': 5},
    'エラベル': {'display': 'エラベルエッグ', 'kind': 'erabel_choice', 'initial_uses': 4, 'max_uses': 5},
    'いっぱつ': {'display': 'いっぱつエッグ', 'kind': 'ippatsu_random', 'initial_uses': 1, 'max_uses': 1},
    'キング': {'display': 'キングエッグ', 'kind': 'fixed', 'monster': 'キングエッグマン', 'initial_uses': 1, 'max_uses': 1},
    'スロット': {'display': 'スロットエッグ', 'kind': 'slot_random', 'initial_uses': 4, 'max_uses': 5},
    'サイバー': {'display': 'サイバーエッグ', 'kind': 'fixed_scaled_hp', 'monster': 'マシンナイト', 'initial_uses': 4, 'max_uses': 5},
    'まねっこ': {'display': 'まねっこエッグ', 'kind': 'copy', 'initial_uses': 4, 'max_uses': 5},
    'かどまつ': {'display': 'かどまつエッグ', 'kind': 'fixed_transform', 'monster': 'あけまつ', 'initial_uses': 4, 'max_uses': 5},
    'くさってる': {'display': 'くさってるエッグ', 'kind': 'fixed', 'monster': 'ゾンビ', 'initial_uses': 4, 'max_uses': 5},
    'おそなえ': {'display': 'おそなえエッグ', 'kind': 'fixed', 'monster': 'おめでとり', 'initial_uses': 4, 'max_uses': 5},
    'ベビー': {'display': 'ベビーエッグ', 'kind': 'fixed', 'monster': 'エッグベビー', 'initial_uses': 4, 'max_uses': 5},
    'かぼちゃ': {'display': 'カボチャエッグ', 'kind': 'fixed_scaled_hp', 'monster': 'ランプキン', 'initial_uses': 4, 'max_uses': 5},
    '－': {'display': '－', 'kind': 'none', 'initial_uses': 0, 'max_uses': 0},
}

# egg_other.html「使用回数とHP」の実測表。マシンナイト/ランプキンは残使用
# 回数ごとに最大HPが変わる。
USE_SCALED_MONSTER_HP: dict[str, dict[int, int]] = {
    'マシンナイト': {1: 620, 2: 744, 3: 868, 4: 992, 5: 1116},
    'ランプキン': {1: 125, 2: 150, 3: 175, 4: 200, 5: 225},
}

_EGG_TYPE_ALIASES: dict[str, str] = {
    'カボチャ': 'かぼちゃ', 'カボチャエッグ': 'かぼちゃ',
    'くさってるエッグ': 'くさってる', '－': '－',
}
_EGG_TABLE_MONSTER_ALIASES: dict[str, str] = {
    'あ　た　し　☆': 'あ た し ♥',
    'あ　た　し　♥': 'あ た し ♥',
    'タマゴキャリー': 'たまごキャリー',
    'スプリミリョーネ': 'スプリミョーネ',
    'フリージボーイ': 'フリージーボーイ',
}


def egg_monster_total(name):
    """Return the summed five stats for a known monster, else None."""
    stats = EGG_MONSTER_STATS.get(name) if isinstance(name, str) else None
    return sum(stats) if stats else None


# Picker labels that differ from the MONSTER_SKILLS spelling. Only spellings
# actually read on screen belong here: the battle panel's フリージボーイ and
# タマゴキャリー (judgment/events.py _MONSTER_DISPLAY_ALIASES). The g502
# picker's ASCII 8 in てつじん8ごう (v99) is handled by the digit fold below.
EGG_MONSTER_SCREEN_ALIASES: dict[str, str] = {
    'フリージボーイ': 'フリージーボーイ',
    'タマゴキャリー': 'たまごキャリー',
}
# The four monsters whose EGG_MONSTER_STATS (gcgx) key is spelled differently
# from MONSTER_SKILLS / MONSTER_ATTACK_DATA (wikiwiki). Used only to look up
# the stats, never accepted as an on-screen label.
_EGG_STATS_SPELLING: dict[str, str] = {
    'あ た し ♥': 'あ　た　し　☆',
    'たまごキャリー': 'タマゴキャリー',
    'スプリミョーネ': 'スプリミリョーネ',
    'フリージーボーイ': 'フリージボーイ',
}
_EGG_DIGIT_FOLD = str.maketrans('０１２３４５６７８９', '0123456789')

# Summons with no way to fight (wikiwiki hjksfc エッグモンスター/攻撃データ,
# fetched 2026-12-11). Both skills have 威力 0 and neither is 即死, 自爆 or
# HP半減:
#   しろまどうし  ケアル (HP回復) / ソーリー (両軍エグモンを卵に戻す).
#                 Owner 2026-12-11 called it 無力.
#   ゾンビ        ゾンビパンチ (自分に100ダメージ) / ケアル (自滅).
#   ウゴカザル    なぐれっ！ / かきむしれ！ (効果なし).
#                 ゾンビ and ウゴカザル are the owner's MELEE_ONLY_SUMMONS
#                 (2026-11-24).
#   あけまつ      ごあいさつ (敵味方ステータス交換) / おもてなし (エグモン召喚).
#   エッグマン    エッグチョップ / エッグキック (効果なし).
#   しんエッグマン メガチョップ / メガキック (効果なし).
# A 威力 0 table row is not proof of powerlessness. These still fight:
# ちきゅうちゃん (自爆, 全員HP半減), ダークエルフ / マミー / とうめいにんげん /
# クーモン (即死), ランプキン / くちびるナイト / バリゾーゴン / フリージーボーイ /
# バルーンフィンチ (HP半減).
EGG_POWERLESS_MONSTERS: frozenset[str] = frozenset({
    'しろまどうし', 'ゾンビ', 'ウゴカザル', 'あけまつ', 'エッグマン', 'しんエッグマン',
})

# Owner 2026-12-20: 選べるエッグはこの優先順で選ぶ。表記ゆれを正典の
# 画面/スキル表の名前へ直した順序であり、一覧に無い候補だけ従来の強さ順へ落とす。
EGG_CHOICE_PRIORITY: tuple[str, ...] = (
    'ハデス', 'カバドラゴン', 'バール', 'ムーンマッスル', 'レッドドラゴン',
    'ピスクピグプレム', 'スカイプリンセス', 'フランソワーズ', 'ハデデス', 'ルキュフェル',
    'サイクロプス', 'にんげんライダー', 'デビルウーマン', 'アレス', 'バブリー',
    'ぞうさんだいおう', 'たまごまじん', 'アマゾン', 'スモーキーガスト', 'アモン',
    'ハニワゴーレム', 'フロストベビー', 'シカルドラゴン', 'テュポーン', 'ラビットサタン',
    'あ た し ♥', 'デス', 'ヘビーモス', 'とうめいにんげん', 'メデューサ',
    'ガートルード', 'クレクレ', 'スロウケンタ', 'マシンナイト', 'ドラゴンパピー',
    'ぼーぼーどり', 'ヒュドラ', 'グランドパパ', 'ガーコイル', 'ダディ',
    'てつじん８ごう', 'キノコやろう', 'ランプキン', 'エクスカリバー', 'ボルシチ',
    'ローラーキラー', 'たまごキャリー', 'ゲーラス', 'はんぎょじん', 'おーでーん',
    'コーヒービート', 'バルーンフィンチ', 'モーグリ', 'ハーフドラゴン', 'バッティングマン',
    'エルフ', 'ニンニクマン', 'ベビーモス', 'ケロベロス', 'やよい',
    'モザイクマン', 'ファイナルゼリー', 'ドラゴンたろう', 'フリージーボーイ', 'メトロノーム',
    'メイジュース', 'ライトきょうだい', 'ムンクゴースト', 'ニンフ', 'バリゾーゴン',
    'コロボックル', 'さんようちゅう', 'ゾンビ', 'あいのししゃ', 'エッグスライム',
    'おやすみメリー', 'フラフラ', 'コロコロムシ',
)
_EGG_CHOICE_PRIORITY_INDEX = {name: index for index, name in enumerate(EGG_CHOICE_PRIORITY)}


def egg_choice_priority(name):
    """The owner-ordered selectable-egg rank for a picker label, else None."""
    key = egg_monster_key(name)
    return _EGG_CHOICE_PRIORITY_INDEX.get(key)


def egg_monster_key(name):
    """The MONSTER_SKILLS name for an on-screen picker label, else None.

    Digits compare folded (v99: the picker drew ASCII 8 in てつじん8ごう while
    the table has a full-width ８), so a different number (てつじん9ごう)
    stays unknown.
    """
    if not isinstance(name, str):
        return None
    folded = EGG_MONSTER_SCREEN_ALIASES.get(name, name).translate(_EGG_DIGIT_FOLD)
    for key in MONSTER_SKILLS:
        if key.translate(_EGG_DIGIT_FOLD) == folded:
            return key
    return None


def egg_monster_stats(name):
    """The five gcgx stats (HP, 攻撃, 防御, 命中, 速さ) for a picker label, else None."""
    key = egg_monster_key(name)
    return EGG_MONSTER_STATS.get(_EGG_STATS_SPELLING.get(key, key)) if key else None


def egg_monster_power(name):
    """攻撃力 x the best usable skill's 威力 x 回数, else None.

    wikiwiki 攻撃データ: damage is basically エグモンの攻撃力 x 技威力. An ALL
    row deals only the 攻撃力 to a general, so ALL rows count their 対モ
    column only. 自爆 rows are left out because the normal skill choice never
    fires them. A monster whose skills are effects only (即死, HP半減) keeps
    威力 1, so it ranks by HP x 攻撃力 instead of scoring zero.
    """
    key = egg_monster_key(name)
    stats = egg_monster_stats(key)
    data = MONSTER_ATTACK_DATA.get(key) if key else None
    if stats is None or not isinstance(data, dict):
        return None
    best = 0
    for _skill, vs_monster, vs_general, hits, is_all, self_damage in data.values():
        if self_damage:
            continue
        per_hit = vs_monster if is_all else max(vs_monster, vs_general)
        best = max(best, per_hit * max(1, hits))
    return stats[1] * max(1, best)


def egg_monster_strength(name):
    """(tier, HP x power) for a picker label, else None.

    tier 1 = can fight, 0 = EGG_POWERLESS_MONSTERS. Comparing the tuples puts
    every fighter above every powerless monster.
    """
    key = egg_monster_key(name)
    stats, power = egg_monster_stats(key), egg_monster_power(key)
    if stats is None or power is None:
        return None
    return (0 if key in EGG_POWERLESS_MONSTERS else 1, stats[0] * power)


def egg_choice_scores(names):
    """Evidence rows [label, tier, score] for the decision log (None if unknown)."""
    rows = []
    for name in names or ():
        strength = egg_monster_strength(name)
        rows.append([name, *strength] if strength else [name, None, None])
    return rows


def strongest_egg_candidate(names):
    """Pick the owner-prioritized selectable monster, else the strongest fallback.

    Owner 2026-12-20's explicit order outranks the computed damage score. Only
    when none of the visible candidates is in that order do we use the 2026-12-11
    fallback: any fighter beats any powerless monster, then HP x 攻撃力 x best
    威力 decides. Unknown rows never reorder the picker. Returns the visible label.
    """
    prioritized = [(egg_choice_priority(name), index, name)
                   for index, name in enumerate(names or ())]
    prioritized = [row for row in prioritized if row[0] is not None]
    if prioritized:
        return min(prioritized)[2]
    best, best_strength = None, None
    for name in names or ():
        strength = egg_monster_strength(name)
        if strength is None:
            continue
        if best_strength is None or strength > best_strength:
            best, best_strength = name, strength
    return best

# 卵落 values: CARDS が唯一の出典 (owner 2026-10-03: 全32札を保持)。既存19件の値は
# gcgx card table (fetched 2026-09-29) と同一のまま。A card drops the enemy egg
# when its 卵落 is strictly greater than the two generals' max-HP sum mod 16
# (see egg_drop_threshold / can_drop_egg).
EGG_DROP_VALUES: dict[str, int] = {name: card['egg_drop'] for name, card in CARDS.items()}

# Actual zero-based No., not price or this module's supported-card order.
# Local README examples + https://wikiwiki.jp/hjksfc/切り札 (No. column).
CARD_IDS: dict[str, int] = {
    'イッテツーン': 0, 'ダイチスイム': 1, 'ブラッキー': 2, 'フットバース': 3,
    'グリンボー': 5, 'ピッグローラー': 7, 'カンケリン': 9, 'ノリウツール': 11,
    'クースカン': 13, 'ゼンマイン': 15, 'ミックミー': 17, 'デッドガン': 10,
    'ブレイコウ': 12, 'ブンシーン': 14, 'ファイアーボイス': 18, 'ファバード': 31,
    'エンジェリン': 22, 'マグネガキン': 27, 'ハリケーン': 30,
}
# The whole gcgx kirihuda.html decimal ID table (0-31), for ID sums.
ALL_CARD_IDS: dict[str, int] = {**CARD_IDS,
    'ダンスライン': 4, 'カルゲンジー': 6, 'ラピニアール': 8, 'バルムンク': 16, 'グルミー': 19,
    'ブラックホール': 20, 'シュプレボイス': 21, 'ころぼぐんだん': 23, 'バグストーム': 24,
    'リューキーシ': 25, 'ドデカヘー': 26, 'キャトルミュー': 28, 'ビッグウェイブ': 29,
}

# Owner advice (2026-09-29, gcgx ai.html): the enemy uses its egg when the
# battle's card IDs total 48 or more, so a sortie carries 47 or less, e.g.
# クースカン+ミックミー×2 (47: クースカン then ミックミー wipes a general of
# HP<=69 with his soldiers), クースカン+ビッグウェイブ+イッテツーン (42),
# イッテツーン+グリンボー+ころぼぐんだん (28: cheap, ころぼぐんだん drops eggs
# often), エンジェリン×2+イッテツーン (44: エンジェリン fully heals).
RECOMMENDED_CARD_SETS = (
    ('クースカン', 'ミックミー', 'ミックミー'),
    ('クースカン', 'ビッグウェイブ', 'イッテツーン'),
    ('イッテツーン', 'グリンボー', 'ころぼぐんだん'),
    ('エンジェリン', 'エンジェリン', 'イッテツーン'),
)

# 携行切り札の統一優先順 (owner 2026-12-08)。ダメージ札だけでなく、
# 回復・状態異常・防御半減・条件付きバグストームまで1つの順序で選ぶ。
# owner 2026-12-16: チャート外でも空き枠があればミックミーを追加携行してよい。
#   フットバース: エグモン・ボスの防御力半減
#   ノリウツール: めをまわしてる！の追加効果
#   クースカン: 気絶の追加効果
#   バグストーム: モンスターへだけ100/50ダメージ。両軍半減のため卵なし将軍限定
CARRY_PRIORITY_CARDS = ('バルムンク', 'グルミー', 'エンジェリン', 'ファバード',
                        'ハリケーン', 'ビッグウェイブ', 'マグネガキン', 'リューキーシ',
                        'ドデカヘー', 'キャトルミュー', 'ゼンマイン', 'ミックミー',
                        'フットバース', 'ノリウツール', 'クースカン', 'バグストーム')
# ボス以外に使わない札 (owner 2026-11-06: 「バルムンクはボス専用」)。将軍へのダメージは
# 16しかなく、ボス250・モンスター255が本領なので、通常戦の卵落としや強い札として
# 携行しても戦闘側の使用直前ゲートが開かない。携行だけして将軍の敗北で失う矛盾を
# 防ぐため、出撃側の追加札選びからも外す (owner 2026-11-08、g1153 ココット)。
BOSS_ONLY_CARDS = ('バルムンク',)
# 通常戦の自動使用判断で使わない、または自傷・退却などで自動携行に適さない札。
# egg_drop が 0 でも、自動携行・追加携行・第9話のカーソル順携行では持たせない。
# チャートが明示した札はこの表で携行計画自体を消さない。
AUTO_CARRY_EXCLUDED_CARDS = ('デッドガン', 'ブレイコウ', 'ブラックホール',
                             'シュプレボイス')
# 卵なし将軍だけが携行でき、戦闘ではモンスターへだけ使える札。
# バグストームは両軍の将軍・兵士を半減させるため、卵で身を守れない将軍の
# 対召喚獣/対モンスター型ボス用に限る。対将軍・対象不明・卵持ちでは使わない。
MONSTER_ONLY_EGGLESS_CARDS = ('バグストーム',)
# 自爆札: ボス50ダメージと引き換えに両軍の将軍・兵士のHPを半減する(イベント限定)。
# 携行可否は MONSTER_ONLY_EGGLESS_CARDS の専用ルールが持ち、この表は
# 無条件の携行禁止には使わない。
BOSS_SACRIFICE_CARDS = ('バグストーム',)
# 自爆してよい「弱い将軍」: 卵を持たず(owner 2026-11-04)、最大HPと戦闘が低い将軍だけ。
SACRIFICE_GENERAL_MAX_HP = 50      # この最大HP以下
SACRIFICE_GENERAL_MAX_COMBAT = 5   # かつ gcgx shogun.html の戦闘がこの値以下


def is_eggless_general(name: str | None) -> bool:
    """True only when the shogun table proves this general has no egg.

    ``どうし`` is the protagonist's display name and is normalized to the
    table's ``しゅじんこう`` row.  Unknown or unread names are fail-closed:
    they are not eggless and may not carry monster-only eggless cards.
    """
    stats = GENERAL_STATS.get('しゅじんこう' if name == 'どうし' else name) if name else None
    return bool(stats and stats[3] == '－')


def card_carry_allowed(card: str | None, general: str | None) -> bool:
    """Whether a sortie general may carry this card under static ownership rules."""
    if card not in MONSTER_ONLY_EGGLESS_CARDS:
        return True
    return is_eggless_general(general)


def boss_carry_priority_cards(available, general: str | None, slots: int = 3) -> list[str]:
    """Choose stocked boss-carry copies in ``CARRY_PRIORITY_CARDS`` order.

    ``available`` is a measured card-name -> copy-count mapping.  Copies of a
    higher-priority card keep their rank before lower cards, and the priority
    walk fills every requested slot it can.  Unknown or malformed stock counts
    are ignored rather than treated as inventory.
    """
    if not isinstance(available, dict) or type(slots) is not int or slots <= 0:
        return []
    chosen = []
    # 状態異常・防御半減・自軍半減の札は重ねても効果が伸びず/危険だけ増える。
    # ダメージ・回復札は従来どおり実在庫の複数枚を優先度順に使える。
    single_copy = {'フットバース', 'ノリウツール', 'クースカン', 'バグストーム'}
    for card in CARRY_PRIORITY_CARDS:
        if not card_carry_allowed(card, general):
            continue
        try:
            count = int(available.get(card) or 0)
        except (TypeError, ValueError):
            continue
        if card in single_copy:
            count = min(count, 1)
        if ALL_CARD_IDS.get(card) is None:
            continue
        for _copy in range(count):
            if len(chosen) >= slots:
                return chosen
            chosen.append(card)
    return chosen


def sacrifice_general(name: str | None) -> bool:
    """True for a general the bug-storm self-destruct may use (egg-less, weak).

    The shogun table must list the general: an unlisted name is never a
    sacrifice (fail-closed). ``エッグ種別`` '－' means no egg.
    """
    stats = GENERAL_STATS.get('しゅじんこう' if name == 'どうし' else name) if name else None
    if stats is None:
        return False
    hp, combat, _bonus, egg, _thought = stats
    return (egg == '－' and hp <= SACRIFICE_GENERAL_MAX_HP
            and combat <= SACRIFICE_GENERAL_MAX_COMBAT)


def boss_damage_card(card: str) -> int:
    """The boss-column damage of a card (0 for an unknown name)."""
    row = CARDS.get(card)
    return int(row['boss_damage']) if row else 0


# Castle level (wikiwiki.jp/hjksfc/城, 2026-09-29): the defender's egg monster
# gains +level defense and speed (also egg vs general), a defending general's
# charge speed +level, garrison capacity is level-1 (over it the AI sorties),
# and a defender loses one level per general killed. No bonus at boss castles.
CASTLE_LEVEL_DEFENSE_BONUS = True

# Egg-drop formula: 卵落 > (敵・味方将軍の最大HP合計 mod 16).
EGG_DROP_MOD = 16

# Enemy egg判定: summoned card IDs sum >= threshold, plus AI pattern 0-3.
ENEMY_EGG_CARD_ID_SUM = 48
AI_PATTERNS = (0, 1, 2, 3)

# 半熟レベル needed values (gcgx level table; index = level).
HALF_RAW_LEVEL_NEED = {
    1: 0, 2: 100, 3: 200, 4: 350, 5: 550, 6: 800, 7: 1100, 8: 1500, 9: 2000,
}

# Original six melee/strategy patterns mapped onto bot decisions.
# ①③: continue melee; ②④⑤: chart-directed cards; ⑥: own egg when behind.
MELEE_PATTERNS = {
    '①': {'action': 'pass', 'note': '白兵を続ける（劣勢でない）'},
    '②': {'action': 'chart_card', 'note': 'チャート指示の切り札'},
    '③': {'action': 'pass_clashed', 'note': 'ぶつかり合い後も白兵'},
    '④': {'action': 'chart_card', 'note': 'チャート指示の切り札'},
    '⑤': {'action': 'chart_card', 'note': 'チャート指示の切り札'},
    '⑥': {'action': 'use_egg', 'note': '劣勢/召喚時にたまご'},
}

# Monthly / cave / hot-spring event tables (gcgx event page; labels only).
EVENT_TABLES = {
    'monthly': ('凶作', '豊作', '大豊作', '美女来訪', 'おねだり', '時報'),
    'cave': ('洞窟商人', '将軍遭遇'),
    'spring': ('温泉効果',),
}

# Boss HP samples from the original charts (not exhaustive).
BOSS_HP = {
    'クイーン': None,          # ch1 panel-measured in live runs
    'にせヒーロー': 90,
    'プリンス': 100,
    'だいまおう': 1218,
    'ハードマン': 500,
    'ハードロボ': 1688,
}

# ボス城のモンスター型ボスは chart.BOSSES の初形態だけではない。第6話は
# ハードマン→ハードロボ、第12話は クーモン→スーモン→ボイルド と形態が続く
# (hanjuku_chart 6-B1 / 12-B1 の note)。後形態は chart.BOSSES に載らないため
# ここでボスとして明示する (owner 2026-11-05: ボスモンスターに「かぼちゃ」は
# きかない)。
BOSS_MONSTERS: frozenset[str] = frozenset({'ハードロボ', 'スーモン', 'ボイルド'})

# Every name the final chapter's boss can carry on a battle panel.  A win over
# one of them ends a form, not the game: the clear is proven by the ending.
FINAL_BOSS_FORMS: frozenset[str] = frozenset({
    'クーモン', 'スーモン', 'ボイルド', 'サナギボイルド', 'シリアスボイルド', 'ハイパーボイルド'})

# gcgx shogun.html 将軍一覧 (fetched 2026-10-03; SFC ID 0..127 の128名)。
# owner 2026-10-03: 「ここを参考に、この評をハードコードしてしまって、値を照らし
# 合わせよ。まずは戦闘の値とHPでわかる。補助的に卵補正、たまごのしゅるい、卵仕様
# の思考パターンなどが参考になる」。
# 値は (HP, 戦闘, 半熟レベル補正, エッグ種別, エッグ思考)。補正の一部は季節付き
# ('春+1') のため文字列で保持する。エッグ種別の '－' は卵なし。
# 照合は tests/test_hanjuku_strong_cards.py: HP は char.csv 由来の general_max_hp
# と全127名、思考は hanjuku_egg_reference.GENERAL_EGGS の2列目と全128名が一致する。
# gcgx が全角空白で書く 'ラ ターシュ' は char.csv の綴りに合わせた。
GENERAL_STATS: dict[str, tuple[int, int, str, str, int]] = {
    'しゅじんこう': (90, 14, '0', 'エラベル', 2),  # 0
    'キャラウェイ': (40, 4, '0', '－', 2),  # 1
    'クミン': (27, 2, '0', 'カラフル', 3),  # 2
    'コリアンダー': (38, 7, '1', '－', 2),  # 3
    'バジル': (40, 3, '1', '－', 2),  # 4
    'ミント': (32, 10, '0', '－', 2),  # 5
    'パプリカ': (34, 4, '-1', '－', 2),  # 6
    'シナモン': (39, 6, '-2', '－', 2),  # 7
    'ヘーゼル': (33, 4, '1', 'イビル', 3),  # 8
    'ガルバンゾー': (30, 3, '-1', 'イビル', 3),  # 9
    'ラズベリー': (45, 8, '0', '－', 3),  # 10
    'ピスタチオ': (49, 8, '-2', '－', 2),  # 11
    'マカデミア': (34, 4, '-1', '－', 2),  # 12
    'カシュー': (39, 1, '0', 'イビル', 3),  # 13
    'クランベリー': (51, 5, '-2', '－', 2),  # 14
    'ガスパチョ': (37, 3, '0', 'スーパー', 3),  # 15
    'ビシソワーズ': (27, 3, '1', 'ワンダー', 3),  # 16
    'タピオカ': (50, 7, '0', '－', 2),  # 17
    'キッシュ': (26, 5, '0', 'スーパー', 2),  # 18
    'ロックフォール': (57, 9, '0', '－', 3),  # 19
    'シェーブル': (27, 4, '2', 'ワンダー', 3),  # 20
    'アマンディーヌ': (59, 9, '0', '－', 2),  # 21
    'チコリ': (18, 3, '0', 'イビル', 3),  # 22
    'ビーツ': (29, 9, '0', '－', 3),  # 23
    'セルリアク': (32, 7, '-2', '－', 3),  # 24
    'アンディーブ': (36, 8, '1', '－', 1),  # 25
    'リーキ': (30, 9, '0', 'カラフル', 1),  # 26
    'トレビス': (66, 6, '0', '－', 3),  # 27
    'アルファルファ': (38, 5, '春+1', 'スーパー', 2),  # 28
    'タルタル': (40, 9, '夏+1', '－', 1),  # 29
    'ヘルメス': (63, 9, '0', '－', 1),  # 30
    'リースリング': (37, 5, '0', '－', 3),  # 31
    'デュオニソス': (54, 6, '-3', 'カラフル', 1),  # 32
    'アルテミス': (49, 7, '3', 'ワンダー', 3),  # 33
    'キャンディー': (26, 2, '0', 'いっぱつ', 3),  # 34
    'シャルドネ': (56, 8, '-1', '－', 3),  # 35
    'ソーピニヨン': (48, 10, '-2', 'イビル', 1),  # 36
    'ピオーネ': (46, 2, '0', 'ワンダー', 3),  # 37
    'ヘラ': (59, 10, '-1', '－', 1),  # 38
    'セミヨン': (36, 5, '-2', 'カラフル', 3),  # 39
    'ポワソン': (80, 9, '0', '－', 1),  # 40
    'デーメーテール': (49, 10, '-3', '－', 1),  # 41
    'ユイートル': (57, 8, '春-1', '－', 1),  # 42
    'ヘパイストス': (49, 9, '-2', 'スーパー', 3),  # 43
    'エシャロット': (46, 7, '1', 'ワンダー', 3),  # 44
    'ミュスカデ': (57, 9, '0', '－', 1),  # 45
    'アテナ': (66, 11, '-1', 'スーパー', 1),  # 46
    'エピィ': (57, 9, '-2', 'スロット', 1),  # 47
    'ポセイドン': (85, 15, '-3', '－', 1),  # 48
    'ペコリーノ': (88, 9, '0', '－', 1),  # 49
    'アポロン': (74, 14, '1', 'スーパー', 1),  # 50
    'ジェラート': (49, 6, '0', 'ワンダー', 3),  # 51
    'ミルフィーユ': (39, 6, '1', '－', 2),  # 52
    'ヘスティア': (25, 9, '0', 'イビル', 2),  # 53
    'キール': (65, 12, '-1', '－', 2),  # 54
    'ライム': (69, 10, '-2', '－', 2),  # 55
    'レモン': (27, 2, '2', 'ワンダー', 2),  # 56
    'フェットチーネ': (67, 7, '夏+1', 'ワンダー', 2),  # 57
    'バーミセリ': (89, 12, '0', '－', 2),  # 58
    'カペリーニ': (63, 7, '0', '－', 2),  # 59
    'ブカティーニ': (42, 8, '0', 'ワンダー', 2),  # 60
    'ナストリーニ': (66, 8, '0', '－', 2),  # 61
    'ラビオリ': (87, 8, '0', '－', 2),  # 62
    'フェデリーニ': (8, 3, '-3', '－', 2),  # 63
    'カシス': (73, 15, '0', 'いっぱつ', 2),  # 64
    'グレナデン': (81, 7, '0', '－', 2),  # 65
    'チキータ': (74, 15, '-2', 'いっぱつ', 2),  # 66
    'ランプータン': (27, 4, '1', 'かぼちゃ', 2),  # 67
    'ドリアン': (51, 7, '2', '－', 2),  # 68
    'マスカット': (27, 9, '0', 'スーパー', 2),  # 69
    'マンゴスチン': (85, 12, '0', '－', 3),  # 70
    'バタール': (99, 13, '-2', '－', 2),  # 71
    'バゲット': (37, 14, '0', 'スロット', 2),  # 72
    'ブリオッシュ': (60, 10, '0', 'カラフル', 3),  # 73
    'バトウラ': (55, 11, '2', '－', 2),  # 74
    'ブレッツェル': (71, 11, '0', 'ワンダー', 2),  # 75
    'マフィン': (15, 10, '-1', 'スロット', 2),  # 76
    'ベーグル': (91, 10, '-2', '－', 2),  # 77
    'ミモザ': (66, 12, '1', 'まねっこ', 0),  # 78
    'ショコラ': (56, 11, '3', 'まねっこ', 0),  # 79
    'プラリネ': (87, 13, '0', '－', 0),  # 80
    'ブラマンジェ': (81, 10, '-1', '－', 0),  # 81
    'シフォン': (62, 13, '-2', 'まねっこ', 0),  # 82
    'シュゼット': (90, 13, '0', '－', 2),  # 83
    'ブラウニー': (5, 1, '0', 'くさってる', 2),  # 84
    'キャロット': (60, 12, '0', 'いっぱつ', 3),  # 85
    'マサラ': (77, 11, '-1', '－', 2),  # 86
    'バラクーダ': (76, 9, '-2', '－', 2),  # 87
    'コンポート': (55, 10, '1', 'いっぱつ', 3),  # 88
    'ギー': (71, 14, '2', '－', 2),  # 89
    'グリッシーニ': (74, 15, '3', 'いっぱつ', 2),  # 90
    'シュガー': (49, 12, '2', 'いっぱつ', 2),  # 91
    'オレガノ': (65, 15, '0', 'イビル', 1),  # 92
    'ジキタリス': (26, 11, '2', '－', 3),  # 93
    'ローズマリー': (98, 14, '2', '－', 1),  # 94
    'マーマレード': (74, 11, '-1', '－', 1),  # 95
    'サフラン': (64, 12, '-2', 'カラフル', 1),  # 96
    'アニス': (87, 12, '0', '－', 1),  # 97
    'エストラゴン': (66, 14, '-2', 'スーパー', 1),  # 98
    'エッジ': (99, 13, '0', '－', 2),  # 99
    'リディア': (72, 15, '0', 'スーパー', 2),  # 100
    'ガーラント': (97, 14, '1', '－', 2),  # 101
    'カイン': (74, 15, '0', 'スーパー', 2),  # 102
    'グレイ': (73, 14, '-1', 'カラフル', 2),  # 103
    'レオンハルト': (71, 15, '1', 'エラベル', 2),  # 104
    'フリオニール': (67, 15, '2', 'エラベル', 2),  # 105
    'サムソー': (98, 12, '1', '－', 2),  # 106
    'ハバティー': (54, 11, '2', 'キング', 2),  # 107
    'マリボー': (66, 9, '0', 'まねっこ', 0),  # 108
    'ラクレット': (36, 10, '-1', 'かどまつ', 2),  # 109
    'エダム': (48, 12, '-2', 'ワンダー', 2),  # 110
    'リゴット': (99, 11, '1', '－', 2),  # 111
    'ブリー': (29, 11, '春-1', 'まねっこ', 0),  # 112
    'マルガリータ': (72, 13, '夏-1', 'キング', 2),  # 113
    'ジン': (97, 15, '秋-1', '－', 2),  # 114
    'マラスキーノ': (74, 12, '-2', 'ワンダー', 2),  # 115
    'アクアビット': (69, 14, '1', 'おそなえ', 2),  # 116
    'ラ ターシュ': (69, 14, '2', 'ベビー', 2),  # 117
    'バランタイン': (70, 13, '1', 'かぼちゃ', 2),  # 118
    'カミュ': (73, 15, '3', 'サイバー', 2),  # 119
    'クイーン': (70, 13, '0', 'スーパー', 3),  # 120
    'プリンス': (100, 14, '0', 'スーパー', 3),  # 121
    'にせヒーロー': (90, 14, '0', 'スーパー', 3),  # 122
    'せいめいたい': (500, 9, '0', 'スーパー', 3),  # 123
    'だいじん': (90, 14, '0', '－', 2),  # 124
    'ココット': (24, 8, '3', 'カラフル', 3),  # 125
    'ヴィーナス': (82, 12, '3', 'スーパー', 2),  # 126
    'ゼウス': (85, 13, '0', 'ワンダー', 2),  # 127
}

# ``GENERAL_STATS`` is ordered by the SFC general id (0..127); keep the id
# derived from that single table instead of copying the numbers elsewhere.
GENERAL_IDS: dict[str, int] = {name: idx for idx, name in enumerate(GENERAL_STATS)}

# 騎馬 (wikiwiki 将軍ページの「馬」列、2026-10-20 確認)。ここに無い将軍は
# 徒歩。騎馬は移動・突撃に有利なため、強制解雇の比較では同条件なら徒歩を先に
# 弱いとみなす (Issue #2367)。
GENERAL_HORSES: frozenset[str] = frozenset({
    'ココット', 'ピスタチオ', 'カシュー', 'キッシュ', 'シェーブル', 'タルタル',
    'ヘルメス', 'デーメーテール', 'ミュスカデ', 'エピィ', 'フェットチーネ',
    'バーミセリ', 'フェデリーニ', 'バタール', 'バゲット', 'ブリオッシュ',
    'バトウラ', 'ブレッツェル', 'マフィン', 'ベーグル', 'ブラウニー', 'マサラ',
    'コンポート', 'グリッシーニ', 'オレガノ', 'エストラゴン', 'エッジ',
    'ガーラント', 'バランタイン',
})


# gcgx shogun.html の将軍一覧から、GENERAL_STATS に無い表示項目だけを補う
# (fetched 2026-10-20; SFC ID 0..127 の128名)。値は (対抗%, 得意, 性格, 趣味)。
# 対抗は「自軍がエグモンを召喚している際に対抗してエッグを使用する確率」で、
# 一般的な卵使用率ではない。得意は季節・地形 ('夏２', '城攻' など) をそのまま
# 保持し、'－' は空文字。HP・戦闘・補正・エッグ種別・思考・初登場話数は
# GENERAL_STATS / GENERAL_DEBUT を正本とし、ここへ重複して持たない。
GENERAL_TRAITS: dict[str, tuple[int, str, str, str]] = {
    'しゅじんこう': (50, '', '甘えんぼ', 'つまみぐい'),  # 0
    'キャラウェイ': (50, '夏２', '変な奴', 'ヘヴィメタル'),  # 1
    'クミン': (50, '', '弱気', 'たてごと'),  # 2
    'コリアンダー': (50, '', '楽天家', 'ハニワ'),  # 3
    'バジル': (50, '森', '強気', 'ディスコ'),  # 4
    'ミント': (50, '冬１', '弱気', 'たべあるき'),  # 5
    'パプリカ': (50, '森', '自己陶酔', 'カジノ'),  # 6
    'シナモン': (50, '山', '楽天家', 'よあそび'),  # 7
    'ヘーゼル': (50, '水中', '和風', 'すいえい'),  # 8
    'ガルバンゾー': (50, '平地', '強気', 'サッカー'),  # 9
    'ラズベリー': (50, '森', '献身的', 'おんがく'),  # 10
    'ピスタチオ': (50, '秋１', 'オタク', 'れきし'),  # 11
    'マカデミア': (50, '', '弱気', 'サーフィン'),  # 12
    'カシュー': (50, '', '一般的', 'ボクシング'),  # 13
    'クランベリー': (50, '森', '身勝手', 'パラグライダー'),  # 14
    'ガスパチョ': (50, '', 'オタク', 'にんぎょう'),  # 15
    'ビシソワーズ': (50, '森', 'オタク', 'おっかけ'),  # 16
    'タピオカ': (50, '', '自己陶酔', 'サバイバルゲーム'),  # 17
    'キッシュ': (50, '洞窟', '身勝手', 'カルトクイズ'),  # 18
    'ロックフォール': (50, '', '自己陶酔', 'アイドル'),  # 19
    'シェーブル': (50, '平地', '献身的', 'ジョギング'),  # 20
    'アマンディーヌ': (50, '森', '弱気', 'ケーキづくり'),  # 21
    'チコリ': (75, '', '一般的', 'パッチワーク'),  # 22
    'ビーツ': (75, '', '超世間的', 'ぜん'),  # 23
    'セルリアク': (75, '城守', '泣き虫', 'カラオケ'),  # 24
    'アンディーブ': (25, '夏１', 'お調子者', 'ボディービル'),  # 25
    'リーキ': (50, '春２', '一般的', 'えいがかんしょう'),  # 26
    'トレビス': (25, '水中', '強気', 'ダイビング'),  # 27
    'アルファルファ': (50, '森', '和風', 'あいきどう'),  # 28
    'タルタル': (25, '', '楽天家', 'かていさいえん'),  # 29
    'ヘルメス': (25, '城攻', 'うぬぼれ屋', 'かたな'),  # 30
    'リースリング': (50, '冬２', '変な奴', 'ショッピング'),  # 31
    'デュオニソス': (25, '春２', '説教臭い', 'まじゅつ'),  # 32
    'アルテミス': (75, '春１', '強気', 'バンデット'),  # 33
    'キャンディー': (75, '森', '弱気', 'りょこう'),  # 34
    'シャルドネ': (25, '夏１', '強気', 'さけ'),  # 35
    'ソーピニヨン': (25, '', '一般的', 'ゴルフ'),  # 36
    'ピオーネ': (25, '', '変な奴', 'ハードロック'),  # 37
    'ヘラ': (25, '城守', '説教臭い', 'ぶつぞう'),  # 38
    'セミヨン': (75, '', '泣き虫', 'なつメロ'),  # 39
    'ポワソン': (25, '水中', '自己陶酔', 'ベースギター'),  # 40
    'デーメーテール': (25, '', '献身的', 'テコンドー'),  # 41
    'ユイートル': (25, '水中', '強気', 'エレキギター'),  # 42
    'ヘパイストス': (75, '', '説教臭い', 'しんやのドライブ'),  # 43
    'エシャロット': (25, '', '弱気', 'にちようだいく'),  # 44
    'ミュスカデ': (25, '平地', 'うぬぼれ屋', 'ゲームセンター'),  # 45
    'アテナ': (25, '城守', '強気', 'あさシャン'),  # 46
    'エピィ': (25, '冬２', '和風', 'カブキ'),  # 47
    'ポセイドン': (25, '水中', '一般的', 'パンクロック'),  # 48
    'ペコリーノ': (25, '', '一般的', 'じだいげき'),  # 49
    'アポロン': (25, '城攻', 'うぬぼれ屋', 'ワイン'),  # 50
    'ジェラート': (0, '森', 'うぬぼれ屋', 'ながでんわ'),  # 51
    'ミルフィーユ': (50, '森', '甘えんぼ', 'きつねがり'),  # 52
    'ヘスティア': (50, '水中', '献身的', 'ヨット'),  # 53
    'キール': (50, '', '楽天家', 'てんもんがく'),  # 54
    'ライム': (50, '', '献身的', 'ふくしょく'),  # 55
    'レモン': (50, '森', '泣き虫', 'こびじゅつ'),  # 56
    'フェットチーネ': (50, '春１', '泣き虫', 'しんりんよく'),  # 57
    'バーミセリ': (50, '山', '身勝手', 'やまあるき'),  # 58
    'カペリーニ': (50, '夏１', '身勝手', 'プロレス'),  # 59
    'ブカティーニ': (50, '', '身勝手', 'ローラーブレード'),  # 60
    'ナストリーニ': (50, '森', '自己陶酔', 'ピアノ'),  # 61
    'ラビオリ': (50, '', '自己陶酔', 'スケートボード'),  # 62
    'フェデリーニ': (50, '', '弱気', 'ケーキづくり'),  # 63
    'カシス': (50, '', '泣き虫', 'マージャン'),  # 64
    'グレナデン': (50, '', '身勝手', 'オカルト'),  # 65
    'チキータ': (50, '冬１', '変な奴', 'カエルのかいぼう'),  # 66
    'ランプータン': (50, '夏２', '一般的', 'スコッチ'),  # 67
    'ドリアン': (50, '夏１', '一般的', 'エアーガン'),  # 68
    'マスカット': (50, '秋１', '楽天家', 'ランバダ'),  # 69
    'マンゴスチン': (75, '', '自己陶酔', 'いじめ'),  # 70
    'バタール': (50, '', 'お調子者', 'パズル'),  # 71
    'バゲット': (50, '', 'オタク', 'すうがく'),  # 72
    'ブリオッシュ': (75, '', '弱気', 'がくもんぜんぱん'),  # 73
    'バトウラ': (50, '', '楽天家', 'ぶつりがく'),  # 74
    'ブレッツェル': (50, '', '楽天家', 'ひるね'),  # 75
    'マフィン': (50, '', '泣き虫', 'さんぽ'),  # 76
    'ベーグル': (50, '', '弱気', 'きかがく'),  # 77
    'ミモザ': (75, '森', '甘えんぼ', 'ダジャレ'),  # 78
    'ショコラ': (75, '', '変な奴', 'いっぱつギャグ'),  # 79
    'プラリネ': (75, '森', 'お調子者', 'ダイエット'),  # 80
    'ブラマンジェ': (75, '洞窟', '和風', 'こもんじょ'),  # 81
    'シフォン': (75, '', '一般的', 'れんきんじゅつ'),  # 82
    'シュゼット': (50, '', '一般的', '‥‥なビデオ'),  # 83
    'ブラウニー': (50, '', '弱気', 'おつきみ'),  # 84
    'キャロット': (75, '', '和風', 'いご'),  # 85
    'マサラ': (50, '', '和風', 'つり'),  # 86
    'バラクーダ': (50, '', '超世間的', 'しょうぎ'),  # 87
    'コンポート': (75, '', '超世間的', 'しゃきょう'),  # 88
    'ギー': (50, '春２', '一般的', 'はいく'),  # 89
    'グリッシーニ': (50, '', '強気', 'いくさ'),  # 90
    'シュガー': (50, '春１', '超世間的', 'ちゃのゆ'),  # 91
    'オレガノ': (25, '', '強気', 'トライアスロン'),  # 92
    'ジキタリス': (75, '', '一般的', 'かていいりょう'),  # 93
    'ローズマリー': (25, '森', '超世間的', 'カンフー'),  # 94
    'マーマレード': (25, '春２', 'オタク', 'パソコン'),  # 95
    'サフラン': (25, '', 'オタク', 'こんちゅう'),  # 96
    'アニス': (25, '森', '楽天家', 'かせきひょうほん'),  # 97
    'エストラゴン': (25, '', 'オタク', 'ポップアート'),  # 98
    'エッジ': (50, '', '楽天家', 'バーボン'),  # 99
    'リディア': (50, '森', '強気', 'アメフト'),  # 100
    'ガーラント': (50, '', '泣き虫', 'おはなみ'),  # 101
    'カイン': (50, '', '一般的', 'だいリーグ'),  # 102
    'グレイ': (50, '', '強気', 'せんそうゲーム'),  # 103
    'レオンハルト': (50, '城攻', '自己陶酔', 'かくとうぎ'),  # 104
    'フリオニール': (50, '城攻', 'うぬぼれ屋', 'ポエム'),  # 105
    'サムソー': (50, '', '一般的', 'ハッキング'),  # 106
    'ハバティー': (50, '', '献身的', 'ながでんわ'),  # 107
    'マリボー': (75, '', '献身的', 'キャンプファイア'),  # 108
    'ラクレット': (50, '森', '一般的', 'ジルバ'),  # 109
    'エダム': (50, '', '泣き虫', 'どくしょ'),  # 110
    'リゴット': (50, '', '献身的', 'ぶんつう'),  # 111
    'ブリー': (75, '', '一般的', 'ビリヤード'),  # 112
    'マルガリータ': (50, '森', 'うぬぼれ屋', 'ミントチョコ'),  # 113
    'ジン': (50, '', '一般的', 'ゴーカート'),  # 114
    'マラスキーノ': (50, '森', '自己陶酔', 'たまごりょうり'),  # 115
    'アクアビット': (50, '', '一般的', 'カクテル'),  # 116
    'ラ ターシュ': (50, '', '自己陶酔', 'サボテン'),  # 117
    'バランタイン': (50, '', '自己陶酔', 'インテリア'),  # 118
    'カミュ': (50, '森', '泣き虫', 'ドライフラワー'),  # 119
    'クイーン': (75, '', 'うぬぼれ屋', 'くつコレクション'),  # 120
    'プリンス': (75, '', 'うぬぼれ屋', 'アスレティック'),  # 121
    'にせヒーロー': (75, '', '甘えんぼ', 'いたずら'),  # 122
    'せいめいたい': (75, '', '一般的', 'かいでんぱ'),  # 123
    'だいじん': (50, '', '説教臭い', 'かんぷまさつ'),  # 124
    'ココット': (75, '平地', '泣き虫', 'じょうば'),  # 125
    'ヴィーナス': (50, '森', '一般的', 'テニス'),  # 126
    'ゼウス': (50, '城攻', '一般的', 'ぶどうぜんぱん'),  # 127
}


# Attack data for summoned-monster skills (対モ威力 / 対将威力 / 攻撃回数 /
# 全体攻撃 / 自傷). Source: SFC half-cooked hero data wiki
# "エッグモンスター／攻撃データ"
# https://wikiwiki.jp/hjksfc/エッグモンスター/攻撃データ
# Each entry: monster name -> {'skill1': (name, vs_monster, vs_general,
#   hits, is_all, self_damage), 'skill2': (...)}.
# The whole 121-monster table is transcribed. The first transcription covered
# only ワラワラ/ウッドボール, so the opponent-aware choice in
# hanjuku/judgment/events.py fell back to the first skill for every other
# summon. 攻撃回数 is kept per hit: total damage ranks as 威力 x 回数.
# 'AL' (all targets) becomes hits=1 + is_all=True. Skills whose row lists
# only an effect (即死, HP半減, HP吸収, ...) have 対モ/対将 0 and are never
# preferred over a damaging skill. 自傷 is the wiki 分類 自爆 marker.
MONSTER_ATTACK_DATA: dict[str, dict[str, tuple]] = {
    'エッグスライム': {
        'skill1': ('どろどろ', 5, 3, 1, False, False),
        'skill2': ('ぐちゃぐちゃ', 0, 0, 1, False, False),
    },
    'コロボックル': {
        'skill1': ('たたかう', 0, 0, 1, False, False),
        'skill2': ('あいさつする', 2, 2, 4, False, False),
    },
    'バリゾーゴン': {
        'skill1': ('ばらす', 0, 0, 1, False, False),
        'skill2': ('わるぐち', 0, 0, 1, False, False),
    },
    'ライトきょうだい': {
        'skill1': ('せかいでさいしょ', 4, 3, 2, False, False),
        'skill2': ('なかまわれ', 0, 0, 1, False, False),
    },
    'モザイクマン': {
        'skill1': ('れんぞくこうげき', 4, 3, 2, False, False),
        'skill2': ('コマンダーＸ', 0, 0, 1, False, False),
    },
    'ケロベロス': {
        'skill1': ('かみつく', 4, 3, 2, False, False),
        'skill2': ('しっぽをふる', 0, 0, 1, False, False),
    },
    'ランプキン': {
        'skill1': ('へんなおどり', 0, 0, 1, False, False),
        'skill2': ('かぼちゃ', 0, 0, 1, False, False),
    },
    'ウッドボール': {
        'skill1': ('たいあたり', 9, 6, 1, False, False),
        'skill2': ('ばくはつする', 0, 0, 1, False, True),
    },
    'セクシーボンバー': {
        'skill1': ('ダイナマイト', 10, 6, 1, False, False),
        'skill2': ('ミサイルくん', 7, 4, 1, False, False),
    },
    'おーでーん': {
        'skill1': ('ざんてつけん', 12, 8, 1, False, False),
        'skill2': ('グングニル', 9, 5, 1, False, False),
    },
    'バルーンフィンチ': {
        'skill1': ('ふくらむ', 0, 0, 1, False, False),
        'skill2': ('シャウト', 0, 0, 1, False, False),
    },
    'ボルシチ': {
        'skill1': ('ちゃんこ', 13, 8, 1, False, False),
        'skill2': ('げきからカレー', 0, 0, 1, False, False),
    },
    'くちびるナイト': {
        'skill1': ('じょうねつのキス', 0, 0, 1, False, False),
        'skill2': ('メイクアップ', 0, 0, 1, False, False),
    },
    'てつじん８ごう': {
        'skill1': ('コダイミサイル', 4, 3, 4, False, False),
        'skill2': ('サイシュウヘイキ', 0, 0, 1, False, True),
    },
    'はんぎょじん': {
        'skill1': ('もりこうげき', 13, 8, 1, False, False),
        'skill2': ('あしひれアタック', 7, 5, 2, False, False),
    },
    'グランドパパ': {
        'skill1': ('わらう', 13, 8, 1, False, False),
        'skill2': ('いかる', 0, 0, 1, False, False),
    },
    'グランドパパ(怒)': {
        'skill1': ('だいげきど', 10, 8, 16, False, False),
        'skill2': ('ひっくりかえる', 0, 0, 1, False, False),
    },
    'ガートルード': {
        'skill1': ('であい', 13, 8, 1, False, False),
        'skill2': ('そして わかれ', 5, 4, 4, False, False),
    },
    'デス': {
        'skill1': ('しにがみのカマ', 14, 8, 1, False, False),
        'skill2': ('タマシイヌキ', 0, 0, 1, False, False),
    },
    'さすらいマンボー': {
        'skill1': ('あのひのおもい', 0, 0, 1, False, False),
        'skill2': ('さすらいのうた', 11, 7, 1, False, False),
    },
    'しろまどうし': {
        'skill1': ('ケアル', 0, 0, 1, False, False),
        'skill2': ('ソーリー', 0, 0, 1, False, False),
    },
    'ワラワラ': {
        'skill1': ('９９かいパンチ', 4, 15, 1, False, False),
        'skill2': ('９９かいキック', 15, 4, 1, False, False),
    },
    'ピスクピグプレム': {
        'skill1': ('いばらのむち', 7, 7, 5, False, False),
        'skill2': ('わかくさのかおり', 15, 11, 1, False, False),
    },
    'ムーンマッスル': {
        'skill1': ('ムーンライト', 11, 11, 1, True, False),
        'skill2': ('ダンベルボム', 10, 9, 6, False, False),
    },
    'スカイプリンセス': {
        'skill1': ('ナパームだん', 7, 7, 6, False, False),
        'skill2': ('さいるいだん', 0, 0, 1, False, False),
    },
    'ハデデス': {
        'skill1': ('ギャグ', 11, 8, 1, True, False),
        'skill2': ('ダジャレ', 0, 0, 1, False, True),
    },
    'おやすみメリー': {
        'skill1': ('バリカンでかる', 5, 4, 1, False, False),
        'skill2': ('ヴァイオリン', 0, 0, 1, False, False),
    },
    'さんようちゅう': {
        'skill1': ('ぺろぺろなめる', 2, 1, 1, False, False),
        'skill2': ('もぐりこむ', 0, 0, 1, False, False),
    },
    'ムンクゴースト': {
        'skill1': ('シッポビンタ', 3, 3, 2, False, False),
        'skill2': ('さけび', 0, 0, 1, False, False),
    },
    'メイジュース': {
        'skill1': ('かるくずつき', 6, 5, 1, False, False),
        'skill2': ('メイクイーン', 0, 0, 1, False, False),
    },
    'ファイナルゼリー': {
        'skill1': ('けんかをうる', 6, 1, 1, False, False),
        'skill2': ('へばりつく', 0, 0, 1, False, False),
    },
    'やよい': {
        'skill1': ('そちゃ', 8, 6, 1, False, False),
        'skill2': ('おちゃうけ', 0, 0, 1, False, False),
    },
    'オイジュース': {
        'skill1': ('ずつき', 9, 7, 1, False, False),
        'skill2': ('じゃがいも', 0, 0, 1, False, False),
    },
    'カメレオンマン': {
        'skill1': ('たべちゃうぞー', 11, 8, 1, False, False),
        'skill2': ('とけこむぞー', 0, 0, 1, False, False),
    },
    'ダークエルフ': {
        'skill1': ('ひとだまくん', 0, 0, 1, False, False),
        'skill2': ('ダークフォース', 0, 0, 1, False, False),
    },
    'ウゴカザル': {
        'skill1': ('なぐれっ！', 0, 0, 1, False, False),
        'skill2': ('かきむしれ！', 0, 0, 1, False, False),
    },
    'プチデビル': {
        'skill1': ('とびげり', 9, 6, 1, False, False),
        'skill2': ('リトルモアモア', 0, 0, 1, False, False),
    },
    'キャンドロー': {
        'skill1': ('ロウをたらす', 10, 6, 1, False, False),
        'skill2': ('かなしいはなし', 0, 0, 1, False, False),
    },
    'なめくじおとこ': {
        'skill1': ('たんをはく', 12, 9, 1, False, False),
        'skill2': ('ねんえきネバネバ', 0, 0, 1, False, False),
    },
    'キノコやろう': {
        'skill1': ('トリップダケ', 11, 8, 1, False, False),
        'skill2': ('ワライダケ', 12, 8, 2, False, False),
    },
    'ゲーラス': {
        'skill1': ('ひっかく', 8, 7, 2, False, False),
        'skill2': ('クサイいきをはく', 0, 0, 1, False, False),
    },
    'クレクレ': {
        'skill1': ('ムシャムシャくう', 0, 0, 1, False, False),
        'skill2': ('しょうかえき', 7, 5, 1, True, False),
    },
    'とうめいにんげん': {
        'skill1': ('イタズラがき', 0, 0, 1, False, False),
        'skill2': ('イナイイナイバア', 0, 0, 1, False, False),
    },
    'ラビットサタン': {
        'skill1': ('デスのカマ', 14, 11, 1, False, False),
        'skill2': ('ラビットキック', 7, 6, 4, False, False),
    },
    'スモーキーガスト': {
        'skill1': ('けむにまく', 10, 8, 1, True, False),
        'skill2': ('ちっそくスモーク', 0, 0, 1, False, False),
    },
    'フランソワーズ': {
        'skill1': ('にげまどう', 15, 14, 1, False, False),
        'skill2': ('すねる', 10, 8, 8, False, False),
    },
    'アモン': {
        'skill1': ('きゅうしゅう', 0, 0, 1, False, False),
        'skill2': ('あんこく', 15, 12, 2, False, False),
    },
    'デビルウーマン': {
        'skill1': ('モーニングスター', 12, 10, 2, False, False),
        'skill2': ('とっつかまえる', 11, 8, 4, False, False),
    },
    'ルキュフェル': {
        'skill1': ('６まいのつばさ', 10, 7, 6, False, False),
        'skill2': ('だらくさせる', 0, 0, 1, False, False),
    },
    'バブリー': {
        'skill1': ('バブルストーム', 14, 11, 1, True, False),
        'skill2': ('シルキーミスト', 0, 0, 1, False, False),
    },
    'バール': {
        'skill1': ('もうどく', 15, 12, 1, True, False),
        'skill2': ('マリオネット', 12, 8, 8, False, False),
    },
    'フラフラ': {
        'skill1': ('フラフラアタック', 5, 4, 1, False, False),
        'skill2': ('バタバタアタック', 3, 2, 2, False, False),
    },
    'ゾンビ': {
        'skill1': ('ゾンビパンチ', 0, 0, 1, False, False),
        'skill2': ('ケアル', 0, 0, 1, False, False),
    },
    'ニンフ': {
        'skill1': ('うっふんウインク', 7, 4, 1, False, False),
        'skill2': ('にくたいび', 3, 2, 3, False, False),
    },
    'エルフドラゴン': {
        'skill1': ('かわいいツメ', 8, 6, 1, False, False),
        'skill2': ('かわいくはばたく', 0, 0, 1, False, False),
    },
    'ドラゴンたろう': {
        'skill1': ('ツメとキバ', 5, 4, 2, False, False),
        'skill2': ('キックとパンチ', 3, 3, 4, False, False),
    },
    'ベビーモス': {
        'skill1': ('でんぐりがえし', 8, 6, 1, False, False),
        'skill2': ('おぶさる', 0, 0, 1, False, False),
    },
    'モーグリ': {
        'skill1': ('トライデント', 5, 3, 3, False, False),
        'skill2': ('とっしん', 0, 0, 1, False, False),
    },
    'ハーフドラゴン': {
        'skill1': ('しっぽ', 10, 6, 1, False, False),
        'skill2': ('キック', 5, 4, 2, False, False),
    },
    'コマイヌ': {
        'skill1': ('かみつく', 7, 5, 2, False, False),
        'skill2': ('おどす', 0, 0, 1, False, False),
    },
    'ドラゴンフライ': {
        'skill1': ('シャチホコ', 8, 5, 2, False, False),
        'skill2': ('エビフリャー', 0, 0, 1, False, False),
    },
    'ローラーキラー': {
        'skill1': ('ダッシュプレス', 5, 3, 1, True, False),
        'skill2': ('メガトンプレス', 0, 0, 1, False, False),
    },
    'たまごキャリー': {
        'skill1': ('うっちゃり', 11, 8, 1, False, False),
        'skill2': ('たまご', 0, 0, 1, False, False),
    },
    'ぼーぼーどり': {
        'skill1': ('ほのおのはね', 6, 5, 4, False, False),
        'skill2': ('へるファイア', 0, 0, 1, False, False),
    },
    'マシンナイト': {
        'skill1': ('ロケットパンチ', 7, 5, 4, False, False),
        'skill2': ('すもうタックル', 6, 4, 1, True, False),
    },
    'ダディ': {
        'skill1': ('ボディプレス', 14, 10, 1, False, False),
        'skill2': ('にくあつ', 0, 0, 1, False, False),
    },
    'ドラゴンパピー': {
        'skill1': ('ほのおをはく', 7, 7, 1, True, False),
        'skill2': ('なつく', 0, 0, 1, False, False),
    },
    'ヘビーモス': {
        'skill1': ('けんかをする', 8, 6, 3, False, False),
        'skill2': ('しっぽをふる', 4, 3, 6, False, False),
    },
    'テュポーン': {
        'skill1': ('クジラアタック', 8, 6, 4, False, False),
        'skill2': ('しおふき', 0, 0, 1, False, False),
    },
    'ハニワゴーレム': {
        'skill1': ('ハニードリル', 13, 9, 2, False, False),
        'skill2': ('ハニーはりて', 8, 6, 4, False, False),
    },
    'あ た し ♥': {
        'skill1': ('く ち づ け♥', 15, 11, 1, False, False),
        'skill2': ('か た ら い♥', 0, 0, 1, False, False),
    },
    'ぞうさんだいおう': {
        'skill1': ('パオーのはな', 15, 11, 2, False, False),
        'skill2': ('パオーのおなか', 11, 9, 2, False, False),
    },
    'サイクロプス': {
        'skill1': ('にくだんこうげき', 15, 12, 2, False, False),
        'skill2': ('ほうがんなげ', 10, 9, 4, False, False),
    },
    'にんげんライダー': {
        'skill1': ('ドラゴンアタック', 11, 9, 1, True, False),
        'skill2': ('にんげんアタック', 15, 11, 1, False, False),
    },
    'てんりゅう': {
        'skill1': ('イカズチ', 15, 12, 2, False, False),
        'skill2': ('ほうこう', 11, 9, 2, False, False),
    },
    'ちきゅうちゃん': {
        'skill1': ('だいじしん', 0, 0, 1, False, False),
        'skill2': ('ハルマゲドン', 0, 0, 1, False, True),
    },
    'コロコロムシ': {
        'skill1': ('せなかにはりつく', 5, 4, 1, False, False),
        'skill2': ('いとをだす', 0, 0, 1, False, False),
    },
    'あいのししゃ': {
        'skill1': ('あいのひかり', 6, 4, 1, False, False),
        'skill2': ('だきしめる', 0, 0, 1, False, False),
    },
    'マミー': {
        'skill1': ('ファラオのさばき', 0, 0, 1, False, False),
        'skill2': ('ほうたいのまい', 0, 0, 1, False, False),
    },
    'メトロノーム': {
        'skill1': ('もっとはやく！！', 5, 4, 2, False, False),
        'skill2': ('もっとおそく！！', 0, 0, 1, False, False),
    },
    'フリージーボーイ': {
        'skill1': ('エアコン', 0, 0, 1, False, False),
        'skill2': ('れいとう', 0, 0, 1, False, False),
    },
    'ニンニクマン': {
        'skill1': ('でまえいっちょ', 8, 6, 1, False, False),
        'skill2': ('ニオウンデス', 0, 0, 1, False, False),
    },
    'バッティングマン': {
        'skill1': ('ホームラン', 0, 0, 1, False, False),
        'skill2': ('せんぼんノック', 3, 2, 1, True, False),
    },
    'エルフ': {
        'skill1': ('こうきゅう', 12, 8, 1, False, False),
        'skill2': ('かえんのまい', 0, 0, 1, False, False),
    },
    'サンドワーム': {
        'skill1': ('ドリルでほる', 11, 9, 1, False, False),
        'skill2': ('てぬきこうじ', 4, 3, 3, False, False),
    },
    'コーヒービート': {
        'skill1': ('マラカスビート', 6, 5, 2, False, False),
        'skill2': ('エスプレッソ', 0, 0, 1, False, False),
    },
    'なると': {
        'skill1': ('ぎざぎざ', 2, 2, 1, False, False),
        'skill2': ('うずまき', 0, 0, 1, False, False),
    },
    'エクスカリバー': {
        'skill1': ('エクスカリバる', 0, 0, 1, False, False),
        'skill2': ('マサムネる', 4, 3, 4, False, False),
    },
    'ヒュドラ': {
        'skill1': ('まきつく', 12, 9, 1, False, False),
        'skill2': ('ウォーター', 4, 3, 4, False, False),
    },
    'ユニコーン': {
        'skill1': ('つのでつく', 0, 0, 1, False, False),
        'skill2': ('うしろあしキック', 9, 6, 2, False, False),
    },
    'ガーコイル': {
        'skill1': ('スプリング', 14, 10, 1, False, False),
        'skill2': ('するどいツメ', 7, 5, 3, False, False),
    },
    'スロウケンタ': {
        'skill1': ('ばていしゅりけん', 6, 4, 4, False, False),
        'skill2': ('ぴたんこアロー', 0, 0, 1, False, False),
    },
    'メデューサ': {
        'skill1': ('おうふくビンタ', 10, 8, 2, False, False),
        'skill2': ('せきぞうにおなり', 0, 0, 1, False, False),
    },
    'たまごまじん': {
        'skill1': ('どつく', 14, 10, 2, False, False),
        'skill2': ('いかずちをおとす', 9, 7, 1, True, False),
    },
    'アマゾン': {
        'skill1': ('サラマンドのけん', 11, 9, 2, False, False),
        'skill2': ('ガラハドのけん', 7, 6, 4, False, False),
    },
    'シカルドラゴン': {
        'skill1': ('ステッキでたたく', 13, 10, 2, False, False),
        'skill2': ('せっきょう', 9, 7, 2, False, False),
    },
    'フロストベビー': {
        'skill1': ('バブー', 15, 13, 1, False, False),
        'skill2': ('オギャー', 10, 8, 1, True, False),
    },
    'アレス': {
        'skill1': ('けんできる', 15, 12, 2, False, False),
        'skill2': ('けんをかざす', 11, 10, 1, True, False),
    },
    'レッドドラゴン': {
        'skill1': ('ウイング', 12, 10, 1, True, False),
        'skill2': ('マグマふんしゃ', 11, 10, 6, False, False),
    },
    'カバドラゴン': {
        'skill1': ('きこうだん', 15, 12, 2, False, False),
        'skill2': ('ぼんじこうせん', 10, 9, 6, False, False),
    },
    'ハデス': {
        'skill1': ('デビルオーラ', 15, 6, 1, False, False),
        'skill2': ('サイコバーン', 0, 0, 1, False, False),
    },
    'エッグマン': {
        'skill1': ('エッグチョップ', 0, 0, 1, False, False),
        'skill2': ('エッグキック', 0, 0, 1, False, False),
    },
    'エッグマンナイト': {
        'skill1': ('エッグソード', 3, 2, 1, False, False),
        'skill2': ('エッグビーム', 0, 0, 1, False, False),
    },
    'しんエッグマン': {
        'skill1': ('メガチョップ', 0, 0, 1, False, False),
        'skill2': ('メガキック', 0, 0, 1, False, False),
    },
    'キングエッグマン': {
        'skill1': ('キングこづち', 0, 0, 1, False, False),
        'skill2': ('スーパー…ビーム', 15, 15, 1, False, False),
    },
    'エッグベビー': {
        'skill1': ('バブーチョップ', 15, 8, 1, False, False),
        'skill2': ('オギャービーム', 0, 0, 1, False, False),
    },
    'あけまつ': {
        'skill1': ('ごあいさつ', 0, 0, 1, False, False),
        'skill2': ('おもてなし', 0, 0, 1, False, False),
    },
    'おめでとり': {
        'skill1': ('ミカンをおす', 1, 1, 16, False, False),
        'skill2': ('あたためる', 0, 0, 1, False, True),
    },
    'スプリミョーネ': {
        'skill1': ('つくしんボム', 6, 5, 4, False, False),
        'skill2': ('はるのうた', 0, 0, 1, False, False),
    },
    'フォーリシア': {
        'skill1': ('かれはのまい', 5, 4, 4, False, False),
        'skill2': ('うらみうた', 0, 0, 1, False, False),
    },
    'ウイナッツォ': {
        'skill1': ('あついおでん', 11, 10, 1, False, False),
        'skill2': ('こたつでねむれ', 0, 0, 1, False, False),
    },
    'サマカンテ': {
        'skill1': ('ホットないちげき', 12, 10, 1, False, False),
        'skill2': ('ひとなつのこい', 0, 0, 1, False, False),
    },
    'だいまおう': {
        'skill1': ('かんぺきこうげき', 5, 4, 4, False, False),
        'skill2': ('てんぺんちい', 3, 3, 6, False, False),
    },
    'ハードマン': {
        'skill1': ('ハードアタック', 9, 5, 1, False, False),
        'skill2': ('ハードバズーカ', 2, 2, 1, True, False),
    },
    'ハードロボ': {
        'skill1': ('かたゆでぎり', 15, 10, 1, False, False),
        'skill2': ('エッグスライサー', 7, 5, 1, True, False),
    },
    'ランパイア': {
        'skill1': ('デッドリーネイル', 7, 6, 4, False, False),
        'skill2': ('エキスキッス', 0, 0, 1, False, False),
    },
    'ノブナーガ': {
        'skill1': ('おけはざまぎり', 13, 9, 2, False, False),
        'skill2': ('ナーガいもの', 0, 0, 1, False, False),
    },
    'だいとうりょう': {
        'skill1': ('じょうりゅうけん', 15, 11, 1, False, False),
        'skill2': ('ズグラーク！', 6, 4, 1, True, False),
    },
    'エッグママ': {
        'skill1': ('ぼせいほんのう', 11, 8, 1, True, False),
        'skill2': ('せんのう', 0, 0, 1, False, False),
    },
    'クーモン': {
        'skill1': ('ちょうみりょう', 0, 0, 1, False, False),
        # Wiki row marks the 回数 cell as AL: エグモン即死x2 / 将軍単独時即死.
        'skill2': ('くうもん！', 0, 0, 1, True, False),
    },
    'スーモン': {
        'skill1': ('マントをとじる', 8, 8, 2, False, False),
        'skill2': ('すうもん！', 0, 0, 1, False, False),
    },
}

# Skills that damage the user itself; excluded from normal attack selection.
# Source: SFC half-cooked hero data wiki "エッグモンスター／攻撃データ"
# (https://wikiwiki.jp/hjksfc/エッグモンスター/攻撃データ).
# Only skills explicitly marked 自爆 / 自分にNダメージ in that table are
# listed here.  'ばくはつする' (ウッドボール) is 自爆; 'ハードバズーカ'
# (ハードマン) is NOT self-damage — it is an ALL-target attack (回数=AL)
# with no 自爆 note, so it is intentionally omitted.
MONSTER_SELF_DAMAGE_SKILLS: frozenset[str] = frozenset({
    'ばくはつする',
})

# 威力0 is not "no effect" (owner 2026-12-22). wikiwiki 攻撃データ and
# https://triplequotation.web.fc2.com/Analyze/SFC_EggHero/EggHero.html
#   (自爆半減技, 状態異常発生率, 状態異常回復時の弱体化):
# HP半減  通常の相手は現在HPの半分、ボスは現在HPの1/8 (端数切り上げ)。必中。
#         Live: ちきゅうちゃん 1216->608->304->152->76 (てんりゅう) and
#         951->832->728->637 (エッグママ, 119/104/91 = 1/8 切り上げ).
# 自爆    将軍と兵士は全滅、エッグモンスターは使用者の残りHPと同値、
#         ボスは最大HPの1/8 (端数切り捨て)。必中、使用者は倒れる。
MONSTER_HALVE_SKILLS: frozenset[str] = frozenset({
    'ばらす', 'へんなおどり', 'じょうねつのキス', 'あのひのおもい', 'リトルモアモア',
    'クサイいきをはく', 'ちっそくスモーク', 'シルキーミスト', 'エアコン', 'キングこづち',
    'うらみうた', 'こたつでねむれ', 'せんのう', 'ちょうみりょう', 'すうもん！',
    'シャウト', 'だいじしん',
})
# 全員HP半減: the user's own HP is halved as well.
MONSTER_HALVE_ALL_SKILLS: frozenset[str] = frozenset({'シャウト', 'だいじしん'})
MONSTER_SELF_DESTRUCT_SKILLS: frozenset[str] = frozenset({
    'ばくはつする', 'サイシュウヘイキ', 'ダジャレ', 'あたためる', 'ハルマゲドン',
})
# HP吸収: 攻撃力 x 4 の固定ダメージで必中。減っている自分のHPが上限。
MONSTER_DRAIN_SKILLS: frozenset[str] = frozenset({
    'げきからカレー', 'へばりつく', 'きゅうしゅう', 'ぴたんこアロー',
})
# 状態異常だけを与える技 (威力0)。成功率は エッグモンスター 1/2、将軍 96/256、
# ボス 4/256。成功中の相手は動けず、こちらのダメージ技は必中になる。
MONSTER_STATUS_ONLY_SKILLS: dict[str, str] = {
    'ぐちゃぐちゃ': '不動', 'なかまわれ': '目回', 'さいるいだん': '号泣', 'ヴァイオリン': '眠り',
    'もぐりこむ': '爆笑', 'さけび': '恐怖', 'じゃがいも': '気絶', 'かなしいはなし': '号泣',
    'ねんえきネバネバ': '粘着', 'イナイイナイバア': '爆笑', 'だらくさせる': '高揚',
    'へるファイア': '燃焼', 'か た ら い♥': '気絶', 'いとをだす': '不動', 'だきしめる': '照れ',
    'ほうたいのまい': '不動', 'れいとう': '凍結', 'かえんのまい': '燃焼', 'うずまき': '目回',
    'せきぞうにおなり': '石化', 'サイコバーン': '恐怖', 'エッグビーム': '目回',
    'はるのうた': '高揚', 'ひとなつのこい': '号泣', 'ナーガいもの': '不動',
}
# 効果時間。ターンごとに10、受けたダメージ分も減り、0で回復する。
STATUS_DURATION: dict[str, int] = {
    '眠り': 16, '恐怖': 32, '気絶': 48, '不動': 32, '石化': 240, '泥形': 224, '号泣': 32,
    '高揚': 16, '呆然': 32, '爆笑': 32, '粘着': 96, '燃焼': 96, '凍結': 112, '目回': 32, '照れ': 56,
}

# Skills whose attack-data row is 分類 即死 (instant death).  The wiki notes
# that 即死 is guaranteed against a general and his soldiers but only a low
# probability against an egg monster or boss.  The summon policy therefore
# scores them as the guaranteed top tier only against a measured lone
# general, and as the 0.5 low candidate (above a pure-zero status row,
# below positive damage) in every other case — general with soldiers,
# unread soldier line, and monster/boss opponents (v2044; see
# INSTANT_DEATH_CANDIDATE_SCORE in judgment/events.py).
# ムシャムシャくう is the 将軍・兵士確定即死 variant.
MONSTER_INSTANT_DEATH_SKILLS: frozenset[str] = frozenset({
    'タマシイヌキ', 'ひとだまくん', 'ムシャムシャくう', 'イタズラがき',
    'とっしん', 'ファラオのさばき', 'ホームラン', 'エクスカリバる',
    'つのでつく', 'オギャービーム', 'くうもん！',
})

# Summoned-monster skill tables (wikiwiki attack-data page, transcribed).
# Each unit knows exactly two skills; MONSTER_EFFECT_SKILLS is the global set
# of skills whose effect flag is non-empty (duplicates agree on the flag).
MONSTER_SKILLS: dict[str, tuple[str, ...]] = {
    'エッグスライム': ('どろどろ', 'ぐちゃぐちゃ'),
    'コロボックル': ('たたかう', 'あいさつする'),
    'バリゾーゴン': ('ばらす', 'わるぐち'),
    'ライトきょうだい': ('せかいでさいしょ', 'なかまわれ'),
    'モザイクマン': ('れんぞくこうげき', 'コマンダーＸ'),
    'ケロベロス': ('かみつく', 'しっぽをふる'),
    'ランプキン': ('へんなおどり', 'かぼちゃ'),
    'ウッドボール': ('たいあたり', 'ばくはつする'),
    'セクシーボンバー': ('ダイナマイト', 'ミサイルくん'),
    'おーでーん': ('ざんてつけん', 'グングニル'),
    'バルーンフィンチ': ('ふくらむ', 'シャウト'),
    'ボルシチ': ('ちゃんこ', 'げきからカレー'),
    'くちびるナイト': ('じょうねつのキス', 'メイクアップ'),
    'てつじん８ごう': ('コダイミサイル', 'サイシュウヘイキ'),
    'はんぎょじん': ('もりこうげき', 'あしひれアタック'),
    'グランドパパ': ('わらう', 'いかる'),
    'グランドパパ(怒)': ('だいげきど', 'ひっくりかえる'),
    'ガートルード': ('であい', 'そして わかれ'),
    'デス': ('しにがみのカマ', 'タマシイヌキ'),
    'さすらいマンボー': ('あのひのおもい', 'さすらいのうた'),
    'しろまどうし': ('ケアル', 'ソーリー'),
    'ワラワラ': ('９９かいパンチ', '９９かいキック'),
    'ピスクピグプレム': ('いばらのむち', 'わかくさのかおり'),
    'ムーンマッスル': ('ムーンライト', 'ダンベルボム'),
    'スカイプリンセス': ('ナパームだん', 'さいるいだん'),
    'ハデデス': ('ギャグ', 'ダジャレ'),
    'おやすみメリー': ('バリカンでかる', 'ヴァイオリン'),
    'さんようちゅう': ('ぺろぺろなめる', 'もぐりこむ'),
    'ムンクゴースト': ('シッポビンタ', 'さけび'),
    'メイジュース': ('かるくずつき', 'メイクイーン'),
    'ファイナルゼリー': ('けんかをうる', 'へばりつく'),
    'やよい': ('そちゃ', 'おちゃうけ'),
    'オイジュース': ('ずつき', 'じゃがいも'),
    'カメレオンマン': ('たべちゃうぞー', 'とけこむぞー'),
    'ダークエルフ': ('ひとだまくん', 'ダークフォース'),
    'ウゴカザル': ('なぐれっ！', 'かきむしれ！'),
    'プチデビル': ('とびげり', 'リトルモアモア'),
    'キャンドロー': ('ロウをたらす', 'かなしいはなし'),
    'なめくじおとこ': ('たんをはく', 'ねんえきネバネバ'),
    'キノコやろう': ('トリップダケ', 'ワライダケ'),
    'ゲーラス': ('ひっかく', 'クサイいきをはく'),
    'クレクレ': ('ムシャムシャくう', 'しょうかえき'),
    'とうめいにんげん': ('イタズラがき', 'イナイイナイバア'),
    'ラビットサタン': ('デスのカマ', 'ラビットキック'),
    'スモーキーガスト': ('けむにまく', 'ちっそくスモーク'),
    'フランソワーズ': ('にげまどう', 'すねる'),
    'アモン': ('きゅうしゅう', 'あんこく'),
    'デビルウーマン': ('モーニングスター', 'とっつかまえる'),
    'ルキュフェル': ('６まいのつばさ', 'だらくさせる'),
    'バブリー': ('バブルストーム', 'シルキーミスト'),
    'バール': ('もうどく', 'マリオネット'),
    'フラフラ': ('フラフラアタック', 'バタバタアタック'),
    'ゾンビ': ('ゾンビパンチ', 'ケアル'),
    'ニンフ': ('うっふんウインク', 'にくたいび'),
    'エルフドラゴン': ('かわいいツメ', 'かわいくはばたく'),
    'ドラゴンたろう': ('ツメとキバ', 'キックとパンチ'),
    'ベビーモス': ('でんぐりがえし', 'おぶさる'),
    'モーグリ': ('トライデント', 'とっしん'),
    'ハーフドラゴン': ('しっぽ', 'キック'),
    'コマイヌ': ('かみつく', 'おどす'),
    'ドラゴンフライ': ('シャチホコ', 'エビフリャー'),
    'ローラーキラー': ('ダッシュプレス', 'メガトンプレス'),
    'たまごキャリー': ('うっちゃり', 'たまご'),
    'ぼーぼーどり': ('ほのおのはね', 'へるファイア'),
    'マシンナイト': ('ロケットパンチ', 'すもうタックル'),
    'ダディ': ('ボディプレス', 'にくあつ'),
    'ドラゴンパピー': ('ほのおをはく', 'なつく'),
    'ヘビーモス': ('けんかをする', 'しっぽをふる'),
    'テュポーン': ('クジラアタック', 'しおふき'),
    'ハニワゴーレム': ('ハニードリル', 'ハニーはりて'),
    'あ た し ♥': ('く ち づ け♥', 'か た ら い♥'),
    'ぞうさんだいおう': ('パオーのはな', 'パオーのおなか'),
    'サイクロプス': ('にくだんこうげき', 'ほうがんなげ'),
    'にんげんライダー': ('ドラゴンアタック', 'にんげんアタック'),
    'てんりゅう': ('イカズチ', 'ほうこう'),
    'ちきゅうちゃん': ('だいじしん', 'ハルマゲドン'),
    'コロコロムシ': ('せなかにはりつく', 'いとをだす'),
    'あいのししゃ': ('あいのひかり', 'だきしめる'),
    'マミー': ('ファラオのさばき', 'ほうたいのまい'),
    'メトロノーム': ('もっとはやく！！', 'もっとおそく！！'),
    'フリージーボーイ': ('エアコン', 'れいとう'),
    'ニンニクマン': ('でまえいっちょ', 'ニオウンデス'),
    'バッティングマン': ('ホームラン', 'せんぼんノック'),
    'エルフ': ('こうきゅう', 'かえんのまい'),
    'サンドワーム': ('ドリルでほる', 'てぬきこうじ'),
    'コーヒービート': ('マラカスビート', 'エスプレッソ'),
    'なると': ('ぎざぎざ', 'うずまき'),
    'エクスカリバー': ('エクスカリバる', 'マサムネる'),
    'ヒュドラ': ('まきつく', 'ウォーター'),
    'ユニコーン': ('つのでつく', 'うしろあしキック'),
    'ガーコイル': ('スプリング', 'するどいツメ'),
    'スロウケンタ': ('ばていしゅりけん', 'ぴたんこアロー'),
    'メデューサ': ('おうふくビンタ', 'せきぞうにおなり'),
    'たまごまじん': ('どつく', 'いかずちをおとす'),
    'アマゾン': ('サラマンドのけん', 'ガラハドのけん'),
    'シカルドラゴン': ('ステッキでたたく', 'せっきょう'),
    'フロストベビー': ('バブー', 'オギャー'),
    'アレス': ('けんできる', 'けんをかざす'),
    'レッドドラゴン': ('ウイング', 'マグマふんしゃ'),
    'カバドラゴン': ('きこうだん', 'ぼんじこうせん'),
    'ハデス': ('デビルオーラ', 'サイコバーン'),
    'エッグマン': ('エッグチョップ', 'エッグキック'),
    'エッグマンナイト': ('エッグソード', 'エッグビーム'),
    'しんエッグマン': ('メガチョップ', 'メガキック'),
    'キングエッグマン': ('キングこづち', 'スーパー…ビーム'),
    'エッグベビー': ('バブーチョップ', 'オギャービーム'),
    'あけまつ': ('ごあいさつ', 'おもてなし'),
    'おめでとり': ('ミカンをおす', 'あたためる'),
    'スプリミョーネ': ('つくしんボム', 'はるのうた'),
    'フォーリシア': ('かれはのまい', 'うらみうた'),
    'ウイナッツォ': ('あついおでん', 'こたつでねむれ'),
    'サマカンテ': ('ホットないちげき', 'ひとなつのこい'),
    'だいまおう': ('かんぺきこうげき', 'てんぺんちい'),
    'ハードマン': ('ハードアタック', 'ハードバズーカ'),
    'ハードロボ': ('かたゆでぎり', 'エッグスライサー'),
    'ランパイア': ('デッドリーネイル', 'エキスキッス'),
    'ノブナーガ': ('おけはざまぎり', 'ナーガいもの'),
    'だいとうりょう': ('じょうりゅうけん', 'ズグラーク！'),
    'エッグママ': ('ぼせいほんのう', 'せんのう'),
    'クーモン': ('ちょうみりょう', 'くうもん！'),
    'スーモン': ('マントをとじる', 'すうもん！'),
}
MONSTER_EFFECT_SKILLS: frozenset[str] = frozenset({
    'あたためる', 'あのひのおもい', 'あんこく', 'いかる', 'いとをだす', 'うずまき',
    'うっふんウインク', 'うらみうた', 'おけはざまぎり', 'おちゃうけ', 'おどす', 'おぶさる',
    'おもてなし', 'か た ら い♥', 'かえんのまい', 'かなしいはなし', 'かぼちゃ', 'かわいくはばたく',
    'きゅうしゅう', 'く ち づ け♥', 'くうもん！', 'ぐちゃぐちゃ', 'げきからカレー', 'こたつでねむれ',
    'ごあいさつ', 'さいるいだん', 'さけび', 'さすらいのうた', 'しおふき', 'しっぽをふる',
    'じゃがいも', 'じょうねつのキス', 'じょうりゅうけん', 'すうもん！', 'せきぞうにおなり', 'せっきょう',
    'せんのう', 'たまご', 'だいじしん', 'だきしめる', 'だらくさせる', 'ちっそくスモーク',
    'ちょうみりょう', 'つのでつく', 'とけこむぞー', 'とっしん', 'どつく', 'なかまわれ',
    'なつく', 'にくあつ', 'にんげんアタック', 'ねんえきネバネバ', 'はるのうた', 'ばくはつする',
    'ばらす', 'ひっくりかえる', 'ひとだまくん', 'ひとなつのこい', 'ぴたんこアロー', 'ふくらむ',
    'へばりつく', 'へるファイア', 'へんなおどり', 'ぺろぺろなめる', 'ほうこう', 'ほうたいのまい',
    'まきつく', 'もぐりこむ', 'もっとおそく！！', 'れいとう', 'わかくさのかおり', 'わるぐち',
    'イタズラがき', 'イナイイナイバア', 'エアコン', 'エキスキッス', 'エクスカリバる', 'エスプレッソ',
    'エッグビーム', 'エビフリャー', 'オギャービーム', 'ガラハドのけん', 'キングこづち', 'クサイいきをはく',
    'グングニル', 'ケアル', 'コマンダーＸ', 'サイコバーン', 'サイシュウヘイキ', 'サラマンドのけん',
    'シャウト', 'シルキーミスト', 'ソーリー', 'ゾンビパンチ', 'タマシイヌキ', 'ダジャレ',
    'ダークフォース', 'デスのカマ', 'デビルオーラ', 'トリップダケ', 'ナーガいもの', 'ニオウンデス',
    'ハルマゲドン', 'バブー', 'バリカンでかる', 'パオーのおなか', 'ファラオのさばき', 'ホットないちげき',
    'ホームラン', 'マリオネット', 'ミカンをおす', 'ミサイルくん', 'ムシャムシャくう', 'メイクアップ',
    'メイクイーン', 'メガトンプレス', 'モーニングスター', 'リトルモアモア', 'ワライダケ',
    'ヴァイオリン',
})
# Owner-confirmed heals (2026-09-28): バルーンフィンチ's ふくらむ was picked
# 71 times in a row at full HP, so the enemy never took damage (g407 loop).
MONSTER_HEAL_SKILLS: frozenset[str] = frozenset({'ふくらむ', 'ケアル'})

#食いしばり (endure): lethal card damage clamps to HP-1 when
# damage <= current_hp + 16.
ENDURE_HEADROOM = 16

# These four enemies have general panels but take the boss column of card
# damage, without the allied-soldier bonus.  The chapter-9 chart names the
# summoned ハデス, so chart.BOSSES is not a complete list of general bosses.
# Sources: https://blog.livedoor.jp/hanjukueiyu/archives/1035528547.html
#          https://gcgx.games/hanjuku/03.html and /09.html (soldiers: HP100)
BOSS_GENERALS = frozenset({'クイーン', 'にせヒーロー', 'プリンス', 'せいめいたい'})


def is_boss_target(name: str | None) -> bool:
    """A named boss general or boss monster in the reference tables.

    ``chart.BOSSES`` (the chapter's current boss name) lives in the chart
    module and is checked by the caller.  This covers boss generals, the boss
    rows recorded in ``BOSS_HP`` and the later boss-monster forms in
    ``BOSS_MONSTERS`` that the chart does not list as the chapter boss.
    """
    return bool(name) and (name in BOSS_GENERALS or name in BOSS_HP
                           or name in BOSS_MONSTERS)


GENERAL_SOLDIER_HP = 10
GENERAL_BOSS_SOLDIER_HP = {'クイーン': 10, 'にせヒーロー': 10,
                           'プリンス': 100, 'せいめいたい': 100}
MAX_BATTLE_SOLDIERS = 6


def endure_safe_kill_hp(card_damage: int) -> int:
    """Max enemy HP where ``card_damage`` still kills through 食いしばり."""
    # Need damage > hp + 16, i.e. hp <= damage - 17? Chart: ファバード100 →
    # kill at HP83 or less (84+ survives). 100 - 17 = 83. Yes.
    return card_damage - (ENDURE_HEADROOM + 1)


def card_damage_estimate(card: str, *, target_kind: str,
                         enemy_name: str | None = None, enemy_hp=None,
                         ally_hp=None, ally_soldiers=None, enemy_soldiers=None) -> dict:
    """Conservative single-card damage from the *current* battle observation.

    Ordinary damage is absorbed by enemy soldiers before reaching the
    general.  Their individual remaining HP is not visible: use the full HP
    of every remaining soldier, never reduce it because a card was selected.
    Unread allied/enemy counts use 0/6, respectively.  The caller must discard
    stale observations rather than passing them as current counts or HP.

    ``lethal=True`` means the conservative estimate is sufficient; False
    means it does not prove a kill (damaged soldiers may absorb less).  None
    means a required target/HP/effect is unknown.  This is a prediction, not
    proof that a card was used, hit, killed, or dropped an egg.

    Card formula and soldier absorption examples:
    https://karzu.exblog.jp/24199919/ (battle/card section)
    https://blog.livedoor.jp/hanjukueiyu/archives/1035528547.html
    Special effects: https://gcgx.games/hanjuku/kirihuda.html
    Boss/general exceptions: https://wikiwiki.jp/hjksfc/切り札
    """
    def current_hp(value):
        return value if type(value) is int and 0 < value <= 9999 else None

    def current_soldiers(value):
        return value if type(value) is int and 0 <= value <= MAX_BATTLE_SOLDIERS else None

    hp = current_hp(enemy_hp)
    own_hp = current_hp(ally_hp)
    own_count = current_soldiers(ally_soldiers)
    enemy_count = current_soldiers(enemy_soldiers)
    own_lower = own_count if own_count is not None else 0
    enemy_upper = enemy_count if enemy_count is not None else MAX_BATTLE_SOLDIERS
    basis = []
    if own_count is None:
        basis.append('unread_ally_soldiers_use_zero')
    if enemy_count is None:
        basis.append('unread_enemy_soldiers_use_six')
    if hp is None:
        basis.append('current_enemy_hp_unknown')
    if target_kind == 'general' and enemy_name in BOSS_GENERALS:
        target_kind = 'boss_general'
        basis.append('general_boss_damage_column')
    if (target_kind == 'general' and enemy_name not in GENERAL_STATS
            or target_kind == 'boss_general' and enemy_name not in BOSS_GENERALS
            or target_kind not in {'general', 'boss_general', 'egg_monster', 'boss_monster'}):
        target_kind = 'unknown'

    row = CARDS.get(card)
    result = {'card': card, 'target_kind': target_kind,
              'raw_damage_min': None, 'enemy_soldier_hp_upper': None,
              'damage_lower_bound': None, 'remaining_hp_upper': None,
              'lethal': None, 'effect_kind': 'unknown',
              'self_harm': card in {'デッドガン', 'バグストーム', 'ファバード', 'ブラックホール'},
              'ally_soldiers_lower': own_lower, 'enemy_soldiers_upper': enemy_upper,
              'basis': basis}
    if row is None or target_kind == 'unknown':
        basis.append('unknown_card' if row is None else 'unknown_target')
        return result

    is_general = target_kind in {'general', 'boss_general'}
    soldier_hp = (GENERAL_BOSS_SOLDIER_HP[enemy_name]
                  if target_kind == 'boss_general' else GENERAL_SOLDIER_HP)
    pool = enemy_upper * soldier_hp if is_general else 0
    result['enemy_soldier_hp_upper'] = pool
    if is_general:
        basis.append('remaining_soldiers_at_full_hp')

    effect = 'fixed'
    if card == 'デッドガン':
        result['effect_kind'] = 'mutual_annihilation'
        basis.append('not_a_safe_single_target_kill')
        return result
    if card in {'クースカン', 'バグストーム'} and is_general:
        result['effect_kind'] = ('half_enemy_hp' if card == 'クースカン' else 'half_both_hp')
        # The bonus can apply before or after halving; omit it from the
        # guaranteed amount.  Never infer a soldier-HP reduction in live state.
        result['damage_lower_bound'] = hp // 2 if hp is not None else None
        result['remaining_hp_upper'] = (hp + 1) // 2 if hp is not None else None
        result['lethal'] = False if hp is not None else None
        basis.append('half_hp_rounded_up_ignore_uncertain_bonus')
        return result
    if card == 'バルムンク' and target_kind == 'egg_monster':
        result.update(effect_kind='instant_kill', damage_lower_bound=hp,
                      remaining_hp_upper=0 if hp is not None else None,
                      lethal=True if hp is not None else None)
        basis.append('egg_monster_instant_kill_not_endure_damage')
        return result
    if card == 'ノリウツール':
        effect = 'hp_scaled'
        if target_kind == 'general':
            raw = own_hp // 2 if own_hp is not None else None
        elif target_kind == 'boss_general':
            # Boss formula: 8 + one quarter of the user's current HP.
            raw = 8 + own_hp // 4 if own_hp is not None else 8
        else:
            # Monster-type bosses lack a primary example establishing the
            # HP-scaled addition.  Do not use it to promise a lethal hit.
            raw = row['boss_damage' if target_kind == 'boss_monster' else 'monster_damage']
        basis.append('current_ally_hp_scaling' if own_hp is not None else 'ally_hp_unknown')
    else:
        column = ('boss_damage' if target_kind in {'boss_general', 'boss_monster'}
                  else 'monster_damage' if target_kind == 'egg_monster' else 'general_damage')
        bonus = (own_lower * row['soldier_damage']
                 if target_kind in {'general', 'egg_monster'} else 0)
        raw = row[column] + bonus
        basis.append('boss_damage_no_soldier_bonus' if target_kind in {'boss_general', 'boss_monster'}
                     else 'base_plus_current_ally_soldiers')
    if card == 'エンジェリン':
        effect = 'heal'
    elif card == 'シュプレボイス':
        effect = 'retreat'
    elif card in {'ファイアーボイス', 'ブラックホール'}:
        effect = 'soldier_clear'
        # Clear/damage order is not established: subtract the original pool.
        basis.append('do_not_preapply_soldier_clear')
    elif card == 'クースカン':
        effect = 'damage_and_stun'
    result.update(raw_damage_min=raw, effect_kind=effect)
    if raw is None:
        return result
    damage = max(0, raw - pool)
    if not is_general:
        # Monster/boss monster food-endure is not a general-boss rule: the
        # Prince chart kills HP25 + one HP25 soldier with exactly 50 damage.
        if hp is None:
            basis.append('endure_needs_current_hp')
            return result
        if hp <= damage <= hp + ENDURE_HEADROOM:
            damage = hp - 1
            basis.append('monster_endure_leaves_one_hp')
    result['damage_lower_bound'] = damage
    if hp is not None:
        result['remaining_hp_upper'] = max(0, hp - damage)
        result['lethal'] = damage >= hp
    return result


def enemy_egg_likely(card_ids: list[int]) -> bool:
    """True when a summon's card ID sum meets the gcgx enemy-egg rule."""
    return sum(card_ids) >= ENEMY_EGG_CARD_ID_SUM


def egg_drop_threshold(max_hp_sum: int) -> int:
    """Minimum 卵落 value required to drop an egg given combined max HPs."""
    return max_hp_sum % EGG_DROP_MOD + 1


def egg_drop_plan(enemy_max_hp: int, ally_max_hp: int) -> dict:
    """The egg-drop arithmetic the sortie and battle layers share (#1553).

    ``卵落 > (敵・味方将軍の最大HP合計) mod 16`` で敵の卵が落ちる (gcgx
    kirihuda)。出撃時の携行選択と戦闘時の ``battle_egg_plan`` が同じ
    ``max_hp_sum`` / ``threshold`` を算出できるように一括する。最大HPが読め
    ない側がある時は呼び出し側が fail-closed で使わない。
    """
    total = enemy_max_hp + ally_max_hp
    return {'max_hp_sum': total, 'threshold': egg_drop_threshold(total)}


def egg_drop_value(card: str) -> int | None:
    """The card's 卵落 value, or None when it is outside the measured table."""
    return EGG_DROP_VALUES.get(card)


def egg_drop_remainder(max_hp_sum: int) -> int:
    """The max-HP-sum value the 卵落 comparison uses: sum mod 16 (#2364).

    The display names this ``余り``; ``egg_drop_threshold`` is its +1 form
    (the smallest 卵落 that passes). Keeping both avoids teaching the card an
    off-by-one rule: equality with the remainder does not drop the egg.
    """
    return max_hp_sum % EGG_DROP_MOD


def card_drop_prediction(card: str, max_hp_sum: int | None) -> dict:
    """One card's display/decision prediction from the shared 卵落 arithmetic.

    ``drops`` is None whenever a required input is unknown; a missing value is
    never filled with 0. The battle tactics use ``can_drop_egg`` on the same
    inputs, so the card cannot show a different verdict from the decision.
    """
    value = EGG_DROP_VALUES.get(card)
    if type(max_hp_sum) is not int or max_hp_sum <= 0 or value is None:
        return {'name': card, 'id': ALL_CARD_IDS.get(card), 'egg_drop': value,
                'drops': None}
    return {'name': card, 'id': ALL_CARD_IDS.get(card), 'egg_drop': value,
            'drops': value > egg_drop_remainder(max_hp_sum)}


def can_drop_egg(card: str, max_hp_sum: int) -> bool:
    """True when this card's 卵落 exceeds the HP-sum remainder (gcgx rule).

    ``卵落 > 敵・味方将軍の最大HP合計 mod 16`` drops the enemy's egg, which
    makes its summons unusable for the rest of the battle.
    """
    return card_drop_prediction(card, max_hp_sum)['drops'] is True


def egg_droppers(cards, max_hp_sum: int) -> list[str]:
    """This kit's cards that drop this general's egg, strongest 卵落 first.

    将軍 (最大HP合計) と切り札 (卵落) の組み合わせで候補を絞る。判明しない札は
    候補にしない (fail-closed)。同値は ID の小さい札が先 (携行ID予算を守りやすい)。
    """
    return sorted((card for card in dict.fromkeys(cards) if can_drop_egg(card, max_hp_sum)),
                  key=lambda card: (-EGG_DROP_VALUES[card], ALL_CARD_IDS.get(card, 99), card))


def egg_drop_prediction(enemy_name: str | None, ally_name: str | None) -> dict:
    """卵落予測の完全な計算結果。右ステータス表示と戦術で共用する。

    threshold = (敵最大HP + 味方最大HP) % 16
    成立条件 = 札の卵落値 > threshold

    最大HPが不明な場合は threshold=None で返す (fail-closed)。
    0で穴埋めしない。
    """
    e_hp = general_max_hp(enemy_name)
    a_hp = general_max_hp(ally_name)
    if e_hp is None or a_hp is None:
        return {'enemy_max_hp': e_hp, 'ally_max_hp': a_hp,
                'max_hp_sum': None, 'threshold': None, 'droppers': [],
                '判定不能': True, '理由': 'max_hp_unknown'}
    total = e_hp + a_hp
    threshold = egg_drop_remainder(total)
    return {'enemy_max_hp': e_hp, 'ally_max_hp': a_hp,
            'max_hp_sum': total, 'threshold': threshold, 'droppers': [],
            '判定不能': False, '理由': None}


def card_egg_drop_info(card: str, enemy_name: str | None,
                       ally_name: str | None) -> dict:
    """札ごとの卵落判定。表示と戦術で同じ計算結果を使う。

    「計算上落とせる」「敵が現在卵を持つ/使える」「実際に落とした」を区別する。
    この関数は計算上の予測のみ。実際の使用・落下は呼び出し側が別途管理。
    """
    pred = egg_drop_prediction(enemy_name, ally_name)
    verdict = card_drop_prediction(card, pred['max_hp_sum'])
    value = verdict['egg_drop']
    if verdict['drops'] is None:
        return {**pred, 'card': card, '卵落値': value, 'drops': None,
                '状態': '判定不能'}
    drops = verdict['drops']
    return {**pred, 'card': card, '卵落値': value, 'drops': drops,
            '状態': '計算上落とせる' if drops else '不成立'}


def right_status_data(enemy_name: str | None, ally_name: str | None,
                      held_cards: list[str] | None = None,
                      carried_cards: list[str] | None = None) -> dict:
    """右ステータスオーバーレイ表示用データを集約する。

    敵・味方将軍の詳細、所持切り札、卵落予測をまとめる。
    held_cards: 現在の所持品（在庫全体）。carried_cards: この戦闘へ携行していて
    実際に使える札。carried_cards が None は「携行不明」であり、在庫を携行済みや
    使用候補へ昇格させない (携行 None・droppers 空)。空リストは「携行なし」。
    """
    pred = egg_drop_prediction(enemy_name, ally_name)
    held = list(held_cards or [])
    carried = None if carried_cards is None else list(carried_cards)
    droppers = (egg_droppers(carried, pred['max_hp_sum'])
                if carried is not None and pred['max_hp_sum'] is not None else [])
    cards_info = []
    for card in dict.fromkeys(held):
        info = card_egg_drop_info(card, enemy_name, ally_name)
        info['携行'] = None if carried is None else card in carried
        cards_info.append(info)
    return {
        'enemy': general_full_view(enemy_name),
        'ally': general_full_view(ally_name),
        'egg_drop': pred,
        'droppers': droppers,
        'cards': cards_info,
    }


# 将軍詳細 (gcgx shogun.html 2026-10-20 取得)。
# GENERAL_STATS にない項目を補う。対抗は召喚応答確率、得意は季節・地形。
# 右ステータスオーバーレイ表示用。
GENERAL_DETAILS: dict[str, tuple[str, str, str, str]] = {
    name: (f'{counter}%', aptitude or '－', personality, hobby)
    for name, (counter, aptitude, personality, hobby) in GENERAL_TRAITS.items()
}


def general_details(name: str | None) -> dict | None:
    """将軍の詳細データ (対抗、得意、性格、趣味)。無ければ None。"""
    if name is None:
        return None
    row = GENERAL_DETAILS.get(name)
    if row is None:
        return None
    return {'name': name, '対抗': row[0], '得意': row[1],
            '性格': row[2], '趣味': row[3]}


def general_full_view(name: str | None) -> dict | None:
    """将軍の完全な表示データ。GENERAL_STATS + GENERAL_DEBUT + GENERAL_DETAILS。

    右ステータスオーバーレイ表示用。最大HP・戦闘・対抗確率・思考・
    エッグ種類・卵補正・得意・初登場話数・性格・趣味をまとめる。
    """
    if name is None:
        return None
    stats = general_strength(name)
    hp = general_max_hp(name)
    debut = general_debut_chapter(name)
    details = general_details(name)
    if stats is None and hp is None and details is None:
        return None
    result: dict = {'name': name}
    if stats is not None:
        result['戦闘'] = stats[1]
        result['卵補正'] = stats[2]
        result['エッグ種類'] = stats[3]
        result['思考'] = stats[4]
    if hp is not None:
        result['最大HP'] = hp
    if debut is not None:
        result['初登場話数'] = debut
    if details is not None:
        result.update({'対抗': details['対抗'], '得意': details['得意'],
                       '性格': details['性格'], '趣味': details['趣味']})
    return result


# 強い将軍の主判定 (owner 2026-10-03: 「まずは戦闘の値とHPでわかる」)。
STRONG_GENERAL_COMBAT_GAP = 3      # 敵の戦闘が味方をこの値以上上回る
STRONG_GENERAL_HP_GAP = 20         # 敵の最大HPが味方をこの値以上上回る


def general_strength(name: str | None):
    """gcgx shogun.html の (HP, 戦闘, 補正, エッグ種別, 思考)。表に無ければ None。"""
    return GENERAL_STATS.get(name) if name else None


def general_id(name: str | None) -> int | None:
    """SFC general id (0..127), with the display hero name canonicalized."""
    canonical = 'しゅじんこう' if name == 'どうし' else name
    return GENERAL_IDS.get(canonical) if isinstance(canonical, str) else None


def general_sortie_key(name, *, current_hp=None, has_egg=None,
                       weakest_first=False, index=0):
    """Sort key for normal (strongest-first) and boss (weakest-first) sorties.

    HP=0 is a measured unable-to-fight reading and always goes last. Unknown
    stats sort after known stats; general ids break remaining ties (descending
    for normal sorties, ascending for boss sorties), then ``index`` keeps the
    caller's roster order deterministic.
    """
    canonical = 'しゅじんこう' if name == 'どうし' else name
    stats = general_strength(canonical)
    effective_hp = (current_hp if type(current_hp) is int and current_hp >= 0
                    else (stats[0] if stats else None))
    combat = stats[1] if stats else None
    egg_flag = (bool(has_egg) if type(has_egg) is bool
                else bool(stats and stats[3] != '－'))
    dead = 1 if current_hp == 0 else 0
    gid = general_id(canonical)
    known = 0 if effective_hp is not None and combat is not None else 1
    product = (effective_hp * combat
               if effective_hp is not None and combat is not None else 0)
    hp_value = effective_hp if effective_hp is not None else 0
    combat_value = combat if combat is not None else 0
    if weakest_first:
        return (dead, known, 0 if not egg_flag else 1, product, hp_value,
                combat_value, gid if gid is not None else 10**6, index)
    return (dead, known, 0 if egg_flag else 1, -product, -hp_value,
            -combat_value, -(gid if gid is not None else -1), index)


def general_profile(name: str | None) -> dict | None:
    """A general's display record from the static tables (#2364).

    Nine requested fields plus the name: 戦闘・対抗・思考・エッグ種類・卵補正・
    得意・初登場話数・性格・趣味, and the fixed max HP. Existing tables remain
    the single source: GENERAL_STATS (HP/戦闘/補正/エッグ/思考), GENERAL_TRAITS
    (対抗/得意/性格/趣味), GENERAL_DEBUT (初登場話数), GENERAL_EGGS (卵の有無).
    An unlisted name returns None instead of a zero-filled profile, so callers
    can show 判定不能 rather than inventing stats.
    """
    if not isinstance(name, str) or name not in GENERAL_STATS:
        return None
    stats, traits = GENERAL_STATS.get(name), GENERAL_TRAITS.get(name)
    if stats is None or traits is None:
        return None
    from .hanjuku_egg_reference import GENERAL_DEBUT, GENERAL_EGGS
    hp, combat, egg_bonus, egg_type, thought = stats
    counter, aptitude, personality, hobby = traits
    return {'name': name, 'max_hp': hp, 'combat': combat, 'counter': counter,
            'thought': thought, 'egg_type': egg_type, 'egg_bonus': egg_bonus,
            'aptitude': aptitude, 'debut': GENERAL_DEBUT.get(name),
            'personality': personality, 'hobby': hobby,
            'has_egg': (GENERAL_EGGS.get(name) or (None, None))[0]}


def normalize_egg_type(value: str | None) -> str | None:
    """Canonical short egg type used by the static tables, else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    text = _EGG_TYPE_ALIASES.get(text, text)
    if text.endswith('エッグ'):
        stem = text[:-3]
        if stem in EGG_TYPE_RULES:
            return stem
    return text if text in EGG_TYPE_RULES else None


def _valid_int(value, minimum, maximum):
    return (type(value) is int and minimum <= value <= maximum)


def hanjuku_season(month: int | None) -> str | None:
    """Game season for a calendar month (gcgx info.html: 春3-5/夏6-8/秋9-11/冬12,1,2)."""
    if not _valid_int(month, 1, 12):
        return None
    if 3 <= month <= 5:
        return '春'
    if 6 <= month <= 8:
        return '夏'
    if 9 <= month <= 11:
        return '秋'
    return '冬'


def effective_hanjuku_level(base_level: int | None, egg_bonus: str | None,
                            month: int | None) -> dict:
    """Apply a general's egg level correction and clamp the result to 0..15.

    Seasonal corrections such as ``'春+1'`` apply only in that game season.
    A seasonal bonus with an unknown/invalid month is fail-closed: the applied
    correction and effective level stay None rather than guessing whether the
    season is active. ``base_level`` outside the game's 0..17 range is also
    unknown; the correction itself may still be reported when deterministic.
    """
    valid_base = base_level if _valid_int(base_level, 0, 17) else None
    valid_month = month if _valid_int(month, 1, 12) else None
    season = hanjuku_season(valid_month)
    raw = egg_bonus.strip() if isinstance(egg_bonus, str) else ''
    seasonal = bool(len(raw) > 1 and raw[0] in '春夏秋冬')
    digits = raw[1:] if seasonal else raw
    try:
        nominal = int(digits) if digits else 0
    except ValueError:
        nominal = None
    active = None
    correction = None
    if nominal is not None:
        if not seasonal:
            active = None
            correction = nominal
        elif season is not None:
            active = raw[0] == season
            correction = nominal if active else 0
    unclamped = (valid_base + correction
                 if valid_base is not None and correction is not None else None)
    effective = (min(15, max(0, unclamped)) if unclamped is not None else None)
    unknown = None
    if valid_base is None:
        unknown = 'base_level_unknown'
    elif correction is None:
        unknown = 'correction_unknown'
    return {'base_level': valid_base, 'egg_bonus': raw or None,
            'month': valid_month, 'season': season,
            'seasonal': seasonal, 'season_active': active,
            'correction': correction, 'unclamped_level': unclamped,
            'effective_level': effective,
            'clamped': bool(unclamped is not None and effective != unclamped),
            'unknown_reason': unknown}


def eggman_variant(side: str | None, chapter: int | None) -> str | None:
    """Zero-use Eggman variant (gcgx egg_other.html)."""
    if side == 'enemy':
        return 'ダークエッグマン'
    if side != 'ally' or not _valid_int(chapter, 1, 12):
        return None
    if chapter <= 5:
        return 'エッグマン'
    if chapter <= 9:
        return 'エッグマンナイト'
    return 'しんエッグマン'


def monster_reference(name: str | None) -> dict | None:
    """Bounded static facts for one summon monster, including its skill rows.

    ``vs_monster`` / ``vs_general`` are the wiki attack-data power columns,
    ``hits`` is actions per use, and ``all`` / ``self_damage`` expose the
    whole-target and self-destruct properties needed by the overlay. The enemy
    zero-use ダークエッグマン shares エッグマン's stats and skills (gcgx
    egg_other.html) without pretending it is a separate gcgx egg_all row.
    """
    if not isinstance(name, str) or not name:
        return None
    display = name
    source = 'エッグマン' if name == 'ダークエッグマン' else name
    source = _EGG_TABLE_MONSTER_ALIASES.get(source, source)
    key = egg_monster_key(source) or (source if source in EGG_MONSTER_STATS else None)
    if key is None and source in EGG_MONSTER_STATS:
        key = source
    stats = egg_monster_stats(key or source)
    if stats is None and source in EGG_MONSTER_STATS:
        stats = EGG_MONSTER_STATS[source]
    attack_rows = MONSTER_ATTACK_DATA.get(key or source) or {}
    skills = []
    for slot in ('skill1', 'skill2'):
        row = attack_rows.get(slot)
        if not isinstance(row, tuple) or len(row) != 6:
            continue
        skill_name, vs_monster, vs_general, hits, is_all, self_damage = row
        skills.append({'slot': int(slot[-1]), 'name': skill_name,
                       'vs_monster': vs_monster, 'vs_general': vs_general,
                       'hits': hits, 'all': bool(is_all),
                       'self_damage': bool(self_damage)})
    if stats is None and not skills:
        return None
    hp = attack = defense = accuracy = speed = None
    if stats is not None:
        hp, attack, defense, accuracy, speed = stats
    return {'name': display, 'reference_name': key or source,
            'hp': hp, 'attack': attack, 'defense': defense,
            'accuracy': accuracy, 'speed': speed, 'skills': skills}


def _copy_monster_reference(name, *, hp_override=None):
    ref = monster_reference(name)
    if ref is not None and type(hp_override) is int:
        ref = dict(ref)
        ref['hp'] = hp_override
        ref['hp_scaled'] = True
    return ref


def _appearance_row(remaining_uses, *, monster=None, candidates=(), possible=True,
                    current=False, note=None, scale_hp=False):
    stats = _copy_monster_reference(
        monster,
        hp_override=(USE_SCALED_MONSTER_HP.get(monster) or {}).get(remaining_uses)
        if scale_hp and isinstance(monster, str) else None)
    candidate_rows = []
    # Candidate rows are alternatives inside one random draw.  Keeping only
    # their names avoids copying the same two-skill reference block dozens of
    # times into battle memory; deterministic ``stats`` above still carries
    # the expected monster's detail.
    for candidate in candidates:
        candidate_rows.append({'monster': candidate})
    return {'remaining_uses': remaining_uses, 'monster': monster,
            'stats': stats, 'candidates': candidate_rows,
            'possible': bool(possible), 'current': bool(current),
            'note': note}


def _zero_use_row(side, chapter, *, current=False):
    monster = eggman_variant(side, chapter)
    return _appearance_row(0, monster=monster, possible=monster is not None,
                           current=current,
                           note=None if monster else 'zero_use_variant_unknown')


def _erabel_candidate_names(level, remaining_uses):
    """The Erabel row pool before its random no-duplicate three-choice draw.

    gcgx egg_sp.html: ``乱数B/4 + 1 + 半熟レベル/2 + 使用回数*3`` selects the
    No row and ``乱数A/4*25`` selects one of the four base-egg columns. The
    exact draw is random, so the honest projection is the candidate pool, not
    a single predicted monster.
    """
    if not _valid_int(level, 0, 15) or not _valid_int(remaining_uses, 1, 5):
        return []
    base = remaining_uses * 3 + level // 2 + 1
    names = []
    for offset in range(4):
        no = base + offset
        row = ERABEL_EGG_APPEARANCE_TABLE.get(no)
        if row:
            names.extend(row)
    return list(dict.fromkeys(names))


def _egg_appearance_row(egg_kind, canonical_type, level, use, *, side, chapter,
                        current=False):
    if use == 0:
        return _zero_use_row(side, chapter, current=current)
    if not _valid_int(use, 1, 5):
        return _appearance_row(use, possible=False, current=current,
                               note='remaining_uses_unknown')
    if egg_kind == 'level_table':
        rows = MAIN_EGG_APPEARANCE_TABLES.get(canonical_type) or {}
        monster = (rows.get(level) or (None,) * 5)[use - 1] if level is not None else None
        return _appearance_row(use, monster=monster, possible=monster is not None,
                               current=current,
                               note=None if monster else 'effective_level_unknown')
    if egg_kind == 'ippatsu_random':
        candidates = IPPATSU_EGG_APPEARANCE_TABLE.get(level, ()) if use == 1 else ()
        return _appearance_row(use, candidates=candidates,
                               possible=bool(candidates), current=current,
                               note='random_candidate' if candidates else None)
    if egg_kind == 'erabel_choice':
        candidates = _erabel_candidate_names(level, use)
        return _appearance_row(use, candidates=candidates,
                               possible=bool(candidates), current=current,
                               note='random_choice_candidates' if candidates else None)
    if egg_kind in ('fixed', 'fixed_transform', 'fixed_scaled_hp'):
        rule = EGG_TYPE_RULES.get(canonical_type) or {}
        monster = rule.get('monster') if use <= int(rule.get('max_uses') or 0) else None
        return _appearance_row(use, monster=monster, possible=monster is not None,
                               current=current, scale_hp=egg_kind == 'fixed_scaled_hp',
                               note='scaled_hp' if egg_kind == 'fixed_scaled_hp' and monster else None)
    if egg_kind == 'copy':
        return _appearance_row(use, possible=True, current=current,
                               note='copies_opponent_or_lampkin_when_unknown')
    if egg_kind == 'slot_random':
        return _appearance_row(use, possible=True, current=current,
                               note='slot_random_unknown')
    return _appearance_row(use, possible=False, current=current, note='egg_kind_unknown')


def egg_monster_table_for_general(general_name: str, base_level: int | None,
                                  month: int | None, remaining_uses: int | None,
                                  *, side: str, chapter: int | None,
                                  egg_type: str | None = None,
                                  enemy_uses_observed: int | None = None) -> dict:
    """Egg appearance projection for one general at the current corrected level.

    The return value always distinguishes measured/current facts from random or
    unknown outcomes. ``expected_monster`` is filled only for deterministic
    eggs; random/copy/slot eggs expose candidates or notes instead. Level or
    use-count uncertainty never falls back to a guessed monster.
    """
    canonical_general = ('しゅじんこう' if general_name == 'どうし' else general_name)
    profile = general_profile(canonical_general if isinstance(canonical_general, str) else None)
    raw_type = egg_type if isinstance(egg_type, str) and egg_type else (
        profile.get('egg_type') if isinstance(profile, dict) else None)
    canonical_type = normalize_egg_type(raw_type)
    rule = EGG_TYPE_RULES.get(canonical_type or '') or {}
    egg_bonus = profile.get('egg_bonus') if isinstance(profile, dict) else None
    valid_side = side if side in ('ally', 'enemy') else None
    valid_chapter = chapter if _valid_int(chapter, 1, 12) else None
    # Owner 2026-12-17: enemy eggs start at the chapter level, not the
    # player's 半熟レベル.  The general's egg correction and season still apply.
    level_base = valid_chapter if valid_side == 'enemy' else base_level
    level_info = effective_hanjuku_level(level_base, egg_bonus, month)
    kind = rule.get('kind')
    initial_uses = rule.get('initial_uses')
    max_uses = rule.get('max_uses')
    if valid_side == 'enemy' and initial_uses == 4:
        # Owner 2026-12-17: enemy multi-use eggs start with three uses.  The
        # one-shot いっぱつ/キング rules remain one-use eggs.
        initial_uses = max_uses = 3
    uses = remaining_uses if _valid_int(remaining_uses, 0, 5) else None
    if uses is None and valid_side == 'enemy' and type(initial_uses) is int:
        observed = enemy_uses_observed if _valid_int(enemy_uses_observed, 0, 5) else 0
        uses = max(0, initial_uses - observed)
    level = level_info.get('effective_level')
    rows = []
    if profile is not None and canonical_type and kind != 'none' and valid_side:
        rows = [_egg_appearance_row(kind, canonical_type, level, use,
                                    side=valid_side, chapter=valid_chapter,
                                    current=(uses == use))
                for use in range(5, -1, -1)]
    current_row = next((row for row in rows if row['current']), None)
    candidate_source = current_row
    if candidate_source is None and uses is None and kind == 'ippatsu_random':
        # A one-shot egg has only one positive-use row. Even before the live
        # count is read, that row is the correct conditional appearance table;
        # ``remaining_uses`` stays None and the result remains explicitly
        # unknown rather than claiming the egg is unused.
        candidate_source = next((row for row in rows if row['remaining_uses'] == 1), None)
    candidates = [row['monster'] for row in (candidate_source or {}).get('candidates', [])
                  if isinstance(row, dict) and isinstance(row.get('monster'), str)]
    result = {'general': general_name if isinstance(general_name, str) else None,
              'profile_general': canonical_general if isinstance(canonical_general, str) else None,
              'side': valid_side, 'chapter': valid_chapter,
              'egg_type': rule.get('display') or raw_type,
              'egg_type_key': canonical_type,
              'egg_kind': kind,
              'egg_bonus': egg_bonus,
              'base_level': level_info.get('base_level'),
              'month': level_info.get('month'),
              'season': level_info.get('season'),
              'correction': level_info.get('correction'),
              'season_active': level_info.get('season_active'),
              'effective_level': level,
              'remaining_uses': uses,
              'initial_uses': initial_uses,
              'max_uses': max_uses,
              'expected_monster': (current_row or {}).get('monster'),
              'expected_stats': (current_row or {}).get('stats'),
              'expected_candidates': candidates,
              'table': rows,
              'level_detail': level_info}
    if profile is None:
        result['unknown_reason'] = 'general_unknown'
    elif not canonical_type or kind in (None, 'none'):
        result['unknown_reason'] = 'egg_none_or_unknown'
    elif valid_side is None:
        result['unknown_reason'] = 'side_unknown'
    elif uses is None:
        result['unknown_reason'] = 'remaining_uses_unknown'
    elif level is None and uses != 0:
        result['unknown_reason'] = level_info.get('unknown_reason') or 'effective_level_unknown'
    return result


# 強制解雇で選ぶ「弱い将軍」の順序 (Issue #2367、owner 2026-10-20 20:45 採用)。
# 採用した順序:
#   1. 卵なし (静的なエッグ種別 '－')
#   2. HP × 戦闘 が小さい (HP は最大HP。現在HPの負傷は使わない)
#   3. 騎馬でない (GENERAL_HORSES に無い)
#   4. 最大HP が低い
#   5. 戦闘が低い
#   6. 名前 (同値時の決定的な最終順)
# 卵種別どうしの優劣は未確定のため順位に使わない。未読・残回数0・破損は
# ここでは扱わない (静的な種別だけを見るので「卵なし」と混同しない)。
# HP×戦闘はオーナー提案の候補式であり、この順序をテストで固定する。
def general_weakness(name: str | None):
    """弱い順の比較キー。静的データに無い名前は None (順位を確定しない)。"""
    # 一覧の表示名 `どうし` は静的データでは `しゅじんこう`。賃金表
    # (`fixed_wage`) と撤退判定 (`judgment.retreat`) と同じ別名規則を、
    # ここでも一箇所だけ適用する。他の将軍のキーは変わらない。
    canonical = 'しゅじんこう' if name == 'どうし' else name
    stats = general_strength(canonical)
    hp = general_max_hp(canonical)
    if stats is None or hp is None:
        return None
    max_hp, combat, _bonus, egg, _thought = stats
    if max_hp != hp:
        return None  # 二つの静的HP表が食い違う名前は比較しない
    eggless = egg == '－'
    return (0 if eggless else 1, max_hp * combat,
            1 if (canonical in GENERAL_HORSES) else 0, max_hp, combat, canonical)


def weakest_general(names):
    """候補一覧から最も弱い将軍を選ぶ。未知名が1つでもあれば確定しない。

    返り値は (name, evidence)。name が None のときは、未知名や空の一覧を
    evidence['unresolved'] に残し、既定カーソルを最弱とみなさない。
    """
    evidence = {'basis': 'eggless,hp_x_combat,not_mounted,max_hp,combat,name',
                'candidates': [], 'unresolved': []}
    if (not isinstance(names, (list, tuple)) or not names
            or len(set(names)) != len(names)):
        evidence['unresolved'] = ['empty_or_duplicate_list']
        return None, evidence
    ranked = []
    for name in names:
        key = general_weakness(name) if isinstance(name, str) else None
        if key is None:
            evidence['unresolved'].append(name)
            continue
        ranked.append((key, name))
    evidence['candidates'] = [{'name': name, 'key': list(key)} for key, name in ranked]
    if evidence['unresolved'] or len(ranked) != len(names):
        return None, evidence
    ranked.sort()
    return ranked[0][1], evidence


def strong_general(enemy: str | None, ally: str | None):
    """「強い将軍」判定。返り値は (verdict, evidence)。

    主判定は戦闘と最大HP (gcgx shogun.html)。敵が戦闘を3以上、または最大HPを20
    以上上回る、あるいは戦闘・HPの両方で味方を上回れば強い。逆に味方が両方で
    上回れば弱い。

    どちらが優勢か割れた・同値のときは、owner の指名した補助値を
    補正 → エッグ種別 → 思考 の順に見て決める。

    verdict は bool または None。None はどちらかが表に無く判定不能 (後期ボス等)。
    積極利用の根拠にはせず、evidence['rule'] == 'unknown' を記録する。
    """
    e = general_strength(enemy)
    a = general_strength(ally)
    evidence = {'rule': 'unknown', 'enemy': _strength_dict(enemy, e),
                'ally': _strength_dict(ally, a)}
    if e is None or a is None:
        return None, evidence
    e_hp, e_combat, e_bonus, e_egg, e_thought = e
    a_hp, a_combat, a_bonus, a_egg, a_thought = a
    if (e_combat - a_combat >= STRONG_GENERAL_COMBAT_GAP
            or e_hp - a_hp >= STRONG_GENERAL_HP_GAP
            or (e_combat > a_combat and e_hp > a_hp)):
        rule = ('combat' if e_combat - a_combat >= STRONG_GENERAL_COMBAT_GAP
                else 'hp' if e_hp - a_hp >= STRONG_GENERAL_HP_GAP else 'dominant')
        evidence['rule'] = rule
        return True, evidence
    if (a_combat - e_combat >= STRONG_GENERAL_COMBAT_GAP
            or a_hp - e_hp >= STRONG_GENERAL_HP_GAP
            or (e_combat < a_combat and e_hp < a_hp)):
        evidence['rule'] = 'weaker'
        return False, evidence
    # 主判定が割れた: owner の補助値を順に見る。
    if _bonus_value(e_bonus) != _bonus_value(a_bonus):
        evidence['rule'] = 'bonus'
        return _bonus_value(e_bonus) > _bonus_value(a_bonus), evidence
    if (e_egg != '－') != (a_egg != '－'):
        evidence['rule'] = 'egg'
        return e_egg != '－', evidence
    evidence['rule'] = 'thought'
    return e_thought >= a_thought, evidence


def _bonus_value(raw: str) -> int:
    """半熟レベル補正。季節付き ('春-1') も符号だけを取り出す。"""
    digits = ''.join(ch for ch in raw if ch.isdigit())
    if not digits:
        return 0
    return -int(digits) if '-' in raw else int(digits)


def _strength_dict(name: str | None, row) -> dict | None:
    if row is None:
        return {'name': name}
    hp, combat, bonus, egg, thought = row
    return {'name': name, 'hp': hp, 'combat': combat, 'bonus': bonus,
            'egg': egg, 'thought': thought}
