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
    # Leave lost side castles alone: beating the boss ends the chapter.
    'boss_only': bool,
    # Generals who hold their castle instead of attacking a side castle.
    'stay': tuple,
    # Mechanical side sorties carry no cards: the held ones are for the boss.
    'bare': bool,
    # What a month's visit does, instead of the mechanical money plan:
    # ``cards`` in buying order, then soldiers up to ``soldiers``. Nothing
    # else (egg recovery, hiring, building) is opened.
    'month': dict,
    # Read every general again after the month / look for damaged eggs.
    'month_scan': bool,
    'house_scan': bool,
}

# クイーン and her six soldiers are a pool of 130; the soldiers absorb first.
# クースカン halves it and ゼンマイン takes 50, which left her at HP 1-2 and she
# used her egg at once. With ブラッキー first all eight runs from four seeds ended
# in 31 s without an egg (real ROM, 2026-12-23); as the second card it did not,
# and a single clash instead of it is only sometimes enough.
KIT_1 = ('クースカン', 'ゼンマイン')
# Without the kit the first army always meets ヒュドラ (396 HP; 5 of 18 won), but
# it never comes back and クイーン's lost HP stays: the next army won 17 of 18.
BOSS_CARDS_1 = (('ブラッキー', 'イッテツーン'), 'クースカン', 'ゼンマイン')
BOSS_SEND_1 = tuple({'general': '*', 'source': source, 'target': 'けっかい', 'cards': BOSS_CARDS_1}
                    for source in ('スペンソニア', 'ゴーメン', 'カストーラ', '*'))

# Who holds each castle at first: the same in every seed (2026-12-23). Only the
# chart's documentation reads this (tools/hanjuku_local/chart_doc.py).
DEFENDERS = {
    1: {'キカンドン': 'ミント', 'ナキューメラ': 'コリアンダー', 'ジョンリギ': 'ラズベリー',
        'カストーラ': 'カシュー', 'ゴーメン': 'クミンかガルバンゾー', 'スペンソニア': '毎回変わる',
        'けっかい': 'クイーン'},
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
}

RULES = {
    1: (
        {'id': '1-boss-wait', 'when': {'boss_open': True, 'shopped': False, 'stock_short': KIT_1},
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 0, 'boss_only': True}},
        {'id': '1-boss', 'when': {'boss_open': True}, 'send': BOSS_SEND_1,
         'set': {'hold_checks': True, 'hold_moves': True, 'boss_marches': 2, 'boss_only': True}},
        {'id': '1-open', 'when': {'not_captured': ('ゴーメン', 'カストーラ', 'スペンソニア')},
         'send': (
             {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'キカンドン', 'cards': ()},
             {'general': 'ヴィーナス', 'source': 'アルマムーン', 'target': 'ナキューメラ', 'cards': ()},
             {'general': 'ココット', 'source': 'アルマムーン', 'target': 'ジョンリギ', 'cards': ()},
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
                 'month': {'cards': (('ブラッキー', 1), ('クースカン', 1), ('ゼンマイン', 1),
                                     ('クースカン', 2), ('ゼンマイン', 2)), 'soldiers': 60}}},
    ),
}
