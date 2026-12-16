"""#5957: a field battle settles a unique interrupted/unconfirmed launch."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as policy
from docich.hanjuku import month_audit
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku.state.regions import flow as _flow, plan as _plan_region, sorties as _sorties, world as _world

STEP = 'A:abf3ebdb:Mf90828'
GENERAL = 'アルファルファ'
SOURCE = 'テラビル'
TARGET = 'プルートー'


def memory(*, second=False):
    mem = {'chapter': 7, 'month': '18-6', 'tick': 100}
    _world(mem)['sorties'] = {
        STEP: {'general': GENERAL, 'source': SOURCE, 'target': None,
               'planned_target': TARGET, 'status': 'launched_unconfirmed', 'tick': 90},
    }
    if second:
        _world(mem)['sorties']['A:other:M1'] = {
            'general': GENERAL, 'source': SOURCE, 'target': None,
            'planned_target': TARGET, 'status': 'launched_unconfirmed', 'tick': 91}
    _world(mem)['launched_orders'] = {STEP: {'step': STEP, 'general': GENERAL, 'source': SOURCE,
                                             'target': TARGET, 'purpose': 'attack'}}
    _world(mem)['garrison'] = {SOURCE: [GENERAL, '留守番']}
    _plan_region(mem)['orders'] = {STEP: 'launched_unconfirmed'}
    return mem


def confirmed(mem):
    return [row for row in mem.get('_records') or []
            if row.get('decision') == 'sortie_launch_confirmed']


def test_field_encounter_confirms_the_unique_unconfirmed_launch_once():
    mem = memory()
    screen = Screen([], None, GENERAL + 'しょうぐんがてきとそうぐうしました!!',
                    kind='field_encounter_started')
    assert policy.message_step(screen, mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    sortie = _sorties(mem)[STEP]
    assert sortie['status'] == 'en_route'
    assert sortie['launch_confirmed'] is True
    assert _plan_region(mem)['orders'][STEP] == 'launched'
    assert GENERAL not in _world(mem)['garrison'][SOURCE]
    assert mem['month_sorties']['launches'] == 1
    assert len(confirmed(mem)) == 1
    assert confirmed(mem)[0]['observed_metric']['evidence'] == 'field_encounter_observed'

    policy.message_step(screen, mem)
    assert len(confirmed(mem)) == 1
    assert mem['month_sorties']['launches'] == 1


def test_field_encounter_does_not_guess_between_two_live_marches():
    mem = memory(second=True)
    screen = Screen([], None, GENERAL + 'しょうぐんがてきとそうぐうしました!!',
                    kind='field_encounter_started')
    assert policy.message_step(screen, mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert _sorties(mem)[STEP]['status'] == 'launched_unconfirmed'
    assert _plan_region(mem)['orders'][STEP] == 'launched_unconfirmed'
    assert not confirmed(mem)


def test_battle_start_confirms_the_unique_unconfirmed_launch_and_drops_its_probe():
    mem = memory()
    _flow(mem)['launch_probe'] = {STEP: {'general': GENERAL, 'source': SOURCE,
                                         'target': TARGET, 'blind': True, 'kept': True,
                                         'reads': 5, 'tick': 90}}
    screen = Screen([], None, '', kind='battle', battle=Battle('バゲット', 30, GENERAL, 40))
    assert policy.battle_step(screen, mem) == []       # opening stability read
    policy.battle_step(screen, mem)                    # measured battle_start
    assert any(row.get('decision') == 'battle_start' for row in mem.get('_records') or [])
    assert _sorties(mem)[STEP]['status'] == 'en_route'
    assert _sorties(mem)[STEP]['launch_confirmed'] is True
    assert _plan_region(mem)['orders'][STEP] == 'launched'
    assert STEP not in (_flow(mem).get('launch_probe') or {})
    rows = confirmed(mem)
    assert len(rows) == 1
    assert rows[0]['observed_metric']['evidence'] == 'battle_start'
    assert rows[0]['observed_metric']['enemy'] == 'バゲット'
    assert rows[0]['observed_metric']['probe_kept'] is True


def test_order_start_counts_split_read_only_roster_probes():
    rows = [
        {'decision': 'order_start', 'chart_step': 'A:1', 'roster_probe': True},
        {'decision': 'order_start', 'chart_step': 'A:2', 'roster_probe': True},
        {'decision': 'order_start', 'chart_step': 'A:3'},
    ]
    counts = month_audit._decision_counts(rows)
    assert counts['order_start'] == 3
    assert counts['order_start_roster_probe'] == 2
    assert counts['order_start_departure'] == 1
    assert 'order_start_without_launch' in month_audit._signals({}, counts, 0, 0, 0)


def test_read_only_roster_probe_starts_alone_do_not_raise_order_start_without_launch():
    rows = [
        {'decision': 'order_start', 'chart_step': 'A:1', 'roster_probe': True},
        {'decision': 'order_start', 'chart_step': 'A:2', 'roster_probe': True},
    ]
    counts = month_audit._decision_counts(rows)
    assert counts['order_start'] == 2
    assert counts['order_start_roster_probe'] == 2
    assert counts['order_start_departure'] == 0
    assert 'order_start_without_launch' not in month_audit._signals({}, counts, 0, 0, 0)


def test_castle_entry_arrival_settles_the_unconfirmed_launch_and_probe():
    # docich#6786: the attack-entry message is stronger evidence than the
    # marker/roster launch probe.  If it only marks arrival, the probe and
    # launch latch survive into the battle and the month audit falsely sees
    # order_start_without_launch even though the attacker is already fighting.
    mem = memory()
    mem['sortie_launch_pending'] = STEP
    _flow(mem)['launch_probe'] = {STEP: {'general': GENERAL, 'source': SOURCE,
                                         'target': TARGET, 'blind': True, 'kept': True,
                                         'reads': 5, 'tick': 90}}
    screen = Screen([], None, GENERAL + 'しょうぐんが' + TARGET + 'じょうにのりこんだ!!',
                    kind='attack_started')
    assert policy.message_step(screen, mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    sortie = _sorties(mem)[STEP]
    assert sortie['launch_confirmed'] is True
    assert STEP not in (_flow(mem).get('launch_probe') or {})
    assert mem.get('sortie_launch_pending') is None
    assert _plan_region(mem)['orders'][STEP] == 'launched'
    assert GENERAL not in _world(mem)['garrison'][SOURCE]
    assert mem['month_sorties']['launches'] == 1
    rows = confirmed(mem)
    assert len(rows) == 1
    assert rows[0]['observed_metric']['evidence'] == 'attack_entry_arrival'
    assert rows[0]['observed_metric']['probe_blind'] is True
    assert rows[0]['observed_metric']['probe_kept'] is True

    from docich.hanjuku.strategy.orders import _bind_sortie
    _bind_sortie(mem, STEP, TARGET, GENERAL)
    assert len(confirmed(mem)) == 1
    assert mem['month_sorties']['launches'] == 1
