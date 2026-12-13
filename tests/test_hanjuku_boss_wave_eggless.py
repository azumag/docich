"""Boss-wave ordering with measured eggless generals.

Owner 2026-12-12: eggless generals are no longer excluded from boss waves.
They are simply the weak side of the boss ordering; only a measured zero-use
egg is unfit. A stale remembered egg type still cannot turn a newer measured
「卵なし」 row back into a usable egg.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan

CELLS = chart.castles(6)
NORMAL = [c for c in CELLS if c != 'ボス']
SOURCE = 'オケアナ'


def memory(garrison_at_source, rows):
    garrison = {c: ['ゼウス'] for c in NORMAL}
    garrison[SOURCE] = list(garrison_at_source)
    return {'chapter': 6, 'tick': 1000, 'month': '50-11', 'gold': 500, '_records': [],
            'orders': {}, 'world': {'sorties': {}}, 'captured': list(NORMAL),
            'garrison': garrison, 'general_statuses': {'statuses': rows}}


def boss_attacks(mem):
    return [c for c in replan.interim_candidates(mem, allow_sole=False).values()
            if c.get('target') == 'ボス' and c.get('purpose') == 'attack']


def row(egg, hp=60, **extra):
    return {'hp': hp, 'egg': egg, 'uses': 4 if egg else None, 'broken': False, **extra}


def test_an_eggless_general_goes_before_an_egg_carrier_that_sorts_first():
    mem = memory(['アマンディーヌ', 'ゼウス'],
                 {'アマンディーヌ': row(None), 'ゼウス': row('まねっこエッグ')})
    attacks = boss_attacks(mem)
    assert attacks and attacks[0]['source'] == SOURCE
    assert attacks[0]['general'] == 'アマンディーヌ'


def test_a_castle_of_eggless_generals_still_sends_a_boss_wave():
    mem = memory(['アマンディーヌ', 'ヘラ'], {'アマンディーヌ': row(None), 'ヘラ': row(None)})
    attacks = [a for a in boss_attacks(mem) if a['source'] == SOURCE]
    assert attacks and attacks[0]['general'] == 'アマンディーヌ'


def test_an_unmeasured_general_stays_a_candidate():
    mem = memory(['アマンディーヌ', 'ヘラ'], {})
    assert [a for a in boss_attacks(mem) if a['source'] == SOURCE]


def test_a_row_without_hp_is_not_proof_of_death_or_unfitness():
    mem = memory(['アマンディーヌ', 'ヘラ'],
                 {'アマンディーヌ': {'egg': None}, 'ヘラ': {'egg': None}})
    assert [a for a in boss_attacks(mem) if a['source'] == SOURCE]


def test_a_freshly_observed_egg_type_keeps_the_general():
    from docich.hanjuku.state import egg_memory
    mem = memory(['アマンディーヌ', 'ヘラ'], {'アマンディーヌ': row(None), 'ヘラ': row(None)})
    egg_memory.observe(mem, 'アマンディーヌ', egg='スロットエッグ', uses=4,
                       present=True, source=egg_memory.STATUS)
    attacks = [a for a in boss_attacks(mem) if a['source'] == SOURCE]
    assert attacks and attacks[0]['general'] == 'アマンディーヌ'


def test_a_stale_egg_type_does_not_make_a_measured_eggless_row_usable():
    # #4415 still holds for ordering: a stale egg type cannot outrank the newer
    # measured no-egg row, so the general stays on the weak/eggless side even
    # though he is now an eligible boss-wave candidate.
    mem = memory(['アマンディーヌ', 'ゼウス'],
                 {'アマンディーヌ': row(None), 'ゼウス': row('まねっこエッグ')})
    mem['egg_types'] = {'アマンディーヌ': 'スロットエッグ'}
    attacks = [a for a in boss_attacks(mem) if a['source'] == SOURCE]
    assert attacks and attacks[0]['general'] == 'アマンディーヌ'
