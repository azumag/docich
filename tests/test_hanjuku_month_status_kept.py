"""v2150: 国人数と名簿の人数が合わない月でも、読んだ将軍の状態を翌月へ残す。

g1754 2026-12-22: 16-6 は31人を全員読んだが国人数が32だったため「未完了」で保存され、
16-7 は全員の読み直しから始まった。強い将軍の卵修理は帰還3件の後ろに並び、戦闘で
帰還が中断されるうちに月が替わって、一度も始まらなかった。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.os_layer import roster
from docich.hanjuku.state.regions import flow
# ``arm`` imports it on first use: under the patched ``world._owned`` below it would
# keep the patched function for every later test of the process.
from docich.hanjuku.strategy import corridor as _corridor  # noqa: F401

HUB = chart.hero_hub(12)
IDENTITY = {'runtime_id': 'g1-a', 'game': 'hanjuku-hero', 'generation': 1, 'lease_id': 'x'}
STRONG = ('フリオニール', 'ゼウス')


def castle(broken=False):
    return {'location': 'castle', 'castle': HUB, 'broken': broken, 'hp': 60, 'max_hp': 60,
            'tick': 90}


def camp(hp):
    return {'location': 'camp', 'broken': False, 'hp': hp, 'max_hp': 60, 'tick': 90}


def next_month(phase='ready', chapter=12, dirty=None, unlisted=(), **ledger):
    statuses = {'アクアビット': camp(10), 'ミルフィーユ': camp(30),
                **{name: castle(True) for name in STRONG}, 'シュガー': castle()}
    mem = {'chapter': chapter, 'month': '16-7', 'tick': 100, '_records': [],
           '_run_identity': IDENTITY,
           'world': {'castles': {HUB: 'own'}},
           'country_general_count': {'scope': [chapter, '16-7'], 'count': 32,
                                     'identity': IDENTITY},
           'boss_staging': {'chapter': 12, 'phase': phase, 'since': 0, 'started': 0,
                            'reverts': 0, 'hero_at': HUB},
           'general_statuses': {
               'scope': [chapter, '16-6'], 'identity': IDENTITY, 'statuses': statuses,
               'dirty': dict(dirty or {}), 'pending_joins': [], 'suspected_departures': [],
               'complete': False, 'partial': True, 'unlisted': list(unlisted), 'tick': 90,
               **ledger}}
    return mem


@pytest.fixture(autouse=True)
def _owned(monkeypatch):
    from docich.hanjuku.os_layer import world
    monkeypatch.setattr(world, '_owned', lambda mem: {HUB})


def test_a_full_read_with_a_wrong_headcount_is_reused_next_month():
    mem = next_month(dirty={'シュガー': ['hp']})
    post.arm(mem)
    state = flow(mem)['post_month_status']
    assert set(state['statuses']) == set(mem['general_statuses']['statuses'])
    assert state['dirty'] == ['シュガー']           # only the changed one is opened again
    assert state['complete'] is False               # membership still needs the walk
    assert ('repair', 'フリオニール') in [(j['kind'], j['name']) for j in state['tasks']]
    assert state['scan_after_tasks'] is True


def test_a_walk_with_skipped_generals_is_still_not_reused():
    mem = next_month(partial=False)
    post.arm(mem)
    state = flow(mem)['post_month_status']
    assert state['statuses'] == {} and state['tasks'] == []


def test_a_name_the_walk_did_not_list_is_read_again_before_any_task():
    mem = next_month(unlisted=['フリオニール'], dirty={'フリオニール': ['location']})
    post.arm(mem)
    state = flow(mem)['post_month_status']
    assert 'フリオニール' not in state['statuses'] and state['dirty'] == []
    assert [j['name'] for j in state['tasks'] if j['kind'] == 'repair'] == ['ゼウス']


def test_a_changed_strong_general_is_measured_before_the_repair():
    mem = next_month(dirty={'フリオニール': ['location']})
    post.arm(mem)
    tasks = flow(mem)['post_month_status']['tasks']
    assert [j['name'] for j in tasks if j['kind'] == 'repair'] == ['ゼウス']


def test_battles_keep_marking_the_partial_ledger():
    mem = next_month()
    roster.dirty_status(mem, ['ゼウス'])
    assert mem['general_statuses']['dirty']['ゼウス'] == ['egg', 'hp', 'location']
    assert roster._persistent_status(mem) is None   # never a membership proof


def test_repairs_take_turns_with_recalls_during_the_boss_siege():
    mem = next_month()
    rows = mem['general_statuses']['statuses']
    tasks = post._tasks(rows, list(rows), camp_stays=True, chapter=12, mem=mem)
    kinds = [(j['kind'], j['name']) for j in tasks if j['kind'] in ('recall', 'repair')]
    assert [k for k, _ in kinds] == ['recall', 'repair', 'recall', 'repair']
    assert kinds[0] == ('recall', 'アクアビット')    # the most injured camper still leads


def test_other_phases_keep_every_recall_first():
    mem = next_month(phase='gathering')
    rows = mem['general_statuses']['statuses']
    tasks = post._tasks(rows, list(rows), camp_stays=True, chapter=12, mem=mem)
    assert [j['kind'] for j in tasks] == ['recall', 'recall', 'repair', 'repair']


def test_the_walk_publishes_a_partial_ledger_on_a_headcount_mismatch():
    mem = next_month()
    rows = {name: castle() for name in ('ゼウス', 'シュガー', 'カイン')}
    state = flow(mem)['post_month_status'] = {
        'scope': [12, '16-7'], 'identity': IDENTITY, 'stage': 'roster',
        'names': ['ゼウス', 'シュガー'], 'statuses': rows, 'dirty': [],
        'top_confirmed': True, 'steps': 0, 'started_tick': 50, 'complete': False}
    assert post._complete_scan(mem, state) is True
    ledger = mem['general_statuses']
    assert ledger['complete'] is False and ledger['partial'] is True
    assert ledger['unlisted'] == ['カイン']


def _walk(mem, state, names):
    state.update(names=list(names), dirty=[], top_confirmed=True, stage='roster')
    assert post._complete_scan(mem, state) is True


def test_a_repair_tried_before_the_walk_is_not_tried_again_after_it():
    mem = next_month()
    post.arm(mem)
    state = flow(mem)['post_month_status']
    state['job'] = next(j for j in state['tasks'] if j['kind'] == 'repair')
    tried = state['job']['name']
    post._task_complete(mem, state, result='house_flow_finished')
    _walk(mem, state, state['statuses'])
    repairs = [j['name'] for j in state['tasks'] if j['kind'] == 'repair']
    assert repairs == [name for name in STRONG if name != tried]


def test_a_general_who_fell_during_the_walk_is_measured_next_month():
    mem = next_month()
    post.arm(mem)
    state = flow(mem)['post_month_status']
    roster.defeated(mem, 'ゼウス')
    _walk(mem, state, state['statuses'])
    assert mem['general_statuses']['partial'] is True
    assert set(mem['general_statuses']['dirty']) == {'ゼウス'}


def test_an_unproven_roster_never_drops_an_unknown_location():
    mem = next_month()
    mem['world']['general_location_unknown'] = ['カイン']
    post.arm(mem)
    assert mem['world']['general_location_unknown'] == ['カイン']


def test_the_other_phases_finish_the_early_recalls_before_any_sortie(monkeypatch):
    mem = next_month(phase='gathering')
    post.arm(mem)
    state = flow(mem)['post_month_status']
    assert all(j['kind'] != 'repair' for j in state['tasks'])
    state['job'] = {'kind': 'recall', 'name': 'アクアビット'}
    post._task_complete(mem, state, result='recall_arrival_observed')
    assert 'sortie_turn_launches' not in state
