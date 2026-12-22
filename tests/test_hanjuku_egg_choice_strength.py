"""選べるエッグ（エラベル）の三択で強い召喚獣を選ぶ。

owner 2026-11-26: 三択は「強いモンスター」を選ぶ。
owner 2026-12-11: 5能力の合計（ほぼHP）では しろまどうし などの無力な召喚獣を
選んでしまう。戦うすべのある召喚獣を先にし、その中は HP×攻撃力×技威力 で比べる。
"""
from copy import deepcopy

import pytest

from docich import hanjuku_policy as policy
from docich import hanjuku_reference as reference
from docich.hanjuku_screen import egg_choice_names, parse
from test_hanjuku_chart_bot import egg_choice_frame


def test_the_total_is_the_sum_of_the_five_stats():
    hp, atk, df, hit, spd = reference.EGG_MONSTER_STATS['コロボックル']
    assert reference.egg_monster_total('コロボックル') == hp + atk + df + hit + spd
    assert reference.egg_monster_total('未知のモンスター') is None


def test_the_owner_priority_order_is_canonical_and_complete():
    assert len(reference.EGG_CHOICE_PRIORITY) == len(set(reference.EGG_CHOICE_PRIORITY)) == 78
    assert [name for name in reference.EGG_CHOICE_PRIORITY
            if reference.egg_monster_key(name) != name] == []
    # 所有者表記ゆれの解釈を固定する。
    for index, name in ((5, 'ピスクピグプレム'), (9, 'ルキュフェル'),
                        (22, 'シカルドラゴン'), (25, 'あ た し ♥'),
                        (40, 'てつじん８ごう'), (65, 'メイジュース')):
        assert reference.EGG_CHOICE_PRIORITY[index] == name


def test_the_owner_priority_outranks_the_computed_damage_score():
    # バールはカバドラゴンより計算スコアが高いが、owner順ではカバドラゴンが先。
    assert reference.egg_monster_strength('バール') > reference.egg_monster_strength('カバドラゴン')
    assert reference.strongest_egg_candidate(['バール', 'カバドラゴン']) == 'カバドラゴン'
    # にんげんライダーはデビルウーマンより計算スコアが低いが、owner順では先。
    assert reference.egg_monster_strength('デビルウーマン') > reference.egg_monster_strength('にんげんライダー')
    assert reference.strongest_egg_candidate(['デビルウーマン', 'にんげんライダー']) == 'にんげんライダー'


def test_owner_priority_uses_the_same_screen_spelling_aliases_as_the_picker():
    assert (reference.egg_choice_priority('フリージボーイ')
            == reference.egg_choice_priority('フリージーボーイ'))
    assert (reference.egg_choice_priority('タマゴキャリー')
            == reference.egg_choice_priority('たまごキャリー'))
    names = ['フリージボーイ', 'コロコロムシ', 'タマゴキャリー']
    assert reference.strongest_egg_candidate(names) == 'タマゴキャリー'


def test_unlisted_candidates_fall_back_to_strength_regardless_of_row_order():
    # おめでとり 1000 x (攻撃1 x ミカンをおす 1x16) = 16000。あたためる (自爆)
    # は数えない。owner順に無い候補だけのときだけ、この強さ順へ落ちる。
    names = ['マミー', 'おめでとり', 'ウゴカザル']
    assert all(reference.egg_choice_priority(name) is None for name in names)
    assert reference.strongest_egg_candidate(names) == 'おめでとり'
    assert reference.strongest_egg_candidate(list(reversed(names))) == 'おめでとり'


def test_unknown_names_never_beat_a_known_candidate():
    assert reference.strongest_egg_candidate(['未知A', 'コロボックル', '未知B']) == 'コロボックル'


def test_all_unknown_candidates_keep_the_old_behaviour():
    assert reference.strongest_egg_candidate(['未知A', '未知B']) is None
    assert reference.strongest_egg_candidate([]) is None


def test_the_evidence_table_covers_the_whole_published_roster():
    # 出典の表は 124 体 (2026-11-26 取得)。欠落を検出できるよう件数も固定する。
    assert len(reference.EGG_MONSTER_STATS) == 124
    assert reference.EGG_MONSTER_STATS['エッグマン'] == (1, 1, 1, 1, 4)


