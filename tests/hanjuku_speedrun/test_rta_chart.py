"""The speedrun chart: situation rules, their data and the switches they set."""
import copy
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import month as month_flow
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from docich.hanjuku_speedrun.hanjuku.strategy import bargains, economy, orders, rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import KIT_1, KIT_2, PARAMS, RULES
from docich.hanjuku_speedrun.hanjuku_screen import parse
from .test_hanjuku_chart_bot import month_canvas

# Rules whose chart sends the hero himself (1話の開幕と3話の主人公担当).
HERO_RULES = {'1-open', '3-boss', '3-hero-pata'}

NORMAL_1 = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
BOSS_1 = next(c for c in chart.castles(1) if chart.is_boss_castle(c))


def memory(**extra):
    return {'chapter': 1, 'captured': [], 'lost': [], '_records': [], **extra}


def ids(mem):
    return [rule['id'] for rule in rta_chart.matched(mem)]


def flat(cards):
    return {c for card in cards for c in (card if isinstance(card, tuple) else (card,))}


# -- the data ---------------------------------------------------------------

@pytest.mark.parametrize('chapter', sorted(RULES))
def test_every_rule_names_things_that_exist(chapter):
    cells = chart.castles(chapter)
    seen = set()
    for rule in RULES[chapter]:
        assert rule['id'].startswith(f'{chapter}-') and rule['id'] not in seen
        seen.add(rule['id'])
        assert set(rule) <= {'id', 'when', 'send', 'set'}
        assert set(rule['when']) <= rta_chart.WHEN
        for key in ('captured', 'not_captured', 'lost'):
            assert set(rule['when'].get(key, ())) <= set(cells)
        for name, value in rule.get('set', {}).items():
            assert type(value) is PARAMS[name]
        for wish in rule.get('send', ()):
            # Chapter 9's boss has no fixed place; its cell is measured once it shows.
            assert wish['target'] in cells or (chapter == 9 and wish['target'] == chart.boss_castle(9))
            assert wish['source'] == '*' or wish['source'] in cells
            assert wish['general'] != chart.HERO or rule['id'] in HERO_RULES
            # バルムンク comes from events only; no merchant sells it.
            assert flat(wish['cards']) <= set(economy.KNOWN_PRICES) | (
                {'バルムンク'} if chart.is_boss_castle(wish['target']) else set())


# -- matching ---------------------------------------------------------------

def test_the_opening_rule_ends_once_a_front_castle_is_ours():
    assert '1-open' in ids(memory())
    assert '1-open' not in ids(memory(captured=['ゴーメン']))


def test_boss_rules_follow_the_kit_and_the_months_visit():
    mem = memory()
    assert not [i for i in ids(mem) if i.startswith('1-boss')]
    rta_chart.note_boss_open(mem)
    assert ids(mem)[0] == '1-boss-wait'
    mem['card_stock'] = {card: 1 for card in KIT_1}
    assert ids(mem)[0] == '1-boss'
    mem['card_stock'] = {}
    rta_chart.note_shopped(mem)
    assert ids(mem)[0] == '1-boss'          # shopped, still short: go anyway


def test_the_log_ends_the_month_and_the_march():
    mem = memory(rta_marches={'ゼウス': {'target': BOSS_1, 'due': 9}, 'ココット': {'target': BOSS_1, 'due': 9}})
    rta_chart.observe(mem, [{'decision': 'month_done', 'general': None},
                            {'decision': 'attack_observed', 'general': 'ゼウス'}])
    assert mem['rta_shopped'] == 1
    assert list(rta_chart.marches(mem)) == ['ココット']


def test_an_open_barrier_stays_open_when_a_side_castle_is_lost():
    mem = memory(captured=NORMAL_1[:-1], lost=NORMAL_1[-1:])
    rta_chart.note_boss_open(mem)
    assert rta_chart.situation(mem)['boss_open']
    mem['chapter'] = 2
    assert not rta_chart.situation(mem)['boss_open']


def test_the_boss_castle_stays_once_its_skull_was_on_the_map():
    normal = [c for c in chart.castles(5) if not chart.is_boss_castle(c) and c != chart.home_castle(5)]
    mem = {'chapter': 5, 'captured': list(normal), '_records': []}
    rta_chart.observe(mem, [])
    assert 'rta_boss_open' not in mem       # the ledger alone may be stale
    mem['boss_skull_seen'] = 5
    rta_chart.observe(mem, [])
    mem.update(captured=normal[1:], lost=normal[:1])
    now = [rule['id'] for rule in rta_chart.matched(mem)]
    assert rta_chart.situation(mem)['boss_open']
    assert '5-boss-wait' in now and not [i for i in now if i.startswith('5-retake')]


@pytest.mark.parametrize('marker', [
    {'boss_spawned': 10},
    {'boss_cell': {'chapter': 10, 'cell': [482, 381]}},
])
def test_the_spawned_late_chapter_boss_stays_open_for_the_chart(marker):
    normal = [c for c in chart.castles(10) if not chart.is_boss_castle(c) and c != chart.home_castle(10)]
    mem = memory(chapter=10, captured=normal[1:], lost=normal[:1], **marker)
    assert rta_chart.situation(mem)['boss_open']
    rta_chart.observe(mem, [])
    assert mem['rta_boss_open'] == 10
    now = ids(mem)
    assert any(i in now for i in ('10-boss-wait', '10-boss'))
    assert not [i for i in now if i.startswith('10-retake')]


def test_an_unread_value_never_satisfies_a_bound():
    now = rta_chart.situation(memory())
    assert not rta_chart.matches({'gold_max': 1000}, now)
    assert not rta_chart.matches({'generals_min': 0}, now)


def test_the_switch_turns_the_whole_chart_off(monkeypatch):
    monkeypatch.setenv(rta_chart.ENV, '0')
    assert not rta_chart.enabled() and ids(memory()) == []
    assert rta_chart.month_plan(memory(), '1-5', 200) is None
    candidates = {'attack_1': {'general': 'x'}}
    assert rta_chart.arrange(memory(), candidates, {}) is candidates


# -- the money plan ----------------------------------------------------------

@pytest.mark.parametrize('gold, cards, soldiers', [
    (214, [['ブラッキー', 2], ['クースカン', 3], ['ゼンマイン', 2], ['イッテツーン', 24]], 45),
    (100, [['ブラッキー', 2], ['クースカン', 2], ['ゼンマイン', 1], ['イッテツーン', 14]], 0),
    (30, [['ブラッキー', 2], ['クースカン', 1]], 0),
    (0, [], 0),
])
def test_the_month_buys_a_full_kit_before_a_spare_one(gold, cards, soldiers):
    shop = rta_chart.month_plan(memory(), '1-5', gold)
    assert (shop['items'], shop['soldiers']) == (cards, soldiers)
    assert shop['merchant_done'] is (not cards) and shop['recruit'] is None


