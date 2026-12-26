"""第8話は1人城に残し、主人公を おかざき のハブへ移す。"""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, routes


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(garrison):
    mem = {'chapter': 8, 'month': '5-4', 'tick': 33856, '_records': [], 'lost': [],
           'captured': ['おだわら', 'ながはま', 'おかざき', 'いちじょうだに'],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}, 'orders': {},
           'card_stock': {}, 'card_bought_unseen': {}, 'general_location_unknown': []}
    _world(mem)['garrison'] = {k: list(v) for k, v in garrison.items()}
    _world(mem)['sorties'] = {}
    return mem


def test_the_hero_leaves_for_the_okazaki_hub_with_kept_generals_staying():
    """g1874 第8話 5-4: バゲット・ショコラだけが残る本城から主人公が移る。"""
    mem = memory({
        'あるまむーん': ['どうし', 'バゲット', 'ショコラ'],
        'おかざき': ['バタール'], 'おだわら': ['ヴィーナス'], 'ながはま': ['アルテミス'],
    })
    [move] = [o for o in replan.interim_candidates(mem).values()
              if o.get('hero_hub_move') is True]
    assert (move['general'], move['source'], move['target']) == (
        'どうし', 'あるまむーん', 'おかざき')
    assert orders._ready({**move, 'step': 'I:hero'}, mem)
    assert not [r for r in mem['_records']
                if r.get('decision') == 'hero_hub_move_skipped']


def test_chapter_eight_keeps_one_defender_in_each_castle():
    mem = memory({
        'あるまむーん': ['どうし', 'バゲット', 'ショコラ'],
        'おかざき': ['バタール'], 'おだわら': ['ヴィーナス'], 'ながはま': ['アルテミス'],
    })
    assert not chart.guard_free(8)
    assert chart.sender_min(8) == 2
    assert routes.source_keep(mem, 'おかざき') == 1
    assert not [o for o in replan.interim_candidates(mem).values()
                if o.get('source') == 'おかざき' and o.get('purpose') != 'move']


def test_a_hero_with_no_companion_does_not_empty_the_home_castle():
    mem = memory({'あるまむーん': ['どうし'], 'おかざき': ['バタール']})
    assert not [o for o in replan.interim_candidates(mem).values()
                if o.get('hero_hub_move') is True]
    skipped = [r for r in mem['_records']
               if r.get('decision') == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'


def test_the_hero_hub_move_runs_before_other_sorties_take_his_companion():
    mem = memory({'あるまむーん': ['どうし', 'ゼウス'], 'おかざき': ['バタール']})
    first = next(iter(replan.interim_candidates(mem).values()))
    assert first['general'] == 'どうし'
    assert first.get('hero_hub_move') is True


def test_a_marching_kept_general_does_not_count_as_staying():
    mem = memory({'あるまむーん': ['どうし', 'バゲット'], 'おかざき': ['バタール']})
    _world(mem)['sorties'] = {
        'S1': {'general': 'バゲット', 'target': 'しらかわ', 'status': 'en_route',
               'tick': 33850},
    }
    assert not [o for o in replan.interim_candidates(mem).values()
                if o.get('hero_hub_move') is True]
    skipped = [r for r in mem['_records']
               if r.get('decision') == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'
