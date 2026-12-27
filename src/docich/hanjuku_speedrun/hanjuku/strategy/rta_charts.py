"""The speedrun chart as situation rules (see docs/features/hanjuku-speedrun-chart.md).

Every rule reads the current situation, so there is no list position to fall
off: rules are matched again for every plan, all matches apply top to bottom,
and whatever no rule decides stays with the mechanical planner. Rule ids are
recorded with each decision; the chart grows where no rule matched.

``when`` (all conditions must hold; an unread value never satisfies one):
  captured / not_captured / lost   castles, all of them
  any_lost                         True / False
  all_normal                       True / False: every castle but the boss's is ours
  boss_open                        True / False: the boss castle can be entered (it stays
                                   open when a side castle falls later)
  stock / stock_short              the card store holds all / not all of these
  shopped                          True / False: a month's visit ended in this chapter
  marching_max                     sorties still on the road
  generals_min / generals_max      generals known to be ours
  gold_min / gold_max              the last gold read
``send``: sorties wanted now, best first. One that cannot start (general away,
  castle not ours, target taken or already being marched at) is skipped.
  ``general`` '*' is the strongest known non-hero general at the source;
  ``source`` '*' is the nearest of our castles that has one to send.
  ``relay`` moves everybody spare on, not one army at a time.
``set``: switches for the rest of the bot (the first match wins), see PARAMS.
"""

PARAMS = {
    # Do not open menus to check on troops while a march is still due: the
    # X menu stops the field clock (measured 2026-12-23, +30 s for 30 s).
    'hold_checks': bool,
    # ... nor rearrange garrisons while a march is due.
    'hold_moves': bool,
    # Sorties toward the boss that may be on the road at once.
    'boss_marches': int,
    # No other move than one to those castles: a lost castle does not close the boss.
    'gate_moves': bool,
    # Generals who stay beside the hero: his defeat ends the game.
    'home_keep': int,
    # ... and beside him while the boss wave leaves (two when not set).
    'wave_hero_guards': int,
    # Castles attacked one at a time, in this order.
    'focus': tuple,
    # The hero does not move to the chapter's hub.
    'hero_home': bool,
    # ... until this many others stand there (owner 2026-12-25).
    'hero_follows': int,
    # Armies under way to one castle at the same time (2 from chapter 5 on).
    'armies': int,
    # The castles a boss march arrives from; nobody marches on the boss from another.
    'boss_gates': tuple,
    # Leave lost side castles alone: beating the boss ends the chapter.
    'boss_only': bool,
    # Generals who hold their castle instead of attacking a side castle.
    'stay': tuple,
    # Mechanical side sorties carry no cards: the held ones are for the boss.
    'bare': bool,
    # What a month's visit does, instead of the mechanical money plan:
    # ``cards`` in buying order, then soldiers up to ``soldiers``. Only cash the
    # next kit does not need goes on, to worn eggs and then to more generals
    # (``economy.plan_rta_spare``); nothing is built.
    'month': dict,
    # Read every general again after the month / look for damaged eggs.
    'month_scan': bool,
    'house_scan': bool,
    # Only the chart's own sorties attack: the mechanical planner may still
    # move armies between our castles, but never starts an attack itself.
    'chart_only': bool,
    # Recruit at the month visit while fewer than this many generals serve:
    # FULL_ARMY(4) is sized for the opening chapters; a ten-castle chapter
    # starves on two-per-source sorties long before the roster hits four.
    'full_army': int,
}

# クイーン and her six soldiers are a pool of 130; the soldiers absorb first.
# クースカン halves it and ゼンマイン takes 50, which left her at HP 1-2 and she
# used her egg at once. With ブラッキー first all eight runs from four seeds ended
# in 31 s without an egg (real ROM, 2026-12-23); as the second card it did not,
# and a single clash instead of it is only sometimes enough.
KIT_1 = ('クースカン', 'ゼンマイン')
KIT_2 = ('クースカン', 'イッテツーン', 'ノリウツール')
# にせヒーロー (90 HP, six soldiers) dies before his egg only when クースカン opens and
# ゼンマイン or ノリウツール ends it; 50 other kits left him 42 HP or more and he used
# his egg (real ROM, ゼウス 85 HP, 2026-12-26). クースカン is not sold in chapter 2.
# Of the kits without it, ダイチスイム and two ノリウツール took the most: 48 HP.
BOSS_CARDS_2 = ('クースカン', ('イッテツーン', 'グリンボー', 'ラピニアール'), ('ゼンマイン', 'ノリウツール'))
WEAK_KIT_2 = ('ダイチスイム', 'ノリウツール', 'ノリウツール')
# Without the kit the first army always meets ヒュドラ (396 HP; 5 of 18 won), but
# it never comes back and クイーン's lost HP stays: the next army won 17 of 18.
BOSS_CARDS_1 = (('ブラッキー', 'イッテツーン'), 'クースカン', 'ゼンマイン')
BOSS_SEND_1 = tuple({'general': '*', 'source': source, 'target': 'けっかい', 'cards': BOSS_CARDS_1}
                    for source in ('スペンソニア', 'ゴーメン', 'カストーラ', '*'))
BOSS_SEND_2 = (
    {'general': 'ゼウス', 'source': '*', 'target': 'ボス', 'cards': KIT_2},
    {'general': 'ヴィーナス', 'source': '*', 'target': 'ボス', 'cards': KIT_2},
    {'general': '*', 'source': '*', 'target': 'ボス', 'cards': KIT_2},
)