FULL = {'garrison': {'アルマムーン': ['どうし', 'ゼウス', 'ヴィーナス', 'ココット']}}


def test_recovery_waits_for_the_kit_but_still_opens_with_the_remainder():
    # Two of four trials paid 150G for eggs and 50G for a recruit first and
    # met the boss with no card (2026-12-23). The kit stays first; a recovery
    # the remainder can pay still runs before the month closes.
    header = {'year': 1, 'month': 5, 'gold': 214}
    mem = memory(month='1-5', gold=214, soldiers_seen=5, egg_recheck=['ゼウス', 'ココット'], world=FULL)
    shop = economy._plan(mem, header)
    assert shop['rta'] and shop['recruit'] is None and shop['egg'] == 'check'
    before = dict(shop)
    economy._refresh_egg_priority(mem, shop, header)
    economy._prepare_recruit_egg_check(mem, shop, 214)
    economy._prioritise_recruit(mem, shop, 214)
    assert shop == before
    assert economy._plan(mem, header) is shop

    screen = parse(month_canvas(214, on='たまごのかいふく'))
    assert month_flow._month_extra(screen, mem, shop) is None
    assert not _flow(mem).get('month_sub')
    # Bought out: the list is empty, and nothing has marked the merchant done yet.
    shop.update(items=[], soldiers_done=True)
    mem['card_stock'] = {card: 24 for row in RULES[1] + RULES[2]
                         for card, _count in row.get('set', {}).get('month', {}).get('cards', ())}
    assert month_flow._month_extra(screen, mem, shop) == [month_flow.pad('a')]
    assert _flow(mem)['month_sub']['kind'] == 'egg'


def test_the_rta_month_prices_a_measured_depleted_egg_for_the_remainder():
    mem = memory(month='1-5', gold=852, soldiers_seen=5,
                 egg_uses={'どうし': 4, 'ココット': 4, 'ゼウス': 3, 'ヴィーナス': 3},
                 world=FULL)
    shop = economy._plan(mem, {'year': 1, 'month': 5, 'gold': 852})
    assert shop['egg'] == 'check' and shop['egg_cost'] == 100 and shop['reserve'] == 0
    assert mem['_records'][-1]['observed_metric']['egg_targets'] == ['ゼウス', 'ヴィーナス']


def test_a_short_army_hires_before_the_cards():
    # g1841 (2026-12-24): three generals left, 153G went to cards and soldiers.
    mem = memory(month='1-8', gold=153, world={
        'garrison': {'アルマムーン': ['どうし', 'ココット']},
        'sorties': {'A': {'general': 'ゼウス', 'status': 'en_route'}}})
    shop = economy._plan(mem, {'year': 1, 'month': 8, 'gold': 153})
    spent = sum(economy.KNOWN_PRICES[card] * n for card, n in shop['items']) + shop['soldiers']
    assert shop['recruit'] == 'check' and shop['items'] and spent <= 153 - economy.RECRUIT_COST
    assert not economy._stop_unneeded_recruit(mem, shop)
    assert not economy._stop_uneconomic_recruit(mem, shop)
    assert economy._recruit_egg_ready(mem, shop)
    assert economy._recruit_dialog_cash_ready(mem, shop, 153)[0] is True
    assert economy._recruit_dialog_cash_ready(mem, shop, 40)[0] is False


def test_a_general_lost_in_battle_does_not_count():
    world = {**FULL, 'general_location_unknown': ['ヴィーナス']}
    assert rta_chart.known_generals(memory(world=FULL)) == 4
    assert rta_chart.month_plan(memory(world=world), '1-5', 214)['recruit'] == 'check'
    assert rta_chart.month_plan(memory(world=world), '1-5', 59)['recruit'] is None


def test_the_month_does_not_buy_again_what_is_already_bought():
    # A purchase is booked as bought-unseen until the next inventory read; the
    # plan must count those copies or the next month buys ミックミー twice.
    mem = memory(chapter=2, card_stock={'グリンボー': 11, 'ノリウツール': 1},
                 card_bought_unseen={'ミックミー': 2})
    shop = rta_chart.month_plan(mem, '1-6', 200)
    assert shop['items'] == [] and shop['soldiers'] == 60


def test_the_chapter_two_boss_waits_for_the_month_and_uses_the_kit():
    mem = memory(chapter=2, captured=[c for c in chart.castles(2) if not chart.is_boss_castle(c)])
    rta_chart.note_boss_open(mem)
    assert ids(mem)[0] == '2-boss-wait'
    mem['card_stock'] = {card: 1 for card in KIT_2}
    assert ids(mem)[0] == '2-boss'


def test_the_hero_can_attack_only_in_the_early_chapters():
    from docich.hanjuku_speedrun import hanjuku_chart_adjust as adjust
    order = {'source': chart.home_castle(1), 'general': chart.HERO,
             'target': 'ジョンリギ', 'purpose': 'attack'}
    garrison = {chart.home_castle(1): [chart.HERO, 'ゼウス']}
    assert adjust.startable(order, {'chapter': 1, 'garrison': garrison}) is None
    assert adjust.startable(order, {'chapter': 2, 'garrison': garrison}) is None
    assert adjust.startable(order, {'chapter': 8, 'garrison': garrison}) == 'hero_not_dispatchable'


def test_chart_only_drops_mechanical_attacks_but_keeps_moves(monkeypatch):
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    mem = memory(chapter=2, captured=['フーリック'])
    mechanical = {
        'attack_1': {'general': 'ゼウス', 'source': 'フーリック', 'target': 'グロン', 'purpose': 'attack'},
        'move_1': {'general': 'チコリ', 'source': 'フーリック', 'target': 'アルマムーン', 'purpose': 'move'},
    }
    req = {'owned': ['フーリック'], 'garrison': {'フーリック': ['ヴィーナス', 'ゼウス']},
           'lost': [], 'chapter': 2}
    out = list(rta_chart.arrange(mem, mechanical, req).values())
    assert ('ヴィーナス', 'ハドリバーグ') in [(o['general'], o['target']) for o in out]
    assert not any(o['general'] == 'ゼウス' and o['purpose'] == 'attack' for o in out)
    assert any(o['general'] == 'チコリ' and o['purpose'] == 'move' for o in out)


def test_a_castle_missing_in_the_games_list_sends_nobody(monkeypatch):
    # Chapter 6 seed 3 (2026-12-24): one such send dropped the whole plan on
    # every pass, no sortie for 2000 observations.
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    mem = memory(chapter=2, captured=['フーリック'])
    req = {'owned': ['フーリック'], 'garrison': {'フーリック': ['ヴィーナス', 'ゼウス']},
           'lost': [], 'chapter': 2}
    assert any(o['source'] == 'フーリック' for o in rta_chart.arrange(mem, {}, req).values())
    mem['castle_unlisted_sources'] = {'フーリック': 900}
    assert not any(o['source'] == 'フーリック' for o in rta_chart.arrange(mem, {}, req).values())


