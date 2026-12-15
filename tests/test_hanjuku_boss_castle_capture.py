"""docich#7026: a boss-castle guard win is not castle ownership."""

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import campaign


def attack_win(mem, enemy, *, castle='ボス'):
    mem['battle'] = {'away': 1, 'ally': 'ジェラート', 'enemy': enemy,
                     'castle': castle, 'side': 'attack',
                     'enemy_hp': 0, 'ally_hp': 40}
    policy.battle_end(mem, 'map')


def test_a_ch12_boss_castle_guard_win_does_not_capture_the_boss_castle():
    mem = {'chapter': 12, 'tick': 100, 'captured': ['ユーフォニア'], '_records': []}
    attack_win(mem, 'ぞうさんだいおう')

    assert mem['captured'] == ['ユーフォニア']
    assert not mem.get('boss_defeated')
    assert 'ボス' not in (_world(mem).get('garrison') or {})
    battle_result = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert battle_result['resulting_event'] == 'win'
    assert not battle_result['resulting_event'].startswith('captured:')


def test_a_measured_chapter_boss_defeat_also_does_not_make_the_boss_castle_a_normal_holding():
    mem = {'chapter': 12, 'tick': 100, 'captured': ['ユーフォニア'], '_records': []}
    attack_win(mem, chart.BOSSES[12])

    assert mem['boss_defeated'] == 12
    assert mem['captured'] == ['ユーフォニア']
    assert 'ボス' not in (_world(mem).get('garrison') or {})
    battle_result = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert battle_result['resulting_event'] == 'chapter_12_boss_defeated'


def test_normalization_removes_a_legacy_boss_castle_from_captured_once():
    mem = {'chapter': 12, 'tick': 100, 'captured': ['ユーフォニア', 'ボス'], '_records': []}

    assert campaign.normalize_castle_names(mem) is True
    assert mem['captured'] == ['ユーフォニア']
    repairs = [r for r in mem['_records'] if r['decision'] == 'boss_castle_capture_repaired']
    assert len(repairs) == 1
    assert repairs[0]['observed_metric'] == {'castles': ['ボス']}
    assert campaign.normalize_castle_names(mem) is False