# Who holds each castle at first: the same in every seed (2026-12-23). Only the
# chart's documentation reads this (tools/hanjuku_local/chart_doc.py).
DEFENDERS = {
    1: {'キカンドン': 'ミント', 'ナキューメラ': 'コリアンダー', 'ジョンリギ': 'ラズベリー',
        'カストーラ': 'カシュー', 'ゴーメン': 'クミンかガルバンゾー', 'スペンソニア': '毎回変わる',
        'けっかい': 'クイーン'},
    2: {'フーリック': 'ミュスカデ', 'ハドリバーグ': 'ポワソン', 'スペランザ': 'デーメーテール',
        'ドミノーラ': 'エピィ', 'ウラノポリス': 'ヘパイストス（先にヘラの場合あり）',
        'グロン': 'セミヨン', 'アウスパジア': 'ユイートル', 'ボス': 'にせヒーロー'},
    3: {'グリン': 'ポセイドン', 'コラダイン': 'ペコリーノ', 'イーピヨル': 'ミルフィーユ',
        'ドンダム': '毎回変わる', 'メガパタ': 'ヘスティアかキール', 'パタゴーヌ': 'ジェラート',
        'アバロン': 'レモン', 'リグア': 'ライム', 'ボス': 'プリンス'},
    # First fight at each castle in three seeds (2026-12-24); the rest varied.
    4: {'ビクトリア': 'ブカティーニ', 'ミヒラギアン': 'ナストリーニ', 'アルカ': 'フェデリーニ',
        'ネクスドリア': 'カペリーニ（変わることがある）', 'フヌイヌム': '毎回変わる',
        'マラコビア': 'フェットチーネ'},
    5: {'オトラント': 'グレナデン', 'ヒュペルボレア': 'マンゴスチン',
        'テラビル': 'マスカット（変わることがある）', 'カルーン': '毎回変わる',
        'アイアイエー': '毎回変わる', 'ボッサール': '毎回変わる', 'バスカビル': '毎回変わる',
        'プトレマイス': '毎回変わる', 'クロチェット': 'マンゴスチン（変わることがある）',
        'ジュメルズ': 'ドリアン（変わることがある）'},
    # First attack at each castle in five trials from three seeds (2026-12-24).
    6: {'アルブラーカ': 'バタール', 'ダーラント': 'ブリオッシュ（変わることがある）',
        'イカリア': 'バゲット（変わることがある）', 'カバルッサ': 'セミヨン（変わることがある）',
        'アブダレ': 'ベーグル（変わることがある）', 'バビラリー': '毎回変わる', 'セレーネ': '毎回変わる',
        'オケアナ': '毎回変わる', 'ユージア': '毎回変わる', 'トウトウ': '毎回変わる',
        'グルーポフ': '毎回変わる', 'ボス': 'ハードマン→ハードロボ'},
}


# Who holds each castle when the chapter opens (kasapg.com/hanjuku/story, given by the
# owner 2026-12-24; it agrees with every first fight on record). The random companions
# the page counts are left out. Read by ``rta_chart._egg_defender`` for a castle nobody
# has fought at yet; chapters 1-2 keep the measured fights of ``FIGHTS``.
FIRST_DEFENDERS = {
    1: {'ナキューメラ': ('コリアンダー',), 'キカンドン': ('ミント',), 'ジョンリギ': ('ラズベリー',), 'カストーラ': ('カシュー',),
        'スペンソニア': ('ガルバンゾー', 'タピオカ'), 'ゴーメン': ('クミン',)},
    2: {'ハドリバーグ': ('ポワソン',), 'フーリック': ('ミュスカデ',), 'グロン': ('セミヨン',), 'ドミノーラ': ('エピィ',),
        'ウラノポリス': ('ヘパイストス',), 'スペランザ': ('デーメーテール', 'ピオーネ'), 'アウスパジア': ('ユイートル', 'ヘラ')},
    3: {'グリン': ('ポセイドン',), 'コラダイン': ('ペコリーノ',), 'イーピヨル': ('ミルフィーユ',), 'ドンダム': ('アポロン',),
        'メガパタ': ('ヘスティア', 'キール'), 'パタゴーヌ': ('ジェラート',), 'アバロン': ('レモン',), 'リグア': ('ライム',)},
    4: {'マラコビア': ('フェットチーネ',), 'フヌイヌム': ('バーミセリ',), 'ネクスドリア': ('カペリーニ',), 'ビクトリア': ('ブカティーニ',),
        'ミヒラギアン': ('ナストリーニ',), 'アルカ': ('ラビオリ', 'フェデリーニ')},
    5: {'オトラント': ('グレナデン',), 'クロチェット': ('ランプータン',), 'ジュメルズ': ('ドリアン',), 'テラビル': ('マスカット',),
        'ヒュペルボレア': ('マンゴスチン',), 'バスカビル': ('カシス',), 'プトレマイス': ('チキータ',)},
    6: {'アルブラーカ': ('バタール',), 'イカリア': ('バゲット',), 'バビラリー': ('マフィン',), 'ダーラント': ('ブリオッシュ',), 'セレーネ': ('バトウラ',),
        'アブダレ': ('ベーグル',), 'トウトウ': ('ブレッツェル',)},
    7: {'ベンゴディ': ('ショコラ',), 'レオナール': ('ブラマンジェ',), 'ロキュータ': ('シフォン',), 'リデンブロック': ('ブラウニー',),
        'マンシー': ('シュゼット',), 'プルートー': ('ミモザ',), 'フィロメラ': ('プラリネ',)},
    8: {'おかざき': ('シュガー',), 'しらかわ': ('グリッシーニ',), 'おだわら': ('ギー',), 'いちじょうだに': ('コンポート',), 'しまばら': ('バラクーダ',),
        'まつやま': ('マサラ',), 'ひめじ': ('キャロット',)},
    9: {'ハヤク': ('エストラゴン',), 'タオ': ('マーマレード',), 'ナッテ': ('ジキタリス',), 'シマウ': ('オレガノ',), 'カラ': ('サフラン',),
        'イソ': ('ローズマリー',), 'イデ！': ('アニス',)},
    10: {'マカリア': ('リディア',), 'ファルゲ': ('エッジ',), 'コッカーニュ': ('カイン',), 'カルカル': ('ガーラント',), 'カロナック': ('レオンハルト',),
        'ケントルム': ('マスカット',), 'ジュアム': ('グレイ',)},
    11: {'ゴンダル': ('ブリー',), 'マランマ': ('サムソー',), 'タタール': ('ハバティー',), 'クラボニア': ('リゴット',), 'トリフェ': ('マリボー',),
        'アエンタール': ('ラクレット',), 'ネペンテ': ('エダム',)},
    12: {'ワフェルダ': ('マルガリータ',), 'ブラックランド': ('ジン',), 'アファニア': ('マラスキーノ',), 'ヘリオポリス': ('アクアビット',),
        'ファンゴル': ('ラ ターシュ',), 'ディランダ': ('バランタイン',), 'バラタリア': ('カミュ',)},
}