def test_our_flag_on_a_later_map_read_puts_the_castle_back_in_use():
    # g1841 chapter 6 (2026-12-24): カバルッサ was ours again, its row back in
    # the list, and still barred: every plan was dropped for two months.
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    mem = memory(chapter=6)
    mem['castle_unlisted_sources'] = {'カバルッサ': 40829}

    def flag(kind, tick, chapter=6):
        mem['world_flags'] = {'カバルッサ': {'chapter': chapter, 'kind': kind, 'tick': tick}}
        return routes.source_unlisted(mem, 'カバルッサ')

    assert flag('own', 40800)
    assert flag('enemy', 41974)
    assert flag('own', 41974, chapter=5)
    assert not flag('own', 41974)


# -- marches -----------------------------------------------------------------

def test_checks_wait_for_an_army_on_the_road_and_the_wait_ends():
    mem = memory()
    probe = {'step': 's', 'purpose': 'move', 'source_probe': True}
    attack = {'step': 'a', 'purpose': 'attack'}
    assert not rta_chart.hands_off(mem, probe)
    rta_chart.note_departure(mem, 'ゼウス', chart.home_castle(1), 'キカンドン')
    assert rta_chart.hands_off(mem, probe)
    assert not rta_chart.hands_off(mem, attack)
    for _ in range(400):
        rta_chart.tick(mem)
    assert not rta_chart.marches(mem) and not rta_chart.hands_off(mem, probe)


# -- the sorties ---------------------------------------------------------------

def request(garrison, **extra):
    return {'owned': list(garrison), 'garrison': garrison, 'lost': [], 'chapter': 1, **extra}


def test_sends_come_first_and_drop_the_mechanical_copy(monkeypatch):
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    home = chart.home_castle(1)
    mechanical = {'attack_1': {'general': 'ゼウス', 'source': home, 'target': 'ナキューメラ', 'purpose': 'attack'},
                  'move_1': {'general': 'チコリ', 'source': home, 'target': 'ジョンリギ', 'purpose': 'move'}}
    out = list(rta_chart.arrange(
        memory(), mechanical, request({home: ['どうし', 'ゼウス', 'ヴィーナス', 'ココット', 'チコリ']})).values())
    assert [(o['general'], o['target']) for o in out] == [
        ('どうし', 'ジョンリギ'), ('ゼウス', 'キカンドン'), ('ヴィーナス', 'ナキューメラ'),
        ('チコリ', 'ジョンリギ')]
    assert any(o['general'] == chart.HERO for o in out)


def test_no_army_goes_to_the_boss_before_the_kit_is_bought(monkeypatch):
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    mem = memory(captured=NORMAL_1)
    rta_chart.note_boss_open(mem)
    boss = {'attack_1': {'general': 'ゼウス', 'source': 'ゴーメン', 'target': BOSS_1, 'purpose': 'attack'}}
    assert rta_chart.arrange(mem, boss, request({c: ['ゼウス'] for c in NORMAL_1})) == {}


def _wave(garrison, cards=()):
    boss = next(c for c in chart.castles(3) if chart.is_boss_castle(c))
    rows = [(g, c) for c, names in garrison.items() for g in names if g != chart.HERO]
    return {f'attack_{n}': {'general': g, 'source': c, 'target': boss, 'purpose': 'attack',
                            'cards': list(cards) if n == 0 else []} for n, (g, c) in enumerate(rows)}


def _chapter_three(count):
    normal = [c for c in chart.castles(3) if not chart.is_boss_castle(c)]
    mem = memory(chapter=3, captured=normal, month='3-1', country_general_count={'count': count})
    rta_chart.note_boss_open(mem)
    return mem


def test_a_large_army_attacks_the_boss_as_a_wave(monkeypatch):
    monkeypatch.setattr(rta_chart, 'hidden_army', lambda mem: None)
    # g1841 2026-12-24: 28 generals, 16 idle at home, no boss card in stock.
    monkeypatch.setattr(rta_chart, 'known_generals', lambda mem: mem['country_general_count']['count'])
    home = [chart.HERO, 'マカデミア', 'キャラウェイ', 'セルリアク', 'セミヨン', 'ヴィーナス']
    garrison = {'パタゴーヌ': ['ソーピニヨン'], chart.home_castle(3): home}
    out = list(rta_chart.arrange(_chapter_three(28), _wave(garrison, ['ミックミー']), request(garrison)).values())
    # The castle's only general and the two strongest beside the hero stay.
    assert [o['general'] for o in out] == ['マカデミア', 'キャラウェイ', 'セルリアク']
    assert [o['cards'] for o in out] == [['ミックミー'], [], []]
    # A planned small army still waits for the boss cards.
    assert rta_chart.arrange(_chapter_three(4), _wave(garrison), request(garrison)) == {}


def test_the_guards_attack_when_nobody_else_is_left(monkeypatch):
    monkeypatch.setattr(rta_chart, 'hidden_army', lambda mem: None)
    monkeypatch.setattr(rta_chart, 'known_generals', lambda mem: 9)
    garrison = {'パタゴーヌ': ['ソーピニヨン'], 'リグア': ['ゼウス']}
    out = rta_chart.arrange(_chapter_three(9), _wave(garrison), request(garrison))
    assert len(out) == 2
    # While the wave is still marching they stay (g1841 12:18, タルタル).
    mem = {**_chapter_three(9), 'tick': 100, 'world': {'sorties': {'x': {
        'target': chart.boss_castle(3), 'status': 'en_route', 'tick': 90, 'general': 'キール'}}}}
    assert rta_chart.arrange(mem, _wave(garrison), request(garrison)) == {}


def test_the_boss_kit_is_what_the_army_carries(monkeypatch):
    # The picker's own priority list replaced ブラッキー by a second ゼンマイン
    # and クイーン was left at HP 2 with her egg (2026-12-23).
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    kit = ['ブラッキー', *KIT_1]
    mem = memory(captured=NORMAL_1, card_stock={card: 2 for card in [*kit, 'イッテツーン']})
    rta_chart.note_boss_open(mem)
    side = {'attack_1': {'general': chart.HERO, 'source': 'ジョンリギ', 'target': 'キカンドン',
                         'purpose': 'move', 'cards': ['クースカン'], 'note': '暫定: 移動'}}
    out = list(rta_chart.arrange(mem, side, request({
        'スペンソニア': ['ヴィーナス'], 'ジョンリギ': ['ココット']})).values())
    assert (out[0]['general'], out[0]['target'], out[0]['cards']) == ('ヴィーナス', BOSS_1, kit)
    assert out[-1]['general'] == chart.HERO and out[-1]['cards'] == []
    assert all(rta_chart.fixed_kit(mem, order) for order in out)
    assert not rta_chart.fixed_kit(memory(chapter=5), side['attack_1'])


