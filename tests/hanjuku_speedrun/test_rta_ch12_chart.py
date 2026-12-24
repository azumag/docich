"""Chapter 12: who counts as serving, and which castle comes next."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import economy, rta_chart


def memory(monkeypatch, *, count=17, gold=200, placed=4, **kw):
    monkeypatch.setenv(rta_chart.ENV, '1')
    monkeypatch.setattr(economy, '_recruit_headcount', lambda mem: (count, True, []))
    monkeypatch.setattr(rta_chart, 'placed_generals', lambda mem: {str(n) for n in range(placed)})
    return {'chapter': 12, 'captured': [], 'lost': [], 'gold': gold, 'month': '12-6', '_records': [], **kw}


def test_generals_still_on_their_way_do_not_count_as_serving(monkeypatch):
    # Seeds 1 and 2 2026-12-25: 17 counted, four at home, no hire for five months.
    mem = memory(monkeypatch)
    assert economy._serving_headcount(mem)[0] == 4
    assert economy._recruit_target(mem) == 12
    assert economy._recruit_shortage(mem)['target'] == 12


def test_twelve_at_hand_are_enough_without_spare_cash(monkeypatch):
    mem = memory(monkeypatch, count=13, placed=12)
    assert economy._recruit_shortage(mem) is None


@pytest.mark.parametrize('switch, serving, target', [('0', 17, 5), ('1', 4, 12)])
def test_the_switch_restores_the_old_count(monkeypatch, switch, serving, target):
    mem = memory(monkeypatch)
    monkeypatch.setenv(rta_chart.ENV, switch)
    assert economy._serving_headcount(mem)[0] == serving
    assert economy._recruit_target(mem) == target


@pytest.mark.parametrize('captured, targets', [
    ([], {'ワフェルダ', 'ブラックランド'}),
    (['ワフェルダ'], {'アファニア', 'バラタリア', 'ブラックランド'}),
    (['ワフェルダ', 'ブラックランド'], {'アファニア', 'バラタリア', 'ヘリオポリス', 'ラグナグ'})])
def test_the_road_goes_on_from_the_castles_taken(monkeypatch, captured, targets):
    mem = memory(monkeypatch, captured=captured)
    sends = {wish['target'] for rule in rta_chart.matched(mem) for wish in rule.get('send', ())}
    assert sends - set(captured) == targets


ALL_OURS = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス', 'バラタリア', 'ラグナグ',
            'ユーフォニア', 'アトランテ', 'ディランダ', 'ファンゴル']


def staged(monkeypatch, *, sent=1000, now=1200, phase='gathering', general=None, **kw):
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    return memory(monkeypatch, captured=list(ALL_OURS), tick=now, boss_staging={'chapter': 12, 'phase': phase},
                  world={'sorties': {'A:1': {'general': general or NAME, 'source': 'アルマムーン',
                                             'target': 'ヘリオポリス', 'purpose': 'move',
                                             'status': 'en_route', 'tick': sent}}}, **kw)


def probe(mem):
    return rta_chart._arrival_probe(mem, {*ALL_OURS, 'アルマムーン'})


def test_the_hub_is_read_for_the_hero_when_every_castle_is_ours(monkeypatch):
    # Two seeds 2026-12-25: he left at 606 and 570; the hub was first read at 1535
    # and 1581, once a lost castle gave the read something to aim at.
    order = probe(staged(monkeypatch))
    assert (order['source'], order['target'], order['roster_probe']) == ('ヘリオポリス', 'ボス', True)


@pytest.mark.parametrize('change', [
    {'now': 1050},                              # still on the road
    {'phase': 'ready'},                         # already seen there
    {'general': 'グレイ'},                       # a follower's arrival unlocks nothing
    {'arrival_probe_tick': {'ヘリオポリス': 1100}}])
def test_the_hub_is_not_read_without_a_hero_due(monkeypatch, change):
    assert probe(staged(monkeypatch, **change)) is None