# How each fight is won: ``cards`` in order (a tuple is "whichever is carried"),
# 'drop_egg' for the lightest carried card that must drop this enemy's egg, or
# () for melee alone. '*' needs at least the enemy's HP x combat on our side.
# ``style`` is the melee itself. 'idle' presses nothing: the armies bump into
# each other until it is over and the result does not depend on input timing
# (every offset won without an egg, 10-14 s). A broken-up mash made the same
# enemies use their eggs. 'mash' never lets go; only the boss fight uses it,
# where the card chain does the damage.  Anything melee-only is 'idle': the
# production mash runs about 30% slower than local (owner, 2026-12-23), and a
# mash with gaps loses fights the force says it should win (docich#7773).
# The generals a chapter's rules are written around. When one of them is gone
# the whole chart steps aside (``rta_chart.stood_down``).
CORE = {2: ('ヴィーナス', 'ゼウス')}

FIGHTS = {
    1: (
        {'enemy': 'クイーン', 'cards': BOSS_CARDS_1, 'style': 'mash',
         'note': 'ブラッキーを最初に使い、間を空けずにクースカン→ゼンマイン。卵を使う前に倒す'},
        # Measured on four seeds each: 10 s, no egg, no HP lost.
        {'enemy': 'カシュー', 'cards': (), 'style': 'idle', 'note': '白兵だけで卵を使わせずに倒せる'},
        {'enemy': 'クミン', 'cards': (), 'style': 'idle', 'note': '白兵だけで卵を使わせずに倒せる'},
        # docich#7773: ココットの連打勝ちは本番の遅い入力では成立しなかった。
        # 卵を持たないので、力の上回る将（主人公・ゼウス級）の白兵だけで倒す。
        # 力の劣る側なら entry は通常フローへ返し、無謀な連打をしない。
        {'enemy': 'ラズベリー', 'cards': (), 'style': 'idle', 'note': '卵を持たない。強い将なら白兵だけで倒せる'},
        {'enemy': '*', 'cards': 'drop_egg', 'style': 'idle',
         'note': '最大HPの合計から必ず卵が落ちる札だけを先に使い、白兵で倒す'},
    ),
    2: (
        # Played whatever became of the chapter's plan.
        {'enemy': 'にせヒーロー', 'cards': BOSS_CARDS_2, 'style': 'mash', 'boss_kit': (BOSS_CARDS_2, WEAK_KIT_2),
         'note': 'クースカンから始めて切り札3枚を続けて使い、卵を使う前に倒す'},

        {'enemy': 'エピィ', 'cards': (('グリンボー', 'イッテツーン'), 'イッテツーン'), 'style': 'mash',
         'note': 'グリンボーとイッテツーンで卵を落として削り、連打で白兵'},
        {'enemy': 'ヘパイストス', 'cards': ('イッテツーン',), 'style': 'idle',
         'note': 'イッテツーンで卵を落とし、白兵で倒す'},
        {'enemy': 'ヘラ', 'cards': ('フットバース',), 'style': 'mash',
         'note': 'フットバースで兵士を減らしてから連打で白兵'},
        {'enemy': 'セミヨン', 'cards': ('イッテツーン',), 'style': 'idle',
         'note': 'イッテツーンで卵を落として白兵'},
        {'enemy': 'ミュスカデ', 'cards': (), 'style': 'idle', 'note': '白兵だけで倒せる'},
        {'enemy': 'ポワソン', 'cards': (), 'style': 'idle', 'note': '白兵だけで倒せる'},
        {'enemy': 'デーメーテール', 'cards': ('イッテツーン', 'ブラッキー'), 'style': 'mash',
         'note': 'イッテツーンとブラッキーで削ってから連打で白兵'},
        {'enemy': 'ユイートル', 'cards': ('グリンボー',), 'style': 'mash',
         'note': 'グリンボーで削ってから連打で白兵'},
        {'enemy': 'ピオーネ', 'cards': ('イッテツーン',), 'style': 'mash',
         'note': '開幕イッテツーンで卵を落とし、連打で白兵'},
        {'enemy': 'キャンディー', 'cards': (('ミックミー', 'グリンボー'), 'イッテツーン'),
         'style': 'mash', 'note': 'ミックミー（無ければグリンボー）とイッテツーンで先に倒す'},
        {'enemy': '*', 'cards': (('グリンボー', 'イッテツーン'), 'イッテツーン'), 'style': 'mash',
         'note': 'グリンボーとイッテツーンで先に削り、連打で白兵'},
    ),
}