def test_the_spawned_boss_check_uses_the_measured_barrier():
    mem = memory()
    rta_chart.note_boss_open(mem)
    assert orders._spawned_boss_open(mem)


def test_a_card_bought_but_not_yet_read_is_carried():
    # g1841: a defence stopped the inventory read after the month, and the
    # first boss army left with ブラッキー alone while クースカン x3 was held.
    mem = memory(card_stock={'ブラッキー': 2}, card_bought_unseen={'クースカン': 3})
    assert rta_chart._kit(mem, ('ブラッキー', *KIT_1), 'ヴィーナス') == ['ブラッキー', 'クースカン']
    assert rta_chart._kit(mem, ('ブラッキー',) * 3, 'ヴィーナス') == ['ブラッキー'] * 2


def test_a_small_army_does_not_take_the_kit_money():
    header = {'year': 1, 'month': 5, 'gold': 117}
    mem = memory(month='1-5', gold=117, soldiers_seen=11, soldiers_seen_key='1-5',
                 card_stock={'ブラッキー': 2})
    shop = economy._plan(mem, header)
    before = dict(shop)
    economy._low_army_refill(mem, shop, header)
    assert shop == before and shop['rta'] and ['ゼンマイン', 1] in shop['items']


def marching(target, **extra):
    return {'general': 'ゼウス', 'source': 'ゴーメン', 'target': target, 'purpose': 'attack',
            'status': 'en_route', 'tick': 10, **extra}


def test_a_general_listed_at_his_target_is_no_longer_marching():
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import _en_route
    mem = memory(tick=60, captured=['スペンソニア', 'ゴーメン'], rta_marches={'ゼウス': {'target': 'スペンソニア', 'due': 9}},
                 world={'sorties': {'a': marching('スペンソニア')}},
                 plan={'orders': {'a': 'launched'}})
    assert _en_route(mem)[0] == {'ゼウス'}
    assert orders._settle_listed_arrivals(mem, 'ゴーメン', ['ゼウス']) == []
    assert orders._settle_listed_arrivals(mem, 'スペンソニア', ['ヴィーナス']) == []
    assert orders._settle_listed_arrivals(mem, 'スペンソニア', ['ゼウス']) == ['a']
    assert _en_route(mem)[0] == set() and not rta_chart.marches(mem)


def test_with_nobody_to_send_the_marched_on_castle_is_read_first():
    mem = memory(tick=60, captured=NORMAL_1, world={'sorties': {'a': marching('スペンソニア')}})
    rta_chart.note_boss_open(mem)
    rta_chart.note_shopped(mem)
    out = list(rta_chart.arrange(mem, {}, request({c: [] for c in NORMAL_1})).values())
    assert [(o['source'], o['target'], o['roster_probe']) for o in out] == [('スペンソニア', BOSS_1, True)]
    mem['arrival_probe_tick'] = {'スペンソニア': 60}
    assert rta_chart.arrange(mem, {}, request({c: [] for c in NORMAL_1})) == {}


def test_the_chart_steps_aside_when_its_general_is_gone():
    # g1841 (2026-12-24): ヴィーナス fell in chapter 1. The rules gave her the
    # whole east, forbade other attacks, hired nobody and repaired no egg.
    world = {'garrison': {'アルマムーン': ['どうし', 'ココット', 'ゼウス']}}
    whole = {'garrison': {'アルマムーン': ['どうし', 'ココット', 'ゼウス', 'ヴィーナス']}}
    mem = memory(chapter=2, world=world)
    assert rta_chart.stood_down(mem) and not ids(mem)
    assert rta_chart.month_plan(mem, '1-8', 153) is None
    assert rta_chart.param(mem, 'chart_only') is None
    assert ids(memory(chapter=2, world=whole)) and ids(memory(chapter=2))
    mem['world'] = whole        # found again
    assert ids(mem)
    assert [r['decision'] for r in mem['_records']] == ['rta_chart_stood_down', 'rta_chart_resumed']


def test_a_march_is_shorter_while_the_clock_is_doubled():
    mem = memory(rta_marches={'ゼウス': {'target': 'キカンドン', 'due': 10}})
    rta_chart.tick(mem)
    assert mem['rta_marches']['ゼウス']['due'] == 9
    mem['_input_silence_count'] = 5
    rta_chart.tick(mem)
    assert mem['rta_marches']['ゼウス']['due'] == 7


def test_partial_pages_and_unknown_locations_do_not_stop_the_chart():
    venus = 'ヴィーナス'
    mem = memory(chapter=2, world={
        'garrison_partial': {'アルマムーン': ['どうし', 'ココット', 'ゼウス']},
        'general_location_unknown': [venus]})
    assert not rta_chart.missing(mem, venus)
    assert not rta_chart.stood_down(mem)


def test_another_castles_complete_list_does_not_prove_a_core_general_missing():
    venus = 'ヴィーナス'
    mem = memory(chapter=2, world={
        'garrison': {'ハドリバーグ': ['どうし', 'ココット', 'ゼウス']}})
    assert not rta_chart.missing(mem, venus)
    assert not rta_chart.stood_down(mem)


def test_an_empty_home_list_is_an_unread_list_not_absence_proof():
    venus = 'ヴィーナス'
    mem = memory(chapter=2, world={'garrison': {'アルマムーン': []}})
    assert not rta_chart.missing(mem, venus)
    assert not rta_chart.stood_down(mem)


def test_a_confirmed_sortie_proves_the_general_belongs_to_this_chapter():
    venus = 'ヴィーナス'
    world = {'garrison': {'アルマムーン': ['どうし', 'ココット', 'ゼウス']},
             'sorties': {'a': {'general': venus, 'status': 'en_route'}}}
    assert not rta_chart.missing(memory(chapter=2, world=world), venus)
    world['sorties']['a']['status'] = 'launched_unconfirmed'
    assert rta_chart.missing(memory(chapter=2, world=world), venus)
    world['sorties']['a']['confirmation_tick'] = 12
    assert not rta_chart.missing(memory(chapter=2, world=world), venus)


def test_a_confirmed_loss_is_not_healed_by_a_stale_listing():
    venus = 'ヴィーナス'
    mem = memory(chapter=2, generals_lost=[venus], world={
        'garrison': {'ハドリバーグ': [venus]},
        'sorties': {'a': {'general': venus, 'status': 'en_route'}}})
    assert rta_chart.missing(mem, venus)


def _chapter_four(garrison, count):
    normal = [c for c in chart.castles(4) if not chart.is_boss_castle(c)]
    return memory(chapter=4, month='4-8', tick=5000, captured=normal, card_stock={'ミックミー': 4},
                  country_general_count={'count': count},
                  world={'garrison': garrison, 'garrison_tick': {'ビクトリア': 100}, 'sorties': {},
                         'garrison_partial': {'ビクトリア': [chart.HERO]}})


