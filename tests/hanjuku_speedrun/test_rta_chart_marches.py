"""Marches of the speedrun chart that stop on the way, and the road of chapter 9."""
from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory, request


def test_the_castle_where_a_march_stopped_is_read_while_others_march():
    # Chapter 5 seed 1 (2026-12-24): twelve armies stopped at our own castles
    # on their way; no list but the one at home was read for 6000 observations.
    owned = ['オトラント', 'テラビル', 'ヒュペルボレア', 'カルーン', 'バスカビル', 'アイアイエー', 'ボッサール']
    home = chart.home_castle(5)
    march = {'general': 'ゼウス', 'source': home, 'target': 'ジュメルズ', 'purpose': 'attack',
             'status': 'en_route', 'tick': 10}
    mem = {**memory(chapter=5, tick=900, captured=owned, world={'sorties': {'a': march}}),
           'rta_marches': {'シェーブル': {'target': 'クロチェット', 'due': 30}}}
    out = rta_chart.arrange(mem, {}, request({c: [] for c in [home, *owned]}, chapter=5)).values()
    probe = next(o for o in out if o.get('roster_probe'))
    assert (probe['source'], probe['general']) == ('カルーン', '—')
    assert probe['target'] not in owned
    assert not rta_chart.hands_off(mem, probe)
    # While he is still due on the road, or just after a read, nothing is asked.
    on_road = {**mem, 'rta_marches': {'ゼウス': {'target': 'ジュメルズ', 'due': 30}}}
    assert rta_chart._arrival_probe(on_road, {home, *owned}) is None
    assert rta_chart._arrival_probe({**mem, 'arrival_probe_tick': {'カルーン': 890}}, {home, *owned}) is None


def test_the_road_to_the_ninth_boss_never_waits_for_a_pair():
    from docich.hanjuku_speedrun.hanjuku.strategy import corridor
    lost = {'sortie_history': [{'target': 'イデ！', 'outcome': 'lost', 'enemy_hp': 80}]}
    assert corridor._repelled_alone(memory(chapter=9, **lost), 'イデ！') is False
    assert corridor._repelled_alone(memory(chapter=12, **lost), 'イデ！') is True


def test_the_best_cards_are_saved_for_the_castle_at_the_end_of_the_march():
    mem = memory(chapter=9)
    hand = ['ミックミー', 'ゼンマイン', 'ミックミー', 'ハリケーン']
    assert rta_chart.kept_cards(mem, {'ally': 'マサラ'}, hand) == ['ハリケーン', 'ミックミー']
    assert rta_chart.kept_cards(mem, {'ally': 'マサラ'}, hand[:1]) == ['ミックミー']
    assert rta_chart.kept_cards(memory(chapter=5), {'ally': 'マサラ'}, hand) == ['ハリケーン']
    assert rta_chart.kept_cards(mem, {'ally': 'マサラ'}, []) == []
    assert rta_chart.kept_cards(mem, {'castle': 'イデ！', 'side': 'attack'}, hand) == []
    assert rta_chart.kept_cards(mem, {'castle': 'イソ', 'side': 'defense'}, hand) == []
    assert rta_chart.kept_cards(memory(chapter=2), {'ally': 'マサラ'}, hand) == []


def test_the_front_of_the_road_carries_a_third_card_for_the_fight_on_the_way():
    from docich.hanjuku_speedrun.hanjuku.strategy import corridor
    mem = memory(chapter=9, card_stock={'ハリケーン': 24, 'ミックミー': 64})
    cards = corridor._order(mem, 'ドンドン', 'オオキク', 'オオキク', 'attack')['cards']
    assert sorted(cards) == sorted(['ハリケーン', 'ミックミー', 'ミックミー'])


def test_the_ninth_boss_is_marched_on_once_its_skull_shows():
    mem = memory(chapter=9, boss_skull_seen=9)
    assert not any(rule['id'].startswith('9-boss') for rule in rta_chart.matched(mem))
    rta_chart.observe(mem, [])
    assert rta_chart.param(mem, 'boss_only') is True
