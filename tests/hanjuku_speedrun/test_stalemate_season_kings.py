"""g1841 2026-12-24: two 四季王 beaten and two worn down were "no progress"."""
from docich.hanjuku_speedrun.rta import stalemate


def closed():
    return {'state': 'closed', 'chapter': 4}


def test_each_king_beaten_and_each_quarter_of_its_hp_is_progress():
    data, mem = {'stages': 0, 'chapters': {}}, {'chapter': 4}
    assert stalemate.advance(data, mem, []) == ['chapter']
    # Another chapter-boss reading must not stand in for the kings.
    mem['boss_hp_seen'] = {'castle': '四季王城(南西)', 'monster': 'フォーリシア', 'hp': 428, 'tick': 5}
    assert stalemate.advance(data, mem, []) == ['boss']
    mem['battle'] = {'panel': 'season_king_stack', 'enemy': 'スプリミョーネ', 'enemy_hp': 492,
                     'castle': '四季王城(北東)'}
    assert stalemate.advance(data, mem, []) == ['boss']
    assert stalemate.advance(data, mem, []) == []
    mem['battle']['enemy_hp'] = 174
    assert stalemate.advance(data, mem, []) == ['boss_hp']
    mem['battle']['enemy_hp'] = 380                       # a misread never earns it twice
    assert stalemate.advance(data, mem, []) == []

    mem['season_sites'] = {'四季王城(南東)': closed(), '四季王城(南西)': closed(),
                           '四季王城(北西)': {'state': 'open', 'chapter': 4}}
    assert stalemate.advance(data, mem, []) == ['season_king']
    assert data['chapters']['4']['kings'] == 2
    del mem['season_sites']['四季王城(南東)']              # an unread marker takes nothing back
    assert stalemate.advance(data, mem, []) == []
    mem['season_sites']['四季王城(南東)'] = mem['season_sites']['四季王城(北西)'] = closed()
    assert stalemate.advance(data, mem, []) == ['season_king']