KINGS_ARMY = ['キャラウェイ', 'ビーツ', 'クミン', 'ポワソン', 'ヘーゼル', 'ガルバンゾー', 'ヘスティア', 'シャルドネ']


def test_the_season_kings_lift_the_speedrun_recruit_cap(monkeypatch):
    normal = [c for c in chart.castles(4) if not chart.is_boss_castle(c)]
    mem = memory(chapter=4, captured=normal[:-1], gold=485)
    monkeypatch.setattr(economy, '_serving_headcount', lambda mem: (12, True, []))
    assert economy._recruit_target(mem) == 12
    assert economy._recruit_shortage(mem) is None
    mem['captured'] = normal
    assert economy._recruit_target(mem) == 17      # 2 per castle plus 3 attackers
    assert economy._recruit_shortage(mem)['target'] == 17


def test_chapter_five_stocks_the_shop_sold_boss_fallback():
    before_open = memory(chapter=5, card_stock={}, card_bought_unseen={})
    assert 'リューキーシ' not in rta_chart.boss_need(before_open)
    assert max(goal for card, goal in rta_chart.card_goals(before_open) if card == 'リューキーシ') == 6

    mem = memory(chapter=5, card_stock={}, card_bought_unseen={}, rta_boss_open=5)
    need = rta_chart.boss_need(mem)
    assert need['マグネガキン'] == 8
    assert need['ファバード'] == 4
    assert need['リューキーシ'] == 12          # four boss armies, three slots each
    assert max(goal for card, goal in rta_chart.card_goals(mem) if card == 'リューキーシ') == 18

    stock = {'リューキーシ': 3}
    mem['card_stock'] = dict(stock)
    kit = rta_chart._boss_kit(mem, ('マグネガキン', 'マグネガキン', 'ファバード'), 'ゼウス')
    assert kit == ['リューキーシ', 'リューキーシ', 'リューキーシ']
    mem['card_stock'] = {'マグネガキン': 2, 'ファバード': 1, **stock}
    kit = rta_chart._boss_kit(mem, ('マグネガキン', 'マグネガキン', 'ファバード'), 'ゼウス')
    assert kit == ['マグネガキン', 'マグネガキン', 'ファバード']

    shop_mem = memory(chapter=5, card_stock={'リューキーシ': 0}, card_bought_unseen={}, rta_boss_open=5)
    shop = {'key': '3-7', 'bought': [], 'items': [], 'gold_start': 1000,
            'soldiers_done': True, 'egg': 'not_needed', 'recruit': 'not_needed', 'chikujou': 'done'}
    planned = bargains.plan_bargains(shop_mem, shop, {'year': 3, 'month': 7, 'gold': 1000},
                                     listed={'リューキーシ': 68})
    assert planned['items'][0][0] == 'リューキーシ'
    assert planned['items'][0][1] > 6       # the old general-stock goal stopped at six

    other = memory(chapter=6, card_stock={}, card_bought_unseen={}, rta_boss_open=6)
    assert 'リューキーシ' not in rta_chart.boss_need(other)


def test_the_spare_army_marches_on_the_nearest_kings():
    garrison = {'ビクトリア': [chart.HERO, *KINGS_ARMY], 'アルカ': ['デュオニソス']}
    wave = rta_chart._king_wave(_chapter_four(garrison, 10), garrison)
    # Two stay beside the hero, the sole defender of アルカ stays, three a king.
    assert len(wave) == 6 and {o['source'] for o in wave} == {'ビクトリア'}
    assert len({o['general'] for o in wave}) == 6
    targets = [o['target'] for o in wave]
    assert targets[0].startswith('四季王城(南')
    assert [targets.count(t) for t in dict.fromkeys(targets)] == [3, 3]
    assert sum(o['cards'].count('ミックミー') for o in wave) <= 4


def test_the_heros_castle_is_read_when_the_army_is_missing(monkeypatch):
    # g1841 2026-12-24 15:53-16:24: 17 generals, five located, no sortie.
    monkeypatch.setattr(orders, '_hero_station', lambda mem, owned: 'ビクトリア')
    garrison = {'アルカ': ['デュオニソス'], 'フヌイヌム': ['ヴィーナス']}
    mem = _chapter_four(garrison, 17)
    assert rta_chart.hidden_army(mem) == 'ビクトリア'
    first = next(iter(rta_chart.arrange(mem, {}, request(garrison)).values()))
    assert (first['source'], first['roster_probe']) == ('ビクトリア', True)
    assert rta_chart.hidden_army({**mem, 'arrival_probe_tick': {'ビクトリア': 4900}}) is None
    assert rta_chart.hidden_army(_chapter_four(garrison, 4)) is None
    assert rta_chart.hidden_army({**mem, 'chapter': 3}) is None


def test_a_boss_army_carries_the_cards_that_hurt_the_boss(monkeypatch):
    # Owner 2026-12-24: the boss column of gcgx's card table decides.
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    pick = reference.boss_carry_priority_cards
    strong = [c for c in reference.BOSS_CARRY_PRIORITY if c not in ('フットバース', 'エンジェリン')]
    damage = [reference.boss_damage_card(c) for c in strong]
    assert damage == sorted(damage, reverse=True)
    assert pick({'ミックミー': 9, 'ゼンマイン': 1, 'マグネガキン': 1, 'エンジェリン': 5}, 'ココット') == [
        'エンジェリン', 'エンジェリン', 'エンジェリン']
    assert pick({'ミックミー': 9, 'マグネガキン': 1, 'エンジェリン': 1}, 'ココット') == [
        'エンジェリン', 'マグネガキン', 'ミックミー']
    eggless = next(n for n in reference.GENERAL_STATS if reference.is_eggless_general(n))
    assert pick({'マグネガキン': 1, 'エンジェリン': 5}, eggless) == [
        'マグネガキン', 'エンジェリン', 'エンジェリン']
    assert pick({'ミックミー': 17, 'フットバース': 27, 'ブラッキー': 99, 'クースカン': 71}, 'ココット') == [
        'フットバース', 'ミックミー', 'ミックミー']
    assert pick({'ブラッキー': 99, 'クースカン': 71, 'グリンボー': 98}, 'ココット') == [
        'クースカン', 'ブラッキー', 'ブラッキー']
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert reference.boss_carry_order() is reference.CARRY_PRIORITY_CARDS