RULES = {
    1: (
        {'id': '1-boss-wait', 'when': {'boss_open': True, 'shopped': False, 'stock_short': KIT_1},
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 0, 'boss_only': True}},
        {'id': '1-boss', 'when': {'boss_open': True}, 'send': BOSS_SEND_1,
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 2, 'boss_only': True}},
        {'id': '1-open', 'when': {'not_captured': ('ゴーメン', 'カストーラ', 'スペンソニア')},
         'send': (
             {'general': 'どうし', 'source': 'アルマムーン', 'target': 'ジョンリギ', 'cards': ()},
             {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'キカンドン', 'cards': ()},
             {'general': 'ヴィーナス', 'source': 'アルマムーン', 'target': 'ナキューメラ', 'cards': ()},
         )},
        {'id': '1-advance', 'when': {'any_lost': False, 'boss_open': False},
         'send': (
             {'general': '*', 'source': 'ナキューメラ', 'target': 'カストーラ',
              'cards': ('フットバース',)},
             # ゼウス drops either defender's egg with it (sums mod 16: 0 and 3).
             {'general': '*', 'source': 'キカンドン', 'target': 'ゴーメン',
              'cards': ('イッテツーン',)},
             # ココット (HP 24) lost here in every trial, so a strong one follows.
             {'general': '*', 'source': 'カストーラ', 'target': 'スペンソニア', 'cards': ()},
             {'general': 'ゼウス', 'source': 'ゴーメン', 'target': 'スペンソニア',
              'cards': ('イッテツーン',)},
         ),
         'set': {'stay': ('ココット',)}},
        {'id': '1-rest', 'when': {'any_lost': True, 'boss_open': False},
         'send': tuple({'general': '*', 'source': '*', 'target': target, 'cards': ()}
                       for target in ('ジョンリギ', 'キカンドン', 'ナキューメラ',
                                      'スペンソニア', 'ゴーメン', 'カストーラ'))},
        {'id': '1-hands-off', 'when': {},
         'set': {'hold_checks': True, 'bare': True, 'month_scan': False, 'house_scan': False,
                 'month': {'cards': (('ブラッキー', 2), ('クースカン', 1), ('ゼンマイン', 1),
                                     ('クースカン', 3), ('ゼンマイン', 2), ('イッテツーン', 24)),
                           'soldiers': 45}}},
    ),
    2: (
        {'id': '2-boss-wait', 'when': {'boss_open': True, 'shopped': False, 'stock_short': KIT_2},
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 0, 'boss_only': True}},
        {'id': '2-boss', 'when': {'boss_open': True}, 'send': BOSS_SEND_2,
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 1, 'boss_only': True}},
        *(
            {'id': f'2-retake-{number}', 'when': {'lost': (castle,), 'boss_open': False},
             'send': (
                 {'general': 'ヴィーナス', 'source': '*', 'target': castle,
                  'cards': ('グリンボー', 'フットバース', 'イッテツーン')},
             )}
            for number, castle in enumerate(('フーリック', 'ハドリバーグ', 'ドミノーラ', 'スペランザ',
                                             'ウラノポリス', 'グロン', 'アウスパジア'), 1)
        ),
        {'id': '2-open', 'when': {'not_captured': ('フーリック',), 'boss_open': False},
         'send': (
             {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'フーリック',
              'cards': ('イッテツーン',)},
         )},
        {'id': '2-east', 'when': {'boss_open': False},
         'send': (
             {'general': 'ヴィーナス', 'source': '*', 'target': 'ハドリバーグ',
              'cards': ('イッテツーン',)},
             {'general': 'ヴィーナス', 'source': '*', 'target': 'グロン',
              'cards': ('イッテツーン', 'イッテツーン')},
             {'general': 'ヴィーナス', 'source': '*', 'target': 'スペランザ',
              'cards': ('イッテツーン', 'イッテツーン', 'ブラッキー')},
         )},
        {'id': '2-west', 'when': {'shopped': True, 'boss_open': False},
         'send': (
             {'general': 'ゼウス', 'source': '*', 'target': 'ウラノポリス',
              'cards': ('グリンボー', 'ミックミー', 'イッテツーン')},
             {'general': 'ゼウス', 'source': '*', 'target': 'アウスパジア',
              'cards': ('グリンボー', 'ミックミー', 'イッテツーン')},
         )},
        {'id': '2-domino', 'when': {'captured': ('フーリック', 'ハドリバーグ', 'スペランザ', 'グロン',
                                                 'ウラノポリス', 'アウスパジア'),
                                    'not_captured': ('ドミノーラ',), 'boss_open': False},
         'send': (
             {'general': 'ココット', 'source': '*', 'target': 'ドミノーラ',
              'cards': ('グリンボー', 'イッテツーン', 'イッテツーン')},
         )},
        {'id': '2-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True, 'bare': True, 'chart_only': True,
                 'month_scan': False, 'house_scan': False,
                 'month': {'cards': (('ノリウツール', 1), ('グリンボー', 11), ('ミックミー', 2)),
                           'soldiers': 60}}},
    ),
    3: (
        {'id': '3-boss-wait', 'when': {'boss_open': True, 'stock_short': ('クースカン', 'クースカン', 'ゼンマイン')},
         'set': {'boss_marches': 0, 'boss_only': True}},
        {'id': '3-boss', 'when': {'boss_open': True},
         'send': (
             {'general': 'どうし', 'source': 'パタゴーヌ', 'target': 'ボス',
              'cards': ('クースカン', 'クースカン', 'ゼンマイン')},
         ),
         'set': {'boss_marches': 1, 'boss_only': True, 'hold_moves': True}},
        {'id': '3-retake-1', 'when': {'lost': ('コラダイン',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'コラダイン', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-2', 'when': {'lost': ('グリン',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'グリン', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-3', 'when': {'lost': ('イーピヨル',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'イーピヨル', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-4', 'when': {'lost': ('パタゴーヌ',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'パタゴーヌ', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-5', 'when': {'lost': ('ドンダム',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ドンダム', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-6', 'when': {'lost': ('メガパタ',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'メガパタ', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-7', 'when': {'lost': ('アバロン',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'アバロン', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-retake-8', 'when': {'lost': ('リグア',), 'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'リグア', 'cards': ('グリンボー', 'イッテツーン')},
         )},
        {'id': '3-open', 'when': {'boss_open': False},
         'send': (
             {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'グリン', 'cards': ()},
             {'general': 'ココット', 'source': 'アルマムーン', 'target': 'メガパタ',
              'cards': ('グリンボー', 'グリンボー', 'ミックミー')},
             {'general': 'ヴィーナス', 'source': 'アルマムーン', 'target': 'コラダイン',
              'cards': ('イッテツーン', 'グリンボー', 'グリンボー')},
         )},
        {'id': '3-hero-pata', 'when': {'captured': ('コラダイン',), 'not_captured': ('パタゴーヌ',),
                                       'boss_open': False},
         'send': (
             {'general': 'どうし', 'source': 'アルマムーン', 'target': 'パタゴーヌ',
              'cards': ('イッテツーン', 'グリンボー', 'グリンボー')},
         )},
        {'id': '3-venus-ipi', 'when': {'captured': ('コラダイン',), 'not_captured': ('イーピヨル',),
                                       'boss_open': False},
         'send': (
             {'general': 'ヴィーナス', 'source': 'コラダイン', 'target': 'イーピヨル',
              'cards': ('イッテツーン', 'グリンボー', 'ミックミー')},
         )},
        {'id': '3-coco-ava', 'when': {'captured': ('メガパタ',), 'not_captured': ('アバロン',),
                                      'boss_open': False},
         'send': (
             {'general': 'ココット', 'source': 'メガパタ', 'target': 'アバロン',
              'cards': ('イッテツーン', 'グリンボー', 'グリンボー')},
         )},
        {'id': '3-venus-don', 'when': {'captured': ('イーピヨル',), 'not_captured': ('ドンダム',),
                                       'boss_open': False},
         'send': (
             {'general': 'ヴィーナス', 'source': 'イーピヨル', 'target': 'ドンダム',
              'cards': ('イッテツーン', 'グリンボー', 'ミックミー')},
         )},
        {'id': '3-zeus-rigua', 'when': {'captured': ('グリン',), 'not_captured': ('リグア',),
                                        'boss_open': False},
         'send': (
             {'general': 'ゼウス', 'source': 'グリン', 'target': 'リグア',
              'cards': ('イッテツーン', 'グリンボー', 'グリンボー')},
         )},
        {'id': '3-guard', 'when': {'boss_open': False},
         'send': (
             {'general': '*', 'source': 'アルマムーン', 'target': 'コラダイン', 'purpose': 'move', 'guard': True, 'cards': ()},
             {'general': '*', 'source': 'アルマムーン', 'target': 'グリン', 'purpose': 'move', 'guard': True, 'cards': ()},
             {'general': '*', 'source': 'コラダイン', 'target': 'イーピヨル', 'purpose': 'move', 'guard': True, 'cards': ()},
             {'general': '*', 'source': 'イーピヨル', 'target': 'ドンダム', 'purpose': 'move', 'guard': True, 'cards': ()},
             {'general': '*', 'source': 'アルマムーン', 'target': 'メガパタ', 'purpose': 'move', 'guard': True, 'cards': ()},
             {'general': '*', 'source': 'アルマムーン', 'target': 'パタゴーヌ', 'purpose': 'move', 'guard': True, 'cards': ()},
         )},
        {'id': '3-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True, 'bare': True,
                 'stay': ('ゼウス', 'ヴィーナス', 'ココット', 'どうし'),
                 'month_scan': False, 'house_scan': False}},
    ),
    4: (
        # 第4話: アルマムーンからボス（四季王x4）へは直接行けず、ハブの
        # ビクトリア/マラコビアを先に取る（owner 2026-12-16）。主人公の攻撃
        # 出撃はこの章では禁止（HERO_ATTACK_ALLOWED_CHAPTERS）なので、
        # 名前指定はせず garrison 確認済みの最強将（'*'）に任せる。
        {'id': '4-open', 'when': {'boss_open': False},
         'send': (
             {'general': '*', 'source': 'アルマムーン', 'target': 'ビクトリア',
              'cards': ('エンジェリン', 'マグネガキン', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'ミヒラギアン',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'アルカ',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'ネクスドリア',
              'cards': ('エンジェリン', 'マグネガキン', 'ファバード')},
         )},
        {'id': '4-mara', 'when': {'captured': ('ビクトリア',), 'not_captured': ('マラコビア',),
                                  'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'マラコビア',
              'cards': ('エンジェリン', 'マグネガキン', 'ファバード')},
         )},
        {'id': '4-funu', 'when': {'captured': ('アルカ',), 'not_captured': ('フヌイヌム',),
                                  'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'フヌイヌム',
              'cards': ('ファバード', 'マグネガキン', 'マグネガキン')},
         )},
        *(
            {'id': f'4-retake-{number}', 'when': {'lost': (castle,)},
             'send': (
                 {'general': '*', 'source': '*', 'target': castle,
                  'cards': ('エンジェリン', 'マグネガキン', 'ファバード')},
             )}
            for number, castle in enumerate(('ビクトリア', 'マラコビア', 'ミヒラギアン', 'アルカ',
                                             'フヌイヌム', 'ネクスドリア'), 1)
        ),
        {'id': '4-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True,
                 'month_scan': False, 'house_scan': False}},
    ),
    5: (
        # 第5話: measured_orders(5)。ホームのアルマムーンから4城へ同時出撃し、
        # 取れた城から順に奥へ伸ばす一本道構成。ボスは完熟大魔城の1体だけで、
        # 全通常城制圧後に開く。主人公の攻撃出撃は禁止章なので '*' に任せる。
        {'id': '5-boss-wait', 'when': {'boss_open': True, 'shopped': False,
                                      'stock_short': ('マグネガキン', 'マグネガキン', 'ファバード')},
         'set': {'boss_marches': 0, 'boss_only': True}},
        {'id': '5-boss', 'when': {'boss_open': True},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ボス',
              'cards': ('マグネガキン', 'マグネガキン', 'ファバード')},
         ),
         'set': {'boss_marches': 1, 'boss_only': True}},
        {'id': '5-open', 'when': {'boss_open': False},
         'send': (
             {'general': '*', 'source': 'アルマムーン', 'target': 'テラビル',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'ヒュペルボレア',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'オトラント',
              'cards': ('ファバード',)},
             {'general': '*', 'source': 'アルマムーン', 'target': 'カルーン',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-k2', 'when': {'captured': ('ヒュペルボレア',), 'not_captured': ('ボッサール',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ボッサール',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-z2', 'when': {'captured': ('オトラント',), 'not_captured': ('クロチェット',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'クロチェット',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-c2', 'when': {'captured': ('テラビル',), 'not_captured': ('アイアイエー',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'アイアイエー',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-a2', 'when': {'captured': ('カルーン',), 'not_captured': ('ジュメルズ',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ジュメルズ',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-c3', 'when': {'captured': ('アイアイエー',), 'not_captured': ('バスカビル',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'バスカビル',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '5-c4', 'when': {'captured': ('バスカビル',), 'not_captured': ('プトレマイス',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'プトレマイス',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        *(
            {'id': f'5-retake-{number}', 'when': {'lost': (castle,), 'boss_open': False},
             'send': (
                 {'general': '*', 'source': '*', 'target': castle,
                  'cards': ('ブラッキー', 'クースカン', 'ファバード')},
             )}
            for number, castle in enumerate(('テラビル', 'ヒュペルボレア', 'オトラント', 'カルーン',
                                             'ボッサール', 'クロチェット', 'アイアイエー', 'ジュメルズ',
                                             'バスカビル', 'プトレマイス'), 1)
        ),
        {'id': '5-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True,
                 'month_scan': False, 'house_scan': False}},
    ),
    6: (
        # 第6話: measured_orders(6)。準備の章でボスはハードマン→ハードロボの
        # 2段。トウトウは計測オーダーにないが全通常城制圧には必要なので、
        # 最深部のアブダレが取れてから最後に足す。主人公攻撃は禁止章。
        {'id': '6-boss-wait', 'when': {'boss_open': True, 'shopped': False,
                                      'stock_short': ('エンジェリン', 'マグネガキン',
                                                      'マグネガキン')},
         'set': {'boss_marches': 0, 'boss_only': True}},
        {'id': '6-boss', 'when': {'boss_open': True},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ボス',
              'cards': ('エンジェリン', 'マグネガキン', 'マグネガキン')},
         ),
         # Everybody at the hero's castle marches on the boss from there; none
         # of them waits for another march (g1906 2026-12-28).
         'set': {'boss_marches': 8, 'boss_only': True, 'wave_hero_guards': 0}},
        {'id': '6-open', 'when': {'boss_open': False},
         'send': (
             {'general': '*', 'source': 'アルマムーン', 'target': 'アルブラーカ',
              'cards': ('ファバード',)},
             {'general': '*', 'source': 'アルマムーン', 'target': 'ダーラント',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'バビラリー',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
             {'general': '*', 'source': 'アルマムーン', 'target': 'カバルッサ',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
         )},
        {'id': '6-k2', 'when': {'captured': ('ダーラント',), 'not_captured': ('セレーネ',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'セレーネ',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '6-z2', 'when': {'captured': ('アルブラーカ',), 'not_captured': ('イカリア',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'イカリア',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '6-c2', 'when': {'captured': ('バビラリー',), 'not_captured': ('グルーポフ',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'グルーポフ',
              'cards': ('グリンボー', 'グリンボー', 'ファバード')},
         )},
        {'id': '6-a2', 'when': {'captured': ('カバルッサ',), 'not_captured': ('オケアナ',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'オケアナ',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '6-k3', 'when': {'captured': ('セレーネ',), 'not_captured': ('ユージア',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'ユージア',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '6-a3', 'when': {'captured': ('オケアナ',), 'not_captured': ('アブダレ',),
                                'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'アブダレ',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        {'id': '6-toutou', 'when': {'captured': ('アブダレ',), 'not_captured': ('トウトウ',),
                                    'boss_open': False},
         'send': (
             {'general': '*', 'source': '*', 'target': 'トウトウ',
              'cards': ('ブラッキー', 'クースカン', 'ファバード')},
         )},
        *(
            {'id': f'6-retake-{number}', 'when': {'lost': (castle,), 'boss_open': False},
             'send': (
                 {'general': '*', 'source': '*', 'target': castle,
                  'cards': ('ブラッキー', 'クースカン', 'ファバード')},
             )}
            for number, castle in enumerate(('アルブラーカ', 'ダーラント', 'バビラリー',
                                             'カバルッサ', 'セレーネ', 'イカリア', 'グルーポフ',
                                             'オケアナ', 'ユージア', 'アブダレ', 'トウトウ'), 1)
        ),
        {'id': '6-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True,
                 'month_scan': False, 'house_scan': False}},
    ),
}


KIT = ('ブラッキー', 'クースカン', 'ファバード')


def _road(number, home, boss_kit, first, then, boss_from='*', gate_moves=False, keep=0):
    """A castle-by-castle chapter: boss first, then the opening, then each next castle.

    ``first`` leaves home at once; ``then`` maps the castle just taken to the
    next one. Lost castles are retaken only until the boss castle appears.
    """
    def send(target, source='*', cards=KIT):
        return {'general': '*', 'source': source, 'target': target, 'cards': cards}
    castles = (*first, *(target for _taken, target in then))
    return (
        {'id': f'{number}-boss-wait', 'when': {'boss_open': True, 'shopped': False,
                                               'stock_short': boss_kit},
         'set': {'boss_marches': 0, 'boss_only': True}},
        {'id': f'{number}-boss', 'when': {'boss_open': True},
         'send': (send('ボス', boss_from, cards=boss_kit),),
         'set': {'boss_marches': 1, 'boss_only': True, 'bare': True,
                 **({'gate_moves': True} if gate_moves else {})}},
        {'id': f'{number}-open', 'when': {'boss_open': False},
         'send': tuple(send(target, home) for target in first)},
        *({'id': f'{number}-next-{n}', 'when': {'captured': (taken,), 'not_captured': (target,),
                                                'boss_open': False},
           'send': (send(target),)}
          for n, (taken, target) in enumerate(then, 1)),
        *({'id': f'{number}-retake-{n}', 'when': {'lost': (castle,), 'boss_open': False},
           'send': (send(castle),)}
          for n, castle in enumerate(castles, 1)),
        {'id': f'{number}-hands-off', 'when': {},
         'set': {'hold_checks': True, 'hold_moves': True,
                 'month_scan': False, 'house_scan': False,
                 **({'home_keep': keep} if keep else {})}},
    )


RULES.update({
    # 第7話: ランパイア（HP426）。退却するとHPが200戻るので、部隊を続けて送る。
    7: _road(7, 'アルマムーン', ('マグネガキン', 'マグネガキン', 'ファバード'),
             ('ベンゴディ', 'レオナール'),
             (('ベンゴディ', 'フィロメラ'), ('レオナール', 'ロキュータ'), ('ロキュータ', 'リデンブロック'),
              ('フィロメラ', 'マンシー'), ('リデンブロック', 'プルートー'), ('プルートー', 'ハシオクラム'))),
    8: _road(8, 'あるまむーん', ('ハリケーン', 'ハリケーン', 'ハリケーン'),
             ('ながはま', 'しらかわ', 'おかざき', 'いちじょうだに'),
             (('しらかわ', 'えど'), ('ながはま', 'おだわら'), ('いちじょうだに', 'しまばら'),
              ('えど', 'まつやま'), ('おだわら', 'ひめじ'))),
})

# 第9話: 一本道。イデ！を落とすとボス（せいめいたい、HP500）が右上に現れる。
# 他の城から出すと途中の自城で止まるので、ボスへはイデ！からだけ出す。
RULES[9] = _road(9, 'アルマムーン', ('クースカン', 'クースカン', 'クースカン'), ('ハヤク',),
                 (('ハヤク', 'タオ'), ('タオ', 'サヌト'), ('サヌト', 'オシロガ'), ('オシロガ', 'ドンドン'),
                  ('ドンドン', 'オオキク'), ('オオキク', 'ナッテ'), ('ナッテ', 'シマウ'), ('シマウ', 'カラ'),
                  ('カラ', 'イソ'), ('イソ', 'イデ！')), boss_from='イデ！', gate_moves=True)


# Where a boss march starts decides whether it arrives (153 trials, 2026-12-24;
# arrived / sent). Chapter 5: カルーン 58/61 in 208 observations, home 11/47.
# Chapter 6: オケアナ 9/9 in 279, セレーネ 13/13, トウトウ 6/6, home 66/155,
# ユージア 0/23, ダーラント 0/15, バビラリー 0/13. Chapter 8: おだわら 6/8,
# まつやま 3/3, いちじょうだに 0/4. The rest stood still on the way and came
# back into the books 2200 observations later. (gates, then the way to them)
# The home figure of chapter 6 is older than v2263: the aim was the edge where
# marches camp at the door, and nobody sent a camper in from there. Home is 429
# chart units from the boss with no castle of ours between; by カバルッサ and
# オケアナ it is 791, in three marches (owner 2026-12-28, g1906: アルファルファ left
# home about 06:50 and was still on his way to オケアナ at 07:18).
BOSS_GATES = {
    5: (('カルーン', 'ジュメルズ', 'テラビル', 'バスカビル'),
        (('アルマムーン', 'カルーン'), ('オトラント', 'カルーン'), ('クロチェット', 'ジュメルズ'),
         ('ヒュペルボレア', 'ジュメルズ'), ('ボッサール', 'ジュメルズ'), ('アイアイエー', 'ジュメルズ'),
         ('プトレマイス', 'バスカビル'))),
    6: (('アルマムーン', 'オケアナ', 'セレーネ', 'トウトウ'),
        (('カバルッサ', 'オケアナ'), ('ダーラント', 'セレーネ'),
         ('ユージア', 'セレーネ'), ('イカリア', 'アルマムーン'), ('バビラリー', 'セレーネ'),
         ('アブダレ', 'トウトウ'), ('アルブラーカ', 'アルマムーン'), ('グルーポフ', 'バビラリー'))),
    # One road: a march stops at the next castle of ours. Three armies left イデ！
    # and seven generals stayed at シマウ to the end of a trial (2026-12-24).
    9: (('イデ！',),
        (('イソ', 'イデ！'), ('カラ', 'イソ'), ('シマウ', 'カラ'), ('ナッテ', 'シマウ'), ('オオキク', 'ナッテ'),
         ('ドンドン', 'オオキク'), ('オシロガ', 'ドンドン'), ('サヌト', 'オシロガ'), ('タオ', 'サヌト'),
         ('ハヤク', 'タオ'), ('アルマムーン', 'ハヤク'))),
    8: (('おだわら', 'おかざき', 'まつやま'),
        (('あるまむーん', 'おかざき'), ('いちじょうだに', 'おかざき'), ('えど', 'まつやま'),
         ('しらかわ', 'おだわら'), ('ながはま', 'おだわら'), ('ひめじ', 'おだわら'),
         ('しまばら', 'いちじょうだに'))),
}

# The boss of chapter 6 stood open for 800 observations before the first army
# left for it (seed 1): the walk to the gates starts while the last castles
# fall. Same seeds 2026-12-24: 5585/5293/5546 s against 5781/6107/6502. Chapter 5
# had no such gap and gained nothing.
STAGE_LEFT = {6: 2, 8: 2}

def _with_gates(number, gates, relays):
    rows = [{**rule, 'set': {**rule['set'], 'boss_gates': gates}} if rule['id'] == f'{number}-boss' else rule
            for rule in RULES[number]]
    relay = {'id': f'{number}-relay', 'when': {'boss_open': True},
             'send': tuple({'general': '*', 'source': source, 'target': target, 'purpose': 'move',
                            'relay': True, 'cards': ()} for source, target in relays)}
    if number not in STAGE_LEFT:
        return (*rows[:-1], relay, rows[-1])
    stage = {**relay, 'id': f'{number}-stage', 'when': {'boss_open': False, 'castles_left_max': STAGE_LEFT[number]},
             'set': {'boss_gates': gates}}
    return (*rows[:-1], relay, stage, rows[-1])


RULES.update({number: _with_gates(number, *row) for number, row in BOSS_GATES.items()})

# Home is always a gate of chapter 6, so "every gate lost" never frees the other
# castles: with the next castle of their way lost they walk to another gate.
RULES[6] = (*RULES[6][:-1],
            *({'id': f'6-relay-without-{n}', 'when': {'boss_open': True, 'not_captured': (gone,)},
               'send': tuple({'general': '*', 'source': source, 'target': target, 'purpose': 'move',
                              'relay': True, 'cards': ()} for source, target in ways)}
              for n, (gone, ways) in enumerate((
                  ('オケアナ', (('カバルッサ', 'アルマムーン'),)),
                  ('セレーネ', (('ダーラント', 'アルマムーン'), ('バビラリー', 'アルマムーン'), ('ユージア', 'ダーラント'))),
                  ('トウトウ', (('アブダレ', 'セレーネ'),))), 1)),
            RULES[6][-1])

# Chapter 8, two seeds 2026-12-24: 8279/6540 s with three armies to a castle and
# the gates above, 7938/9682 with two armies, 6629/12285 with neither.
RULES[8] = tuple({**rule, 'set': {**rule['set'], 'armies': 3}} if rule['id'] == '8-hands-off' else rule
                 for rule in RULES[8])

# 第10話: ジュアムはケントルムかカロナックからだけ攻められる。ボスへは本城からだけ。
# Sending all four home generals at once left the hero alone, and he lost (2026-12-24).
RULES[10] = _road(10, 'アルマムーン', ('エンジェリン', 'マグネガキン', 'ファバード'),
                  ('マカリア', 'ピランドリア', 'トルストリア', 'ファルゲ'),
                  (('マカリア', 'コッカーニュ'), ('ピランドリア', 'カルカル'), ('トルストリア', 'カロナック'),
                   ('ファルゲ', 'ケントルム'), ('ケントルム', 'ジュアム')), boss_from='アルマムーン', keep=2)
# With only ジュアム left its two neighbours held one general each, who may not
# leave, while three spare ones waited at home for the marches of castles already
# taken (g1841 11:49-11:54 2026-12-25). One army walks up each of the two roads.
RULES[10] = (*RULES[10][:-1],
             {'id': '10-supply', 'when': {'boss_open': False, 'castles_left_max': 1, 'not_captured': ('ジュアム',)},
              'send': tuple({'general': '*', 'source': source, 'target': target, 'purpose': 'move', 'cards': ()}
                            for source, target in (('ファルゲ', 'ケントルム'), ('トルストリア', 'カロナック'),
                                                   ('アルマムーン', 'ファルゲ'), ('アルマムーン', 'トルストリア')))},
             RULES[10][-1])
# The boss is reached from アルマムーン only, and seven spare generals stood in
# four castles: one gathering move left, and the rest waited for every march to
# end (g1841 12:28-12:48 2026-12-25).
RULES[10] = _with_gates(10, ('アルマムーン',), (
    ('ファルゲ', 'アルマムーン'), ('ピランドリア', 'アルマムーン'), ('マカリア', 'アルマムーン'),
    ('トルストリア', 'ピランドリア'), ('ケントルム', 'ファルゲ'), ('コッカーニュ', 'マカリア'),
    ('カロナック', 'トルストリア'), ('カルカル', 'トルストリア'), ('ジュアム', 'ケントルム')))

# 第11話: 敵城は最初から3人ずつ。奥の4城へはタタールからしか行けない。
# It was held by one man at a time - 40 sorties and twelve lost defences in 14000
# observations while seven generals waited at home for the hero's move there. So
# everybody spare walks to タタール, and the hero follows once three stand there
# (recruits join his castle; owner 2026-12-25) - nobody waits for him. Three castles attacked at
# once got one general each, who beat two or three and fell (no new castle in 7000
# observations), so the back half falls one castle at a time.
RULES[11] = _road(11, 'アルマムーン', ('エンジェリン', 'マグネガキン', 'ファバード'),
                  ('チリベット', 'ゴンダル', 'タプロベイン'),
                  (('タプロベイン', 'タタール'), ('チリベット', 'マランマ'), ('ゴンダル', 'ジャンセニア'),
                   ('タタール', 'クラボニア'), ('クラボニア', 'アエンタール'), ('アエンタール', 'トリフェ'),
                   ('トリフェ', 'ネペンテ')), keep=2)
RULES[11] = (*RULES[11][:-1],
             {'id': '11-supply', 'when': {'captured': ('タタール',), 'boss_open': False},
              'send': tuple({'general': '*', 'source': source, 'target': 'タタール', 'purpose': 'move',
                             'relay': True, 'cards': ()}
                            for source in ('アルマムーン', 'タプロベイン', 'チリベット', 'ゴンダル', 'マランマ',
                                           'ジャンセニア')),
              'set': {'boss_gates': ('タタール',), 'focus': ('クラボニア', 'アエンタール', 'トリフェ', 'ネペンテ')}},
             {**RULES[11][-1], 'set': {**RULES[11][-1]['set'], 'armies': 5, 'hero_home': True,
                                                     'hero_follows': 3}})

# 第12話: 手前の城から始め、攻め落とした城の隣へ順に進む。
# ボスは既存のハブ集結（ヘリオポリス）に任せる。
RULES[12] = tuple(rule for rule in _road(
    12, 'アルマムーン', (), ('ワフェルダ', 'ブラックランド'),
    (('ワフェルダ', 'アファニア'), ('ブラックランド', 'ヘリオポリス'), ('ワフェルダ', 'バラタリア'),
     ('ブラックランド', 'ラグナグ'), ('アファニア', 'ユーフォニア'), ('ラグナグ', 'アトランテ'),
     ('ヘリオポリス', 'ディランダ'), ('アファニア', 'ファンゴル')), keep=2)
    if not rule['id'].startswith('12-boss'))