def test_every_summon_in_the_skill_table_has_stats_and_attack_data():
    # The four spelling differences between gcgx and wikiwiki must not leave a
    # selectable monster unranked.
    missing = [name for name in reference.MONSTER_SKILLS
               if reference.egg_monster_stats(name) is None
               or reference.egg_monster_power(name) is None]
    assert missing == []
    assert reference.egg_monster_stats('あ た し ♥') == reference.EGG_MONSTER_STATS['あ　た　し　☆']
    assert reference.egg_monster_stats('スプリミョーネ') == reference.EGG_MONSTER_STATS['スプリミリョーネ']


def test_a_powerless_summon_loses_to_any_fighter_even_with_more_hp():
    # しろまどうし HP 786 (ケアル / ソーリー) against エッグスライム HP 15.
    assert reference.strongest_egg_candidate(['しろまどうし', 'エッグスライム']) == 'エッグスライム'
    assert reference.strongest_egg_candidate(['しろまどうし', 'ニンフ', 'ゾンビ']) == 'ニンフ'


def test_all_unlisted_powerless_candidates_still_pick_one():
    # しろまどうし 786 x 8 = 6288 > ウゴカザル 960。owner順に載るゾンビは
    # 明示順があるため、この計算 fallback の対象にしない。
    names = ['ウゴカザル', 'しろまどうし', 'あけまつ']
    assert all(reference.egg_choice_priority(name) is None for name in names)
    assert reference.strongest_egg_candidate(names) == 'しろまどうし'


def test_live_g1635_triple_keeps_its_pick_and_ranks_by_damage():
    # g1635 2026-12-11 step 27074: ぞうさんだいおう 835 x 15 x (パオーのはな 15x2) = 375750.
    names = ['ぞうさんだいおう', 'フロストベビー', 'しろまどうし']
    assert reference.strongest_egg_candidate(names) == 'ぞうさんだいおう'
    assert reference.egg_choice_scores(names) == [
        ['ぞうさんだいおう', 1, 375750], ['フロストベビー', 1, 132990], ['しろまどうし', 0, 6288]]


def test_damage_outranks_raw_hp_among_unlisted_fighters():
    # Old 5-stat total: ちきゅうちゃん 10028 > てんりゅう 1250. Even so the
    # fallback damage score is 149985 vs 547200.
    names = ['ちきゅうちゃん', 'てんりゅう']
    assert all(reference.egg_choice_priority(name) is None for name in names)
    assert reference.egg_monster_total('ちきゅうちゃん') > reference.egg_monster_total('てんりゅう')
    assert reference.strongest_egg_candidate(names) == 'てんりゅう'


def test_effect_only_fighters_are_not_powerless():
    # wikiwiki 攻撃データ: 威力0の行でも 即死・自爆・HP半減 は戦える。
    for name in ('ちきゅうちゃん', 'クーモン', 'ダークエルフ', 'マミー', 'とうめいにんげん',
                 'ランプキン', 'くちびるナイト', 'バリゾーゴン', 'フリージーボーイ', 'バルーンフィンチ'):
        assert name not in reference.EGG_POWERLESS_MONSTERS
        assert reference.egg_monster_strength(name)[0] == 1
    assert reference.strongest_egg_candidate(['しろまどうし', 'ダークエルフ']) == 'ダークエルフ'


def test_the_powerless_set_has_no_damage_instant_death_or_self_destruct():
    assert reference.EGG_POWERLESS_MONSTERS == frozenset({
        'しろまどうし', 'ゾンビ', 'ウゴカザル', 'あけまつ', 'エッグマン', 'しんエッグマン'})
    for name in reference.EGG_POWERLESS_MONSTERS:
        for skill, vs_monster, vs_general, _hits, _is_all, self_damage in (
                reference.MONSTER_ATTACK_DATA[name].values()):
            assert (vs_monster, vs_general, self_damage) == (0, 0, False)
            assert skill not in reference.MONSTER_INSTANT_DEATH_SKILLS