def test_angel_restores_the_boss_fight_egg_once_per_spent_egg(monkeypatch):
    # Owner 2026-12-24: usable every time the egg has become unusable.
    from docich.hanjuku_speedrun.hanjuku.flows.battle_menus import _boss_card_priority_cards
    from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    full = rules.general_max_hp('ココット')
    cur = {'ally': 'ココット', 'enemy': 'キカンドン', 'ally_hp': full, 'start_ally_hp': full,
           'enemy_hp': 200, 'entry_evidence': 'measured_boss_entry', 'step': '3-B1',
           'planned_cards': ['エンジェリン', 'エンジェリン', 'マグネガキン'],
           'ally_egg_summoned': True, 'ally_egg_lost': False}
    mem = {'chapter': 3, 'battle': cur, 'egg_uses': {'ココット': 1}, 'tick': 5}
    assert rules._card_healing_needed(mem, cur) is False       # the egg still works
    cur['ally_egg_lost'] = True
    mem['egg_uses']['ココット'] = 0
    assert rules._card_healing_needed(mem, cur) is True        # spent, although HP is full
    assert _boss_card_priority_cards(mem, cur)[0] == 'エンジェリン'
    cur['cards_selected'] = ['エンジェリン']
    rules._confirm_card_effect(mem, cur, {'card': 'エンジェリン'}, observed={}, expected='', reason='')
    assert rules._card_healing_needed(mem, cur) is False       # the second copy waits
    assert rules._own_egg_positive(mem, cur) is True
    assert _boss_card_priority_cards(mem, cur) == []           # the egg comes first again
    cur.update(ally_egg_summoned=True, ally_egg_lost=True)
    assert rules._card_healing_needed(mem, cur) is True
    assert _boss_card_priority_cards(mem, cur)[0] == 'エンジェリン'


def test_the_army_that_arrives_after_the_starting_party_is_read():
    # Chapter 5 seed 2 (2026-12-24): eighteen generals, one known per castle,
    # thirteen idle at home, no attack for 2000 observations.
    home = chart.home_castle(5)
    garrison = {home: [chart.HERO], 'オトラント': ['キャンディー'], 'テラビル': ['ヴィーナス']}
    mem = {'chapter': 5, 'tick': 5000, 'captured': ['オトラント', 'テラビル'], 'lost': [], '_records': [],
           'garrison': dict(garrison), 'country_general_count': {'count': 18}, 'garrison_tick': {home: 4000}}

    def read_at(tick, **extra):
        return {**copy.deepcopy(fresh), 'world': {'garrison_tick': {home: tick}}, **extra}

    fresh = copy.deepcopy(mem)
    assert rta_chart.hidden_army(mem) == home
    ask = {**request(garrison), 'chapter': 5, 'owned': [home, 'オトラント', 'テラビル']}
    first = next(iter(rta_chart.arrange(mem, {}, ask).values()))
    assert (first['source'], first['roster_probe']) == (home, True)
    assert not chart.is_boss_castle(first['target'])
    assert rta_chart.hidden_army({**mem, 'arrival_probe_tick': {home: 4900}}) is None
    # Its own start must not drop it from the next plan before the list is read.
    under_way = {**mem, 'arrival_probe_tick': {home: 4999},
                 'plan': {'active': 'probe', 'chart_plan': {'orders': [{**first, 'step': 'probe'}]}}}
    assert rta_chart.hidden_army(under_way) == home
    # A battle broke it off: asked again soon, not after the full interval.
    assert rta_chart.hidden_army({**mem, 'arrival_probe_tick': {home: 4800}}) == home
    # The month brings three more: read at once after it, then not until the next.
    assert rta_chart.hidden_army(read_at(4950)) is None
    assert rta_chart.hidden_army(read_at(4950, rta_month_done_tick=4990)) == home
    assert rta_chart.hidden_army(read_at(4600, rta_month_done_tick=4590)) is None
    # Seed 1 the same day: planned, and refused for 1400 observations because
    # one march after another was on the road.
    first = {**first, 'step': 'probe', 'purpose': 'move'}
    rta_chart.note_departure(mem, 'キャンディー', 'オトラント', 'クロチェット')
    assert rta_chart.param(mem, 'hold_checks', False) is True
    assert not rta_chart.hands_off(mem, first)
    assert rta_chart.hands_off(mem, {**first, 'source': 'オトラント'})


def test_generals_who_have_not_arrived_do_not_stop_the_hiring():
    # Chapter 5 seed 1 (2026-12-24): 21 in the country, five on the map, eight
    # months without a hire while 450 to 1287G lay unused.
    from docich.hanjuku_speedrun.hanjuku.os_layer.roster import MAX_GENERALS
    home = chart.home_castle(5)
    RUN = {'game': 'hanjuku-speedrun', 'generation': 1, 'lease_id': 'x', 'runtime_id': 'r'}

    def country(total, chapter=5):
        return {'chapter': chapter, 'month': '4-6', 'tick': 5000, 'captured': ['オトラント'], 'lost': [],
                '_records': [], 'gold': 800, 'garrison': {home: [chart.HERO], 'オトラント': ['キャンディー']},
                '_run_identity': RUN, 'country_general_count': {
                    'count': total, 'scope': [chapter, '4-6'], 'identity': RUN, 'tick': 4990}}
    assert economy._recruit_headcount(country(21))[:2] == (21, True)
    assert economy._serving_headcount(country(21))[0] == 2
    # Owner 2026-12-24: twenty in all, located or not.
    assert economy._recruit_sufficient(country(21)) is True
    assert economy._recruit_target(country(18)) == 4
    # The game's limit counts everyone, so only the free places are asked for.
    assert economy._recruit_sufficient(country(MAX_GENERALS)) is True
    # One or two missing names are bookkeeping, not an army on its way.
    assert economy._serving_headcount(country(4))[0] == 4


def test_once_the_boss_castle_stands_the_lists_are_read_during_a_march():
    # g1841 2026-12-24 19:40-19:49: five recruits unread at home behind one march.
    mem = {**memory(chapter=5), 'rta_boss_open': 5}
    rta_chart.note_departure(mem, 'ロックフォール', 'アイアイエー', 'プトレマイス')
    assert rta_chart.param(mem, 'hold_checks', False) is True
    read = {'step': 'r', 'purpose': 'move', 'roster_probe': True, 'source': 'アルマムーン'}
    assert not rta_chart.hands_off(mem, read)
    mem['plan'] = {'orders': {'l': 'launched_unconfirmed'}}
    assert rta_chart.hands_off(mem, {'step': 'l', 'purpose': 'move', 'source': 'アイアイエー'})
    mem['rta_boss_open'] = None
    assert rta_chart.hands_off(mem, read)


