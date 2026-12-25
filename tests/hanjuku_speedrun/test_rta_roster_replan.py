"""g1841 2026-12-25 19:46: a list read showed eighteen generals and none was sent."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.state.regions import plan

HOME = 'アルマムーン'


def planned(**region):
    mem = {'chapter': 12, 'tick': 100, 'chart_plan_tick': 90}
    orders = [{'step': name, 'source': source, 'target': target, 'purpose': 'attack', 'roster_probe': True}
              for name, source, target in (('p1', HOME, 'アトランテ'), ('p2', 'ワフェルダ', 'アファニア'))]
    plan(mem).update(active=None, chart_plan={'source': 'mechanical', 'orders': orders},
                     orders={'p1': 'done'}, **region)
    return mem


@pytest.mark.parametrize('enabled', ['1', '0'])
def test_a_list_read_drops_the_plan_written_before_it(monkeypatch, enabled):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', enabled)
    mem = planned()
    deploy._replan_with_roster(mem, HOME)
    assert (plan(mem)['chart_plan'] is None) is (enabled == '1')
    assert plan(mem)['orders'] == {'p1': 'done'}        # the finished check is not repeated

