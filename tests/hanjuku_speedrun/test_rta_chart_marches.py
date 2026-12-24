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