def test_a_check_that_waits_leaves_the_next_order_to_start(monkeypatch):
    from types import SimpleNamespace
    from docich.hanjuku_speedrun.hanjuku.flows import map as flow
    check = {'step': 'l', 'purpose': 'move', 'general': 'ロックフォール',
             'source': 'アイアイエー', 'target': 'プトレマイス'}
    attack = {'step': 'b', 'purpose': 'attack', 'general': 'アルテミス',
              'source': 'アルマムーン', 'target': 'ボス'}
    mem = {**memory(chapter=5), 'rta_boss_open': 5, 'tick': 900,
           'plan': {'orders': {'l': 'launched_unconfirmed'}},
           'sorties': {'l': {**check, 'status': 'launched_unconfirmed'}}}
    rta_chart.note_departure(mem, 'ロックフォール', 'アイアイエー', 'プトレマイス')
    seen = []
    monkeypatch.setattr(flow, '_owned', lambda mem: {'アイアイエー', 'アルマムーン', 'プトレマイス'})
    monkeypatch.setattr(flow, '_order_for_step', lambda mem, step: {'l': check, 'b': attack}.get(step))
    monkeypatch.setattr(flow, 'next_order', lambda mem: attack)
    monkeypatch.setattr(flow, '_off_chart', lambda mem: None)
    monkeypatch.setattr(flow, '_world_map_wanted', lambda mem: False)
    monkeypatch.setattr(flow, '_order_start_due', lambda mem, step: seen.append(step))
    screen = SimpleNamespace(kind='map', marker=None, text='', lines=(), hand=None, header=None,
                             cursor=(120, 100), has=lambda word: False)
    flow.map_step(screen, mem, None)
    assert seen == ['b']


def _endgame(home_names, captured, garrison=None):
    """Chapter 5 with ``home_names`` beside the hero and one general in each other castle."""
    home = chart.home_castle(5)
    owned = [home, *captured]
    rows = {home: [chart.HERO, *home_names], **{c: [f'守{n}'] for n, c in enumerate(captured)}, **(garrison or {})}
    mem = {'chapter': 5, 'tick': 5000, 'captured': list(captured), 'lost': [], '_records': [], 'garrison': dict(rows)}
    return mem, {'owned': owned, 'garrison': rows, 'lost': [], 'chapter': 5}


def test_idle_generals_follow_the_first_army_to_a_castle():
    # Chapter 5 seed 2 (2026-12-24): seven idle at home, one army lost on the
    # road, and its castle waited 2300 observations for the next.
    many = ['ポワソン', 'ヘルメス', 'ミント', 'バジル', 'タピオカ', 'マカデミア', 'ラビオリ']
    home = chart.home_castle(5)
    others = [c for c in chart.castles(5) if c not in (home, 'オトラント') and not chart.is_boss_castle(c)
              and c not in ('クロチェット',)]
    mem, ask = _endgame(many, others)
    sends = [o for o in rta_chart.arrange(mem, {}, ask).values() if o['target'] == 'オトラント']
    assert len(sends) == 2 and len({o['general'] for o in sends}) == 2
    mem, ask = _endgame(many[:2], others)
    assert len([o for o in rta_chart.arrange(mem, {}, ask).values() if o['target'] == 'オトラント']) == 1


def test_a_castle_on_the_way_is_reinforced_first():
    # アルマムーン→プトレマイス stops at our own バスカビル, whose only general may not leave.
    home = chart.home_castle(5)
    others = [c for c in chart.castles(5) if c not in (home, 'プトレマイス') and not chart.is_boss_castle(c)]
    assert chart.march_blocker(5, home, 'プトレマイス', {home, *others}) == 'バスカビル'
    mem, ask = _endgame(['ポワソン', 'ヘルメス', 'ミント'], others)
    first = [o for o in rta_chart.arrange(mem, {}, ask).values() if o['note'].startswith('チャート')][0]
    assert (first['source'], first['target'], first['purpose']) == (home, 'バスカビル', 'move')
    rta_chart.note_departure(mem, '守0', 'オトラント', 'クロチェット')
    assert not rta_chart.hands_off(mem, first)
    # Two there: the attack leaves from it.
    mem, ask = _endgame(['ミント'], others, {'バスカビル': ['ポワソン', 'ヘルメス']})
    assert any((o['source'], o['target'], o['purpose']) == ('バスカビル', 'プトレマイス', 'attack')
               for o in rta_chart.arrange(mem, {}, ask).values())


def test_a_card_list_with_counts_hidden_by_a_castle_is_still_used():
    # Chapter 8 (2026-12-24): nobody left いちじょうだに for months.
    from pathlib import Path
    from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
    from docich.hanjuku_speedrun.hanjuku.os_layer.readers import _measured_card_select
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
    from docich.hanjuku_speedrun.hanjuku.strategy.kit import _observe_card_stock
    frame = read_png(Path(__file__).parent.parent
                     / 'fixtures/hanjuku/speedrun-ch8-card-list-castle-behind.png')
    assert _measured_card_select(parse(frame), frame) is None    # one bad frame is read again
    inventory = _measured_card_select(parse(frame), frame, hidden_counts=True)
    assert [(row['card'], row['stock'], bool(row.get('stock_unread'))) for row in inventory['rows']] == [
        ('ダイチスイム', 1, True), ('ブラッキー', 1, True),
        ('フットバース', 99, False), ('ダンスライン', 26, False)]
    # An unread count never replaces what the ledger already knows.
    mem = {**memory(chapter=8), 'card_stock': {'ダイチスイム': 27}, '_records': []}
    _observe_card_stock(mem, inventory)
    assert mem['card_stock']['ダイチスイム'] == 27
    assert mem['card_stock']['フットバース'] == 99
    assert 'ブラッキー' not in mem['card_stock']
    from docich.hanjuku_speedrun.hanjuku.strategy.bargains import note_card_carried, row_stock
    for row in inventory['rows'][:2]:
        note_card_carried(mem, row['card'], row_stock(mem, row), 1)
    assert mem['card_stock']['ダイチスイム'] == 26
    assert 'ブラッキー' not in mem['card_stock']


def test_a_card_name_with_its_last_glyph_hidden_by_a_castle_is_still_used():
    """g1874 2026-12-27 01:06:50: at いちじょうだに the stone castle covered the
    last glyph of フットバース (read as フットバー) and the whole panel was
    refused; the sortie was cancelled and its order failed."""
    from pathlib import Path
    from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
    from docich.hanjuku_speedrun.hanjuku.os_layer.readers import _measured_card_select
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
    frame = read_png(Path(__file__).parent.parent
                     / 'fixtures/hanjuku/g1874-ch8-card-select-occluded-name.png')
    assert _measured_card_select(parse(frame), frame) is None
    inventory = _measured_card_select(parse(frame), frame, hidden_counts=True)
    assert [(row['card'], row['stock'], bool(row.get('stock_unread'))) for row in inventory['rows']] == [
        ('ダイチスイム', 1, True), ('フットバース', 1, True),
        ('ノリウツール', 12, False), ('ミックミー', 1, False)]
    assert inventory['selected_y'] == 55 and inventory['remaining'] == 3