def test_on_screen_spellings_resolve_to_the_table_names():
    assert reference.egg_monster_key('てつじん8ごう') == 'てつじん８ごう'
    assert reference.egg_monster_key('フリージボーイ') == 'フリージーボーイ'
    assert reference.egg_monster_key('タマゴキャリー') == 'たまごキャリー'
    assert reference.egg_monster_key('てつじん9ごう') is None
    assert reference.egg_monster_key('ハズレ') is None
    # The half-width digit used to leave てつじん8ごう unranked.
    assert reference.egg_monster_strength('てつじん8ごう') == reference.egg_monster_strength('てつじん８ごう')


@pytest.mark.parametrize('names', [
    ('フリージボーイ', 'ゲーラス', 'ガーコイル'),
    ('ゲーラス', 'タマゴキャリー', 'ガーコイル'),
])
def test_a_battle_panel_spelling_no_longer_hides_the_whole_picker(names):
    screen = parse(egg_choice_frame(names, cursor=0))
    assert screen.kind == 'egg_choice_menu'
    assert egg_choice_names(screen) == list(names)


@pytest.mark.parametrize('blocked_by', ['battle', 'egg_rows'])
def test_background_panels_do_not_hide_the_exact_picker_rows(blocked_by):
    from types import SimpleNamespace
    from docich.hanjuku_font import TextLine

    def line(y, word):
        return TextLine(y, tuple((176 + i * 8, ch) for i, ch in enumerate(word)))

    names = ('ぼーぼーどり', 'ゲーラス', 'ガーコイル')
    screen = SimpleNamespace(
        menu_rows=[line(y, word) for y, word in zip((176, 192, 208), names)],
        battle=object() if blocked_by == 'battle' else None,
        egg_rows=[object()] if blocked_by == 'egg_rows' else [])
    assert egg_choice_names(screen) == list(names)


def test_the_picker_chooses_the_strongest_visible_monster(monkeypatch):
    from types import SimpleNamespace
    from docich.hanjuku.flows import battle_menus as menus
    from docich.hanjuku.os_layer import screen as screen_mod

    events = []
    monkeypatch.setattr(screen_mod, 'egg_choice_names',
                        lambda screen: ['マミー', 'おめでとり', 'ウゴカザル'])
    monkeypatch.setattr(menus, '_screen_egg_empty', lambda *a, **kw: False)
    monkeypatch.setattr(menus, '_summon_scene', lambda mem: None)
    monkeypatch.setattr(menus, '_battle_menu_to', lambda screen, name: 'here')
    monkeypatch.setattr(menus, '_menu_move_batch', lambda screen, name, move: move)
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: events.append((event, kw)))
    # この卵は通常エッグ（スロットではない）として扱う
    monkeypatch.setattr(menus.egg_memory, 'egg_type', lambda mem, actor: 'カラフルエッグ')

    screen = SimpleNamespace(kind='egg_choice_menu', menu_cursor=176, menu_rows=[],
                             egg_rows=[], text='')
    mem = {'battle': {'ally': 'ヘルメス'}}
    actions = menus.egg_choice_step(screen, mem)

    assert actions == [menus.pad('a')]
    selects = [kw for name, kw in events if name == 'egg_choice_select']
    assert [kw['observed_metric'].get('choice') for kw in selects] == ['おめでとり']
    assert selects[0]['observed_metric']['scores'] == [
        ['マミー', 1, 497], ['おめでとり', 1, 16000], ['ウゴカザル', 0, 960]]


def test_the_picker_moves_off_a_powerless_row_under_the_knight():
    # The knight sits on しろまどうし (HP 786, row 1). ニンフ (HP 100) is the
    # next row down and is the only fighter.
    screen = parse(egg_choice_frame(('ゾンビ', 'しろまどうし', 'ニンフ'), cursor=1))
    mem = {}
    assert policy.egg_choice_step(screen, mem) == [policy.pad('down')]
    assert 'egg_choice_select' not in [r['decision'] for r in mem.get('_records', [])]


