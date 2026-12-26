"""Owner 2026-12-26: send a general whose egg broke to the repair house when he can be spared (v2363)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_house as house, hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import house as house_flow
from docich.hanjuku_speedrun.hanjuku.state import egg_memory
from docich.hanjuku_speedrun.hanjuku.state.regions import flow
from docich.hanjuku_speedrun.hanjuku_screen import Screen
from .test_hanjuku_house import castle_status_panel, feed, roster, status

OWNED = ['ビクトリア', 'アルカ', 'ミヒラギアン', 'ネクスドリア', 'マラコビア', 'フヌイヌム']
NAMES = ('どうし', 'ゼウス', 'レモン')


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(names=NAMES, captured=OWNED, **extra):
    mem = {'chapter': 4, 'month': '1-6', 'gold': 250, 'tick': 1000, 'map_idle_tick': 1000,
           'captured': list(captured), 'lost': [], '_records': [],
           'world': {'garrison': {'ビクトリア': list(names)}}, **extra}
    egg_memory.note_beaten(mem, 'ゼウス')
    return mem


def visit(mem):
    return house_flow._beaten_egg_visit(Screen([], None, '', kind='map'), mem)


def test_he_is_looked_up_and_sent_from_his_castle():
    mem = memory()
    assert visit(mem) == [p.pad('x')]
    flow(mem)['house']['phase'] = 'roster'
    assert feed(mem, roster(NAMES, selected=1)) == [p.pad('a')]
    assert feed(mem, status('ゼウス')) == [p.pad('b')]
    assert flow(mem)['house']['pending'] == ['ゼウス']
    assert feed(mem, roster(NAMES, selected=1)) == [p.pad('b')]
    assert flow(mem)['house']['phase'] == 'leave_roster'
    house.step(Screen([], None, '', kind='map'), mem, None)
    state = flow(mem)['house']
    assert state['phase'] == 'find_castle' and state['general'] == 'ゼウス'
    assert state['castles'][0] == 'ビクトリア'


def test_an_egg_that_reads_usable_ends_the_visit_and_frees_him():
    mem = memory()
    visit(mem)
    flow(mem)['house']['phase'] = 'roster'
    feed(mem, roster(NAMES, selected=1))
    feed(mem, status('ゼウス', 'エラベルエッグ4'))
    assert 'ゼウス' not in mem['egg_beaten'] and flow(mem)['house']['pending'] == []


def test_one_try_a_month():
    mem = memory()
    assert visit(mem)
    flow(mem).pop('house')
    assert visit(mem) is None
    mem['month'] = '1-7'
    assert visit(mem)


@pytest.mark.parametrize('change', [
    {'names': ('ゼウス',)},                 # nobody left behind
    {'names': ('どうし', 'ゼウス')},         # the hero left alone
    {'gold': 20},
    {'chapter': 9},
    {'map_idle_tick': 100},                 # a sortie is ready
    {'castle_jump': {'phase': 'menu'}},
])
def test_he_stays_when_he_cannot_be_spared(change):
    assert visit(memory(**change)) is None


def test_an_enemy_castle_on_the_road_keeps_him_home():
    def at_nex(captured):
        return memory(captured=captured, world={'garrison': {'ネクスドリア': list(NAMES)}})
    assert visit(at_nex(OWNED)) == [p.pad('x')]
    assert visit(at_nex([c for c in OWNED if c != 'フヌイヌム'])) is None
    mem = at_nex(OWNED)
    mem['world_flags'] = {'フヌイヌム': {'chapter': 4, 'kind': 'enemy', 'tick': 990}}
    assert visit(mem) is None


def test_the_last_guard_is_not_sent_even_if_the_list_changed():
    mem = memory()
    visit(mem)
    assert not house_flow._sole_defender_repair_due(mem, 'ゼウス', 'ビクトリア')


@pytest.mark.parametrize('names,phase', [(('どうし', 'ゼウス'), 'close'), (NAMES, 'castle_verify')])
def test_the_castle_panel_keeps_a_general_beside_the_hero(names, phase):
    mem = memory()
    visit(mem)
    flow(mem)['house'].update(phase='castle_verify', general='ゼウス', source='ビクトリア', castles=[])
    feed(mem, castle_status_panel(names, 'ビクトリア'))
    assert (flow(mem)['house']['phase'] == 'close') == (phase == 'close')


def test_an_unread_page_does_not_hold_the_recruiting():
    mem = memory()
    visit(mem)
    house_flow._exit(mem, '読めない')
    assert 'recruit_hold' not in mem and 'recruit_roster_recheck' not in mem
