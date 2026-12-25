"""v2293: the hero joins タタール once three others stand there (owner 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, rta_chart

HOME, HUB = 'アルマムーン', 'タタール'


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def state(hub, home=('どうし', 'バジル', 'フェデリーニ')):
    garrison = {HOME: list(home), HUB: list(hub), 'チリベット': ['アテナ'], 'タプロベイン': ['マスカット'],
                'ゴンダル': ['リーキ'], 'マランマ': ['レモン'], 'ジャンセニア': ['アポロン']}
    return {'chapter': 11, 'month': '13-2', 'tick': 100, '_records': [], 'lost': [], 'orders': {},
            'captured': [c for c in garrison if c != HOME], 'garrison': garrison}


def hero(mem):
    return [o for o in replan.interim_candidates(mem).values() if o['general'] == 'どうし']


def test_he_leaves_first_once_three_stand_at_the_hub():
    mem = state(('シフォン', 'ラズベリー', 'ミルフィーユ'))
    first = next(iter(replan.interim_candidates(mem).values()))
    assert (first['general'], first['source'], first['target']) == ('どうし', HOME, HUB)
    assert first['hero_hub_move'] is True and len(hero(mem)) == 1
    assert orders._ready(dict(first, step='x'), mem)
    mem['rta_marches'] = {'セミヨン': {'target': 'クラボニア', 'due': 973}}
    assert not rta_chart.hands_off(mem, first)      # no march holds him back


def test_two_are_not_enough_and_nobody_waits_for_him():
    mem = state(('シフォン', 'ラズベリー'), home=('どうし', 'バジル', 'フェデリーニ', 'セルリアク'))
    assert not hero(mem)
    moves = [o for o in replan.interim_candidates(mem).values()
             if (o['source'], o['target']) == (HOME, HUB) and o['purpose'] == 'move']
    assert moves and orders._ready(dict(moves[0], step='x'), mem)


def test_the_guards_already_marching_away_do_not_count():
    mem = state(('シフォン', 'ラズベリー', 'ミルフィーユ'))
    mem['rta_marches'] = {}
    mem['sorties'] = {'s': {'general': 'シフォン', 'source': HUB, 'target': 'クラボニア', 'purpose': 'attack',
                            'status': 'en_route', 'tick': 95}}
    assert not hero(mem)


@pytest.mark.parametrize('others, sent', [(2, False), (3, True)])
def test_two_guards_stay_beside_him_at_the_hub(others, sent):
    mem = state(('どうし', 'シフォン', 'ラズベリー', 'ミルフィーユ')[:others + 1], home=('バジル',))
    assert not hero(mem)
    leaving = [o for o in replan.interim_candidates(mem).values() if o['source'] == HUB
               and o.get('roster_probe') is not True and orders._ready(dict(o, step='x'), mem)]
    assert bool(leaving) is sent


def test_only_the_speedrun_chart_does_this(monkeypatch):
    mem = state(('シフォン', 'ラズベリー', 'ミルフィーユ'))
    assert rta_chart.hero_follows(mem)
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert not rta_chart.hero_follows(mem)