def test_a_boss_army_fills_its_kit_when_the_charted_cards_are_sold_out():
    # g1841 2026-12-24 19:49-20:09: eleven armies met だいまおう with no card.
    wish = ('マグネガキン', 'マグネガキン', 'ファバード')
    stock = {'ブラッキー': 90, 'クースカン': 79, 'グリンボー': 95, 'ミックミー': 85, 'フットバース': 27}
    mem = memory(card_stock=stock)
    assert rta_chart._kit(mem, wish, 'アポロン') == []
    assert rta_chart._boss_kit(mem, wish, 'アポロン') == ['フットバース', 'ミックミー', 'ミックミー']
    mem = memory(card_stock={**stock, 'マグネガキン': 1})
    assert rta_chart._boss_kit(mem, wish, 'アポロン') == ['マグネガキン', 'フットバース', 'ミックミー']
    mem = memory(card_stock={'マグネガキン': 2, 'ファバード': 1, 'ミックミー': 9})
    assert rta_chart._boss_kit(mem, wish, 'アポロン') == list(wish)
    assert rta_chart._boss_kit(memory(card_stock={'クースカン': 5}), ('クースカン',), 'アポロン') == ['クースカン']


def test_the_boss_order_leaves_with_the_filled_kit(monkeypatch):
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    monkeypatch.setattr(rta_chart, 'known_generals', lambda mem: 12)
    castles = [c for c in chart.castles(5) if not chart.is_boss_castle(c)]
    garrison = {c: [] for c in castles} | {'テラビル': ['アポロン', 'ゼウス']}
    mem = {**memory(chapter=5, captured=castles, card_stock={'ミックミー': 85}), 'rta_boss_open': 5,
           'garrison': garrison, 'country_general_count': {'count': 12}}
    req = {'owned': castles, 'garrison': garrison, 'lost': [], 'chapter': 5}
    boss = [o for o in rta_chart.arrange(mem, {}, req).values() if chart.is_boss_castle(o['target'])
            and not o.get('roster_probe')]
    assert boss and all(o['cards'] == ['ミックミー'] * 3 for o in boss)


def test_a_castle_army_replaces_a_sold_out_card():
    # g1841 2026-12-24 20:26:30: アルテミス left for アルブラーカ with no card.
    stock = {'ブラッキー': 89, 'クースカン': 78, 'グリンボー': 95, 'ミックミー': 87}
    for wish in (('ファバード',), ('ブラッキー', 'クースカン', 'ファバード')):
        assert (rta_chart._castle_kit(memory(card_stock=stock), wish, 'デュオニソス')
                == ['クースカン', 'ミックミー', 'ミックミー'])
    stock['ミックミー'] = 1
    mem = memory(card_stock=stock)
    assert rta_chart._castle_kit(mem, ('ファバード',), 'アルテミス') == ['ブラッキー', 'クースカン', 'グリンボー']
    assert (rta_chart._castle_kit(mem, ('ブラッキー', 'クースカン', 'ファバード'), 'アルテミス')
            == ['ブラッキー', 'クースカン', 'グリンボー'])
    assert rta_chart._castle_kit(mem, (), 'アルテミス') == []
    mem = memory(card_stock={**stock, 'ファバード': 1})
    assert rta_chart._castle_kit(mem, ('ファバード',), 'アルテミス') == ['ファバード']


def test_a_known_egg_holder_meets_a_general_who_can_drop_it():
    # g1841 2026-12-24 20:35:19: ヴィーナス (82+27, remainder 13) could not.
    stock = {'イッテツーン': 5, 'ブラッキー': 86, 'クースカン': 77, 'グリンボー': 90, 'フットバース': 27}
    mem = memory(chapter=6, card_stock=stock,
                 castle_defenders={'オケアナ': {'chapter': 6, 'general': 'ランプータン'}})
    assert rta_chart._egg_defender(mem, 'オケアナ') == 'ランプータン'
    assert rta_chart._egg_defender(mem, 'ユージア') is None
    assert rta_chart._drop_card(mem, 'ヴィーナス', 'ランプータン') is None
    names = ['ヴィーナス', 'ロックフォール', 'ナストリーニ', 'アルテミス', 'ガスパチョ', 'デュオニソス', 'ゼウス']
    able = rta_chart._egg_drop_senders(mem, names, 'ランプータン')
    assert able and 'ヴィーナス' not in able
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    for name in able:
        kit = rta_chart._with_drop_card(mem, ['ブラッキー', 'クースカン', 'グリンボー'], name, 'ランプータン')
        total = reference.egg_drop_prediction('ランプータン', name)['max_hp_sum']
        assert reference.can_drop_egg(kit[0], total) and len(kit) <= 3
    assert rta_chart._with_drop_card(mem, ['ブラッキー'], 'ヴィーナス', 'ランプータン') == ['ブラッキー']


def test_the_order_against_a_known_egg_holder_carries_the_dropper(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    monkeypatch.setattr(routes, 'order_allowed', lambda *a: True)
    owned = ['アルマムーン', 'カバルッサ']
    garrison = {'アルマムーン': ['どうし', 'アルテミス', 'ゼウス'], 'カバルッサ': ['ヴィーナス', 'ロックフォール']}
    mem = {**memory(chapter=6, captured=['カバルッサ'],
                    card_stock={'グリンボー': 90, 'ブラッキー': 86, 'クースカン': 77, 'フットバース': 27, 'イッテツーン': 5}),
           'garrison': garrison, 'castle_defenders': {'オケアナ': {'chapter': 6, 'general': 'ランプータン'}}}
    req = {'owned': owned, 'garrison': garrison, 'lost': [], 'chapter': 6}
    orders = [o for o in rta_chart.arrange(mem, {}, req).values() if o['target'] == 'オケアナ']
    assert orders and orders[0]['general'] == 'ロックフォール'
    assert orders[0]['cards'][0] in ('フットバース', 'イッテツーン')


def test_the_first_defenders_are_known_before_any_fight():
    from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIRST_DEFENDERS
    from docich.hanjuku_speedrun.hanjuku_egg_reference import GENERAL_EGGS
    for chapter, castles in FIRST_DEFENDERS.items():
        assert set(castles) <= set(chart.castles(chapter))
        assert {name for names in castles.values() for name in names} <= set(GENERAL_EGGS)
    chapter, target, name = 6, 'イカリア', 'バゲット'
    mem = memory(chapter=chapter)
    assert rta_chart._egg_defender(mem, target) == name
    assert rta_chart._egg_defender({**mem, 'captured': [target]}, target) is None
    assert rta_chart._egg_defender({**mem, 'world': {'garrison': {'アルマムーン': [name]}}}, target) is None
    met = {target: {'chapter': chapter, 'general': 'ランプータン'}}
    assert rta_chart._egg_defender({**mem, 'castle_defenders': met}, target) == 'ランプータン'


def test_the_first_defenders_cover_every_chapter():
    from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIRST_DEFENDERS
    assert set(FIRST_DEFENDERS) == set(range(1, 13))
    assert rta_chart._egg_defender(memory(chapter=1), 'カストーラ') is None      # its fight is measured
    assert rta_chart._egg_defender(memory(chapter=3), 'ドンダム') == 'アポロン'
    assert rta_chart._egg_defender(memory(chapter=4), 'ビクトリア') == 'ブカティーニ'
