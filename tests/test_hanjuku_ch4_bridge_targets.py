"""owner 2026-12-16: 第4話は経由城に加えてハブ候補2城も優先して確保する。"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan


def test_bridge_sources_are_the_boss_leg_sources():
    bridges = set(chart.boss_bridge_sources(4))
    assert bridges == {'アルカ', 'ネクスドリア', 'フヌイヌム', 'ミヒラギアン'}


def test_chapter_four_hub_candidates_are_mihirgian_and_maracobia():
    assert chart.hero_hub(4) == 'ミヒラギアン'
    assert chart.hero_hub_candidates(4) == ('ミヒラギアン', 'マラコビア')


def _mem(captured):
    return {'chapter': 4, 'tick': 100, 'month': '7-1', 'captured': list(captured),
            'lost': [], 'world': {'garrison': {}, 'sorties': {}},
            'plan': {'orders': {}}, '_records': []}


def test_chapter_four_skips_enemy_castles_that_are_not_bridges():
    mem = _mem(['アルマムーン'])
    with chart.map_context(mem):
        cands = replan.interim_candidates(mem)
    targets = {c.get('target') for c in cands.values() if c.get('purpose') == 'attack'}
    assert 'ビクトリア' not in targets
    assert 'ミヒラギアン' in targets
    # ミヒラギアンを取ると第2ハブ候補のマラコビアへ進み、未確保の他城も残す。
    mem = _mem(['アルマムーン', 'ミヒラギアン'])
    with chart.map_context(mem):
        cands = replan.interim_candidates(mem)
    targets = {c.get('target') for c in cands.values() if c.get('purpose') == 'attack'}
    assert 'マラコビア' in targets
    assert 'アルカ' in targets
    assert 'ビクトリア' not in targets
