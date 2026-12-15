"""docich#7026: boss-castle assault wins are not castle ownership."""

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import starter
from docich.hanjuku.os_layer.world import _owned, repair_false_boss_capture
from docich.hanjuku.strategy.campaign import normalize_castle_names
from docich.hanjuku.strategy.replan import _stale_boss_roster_probe
from docich.hanjuku.strategy import orders


def _mem(enemy='ぞうさんだいおう', castle='ボス'):
    return {'chapter': 12, 'tick': 100, '_records': [],
            'captured': ['ヘリオポリス'], 'lost': [],
            'battle': {'enemy': enemy, 'ally': 'ジェラート', 'enemy_hp': 0,
                       'ally_hp': 12, 'castle': castle, 'side': 'attack',
                       'step': 'A:x:M1', 'cards_used': []}}


def test_a_boss_castle_defender_win_is_not_a_capture():
    mem = _mem()
    battle_flow.battle_end(mem, 'map'); battle_flow.battle_end(mem, 'map')
    assert mem['captured'] == ['ヘリオポリス']
    assert 'ボス' not in (mem.get('lost') or [])
    assert 'ボス' not in ((mem.get('world') or {}).get('garrison') or {})
    assert 'ボス' not in (mem.get('roster_read_due') or {})
    result = next(r for r in mem['_records'] if r['decision'] == 'battle_result')
    assert result['outcome'] == 'win'
    assert result['resulting_event'] == 'win'


def test_a_true_boss_win_still_marks_only_the_boss_defeat():
    mem = _mem(enemy=chart.BOSSES[12])
    battle_flow.battle_end(mem, 'map'); battle_flow.battle_end(mem, 'map')
    assert mem['boss_defeated'] == 12
    assert mem['captured'] == ['ヘリオポリス']
    result = next(r for r in mem['_records'] if r['decision'] == 'battle_result')
    assert result['resulting_event'] == 'chapter_12_boss_defeated'


def test_chapter_end_does_not_treat_a_captured_boss_row_as_boss_finished():
    mem = {'chapter': 12, 'captured': ['ボス']}
    assert starter._chapter_boss_finished(mem, 12) is False
    mem['boss_defeated'] = 12
    assert starter._chapter_boss_finished(mem, 12) is True


def test_false_boss_capture_repair_drops_ownership_and_marks_residents_unknown():
    mem = {'chapter': 12, 'tick': 100, '_records': [],
           'captured': ['ヘリオポリス', 'ボス'], 'lost': ['ボス'],
           'roster_read_due': {'ボス': 130},
           'castle_income': {'ボス': 9},
           'castle_ownership': {'ボス': {'owner': 'own'}},
           'castle_defenders': {'ボス': {'general': 'ぞうさんだいおう'}},
           'world': {'garrison': {'ボス': ['ジェラート'], 'ヘリオポリス': ['カシス']},
                     'garrison_partial': {'ボス': ['ジェラート']}}}
    assert repair_false_boss_capture(mem) == ['ボス']
    assert mem['captured'] == ['ヘリオポリス']
    assert mem['lost'] == []
    assert 'ボス' not in mem['roster_read_due']
    assert 'ボス' not in mem['castle_income']
    assert 'ボス' not in mem['castle_ownership']
    assert 'ボス' not in mem['castle_defenders']
    assert 'ボス' not in mem['world']['garrison']
    assert 'ボス' not in mem['world']['garrison_partial']
    assert 'ジェラート' in mem['world']['general_location_unknown']
    assert 'ボス' not in _owned(mem)
    rows = [r for r in mem['_records'] if r['decision'] == 'false_boss_capture_removed']
    assert len(rows) == 1
    assert rows[0]['observed_metric']['captured'] == ['ボス']
    assert rows[0]['observed_metric']['dropped_garrison'] == {'ボス': ['ジェラート']}
    assert repair_false_boss_capture(mem) == []
    assert len([r for r in mem['_records'] if r['decision'] == 'false_boss_capture_removed']) == 1


def test_normalize_castle_names_runs_the_false_capture_repair():
    mem = {'chapter': 12, 'tick': 100, '_records': [], 'captured': ['ボス']}
    normalize_castle_names(mem)
    assert mem['captured'] == []
    assert any(r['decision'] == 'false_boss_capture_removed' for r in mem['_records'])


def test_a_false_boss_capture_row_does_not_hide_the_roster_probe_target():
    chapter = 12
    castles = chart.castles(chapter)
    home = chart.home_castle(chapter)
    mem = {'chapter': chapter, 'tick': 100, '_records': [],
           'captured': [home, 'ボス'], 'country_general_count': {'count': 2},
           'world': {'garrison': {home: ['どうし']}}}
    owned = _owned(mem) & set(castles)
    probe = _stale_boss_roster_probe(mem, chapter, castles, owned, set())
    assert probe is not None
    assert probe['source'] == home
    assert probe['target'] == 'ボス'


def test_boss_defeat_closes_the_boss_target_without_any_capture_row():
    mem = {'chapter': 12, 'boss_defeated': 12, 'captured': []}
    assert orders._boss_target_unlocked({'target': 'ボス'}, mem) is False