def test_a_stale_pumpkin_egg_type_still_chooses_like_elabel():
    # owner 2026-12-11: ランプータンなどのカボチャエッグは戦闘後に選べるエッグへ
    # 変わることがある。記憶が古い「カボチャエッグ」のままでもスロット扱いせず、
    # 三択を選ぶ (ぼーぼーどり 106848 > ゲーラス 66000 > ガーコイル 59241)。
    mem = {'battle': {'ally': 'ランプータン'}, 'egg_types': {'ランプータン': 'カボチャエッグ'}}
    screen = parse(egg_choice_frame(('ぼーぼーどり', 'ゲーラス', 'ガーコイル'), cursor=2))
    assert policy.egg_choice_step(screen, deepcopy(mem)) == [
        policy.pad('up'), {'type': 'wait', 'ms': 60}, policy.pad('up')]
    at_top = deepcopy(mem)
    assert policy.egg_choice_step(parse(egg_choice_frame(cursor=0)), at_top) == [policy.pad('a')]
    assert at_top['egg_choice']['mode'] == 'elabel'
    select = next(r for r in at_top['_records'] if r['decision'] == 'egg_choice_select')
    assert select['observed_metric']['choice'] == 'ぼーぼーどり'


def test_the_picker_records_the_measured_battle_step_not_the_next_active_order():
    # docich#6703 (g1635 ch12 26-11): the boss wave had already activated the
    # next attack order, so egg_choice_select inherited that active step even
    # though the visible summon belonged to the entered boss sortie. The audit
    # then rejected the real egg use as foreign-step evidence.
    mem = {'plan': {'active': 'A:5f77e647:M5932b4'},
           'battle': {'ally': 'フリオニール', 'step': 'A:5f77e647:Ma78a82'}}
    screen = parse(egg_choice_frame(cursor=0))
    assert policy.egg_choice_step(screen, mem) == [policy.pad('a')]
    select = next(r for r in mem['_records'] if r['decision'] == 'egg_choice_select')
    assert select['chart_step'] == 'A:5f77e647:Ma78a82'


def rising_frame(names, top):
    from test_hanjuku_chart_bot import Canvas
    c = Canvas()
    for i, name in enumerate(names):
        if top + 16 * i <= 216:
            c.text(176, top + 16 * i, name)
    return c.frame()


@pytest.mark.parametrize('names,top', [
    (('アレス', 'シカルドラゴン', 'ハデス'), 200),    # g1754 2026-12-22 18:30:39
    (('アレス', 'シカルドラゴン', 'ハデス'), 184), (('アレス', 'シカルドラゴン', 'ハデス'), 216)])
def test_the_rising_box_never_takes_its_top_row(names, top):
    from docich.hanjuku_bot import decide
    state = {'policy': {'chapter': 12, 'battle': {
        'ally': 'フリオニール', 'enemy': 'ローズマリー', 'ally_hp': 67, 'enemy_hp': 98}}}
    actions, state = decide(rising_frame(names, top), state)
    assert state['screen_kind'] == 'egg_choice_menu' and actions == []
    actions, state = decide(egg_choice_frame(names, cursor=0), state)
    assert actions[0]['buttons'] == ['down']           # ハデス leads the owner's order


def test_a_box_that_never_settles_is_not_held_forever():
    screen, mem = parse(rising_frame(('アレス', 'シカルドラゴン'), 200)), {}
    looks = [policy.egg_choice_step(screen, mem) for _ in range(7)]
    assert looks == [[]] * 6 + [[policy.pad('a')]]


def test_a_name_drawn_with_gaps_does_not_hide_the_picker():
    from types import SimpleNamespace
    from docich.hanjuku_font import TextLine

    def line(y, cells):
        return TextLine(y, tuple(cells))
    rows = [line(176, [(176 + 8 * i, ch) for i, ch in enumerate('ゾンビ')]),
            line(192, [(176 + 16 * i, ch) for i, ch in enumerate('あたし♥')]),
            line(208, [(176 + 8 * i, ch) for i, ch in enumerate('ニンフ')])]
    assert egg_choice_names(SimpleNamespace(menu_rows=rows)) == ['ゾンビ', 'あ た し ♥', 'ニンフ']
